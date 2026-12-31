"""Registo das marcas/slicers suportados pelo Preparar 3MF.

Cada marca indica o slicer que a representa, onde procurar o executável e os
perfis oficiais instalados localmente, e que materiais/bicos são suportados.
A Anycubic mantém o comportamento histórico e é a omissão; a Bambu Studio lê
os perfis BBL instalados no computador e o OrcaSlicer lê os seus perfis
oficiais (não são redistribuídos no pacote).
"""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass
from pathlib import Path

MARCA_PADRAO = "anycubic"


@dataclass(frozen=True)
class Marca:
    id: str
    nome: str
    backend: str
    slicer_nome: str
    conf_nome: str
    vendor: str
    bundled: bool
    prioridade: int
    bicos: tuple[str, ...]
    materiais_por_bico: dict[str, tuple[str, ...]]
    prefixo_perfis: str


MARCAS: tuple[Marca, ...] = (
    Marca(
        id="anycubic",
        nome="Anycubic",
        backend="anycubic-slicer-next",
        slicer_nome="Anycubic Slicer Next",
        conf_nome="AnycubicSlicerNext.conf",
        vendor="Anycubic",
        bundled=True,
        prioridade=0,
        bicos=("0.25", "0.4", "0.6"),
        materiais_por_bico={"0.25": ("PLA", "PETG"), "0.4": ("PLA", "PLA+", "PETG"), "0.6": ("PLA", "PLA+", "PETG")},
        prefixo_perfis="Anycubic",
    ),
    Marca(
        id="bambu",
        nome="Bambu Lab",
        backend="bambu-studio",
        slicer_nome="Bambu Studio",
        conf_nome="BambuStudio.conf",
        vendor="BBL",
        bundled=False,
        prioridade=1,
        bicos=("0.4", "0.6"),
        materiais_por_bico={"0.4": ("PLA", "PLA+", "PETG"), "0.6": ("PLA", "PLA+", "PETG")},
        prefixo_perfis="Bambu",
    ),
    Marca(
        id="creality",
        nome="Creality",
        backend="orca-slicer",
        slicer_nome="OrcaSlicer",
        conf_nome="",
        vendor="Creality",
        bundled=False,
        prioridade=2,
        bicos=("0.4", "0.6"),
        materiais_por_bico={"0.4": ("PLA", "PLA+", "PETG"), "0.6": ("PLA", "PLA+", "PETG")},
        prefixo_perfis="Creality",
    ),
    Marca(
        id="prusa",
        nome="Prusa",
        backend="orca-slicer",
        slicer_nome="OrcaSlicer",
        conf_nome="",
        vendor="Prusa",
        bundled=False,
        prioridade=3,
        bicos=("0.4",),
        materiais_por_bico={"0.4": ("PLA", "PLA+", "PETG")},
        prefixo_perfis="Prusa",
    ),
    Marca(
        id="elegoo",
        nome="Elegoo",
        backend="orca-slicer",
        slicer_nome="OrcaSlicer",
        conf_nome="",
        vendor="Elegoo",
        bundled=False,
        prioridade=4,
        bicos=("0.4", "0.6"),
        materiais_por_bico={"0.4": ("PLA", "PLA+", "PETG"), "0.6": ("PLA", "PLA+", "PETG")},
        prefixo_perfis="Elegoo",
    ),
    Marca(
        id="voron",
        nome="Voron",
        backend="orca-slicer",
        slicer_nome="OrcaSlicer",
        conf_nome="",
        vendor="Voron",
        bundled=False,
        prioridade=5,
        bicos=("0.4", "0.6"),
        materiais_por_bico={"0.4": ("PLA", "PLA+", "PETG"), "0.6": ("PLA", "PLA+", "PETG")},
        prefixo_perfis="Voron",
    ),
)
_POR_ID = {m.id: m for m in MARCAS}
_ALIAS = {
    "anycubic": "anycubic", "anycubic-slicer-next": "anycubic", "anycubic slicer next": "anycubic",
    "slicer next": "anycubic", "slicernext": "anycubic",
    "bambu": "bambu", "bambu lab": "bambu", "bambu-studio": "bambu", "bambu studio": "bambu",
    "bambustudio": "bambu", "bbl": "bambu",
    "creality": "creality", "creality print": "creality",
    "prusa": "prusa", "prusaslicer": "prusa",
    "elegoo": "elegoo",
    "voron": "voron",
}

_PREFIXOS_MARCA = (
    ("bambu", "bambu"),
    ("anycubic", "anycubic"),
    ("creality", "creality"),
    ("prusa", "prusa"),
    ("elegoo", "elegoo"),
    ("voron", "voron"),
)


def marca_id_do_nome(impressora: str | None) -> str | None:
    """Marca reconhecida pelo prefixo do nome, ou None se não for conhecida."""
    nome = str(impressora or "").strip().casefold()
    for prefixo, mid in _PREFIXOS_MARCA:
        if nome.startswith(prefixo):
            return mid
    return None


def normalizar_marca(valor) -> str | None:
    """Devolve o id canónico da marca ou None se não for reconhecida."""
    s = str(valor or "").strip().casefold()
    if not s:
        return None
    return _ALIAS.get(s)


def obter_marca(valor=None) -> Marca:
    """Marca pedida; valores vazios ou legados caem na omissão Anycubic."""
    return _POR_ID[normalizar_marca(valor) or MARCA_PADRAO]


def lista_marcas() -> list[Marca]:
    return sorted(MARCAS, key=lambda m: m.prioridade)


def marca_de_impressora(impressora: str | None, marca=None) -> Marca:
    """Resolve a marca a partir do pedido explícito ou do nome da impressora."""
    if normalizar_marca(marca):
        return obter_marca(marca)
    mid = marca_id_do_nome(impressora)
    if mid:
        return obter_marca(mid)
    return obter_marca("anycubic")


def _env(*nomes: str) -> str:
    for nome in nomes:
        valor = (os.environ.get(nome) or "").strip()
        if valor:
            return valor
    return ""


def _ignorar() -> bool:
    return os.environ.get("PREPARAR3MF_IGNORAR_SLICER") == "1"


# ---- Anycubic (comportamento histórico) ---------------------------------
def _anycubic_exe_candidates() -> list[Path]:
    out: list[Path] = []
    env = _env("PREPARAR3MF_SLICER_EXE", "ANYCUBIC_SLICER_EXE")
    if env:
        out.append(Path(env).expanduser())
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


def _anycubic_data_candidates() -> list[Path]:
    out: list[Path] = []
    env = _env("ANYCUBIC_SLICER_DATA", "PREPARAR3MF_SLICER_DATA")
    if env:
        out.append(Path(env).expanduser())
    if os.name == "nt":
        if os.environ.get("APPDATA"):
            out.append(Path(os.environ["APPDATA"]) / "AnycubicSlicerNext")
        if os.environ.get("LOCALAPPDATA"):
            out.append(Path(os.environ["LOCALAPPDATA"]) / "AnycubicSlicerNext")
    else:
        home = Path.home()
        out += [home / ".config" / "AnycubicSlicerNext",
                home / ".var" / "app" / "AnycubicSlicerNext" / "config" / "AnycubicSlicerNext",
                home / "snap" / "anycubicslicernext" / "current" / ".config" / "AnycubicSlicerNext"]
    return out


# ---- Bambu Studio ---------------------------------------------------------
def _bambu_exe_candidates() -> list[Path]:
    out: list[Path] = []
    env = _env("PREPARAR3MF_BAMBU_EXE", "BAMBU_STUDIO_EXE")
    if env:
        out.append(Path(env).expanduser())
    if os.name == "nt":
        for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)")):
            if base:
                out.append(Path(base) / "Bambu Studio" / "bambu-studio.exe")
        if os.environ.get("LOCALAPPDATA"):
            out.append(Path(os.environ["LOCALAPPDATA"]) / "Programs" / "Bambu Studio" / "bambu-studio.exe")
        out.append(Path("C:/Program Files/Bambu Studio/bambu-studio.exe"))
    else:
        for nome in ("bambu-studio", "BambuStudio", "bambustudio"):
            which = shutil.which(nome)
            if which:
                out.append(Path(which))
        home = Path.home()
        out += [Path("/opt/bambu-studio/bambu-studio"),
                Path("/opt/BambuStudio/bambu-studio"),
                Path("/usr/bin/bambu-studio"),
                Path("/usr/local/bin/bambu-studio"),
                home / ".local" / "bin" / "bambu-studio",
                home / "Applications" / "BambuStudio.AppImage",
                home / "Applications" / "Bambu_Studio.AppImage"]
    return out


def _bambu_data_candidates() -> list[Path]:
    out: list[Path] = []
    env = _env("PREPARAR3MF_BAMBU_DATA", "BAMBU_STUDIO_DATA")
    if env:
        out.append(Path(env).expanduser())
    if os.name == "nt":
        if os.environ.get("APPDATA"):
            out.append(Path(os.environ["APPDATA"]) / "BambuStudio")
        if os.environ.get("LOCALAPPDATA"):
            out.append(Path(os.environ["LOCALAPPDATA"]) / "BambuStudio")
    else:
        home = Path.home()
        out += [home / ".config" / "BambuStudio",
                home / ".var" / "app" / "com.bambulab.BambuStudio" / "config" / "BambuStudio",
                home / "snap" / "bambustudio" / "current" / ".config" / "BambuStudio"]
    return out


# ---- OrcaSlicer -----------------------------------------------------------
def _orca_exe_candidates(marca: Marca) -> list[Path]:
    out: list[Path] = []
    env = _env(f"PREPARAR3MF_{marca.id.upper()}_EXE", "PREPARAR3MF_ORCA_EXE", "ORCA_SLICER_EXE")
    if env:
        out.append(Path(env).expanduser())
    if os.name == "nt":
        for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)")):
            if base:
                out.append(Path(base) / "OrcaSlicer" / "orca-slicer.exe")
        if os.environ.get("LOCALAPPDATA"):
            out.append(Path(os.environ["LOCALAPPDATA"]) / "Programs" / "OrcaSlicer" / "orca-slicer.exe")
        out.append(Path("C:/Program Files/OrcaSlicer/orca-slicer.exe"))
    else:
        for nome in ("orca-slicer", "OrcaSlicer", "orcaslicer"):
            which = shutil.which(nome)
            if which:
                out.append(Path(which))
        home = Path.home()
        out += [
            Path("/opt/orca-slicer/orca-slicer"),
            Path("/opt/OrcaSlicer/orca-slicer"),
            Path("/usr/bin/orca-slicer"),
            Path("/usr/local/bin/orca-slicer"),
            home / ".local" / "bin" / "orca-slicer",
            home / "Applications" / "OrcaSlicer.AppImage",
            home / "Applications" / "orca-slicer.AppImage",
        ]
    return out


def perfis_dir_orca(marca=None) -> Path | None:
    """Pasta ``resources/profiles`` do OrcaSlicer instalado, se tiver o pacote da marca."""
    m = obter_marca(marca or MARCA_PADRAO)
    if m.backend != "orca-slicer":
        return None
    candidatos: list[Path] = []
    env_dir = _env("PREPARAR3MF_ORCA_PROFILES")
    if env_dir:
        candidatos.append(Path(env_dir).expanduser())
    for exe in _orca_exe_candidates(m):
        try:
            if exe.is_file():
                candidatos.append(exe.parent / "resources" / "profiles")
        except OSError:
            continue
    for pasta in candidatos:
        try:
            if pasta.is_dir() and (pasta / f"{m.vendor}.opc").is_file():
                return pasta.resolve()
        except OSError:
            continue
    return None


def _candidatos_exe(marca: Marca) -> list[Path]:
    if marca.backend == "orca-slicer":
        return _orca_exe_candidates(marca)
    return _bambu_exe_candidates() if marca.id == "bambu" else _anycubic_exe_candidates()


def _candidatos_dados(marca: Marca) -> list[Path]:
    if marca.backend == "orca-slicer":
        pasta = perfis_dir_orca(marca.id)
        return [pasta] if pasta is not None else []
    return _bambu_data_candidates() if marca.id == "bambu" else _anycubic_data_candidates()


def localizar_exe(marca=None) -> Path | None:
    m = obter_marca(marca)
    if _ignorar():
        return None
    for p in _candidatos_exe(m):
        try:
            if p.is_file():
                return p.resolve()
        except OSError:
            continue
    return None


def localizar_dados(marca=None) -> Path | None:
    m = obter_marca(marca)
    if _ignorar():
        return None
    if m.backend == "orca-slicer":
        return perfis_dir_orca(m.id)
    for p in _candidatos_dados(m):
        try:
            if p.is_dir() and ((p / "system").is_dir() or (p / m.conf_nome).is_file()):
                return p.resolve()
        except OSError:
            continue
    return None


def fonte_perfis(marca=None, *, exe=None, data=None) -> str:
    """Texto curto e explícito sobre a origem dos perfis usados."""
    m = obter_marca(marca)
    tem_exe = exe if exe is not None else localizar_exe(m)
    tem_data = data if data is not None else localizar_dados(m)
    if m.backend == "orca-slicer":
        if tem_exe is not None and tem_data is not None:
            return "OrcaSlicer instalado com perfis oficiais lidos do computador (só leitura)"
        if tem_data is not None:
            return "perfis oficiais lidos da pasta do OrcaSlicer (executável não encontrado)"
        return "OrcaSlicer não instalado"
    if m.bundled:
        if tem_exe is not None or tem_data is not None:
            return "Slicer instalado com cópia incluída de reserva"
        return "cópia incluída dos perfis (Slicer não instalado)"
    if tem_exe is not None:
        return "Bambu Studio instalado com perfis oficiais lidos do computador"
    if tem_data is not None:
        return "perfis oficiais lidos da pasta do Bambu Studio (executável não encontrado)"
    return "Bambu Studio não instalado"


def versao_slicer(marca=None, *, conf: dict | None = None, exe: Path | None = None) -> str:
    m = obter_marca(marca)
    conf = conf or {}
    versao = str((conf.get("app") or {}).get("version") or "").strip()
    if versao:
        return versao
    if exe is not None and os.name == "nt":
        # A versão também aparece no nome do executável/DLL em algumas builds;
        # sem ficha de versão legível fica vazio em vez de inventar.
        return ""
    return ""
