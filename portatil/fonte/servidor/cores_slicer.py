"""Leitura (só leitura) das cores dos filamentos dos slicers suportados.

Cada slicer guarda as cores das bobinas no seu próprio ficheiro de
configuração, fora da aplicação:

- **Anycubic Slicer Next** (ACE 2 Pro): ``%APPDATA%/AnycubicSlicerNext/
  AnycubicSlicerNext.conf``, bloco ``anycubic_presets`` (por máquina/bico),
  campo ``filament_colors`` e nomes em ``filament_01``…/``filament``.
- **Bambu Studio** (AMS): ``%APPDATA%/BambuStudio/BambuStudio.conf``,
  ``presets.filament_colors`` e ``presets.filaments`` (nomes dos filamentos).
- **OrcaSlicer** (Creality, Prusa, Elegoo, Voron): ``%APPDATA%/OrcaSlicer/
  OrcaSlicer.conf``, lista ``orca_presets`` com ``filament_colors``,
  ``filament``/``filaments`` e ``machine``.

A aplicação **nunca escreve** nesses ficheiros nem em qualquer pasta dos
slicers: este módulo só lê. Devolve até 4 slots com a cor normalizada
``#rrggbb`` e o material inferido do nome do perfil (PLA, PLA+ ou PETG). A UI
mostra o resultado ao utilizador, que tem de o confirmar e guardar em
``Avançado > Bobinas e slots``.
"""

from __future__ import annotations

import json
import os
import re
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

from motor.cores import normalizar_cor

_MAX_SLOTS = 4

# backend -> (nome do conf, pasta do conf, fonte legível)
_BACKENDS: dict[str, dict] = {
    "anycubic": {
        "conf": "AnycubicSlicerNext.conf",
        "pasta": "AnycubicSlicerNext",
        "fonte": "Anycubic Slicer Next",
        "lista": "anycubic_presets",
        "chaves": ("anycubic_presets",),
    },
    "bambu": {
        "conf": "BambuStudio.conf",
        "pasta": "BambuStudio",
        "fonte": "Bambu Studio",
        "lista": None,
        "chaves": ("presets", "bambu_presets"),
    },
    "orca": {
        "conf": "OrcaSlicer.conf",
        "pasta": "OrcaSlicer",
        "fonte": "OrcaSlicer",
        "lista": "orca_presets",
        "chaves": ("orca_presets",),
    },
}

_ALIAS = {
    "anycubic": "anycubic", "anycubic-slicer-next": "anycubic", "anycubic slicer next": "anycubic",
    "slicer next": "anycubic", "slicernext": "anycubic",
    "bambu": "bambu", "bambu lab": "bambu", "bambu-studio": "bambu", "bambu studio": "bambu",
    "bambustudio": "bambu", "bbl": "bambu",
    "orca": "orca", "orcaslicer": "orca", "orca-slicer": "orca", "orca slicer": "orca",
    "creality": "orca", "prusa": "orca", "elegoo": "orca", "voron": "orca",
    "creality print": "orca", "prusaslicer": "orca",
}

_ENV_CONF = {
    "anycubic": ("PREPARAR3MF_SLICER_NEXT_CONF", "ANYCUBIC_SLICER_DATA", "PREPARAR3MF_SLICER_DATA",
                 "PREPARAR3MF_SLICER_NEXT_DATA"),
    "bambu": ("PREPARAR3MF_BAMBU_CONF", "PREPARAR3MF_BAMBU_DATA", "BAMBU_STUDIO_DATA"),
    "orca": ("PREPARAR3MF_ORCA_CONF", "PREPARAR3MF_ORCA_DATA", "ORCA_SLICER_DATA"),
}


def _norm(texto) -> str:
    s = str(texto or "").strip().lower()
    return "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")


def backend_da_marca(marca) -> str | None:
    """Mapeia a marca pedida para o backend do slicer correspondente."""
    s = _norm(marca)
    if not s:
        return None
    return _ALIAS.get(s)


def conf_candidatos(marca="anycubic") -> list[Path]:
    """Caminhos possíveis do conf do slicer da marca (só leitura)."""
    backend = backend_da_marca(marca) or "anycubic"
    info = _BACKENDS[backend]
    nome = info["conf"]
    out: list[Path] = []
    for env_name in _ENV_CONF[backend]:
        valor = (os.environ.get(env_name) or "").strip()
        if not valor:
            continue
        p = Path(valor).expanduser()
        out.append(p if p.suffix.lower() == ".conf" else (p / nome))
    if os.name == "nt":
        for env_name in ("APPDATA", "LOCALAPPDATA"):
            base = os.environ.get(env_name)
            if base:
                out.append(Path(base) / info["pasta"] / nome)
    else:
        home = Path.home()
        out += [
            home / ".config" / info["pasta"] / nome,
            home / ".var" / "app" / "com.bambulab.BambuStudio" / "config" / "BambuStudio" / nome,
            home / ".var" / "app" / "io.github.softfever.OrcaSlicer" / "config" / "OrcaSlicer" / nome,
            home / ".var" / "app" / "AnycubicSlicerNext" / "config" / "AnycubicSlicerNext" / nome,
            home / "snap" / "bambustudio" / "current" / ".config" / "BambuStudio" / nome,
            home / "snap" / "orcaslicer" / "current" / ".config" / "OrcaSlicer" / nome,
            home / "snap" / "anycubicslicernext" / "current" / ".config" / "AnycubicSlicerNext" / nome,
        ]
    vistos: list[Path] = []
    for p in out:
        if p not in vistos:
            vistos.append(p)
    return vistos


def _ler_conf(path: Path) -> dict | None:
    """Lê o JSON do conf; o ficheiro pode ter um comentário MD5 no fim."""
    try:
        raw = path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return None
    i = raw.find("{")
    if i < 0:
        return None
    try:
        obj, _end = json.JSONDecoder().raw_decode(raw, i)
    except ValueError:
        return None
    return obj if isinstance(obj, dict) else None


def _material_do_nome(nome) -> str:
    u = str(nome or "").upper()
    for mat in ("PLA+", "PETG", "PLA"):
        if mat in u:
            return mat
    return ""


def _nomes_filamento(preset: dict) -> list[str]:
    """Nomes dos filamentos do preset (Bambu, Orca ou Anycubic)."""
    nomes: list[str] = []
    for i in range(1, 65):
        v = preset.get(f"filament_{i:02d}")
        if v:
            nomes.append(str(v))
    if not nomes:
        if isinstance(preset.get("filaments"), list):
            nomes = [str(x) for x in preset["filaments"] if x]
        elif preset.get("filament"):
            nomes = [str(preset["filament"])]
    return nomes


def _escolher_preset(presets, impressora=None, bico=None) -> dict | None:
    if isinstance(presets, dict):
        presets = [presets]
    if not isinstance(presets, list):
        return None
    validos = [p for p in presets if isinstance(p, dict) and str(p.get("filament_colors") or "").strip()]
    if not validos:
        return None
    pedido = _separar_maquina_bico(impressora)
    if pedido is None:
        return None
    imp, bico_nome = pedido
    boc = _normalizar_bico(bico)
    if bico_nome and boc and bico_nome != boc:
        return None
    alvo_bico = boc or bico_nome
    if not imp or not alvo_bico:
        return None
    for p in validos:
        atual = _separar_maquina_bico(p.get("machine"))
        if atual is None:
            continue
        maq, maq_bico = atual
        if maq_bico is None:
            continue
        if maq == imp and maq_bico == alvo_bico:
            return p
    # Sem correspondência exata de máquina+bico: nunca adivinhar outra máquina.
    return None


_RE_NOZZLE = re.compile(r"^(.*?)\s+([0-9]+(?:[.,][0-9]+)?)\s+nozzle\s*$", re.IGNORECASE)


def _normalizar_bico(valor) -> str | None:
    s = _norm(valor)
    if not s:
        return None
    s = re.sub(r"\s*(?:mm|nozzle)\s*$", "", s).strip()
    if not s:
        return None
    try:
        return f"{float(s.replace(',', '.')):g}"
    except ValueError:
        return " ".join(s.split())


def _separar_maquina_bico(texto) -> tuple[str, str | None] | None:
    """Separa ``<máquina> <bico> nozzle`` em (máquina normalizada, bico)."""
    s = " ".join(_norm(texto).split())
    if not s:
        return None
    m = _RE_NOZZLE.match(s)
    if not m:
        return s, None
    maq = m.group(1).strip()
    try:
        bico = f"{float(m.group(2).replace(',', '.')):g}"
    except ValueError:
        return s, None
    return maq, bico


def _extrair_slots(preset: dict) -> list[dict]:
    cores = [str(c).strip() for c in str(preset.get("filament_colors") or "").split(",")]
    nomes = _nomes_filamento(preset)
    slots: list[dict] = []
    for i, cor_bruta in enumerate(cores[:_MAX_SLOTS], 1):
        cor = normalizar_cor(cor_bruta)
        if not cor:
            continue
        nome = nomes[i - 1] if i - 1 < len(nomes) else ""
        slots.append({
            "indice": i,
            "cor": cor,
            "material": _material_do_nome(nome),
            "filamento": nome[:120],
        })
    return slots


def _preset_do_backend(backend: str, obj: dict, impressora, bico) -> dict | None:
    if backend == "bambu":
        pres = obj.get("presets")
        if isinstance(pres, dict) and str(pres.get("filament_colors") or "").strip():
            escolhido = _escolher_preset([pres], impressora, bico)
            if escolhido is not None:
                return escolhido
        lista = obj.get("bambu_presets")
        if isinstance(lista, list):
            return _escolher_preset(lista, impressora, bico)
        return None
    return _escolher_preset(obj.get(_BACKENDS[backend]["lista"]), impressora=impressora, bico=bico)


def ler_cores_slicer(impressora=None, bico=None, marca=None, conf_path=None) -> dict:
    """Deteção só de leitura. Nunca levanta exceção nem escreve nada."""
    backend = backend_da_marca(marca) if marca is not None else None
    if backend is None:
        # Sem marca explícita: tentar Anycubic Slicer Next (ACE 2 Pro), depois Bambu e Orca.
        ordem = ["anycubic", "bambu", "orca"]
    else:
        ordem = [backend]
    escolhido: Path | None = None
    obj: dict | None = None
    usado: str = ordem[0]
    for b in ordem:
        caminhos = [Path(conf_path).expanduser()] if conf_path else conf_candidatos(b)
        achado = False
        for p in caminhos:
            if not p.is_file():
                continue
            lido = _ler_conf(p)
            if lido is not None:
                escolhido, obj, usado, achado = p, lido, b, True
                break
        if achado:
            break
    if obj is None or escolhido is None:
        nomes = " / ".join(_BACKENDS[b]["fonte"] for b in ordem)
        return {
            "disponivel": False,
            "marca": backend or "",
            "motivo": f"Não encontrei o ficheiro de configuração do {nomes} neste computador.",
            "slots": [],
        }
    preset = _preset_do_backend(usado, obj, impressora=impressora, bico=bico)
    if preset is None:
        return {
            "disponivel": False,
            "marca": usado,
            "fonte": _BACKENDS[usado]["fonte"],
            "motivo": f"O {_BACKENDS[usado]['fonte']} ainda não tem presets com cores guardadas.",
            "ficheiro": str(escolhido),
            "slots": [],
        }
    slots = _extrair_slots(preset)
    if not slots:
        return {
            "disponivel": False,
            "marca": usado,
            "fonte": _BACKENDS[usado]["fonte"],
            "motivo": f"O preset do {_BACKENDS[usado]['fonte']} não tem cores válidas.",
            "ficheiro": str(escolhido),
            "slots": [],
        }
    try:
        mtime = datetime.fromtimestamp(escolhido.stat().st_mtime, timezone.utc).isoformat(timespec="seconds")
    except OSError:
        mtime = ""
    return {
        "disponivel": True,
        "marca": usado,
        "fonte": _BACKENDS[usado]["fonte"],
        "ficheiro": str(escolhido),
        "atualizado_em": mtime,
        "maquina": str(preset.get("machine") or ""),
        "processo": str(preset.get("process") or ""),
        "slots": slots,
        "aviso": f"Cores lidas do {_BACKENDS[usado]['fonte']} (só leitura). Revê e guarda os slots para as usar.",
    }
