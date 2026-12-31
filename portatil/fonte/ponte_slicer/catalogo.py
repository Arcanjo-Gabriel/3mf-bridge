"""Catálogo de perfis dos slicers suportados, só de leitura.

A Anycubic Slicer Next mantém a prioridade histórica: perfis do Slicer
instalado, pasta do utilizador e cópia incluída como fallback. A Bambu Studio
e o OrcaSlicer leem os perfis oficiais da instalação local e da pasta do
utilizador; não há cópia incluída desses perfis no pacote.

Nunca se escreve na pasta de dados dos slicers nem se usam dados de projetos
antigos. A escolha de marca é explícita; sem marca, a omissão é Anycubic.
"""

from __future__ import annotations

import copy
import json
from dataclasses import dataclass, field
from pathlib import Path

from motor.caminhos import recursos_dir
from .marcas import (
    Marca, fonte_perfis, localizar_dados as _localizar_dados, localizar_exe as _localizar_exe,
    obter_marca, versao_slicer,
)

KINDS = ("machine", "process", "filament")
_IDENTIDADE_INCLUDE = {
    "name", "type", "from", "inherits", "instantiation", "include", "setting_id",
}


def localizar_exe(marca=None) -> Path | None:
    return _localizar_exe(marca)


def localizar_dados_instalados(marca=None) -> Path | None:
    return _localizar_dados(marca)


def _ler_conf(data: Path, nome_conf: str) -> dict:
    """Lê o bloco JSON do conf, mesmo com comentários/lixo depois dele.

    Um conf inexistente não é erro (o slicer pode ainda não o ter criado).
    Um conf existente mas ilegível levanta ``ValueError`` para o chamador o
    registar em ``erro_carga`` em vez de o silenciar.
    """
    if not nome_conf:
        return {}
    path = data / nome_conf
    try:
        text = path.read_text(encoding="utf-8-sig", errors="replace")
    except FileNotFoundError:
        return {}
    inicio = text.find("{")
    if inicio < 0:
        raise ValueError(f"O ficheiro {nome_conf} não contém um objeto JSON.")
    try:
        conf, _fim = json.JSONDecoder().raw_decode(text, inicio)
    except ValueError as e:
        raise ValueError(f"O ficheiro {nome_conf} tem JSON inválido: {e}") from e
    if not isinstance(conf, dict):
        raise ValueError(f"O ficheiro {nome_conf} não contém um objeto JSON.")
    return conf


@dataclass
class Preset:
    name: str
    kind: str
    source: str          # "pacote" | "slicer-instalado" | "utilizador"
    path: Path
    raw: dict = field(repr=False)
    marca: str = "anycubic"

    @property
    def visible(self) -> bool:
        return self.source == "utilizador" or str(self.raw.get("instantiation", "true")).lower() == "true"

    @property
    def installed(self) -> bool:
        return self.source in ("slicer-instalado", "utilizador")


class PresetStore:
    def __init__(self, marca=None) -> None:
        self.marca_obj: Marca = obter_marca(marca)
        self.marca = self.marca_obj.id
        self._resolve_cache: dict[tuple[int, str], dict] = {}
        self.reload()

    def reload(self) -> None:
        self._resolve_cache = {}
        self.erro_carga = ""
        self.exe = _localizar_exe(self.marca)
        self.data = _localizar_dados(self.marca)
        self.bundled_root = (recursos_dir() / "perfis-slicer") if self.marca_obj.bundled else None
        try:
            self.conf = _ler_conf(self.data, self.marca_obj.conf_nome) if self.data else {}
        except (OSError, ValueError) as exc:
            self.conf = {}
            self.erro_carga = f"Não foi possível ler {self.marca_obj.conf_nome}: {exc}"
        user_folder = (self.conf.get("app") or {}).get("preset_folder") or "default"
        presets: dict[str, dict[str, Preset]] = {k: {} for k in KINDS}
        shadowed: dict[str, dict[str, Preset]] = {k: {} for k in KINDS}
        origens: list[str] = []

        if self.marca_obj.backend == "orca-slicer":
            self.user_folder = user_folder
            self.shadowed = shadowed
            self.presets = presets
            self.origens = origens
            if self.exe is not None and self.data is not None:
                try:
                    from .orca_opc import perfis_orca_em_cache

                    perfis = perfis_orca_em_cache(self.data, self.marca_obj.vendor)
                except Exception as exc:
                    self.erro_carga = str(exc)
                    return
                pacote = self.data / f"{self.marca_obj.vendor}.opc"
                origens.append(str(pacote))
                biblioteca = self.data / "OrcaFilamentLibrary.opc"
                if biblioteca.is_file():
                    origens.append(str(biblioteca))
                for kind in KINDS:
                    for nome, cfg in perfis.get(kind, {}).items():
                        presets[kind][nome] = Preset(
                            nome, kind, "slicer-instalado", pacote, dict(cfg), self.marca)
            return

        def carregar(kind: str, path: Path, source: str) -> None:
            try:
                raw = json.loads(path.read_text(encoding="utf-8-sig"))
            except (OSError, ValueError):
                return
            if not isinstance(raw, dict) or raw.get("type") == "machine_model":
                return
            name = raw.get("name") or path.stem
            if isinstance(name, str):
                presets[kind][name] = Preset(name, kind, source, path, raw, self.marca)

        def scan_vendor(root: Path, source: str, kinds: tuple[str, ...] = KINDS) -> None:
            """root contém diretamente machine/process/filament."""
            if not root.is_dir():
                return
            origens.append(str(root))
            for kind in kinds:
                pasta = root / kind
                if not pasta.is_dir():
                    continue
                for path in sorted(pasta.rglob("*.json")):
                    carregar(kind, path, source)

        def scan_vendors(root: Path, source: str) -> None:
            """root contém pastas por fabricante; lê só a pasta da marca."""
            if not root.is_dir():
                return
            vendor = root / self.marca_obj.vendor
            if vendor.is_dir():
                scan_vendor(vendor, source)
                return
            # Alguns perfis antigos guardam o fabricante com outra capitalização.
            for filho in sorted(p for p in root.iterdir() if p.is_dir()):
                if filho.name.casefold() == self.marca_obj.vendor.casefold():
                    scan_vendor(filho, source)
                    return

        # 1. Cópia incluída (só Anycubic), 2. instalação por cima.
        if self.bundled_root is not None:
            scan_vendors(self.bundled_root, "pacote")
        if self.exe is not None:
            scan_vendors(self.exe.parent / "resources" / "profiles", "slicer-instalado")
        if self.data is not None:
            system_dir = self.data / "system"
            scan_vendors(system_dir, "slicer-instalado")
            user_root = self.data / "user" / user_folder
            if user_root.is_dir():
                for kind in KINDS:
                    system = dict(presets[kind])
                    origens.append(str(user_root / kind))
                    pasta = user_root / kind
                    if not pasta.is_dir():
                        continue
                    for path in sorted(pasta.rglob("*.json")):
                        carregar(kind, path, "utilizador")
                    shadowed[kind] = {n: p for n, p in system.items() if presets[kind].get(n) is not p}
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
                base = [p for p in base if not p.installed or p.name.startswith(self.marca_obj.prefixo_perfis)]
            if len(base) == 1:
                return base[0]
            matches = fitting or matches
        nomes = ", ".join(sorted(p.name for p in matches)[:15])
        raise LookupError(f"'{name}' é ambíguo para {kind}; candidatos: {nomes}")

    def _resolve_preset(self, kind: str, preset: Preset, ativos: set[int]) -> dict:
        """Resolve herança e includes de um preset, com deteção de ciclos."""
        cache_key = (id(preset), kind)
        if cache_key in self._resolve_cache:
            return copy.deepcopy(self._resolve_cache[cache_key])
        if id(preset) in ativos:
            raise ValueError(f"Ciclo de herança no perfil '{preset.name}'.")
        ativos = set(ativos)
        ativos.add(id(preset))
        chain: list[Preset] = []
        p: Preset | None = preset
        vistos: set[int] = set()
        while p is not None:
            if id(p) in vistos:
                raise ValueError(f"Ciclo de herança no perfil '{p.name}'.")
            vistos.add(id(p))
            chain.append(p)
            parent = p.raw.get("inherits") or ""
            p = self._parent(kind, p)
            if parent and p is None:
                raise LookupError(f"{kind} '{chain[-1].name}' herda de '{parent}', que não existe.")
        merged: dict = {}
        for base in reversed(chain):
            for inc in base.raw.get("include") or []:
                if not isinstance(inc, str) or not inc.strip():
                    continue
                inc_preset = self.presets[kind].get(inc)
                if inc_preset is None:
                    raise LookupError(f"{kind} '{base.name}' inclui '{inc}', que não existe.")
                if id(inc_preset) in ativos:
                    raise ValueError(f"Ciclo de include no perfil '{inc_preset.name}'.")
                inc_cfg = self._resolve_preset(kind, inc_preset, ativos)
                for k, v in inc_cfg.items():
                    if k not in _IDENTIDADE_INCLUDE and not k.startswith("_"):
                        merged[k] = copy.deepcopy(v)
            for k, v in base.raw.items():
                if k == "include":
                    continue
                merged[k] = copy.deepcopy(v)
        top = chain[0]
        merged["name"] = top.name
        merged["type"] = kind
        merged["inherits"] = ""
        merged.pop("include", None)
        # O CLI só aceita "system" ou "User" aqui.
        merged["from"] = "system" if top.source != "utilizador" else "User"
        merged["_origem_pacote"] = top.source
        self._resolve_cache[cache_key] = copy.deepcopy(merged)
        return merged

    def resolve(self, kind: str, name: str) -> dict:
        preset = self.get(kind, name)
        return self._resolve_preset(kind, preset, set())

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
        if isinstance(compatible, str):
            compatible = [compatible]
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
                    "caminho": str(p.path), "marca": self.marca}
            if p.source == "utilizador":
                item["inherits"] = p.raw.get("inherits", "")
            if printer and kind != "machine" and not compatible:
                item["compatible"] = False
            out.append(item)
        out.sort(key=lambda d: (d["source"] != "utilizador", d["name"]))
        return out

    def status(self) -> dict:
        version = (self.conf.get("app") or {}).get("version") or versao_slicer(
            self.marca, conf=self.conf, exe=self.exe)
        counts = {k: sum(p.visible for p in self.presets[k].values()) for k in KINDS}
        instalados = sum(1 for k in KINDS for p in self.presets[k].values() if p.installed and p.visible)
        return {
            "marca": self.marca,
            "marca_id": self.marca_obj.id,
            "marca_nome": self.marca_obj.nome,
            "backend": self.marca_obj.backend,
            "slicer_nome": self.marca_obj.slicer_nome,
            "exe": str(self.exe) if self.exe else "",
            "exe_existe": bool(self.exe),
            "versao": version,
            "data_dir": str(self.data) if self.data else "",
            "perfis": counts,
            "perfis_instalados_visiveis": instalados,
            "perfis_do_pacote": sum(p.visible for k in KINDS for p in self.presets[k].values() if p.source == "pacote"),
            "prioridade": "Slicer instalado > cópia incluída" if self.marca_obj.bundled else "Perfis oficiais instalados localmente (só leitura)",
            "origens": self.origens[:12],
            "fonte_perfis": fonte_perfis(self.marca, exe=self.exe, data=self.data),
            "erro_carga": self.erro_carga,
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
