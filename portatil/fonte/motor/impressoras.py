"""Catálogo de impressoras Anycubic suportadas.

A lista é calculada a partir dos perfis oficiais do Anycubic Slicer Next
(instalado ou cópia incluída): uma máquina só é oferecida para um bico se
existirem os perfis Standard de todos os objetivos das regras e os perfis de
filamento necessários (PLA/PETG e, fora de 0.25, PLA+). Isto evita prometer
uma impressora que o motor não consegue preparar.

A impressora por omissão continua a ser a Anycubic Kobra S1 Max (Combo + ACE
2 Pro), preservando o comportamento e os dados das versões anteriores.
"""

from __future__ import annotations

import re
from collections import defaultdict

IMPRESSORA_PADRAO = "Anycubic Kobra S1 Max"
IMPRESSORA_PADRAO_ROTULO = "Anycubic Kobra S1 Max Combo + ACE 2 Pro"
BICOS_SUPORTADOS = ("0.25", "0.4", "0.6")
ROTULOS = {IMPRESSORA_PADRAO: IMPRESSORA_PADRAO_ROTULO}
_RE_MAQUINA = re.compile(r"^(Anycubic .+?)\s+(\d+(?:\.\d+)?)\s+nozzle$", re.IGNORECASE)
_MATERIAIS_POR_BICO = {"0.25": ("PLA", "PETG"), "0.4": ("PLA", "PLA+", "PETG"), "0.6": ("PLA", "PLA+", "PETG")}


def base_slicer(valor) -> str | None:
    """Normaliza um rótulo/nome de perfil para o nome-base do perfil Slicer.

    Aceita o rótulo histórico ``Anycubic Kobra S1 Max Combo + ACE 2 Pro``, o
    nome-base e um perfil ``... 0.4 nozzle``. Devolve ``None`` para valores
    que não pareçam uma impressora Anycubic.
    """
    s = str(valor or "").strip()
    if not s:
        return None
    if s.casefold() in (IMPRESSORA_PADRAO_ROTULO.casefold(), IMPRESSORA_PADRAO.casefold()):
        return IMPRESSORA_PADRAO
    m = _RE_MAQUINA.match(s)
    if m:
        return m.group(1).strip()
    if s.casefold().startswith("anycubic "):
        return s
    return None


def rotulo(base: str | None) -> str:
    b = base_slicer(base)
    return ROTULOS.get(b or "", b or IMPRESSORA_PADRAO_ROTULO)


def eh_padrao(impressora: str | None) -> bool:
    return base_slicer(impressora) == IMPRESSORA_PADRAO


def tem_ace_2_pro(impressora: str | None) -> bool:
    """Só a configuração por omissão tem o ACE 2 Pro confirmado."""

    return base_slicer(impressora) == IMPRESSORA_PADRAO


def _alturas_objetivo(bico: str) -> list[str]:
    try:
        from .regras import obter_regras

        objetivos = obter_regras()["stl"]["objetivos"]
        alturas = {f"{float(o['camadas'][bico]):.2f}" for o in objetivos.values()
                   if isinstance(o, dict) and bico in (o.get("camadas") or {})}
        return sorted(alturas)
    except Exception:  # regras ausentes/inválidas: não inventar disponibilidade
        return []


def _entrada_padrao() -> dict:
    return {"id": IMPRESSORA_PADRAO, "rotulo": IMPRESSORA_PADRAO_ROTULO,
            "bicos": list(BICOS_SUPORTADOS), "ace": True}


def listar_disponiveis(store=None) -> list[dict]:
    """Impressoras Anycubic com perfis completos para pelo menos um bico."""
    try:
        if store is None:
            from ponte_slicer.catalogo import PresetStore
            store = PresetStore()
        maquinas = [p.name for p in store.presets.get("machine", {}).values()
                    if getattr(p, "visible", False) and p.name.lower().startswith("anycubic ")]
        processos = {p.name for p in store.presets.get("process", {}).values() if getattr(p, "visible", False)}
        filamentos = {p.name for p in store.presets.get("filament", {}).values() if getattr(p, "visible", False)}
    except Exception:
        return [_entrada_padrao()]
    grupos: dict[str, list[str]] = defaultdict(list)
    for nome in maquinas:
        m = _RE_MAQUINA.match(nome)
        if not m:
            continue
        base, bico = m.group(1).strip(), m.group(2)
        if bico in BICOS_SUPORTADOS:
            grupos[base].append(bico)
    disponiveis: list[dict] = []
    for base, bicos in grupos.items():
        bons: list[str] = []
        for bico in sorted(set(bicos), key=float):
            alturas = _alturas_objetivo(bico)
            if not alturas:
                continue
            maquina = f"{base} {bico} nozzle"
            if not all(f"{h}mm Standard @{maquina}" in processos for h in alturas):
                continue
            materiais = _MATERIAIS_POR_BICO[bico]
            if not all(f"Anycubic {mat} @{maquina}" in filamentos for mat in materiais):
                continue
            bons.append(bico)
        if bons:
            disponiveis.append({"id": base, "rotulo": rotulo(base), "bicos": bons, "ace": tem_ace_2_pro(base)})
    if not disponiveis:
        return [_entrada_padrao()]
    return sorted(disponiveis, key=lambda x: (x["id"] != IMPRESSORA_PADRAO, x["id"].casefold()))


def bicos_para(impressora: str | None, lista: list[dict] | None = None) -> list[str]:
    base = base_slicer(impressora) or IMPRESSORA_PADRAO
    for item in (lista if lista is not None else listar_disponiveis()):
        if item.get("id") == base:
            return list(item.get("bicos") or [])
    return []


def suporta(impressora: str | None, bico: str, lista: list[dict] | None = None) -> bool:
    return str(bico) in bicos_para(impressora, lista)


def maquina_para(impressora: str | None, bico: str) -> str:
    base = base_slicer(impressora) or IMPRESSORA_PADRAO
    return f"{base} {bico} nozzle"
