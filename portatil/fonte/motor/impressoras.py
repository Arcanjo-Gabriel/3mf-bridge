"""Catálogo dinâmico de impressoras de várias marcas.

A lista é calculada a partir dos perfis oficiais instalados de cada slicer
(Anycubic Slicer Next e Bambu Studio; a Anycubic tem ainda a cópia incluída de
reserva). Uma máquina só é oferecida para um bico se existirem os perfis
oficiais completos dos objetivos/materiais que o motor consegue preparar.

A Anycubic Kobra S1 Max (Combo + ACE 2 Pro) continua a ser a omissão e os dados
antigos sem marca continuam a ser interpretados como dessa impressora.
"""

from __future__ import annotations

import re
from collections import defaultdict

from ponte_slicer import adaptadores as _adaptadores
from ponte_slicer.marcas import lista_marcas, marca_de_impressora, obter_marca

IMPRESSORA_PADRAO = "Anycubic Kobra S1 Max"
IMPRESSORA_PADRAO_ROTULO = "Anycubic Kobra S1 Max Combo + ACE 2 Pro"
BICOS_SUPORTADOS = ("0.25", "0.4", "0.6")
ROTULOS = {IMPRESSORA_PADRAO: IMPRESSORA_PADRAO_ROTULO}
_RE_MAQUINA = re.compile(r"^(Anycubic .+?)\s+(\d+(?:\.\d+)?)\s+nozzle$", re.IGNORECASE)
_RE_BAMBU = re.compile(r"^(Bambu Lab .+?)\s+(\d+(?:\.\d+)?)\s+nozzle$", re.IGNORECASE)


def base_slicer(valor) -> str | None:
    """Normaliza um rótulo/nome de perfil para o nome-base da impressora.

    Aceita o rótulo histórico ``Anycubic Kobra S1 Max Combo + ACE 2 Pro``, nomes
    base e perfis ``... 0.4 nozzle`` de Anycubic ou Bambu Lab. Devolve ``None``
    para valores que não pareçam uma impressora de uma marca suportada.
    """
    s = str(valor or "").strip()
    if not s:
        return None
    if s.casefold() in (IMPRESSORA_PADRAO_ROTULO.casefold(), IMPRESSORA_PADRAO.casefold()):
        return IMPRESSORA_PADRAO
    m = _RE_MAQUINA.match(s)
    if m:
        return m.group(1).strip()
    m = _RE_BAMBU.match(s)
    if m:
        base = m.group(1).strip()
        if " template " in base.casefold():
            return None
        return base
    if s.casefold().startswith("anycubic ") or s.casefold().startswith("bambu lab "):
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


def marca_id(impressora: str | None = None, marca: str | None = None) -> str:
    return marca_de_impressora(base_slicer(impressora) or impressora, marca).id


def marca_info(marca=None) -> dict:
    m = obter_marca(marca) if marca is not None else obter_marca(IMPRESSORA_PADRAO)
    return _adaptadores.info_marca(m.id)


def info_marca(marca=None) -> dict:
    """Alias usado pelos módulos de recomendações/IA."""
    return marca_info(marca)


def marcas_disponiveis() -> list[dict]:
    return _adaptadores.status_marcas()


def listar_marcas() -> list[dict]:
    return [_adaptadores.info_marca(m.id) for m in lista_marcas()]


def _entrada_padrao() -> dict:
    return {"id": IMPRESSORA_PADRAO, "rotulo": IMPRESSORA_PADRAO_ROTULO,
            "bicos": list(BICOS_SUPORTADOS), "ace": True,
            "marca": "Anycubic", "marca_id": "anycubic", "marca_nome": "Anycubic",
            "backend": "anycubic-slicer-next", "slicer": "Anycubic Slicer Next",
            "perfil_id": IMPRESSORA_PADRAO, "sistema_cores": "ACE 2 Pro (confirmado só na S1 Max)"}


def listar_disponiveis(store=None, marca=None) -> list[dict]:
    """Impressoras de todas as marcas (ou de uma) com perfis completos para algum bico."""
    if store is not None and marca is None:
        marca = getattr(store, "marca", None)
    if marca is None and store is None:
        itens = _adaptadores.listar_todas()
    else:
        itens = _adaptadores.listar_impressoras(marca, store=store)
    for item in itens:
        item.setdefault("marca_id", marca_id(item.get("id")))
        item["rotulo"] = rotulo(item.get("id"))
        m = obter_marca(item["marca_id"])
        item.setdefault("marca", m.nome)
        item.setdefault("marca_nome", m.nome)
        item.setdefault("backend", m.backend)
        item.setdefault("slicer", m.slicer_nome)
    return sorted(itens, key=lambda x: (x["id"] != IMPRESSORA_PADRAO, x.get("marca_id") != "anycubic", x["id"].casefold()))


def bicos_para(impressora: str | None, lista: list[dict] | None = None) -> list[str]:
    base = base_slicer(impressora) or IMPRESSORA_PADRAO
    mid = marca_id(base)
    for item in (lista if lista is not None else listar_disponiveis(marca=mid)):
        if item.get("id") == base and item.get("marca_id", mid) == mid:
            return list(item.get("bicos") or [])
    return []


def suporta(impressora: str | None, bico: str, lista: list[dict] | None = None) -> bool:
    return str(bico) in bicos_para(impressora, lista)


def maquina_para(impressora: str | None, bico: str) -> str:
    base = base_slicer(impressora) or IMPRESSORA_PADRAO
    return f"{base} {bico} nozzle"


def bicos_suportados(marca=None) -> tuple[str, ...]:
    return tuple(_adaptadores.bicos_da_marca(marca))


def ajustes_locais_ativos(impressora: str | None = None, marca=None) -> bool:
    return _adaptadores.ajustes_locais_ativos(impressora, marca)


def perfis_para(impressora: str | None, bico: str, material: str, camada: str) -> dict:
    return _adaptadores.nomes_perfis(marca_id(impressora), base_slicer(impressora) or IMPRESSORA_PADRAO, bico, material, camada)


def filamento_para(impressora: str | None, bico: str, material: str) -> str | None:
    return _adaptadores.filamento_para(marca_id(impressora), base_slicer(impressora) or IMPRESSORA_PADRAO, bico, material)


def material_base_para(impressora: str | None, material: str, bico: str) -> str:
    return _adaptadores.material_base(marca_id(impressora), material, bico)


def perfil_base_calibracao(material: str, bico: str, impressora: str | None = None, marca=None) -> str | None:
    return _adaptadores.perfil_base_calibracao(material, bico, base_slicer(impressora), marca=marca)
