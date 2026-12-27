"""Catálogo de perfis do Slicer Next, só de leitura.

Prioridade:
1. perfis do Slicer instalado (recursos da instalação e pasta de sistema do
   utilizador, apenas lidos);
2. perfis do utilizador do Slicer instalado (apenas lidos);
3. cópia incluída no pacote (usada quando o Slicer não está instalado).

Nunca se lê nem escreve em pastas de plugins/dados externos nem no plugin antigo. A pasta de
dados do Slicer nunca é escrita por este módulo.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path

from motor.caminhos import recursos_dir

KINDS = ("machine", "process", "filament")
NOMES_EXE = {"nt": "AnycubicSlicerNext.exe", "posix": "AnycubicSlicerNext"}


def _windows_data_candidates() -> list[Path]:
    out = []
    if os.environ.get("APPDATA"):
        out.append(Path(os.environ["APPDATA"]) / "AnycubicSlicerNext")
    if os.environ.get("LOCALAPPDATA"):
        out.append(Path(os.environ["LOCALAPPDATA"]) / "AnycubicSlicerNext")
    return out


def _linux_data_candidates() -> list[Path]:
    home = Path.home()
    return [home / ".config" / "AnycubicSlicerNext",
            home / ".var" / "app" / "AnycubicSlicerNext" / "config" / "AnycubicSlicerNext",
            home / "snap" / "anycubicslicernext" / "current" / ".config" / "AnycubicSlicerNext"]


def _exe_candidates() -> list[Path]:
    envs = [os.environ.get("PREPARAR3MF_SLICER_EXE"), os.environ.get("ANYCUBIC_SLICER_EXE")]
    out = [Path(e).expanduser() for e in envs if e]
    if os.name == "nt":
        for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)")):
            if base:
                out.append(Path(base) / "AnycubicSlicerNext" / "AnycubicSlicerNext.exe")
        out.append(Path("C:/Program Files/AnycubicSlicerNext/AnycubicSlicerNext.exe"))
    else:
        which = shutil.which("AnycubicSlicerNext") or shutil.which("anycubicslicernext")
        if which:
            out.append(Path(which))
        home = Path.home()
        out += [Path("/opt/AnycubicSlicerNext/AnycubicSlicerNext"),
                Path("/opt/anycubic-slicer-next/AnycubicSlicerNext"),
                Path("/usr/bin/AnycubicSlicerNext"),
                Path("/usr/local/bin/AnycubicSlicerNext"),
                home / ".local" / "bin" / "AnycubicSlicerNext",
                home / "Applications" / "AnycubicSlicerNext.AppImage"]
    return out


def _data_candidates() -> list[Path]:
    env = os.environ.get("ANYCUBIC_SLICER_DATA") or os.environ.get("PREPARAR3MF_SLICER_DATA")
    out = [Path(env).expanduser()] if env else []
    out += _windows_data_candidates() if os.name == "nt" else _linux_data_candidates()
    return out


def localizar_exe() -> Path | None:
    if os.environ.get("PREPARAR3MF_IGNORAR_SLICER") == "1":
        return None
    for p in _exe_candidates():
        try:
            if p.is_file():
                return p.resolve()
        except OSError:
            continue
    return None


def localizar_dados_instalados() -> Path | None:
    if os.environ.get("PREPARAR3MF_IGNORAR_SLICER") == "1":
        return None
    for p in _data_candidates():
        try:
            if p.is_dir() and ((p / "system").is_dir() or (p / "AnycubicSlicerNext.conf").is_file()):
                return p.resolve()
        except OSError:
            continue
    return None


@dataclass
class Preset:
    name: str
    kind: str
    source: str          # "pacote" | "slicer-instalado" | "utilizador"
    path: Path
    raw: dict = field(repr=False)

    @property
    def visible(self) -> bool:
        return self.source == "utilizador" or str(self.raw.get("instantiation", "true")).lower() == "true"

    @property
    def installed(self) -> bool:
        return self.source in ("slicer-instalado", "utilizador")


def _ler_conf(data: Path) -> dict:
    path = data / "AnycubicSlicerNext.conf"
    try:
        text = path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return {}
    text = re.sub(r"\n#[^\n]*\s*$", "", text.rstrip())
    try:
        conf = json.loads(text)
    except ValueError:
        return {}
    return conf if isinstance(conf, dict) else {}


class PresetStore:
    def __init__(self) -> None:
        self.reload()

    def reload(self) -> None:
        self.exe = localizar_exe()
        self.data = localizar_dados_instalados()
        self.bundled_root = recursos_dir() / "perfis-slicer"
        self.conf = _ler_conf(self.data) if self.data else {}
        user_folder = (self.conf.get("app") or {}).get("preset_folder") or "default"
        presets: dict[str, dict[str, Preset]] = {k: {} for k in KINDS}
        shadowed: dict[str, dict[str, Preset]] = {k: {} for k in KINDS}
        origens: list[str] = []

        def scan_root(root: Path, source: str, kinds: tuple[str, ...] = KINDS) -> None:
            if not root.is_dir():
                return
            origens.append(str(root))
            for vendor in sorted(p for p in root.iterdir() if p.is_dir()):
                for kind in kinds:
                    for path in sorted((vendor / kind).rglob("*.json")):
                        try:
                            raw = json.loads(path.read_text(encoding="utf-8-sig"))
                        except (OSError, ValueError):
                            continue
                        if not isinstance(raw, dict) or raw.get("type") == "machine_model":
                            continue
                        name = raw.get("name") or path.stem
                        if isinstance(name, str):
                            presets[kind][name] = Preset(name, kind, source, path, raw)

        # 1. Cópia incluída primeiro (fallback), 2. instalação por cima.
        if self.bundled_root.is_dir():
            scan_root(self.bundled_root, "pacote")
        if self.exe is not None:
            scan_root(self.exe.parent / "resources" / "profiles", "slicer-instalado")
        if self.data is not None:
            system_dir = self.data / "system"
            if system_dir.is_dir():
                origens.append(str(system_dir))
                for vendor in sorted(p for p in system_dir.iterdir() if p.is_dir()):
                    for kind in KINDS:
                        for path in sorted((vendor / kind).rglob("*.json")):
                            try:
                                raw = json.loads(path.read_text(encoding="utf-8-sig"))
                            except (OSError, ValueError):
                                continue
                            if not isinstance(raw, dict) or raw.get("type") == "machine_model":
                                continue
                            name = raw.get("name") or path.stem
                            if isinstance(name, str):
                                presets[kind][name] = Preset(name, kind, "slicer-instalado", path, raw)
            user_root = self.data / "user" / user_folder
            if user_root.is_dir():
                for kind in KINDS:
                    system = dict(presets[kind])
                    origens.append(str(user_root / kind))
                    for path in sorted((user_root / kind).rglob("*.json")):
                        try:
                            raw = json.loads(path.read_text(encoding="utf-8-sig"))
                        except (OSError, ValueError):
                            continue
                        if not isinstance(raw, dict) or raw.get("type") == "machine_model":
                            continue
                        name = raw.get("name") or path.stem
                        if isinstance(name, str):
                            presets[kind][name] = Preset(name, kind, "utilizador", path, raw)
                    shadowed[kind] = {n: p for n, p in system.items() if presets[kind][n] is not p}
        self.user_folder = user_folder
        self.presets = presets
        self.shadowed = shadowed
        self.origens = origens

    # ---- lookup ---------------------------------------------------------
    def _parent(self, kind: str, preset: Preset) -> Preset | None:
        parent = preset.raw.get("inherits") or ""
        if not isinstance(parent, str) or not parent:
            return None
        if parent == preset.name:
            return self.shadowed[kind].get(parent)
        return self.presets[kind].get(parent)

    def get(self, kind: str, name: str, printer: str | None = None) -> Preset:
        table = self.presets[kind]
        if name in table:
            return table[name]
        lowered = name.lower()
        matches = [p for n, p in table.items() if lowered in n.lower() and p.visible]
        if len(matches) == 1:
            return matches[0]
        if not matches:
            raise LookupError(f"Nenhum perfil {kind} corresponde a '{name}'.")
        exact = [p for p in matches if p.name.lower() == lowered]
        if exact:
            return exact[0]
        if printer and kind != "machine":
            fitting = [p for p in matches if self.is_compatible(kind, p.name, printer)]
            if len(fitting) == 1:
                return fitting[0]
            base = [p for p in fitting if p.name.split(" @")[0].strip().lower() == lowered]
            if len(base) > 1:
                base = [p for p in base if not p.installed or p.name.startswith("Anycubic")]
            if len(base) == 1:
                return base[0]
            matches = fitting or matches
        nomes = ", ".join(sorted(p.name for p in matches)[:15])
        raise LookupError(f"'{name}' é ambíguo para {kind}; candidatos: {nomes}")

    def resolve(self, kind: str, name: str) -> dict:
        chain: list[Preset] = []
        seen: set[int] = set()
        preset: Preset | None = self.get(kind, name)
        while preset is not None:
            if id(preset) in seen:
                raise ValueError(f"Ciclo de herança no perfil '{preset.name}'.")
            seen.add(id(preset))
            chain.append(preset)
            parent = preset.raw.get("inherits") or ""
            preset = self._parent(kind, preset)
            if parent and preset is None:
                raise LookupError(f"{kind} '{chain[-1].name}' herda de '{parent}', que não existe.")
        merged: dict = {}
        for p in reversed(chain):
            merged.update(p.raw)
        top = chain[0]
        merged["name"] = top.name
        merged["type"] = kind
        merged["inherits"] = ""
        # O CLI do Slicer (BambuStudio) só aceita "system" ou "User" aqui.
        merged["from"] = "system" if top.source != "utilizador" else "User"
        merged["_origem_pacote"] = top.source
        return merged

    def system_root_name(self, kind: str, name: str) -> str:
        seen: set[int] = set()
        preset: Preset | None = self.get(kind, name)
        while preset is not None and id(preset) not in seen:
            if preset.source != "utilizador" and preset.visible:
                return preset.name
            seen.add(id(preset))
            preset = self._parent(kind, preset)
        return name

    def is_compatible(self, kind: str, name: str, printer: str) -> bool:
        try:
            cfg = self.resolve(kind, name)
        except (LookupError, ValueError):
            return False
        compatible = cfg.get("compatible_printers") or []
        if not compatible:
            return True
        return printer in compatible or self.system_root_name("machine", printer) in compatible

    def list(self, kind: str, printer: str | None = None, search: str | None = None,
             include_incompatible: bool = False) -> list[dict]:
        out = []
        for p in self.presets[kind].values():
            if not p.visible:
                continue
            if search and search.lower() not in p.name.lower():
                continue
            compatible = True
            if printer and kind != "machine":
                compatible = self.is_compatible(kind, p.name, printer)
                if not compatible and not include_incompatible:
                    continue
            item = {"name": p.name, "source": p.source, "origem_instalada": p.installed,
                    "caminho": str(p.path)}
            if p.source == "utilizador":
                item["inherits"] = p.raw.get("inherits", "")
            if printer and kind != "machine" and not compatible:
                item["compatible"] = False
            out.append(item)
        out.sort(key=lambda d: (d["source"] != "utilizador", d["name"]))
        return out

    def status(self) -> dict:
        version = (self.conf.get("app") or {}).get("version") or ""
        counts = {k: sum(p.visible for p in self.presets[k].values()) for k in KINDS}
        instalados = sum(1 for k in KINDS for p in self.presets[k].values() if p.installed and p.visible)
        return {
            "exe": str(self.exe) if self.exe else "",
            "exe_existe": bool(self.exe),
            "versao": version,
            "data_dir": str(self.data) if self.data else "",
            "perfis": counts,
            "perfis_instalados_visiveis": instalados,
            "perfis_do_pacote": sum(p.visible for k in KINDS for p in self.presets[k].values() if p.source == "pacote"),
            "prioridade": "Slicer instalado > cópia incluída",
            "origens": self.origens[:12],
        }

    def defaults_for(self, machine: str) -> dict:
        cfg = self.resolve("machine", machine)
        process = cfg.get("default_print_profile")
        filaments = cfg.get("default_filament_profile") or []
        if isinstance(filaments, str):
            filaments = [filaments]
        if not process or not filaments:
            raise ValueError(f"Sem processo/filamento por omissão para '{machine}'.")
        return {"process": process, "filaments": filaments[:1]}
