"""Calibrações por bobina, guardadas apenas no pacote.

Uma calibração é uma medição explícita do utilizador ou uma referência oficial
do perfil do slicer, sempre confirmada (``aceite: true``). Fica ligada a um
slot, material e bico; o plano mostra sempre os valores oficiais e o conflito.
O módulo lê perfis oficiais apenas para a referência pedida pelo utilizador;
não escreve no Slicer, não imprime e não fala com a rede.
"""

from __future__ import annotations

import copy
import json
import os
import uuid
from datetime import date
from pathlib import Path

from .caminhos import dados_dir
from .dominio import BICOS, MATERIAIS
from .erros import ErroPreparacao
from .ficheiro import escrever_texto_atomico
from .impressoras import (
    IMPRESSORA_PADRAO, base_slicer as _base_impressora, marca_id as _marca_id,
    perfil_base_calibracao as _perfil_base_calibracao,
)
from ponte_slicer.marcas import marca_de_impressora, normalizar_marca
from .tempo import agora_iso

ORIGEM_MEDICAO = "medicao"
ORIGEM_REFERENCIA = "referencia_oficial"
ORIGENS = (ORIGEM_MEDICAO, ORIGEM_REFERENCIA)

# campo da calibração -> (chave do perfil, rótulo, unidade, mínimo, máximo)
CAMPOS = {
    "temperatura_c": ("nozzle_temperature", "Temperatura do bico", "°C", 150.0, 350.0),
    "temperatura_primeira_camada_c": ("nozzle_temperature_initial_layer", "Temperatura da 1.ª camada", "°C", 150.0, 350.0),
    "flow_ratio": ("filament_flow_ratio", "Flow ratio", "×", 0.3, 2.0),
    "fluxo_maximo_mm3_s": ("filament_max_volumetric_speed", "Fluxo máximo", "mm³/s", 0.1, 100.0),
    "pressure_advance": ("pressure_advance", "Pressure advance", "", 0.0, 2.0),
}


def _agora() -> str:
    return agora_iso()


def _erro(mensagem: str, codigo: str = "calibracao-invalida", detalhes: dict | None = None) -> ErroPreparacao:
    return ErroPreparacao(codigo, mensagem, detalhes)


def caminho_calibracoes() -> Path:
    personalizado = (os.environ.get("PREPARAR3MF_CALIBRACOES") or os.environ.get("DSH_3MF_CALIBRACOES") or "").strip()
    if personalizado:
        return Path(personalizado).expanduser().resolve()
    return dados_dir() / "calibracoes.json"


def perfil_base_para(material: str, bico: str, impressora: str | None = None) -> str | None:
    """Perfil oficial de partida quando o material/bico não tem perfil próprio."""
    material, bico = str(material).strip().upper(), str(bico).replace(",", ".")
    return _perfil_base_calibracao(material, bico, _base_impressora(impressora) or IMPRESSORA_PADRAO)


def _numero(dados: dict, campo: str) -> float:
    valor = dados.get(campo)
    if isinstance(valor, bool) or not isinstance(valor, (int, float)):
        raise _erro(f"O campo {campo} tem de ser numérico.")
    n = float(valor)
    if not (CAMPOS[campo][3] <= n <= CAMPOS[campo][4]):
        raise _erro(f"O campo {campo} tem de estar entre {CAMPOS[campo][3]:g} e {CAMPOS[campo][4]:g}.")
    return int(n) if n.is_integer() else n


def _origem(dados: dict) -> str:
    origem = str(dados.get("origem") or ORIGEM_MEDICAO).strip().lower()
    if origem not in ORIGENS:
        raise _erro("A origem da calibração tem de ser 'medicao' ou 'referencia_oficial'.")
    return origem


def _perfil_oficial_referencia(dados: dict, material: str, bico: str, impressora: str, marca: str,
                               permitir_legado: bool = False) -> dict:
    """Valida os metadados da referência oficial e devolve uma cópia normalizada."""
    bruto = dados.get("perfil_oficial") if isinstance(dados, dict) else None
    if not isinstance(bruto, dict):
        raise _erro(
            "A referência oficial precisa dos metadados do perfil oficial usado (nome, material, bico e impressora).",
            "referencia-oficial-invalida",
        )
    nome = str(bruto.get("nome") or "").strip()[:200]
    mat_ref = str(bruto.get("material") or "").strip().upper()
    bico_ref = str(bruto.get("bico_mm") or "").replace(",", ".").strip().removesuffix("mm").strip()
    imp_ref = _base_impressora(bruto.get("impressora")) or ""
    slicer = str(bruto.get("slicer") or "").strip()[:80]
    fonte_perfis = str(bruto.get("fonte_perfis") or "").strip()[:200]
    marca_ref = str(bruto.get("marca") or "").strip().lower()[:40]
    legado = False
    if permitir_legado and not all((nome, mat_ref, bico_ref, imp_ref, marca_ref, slicer, fonte_perfis)):
        # Referências gravadas antes desta validação estrita continuam
        # legíveis e não são apagadas; ficam marcadas explicitamente como
        # legado e são completadas apenas em memória a partir do próprio item.
        legado = True
        nome = nome or str(dados.get("nome") or "").strip()[:200] or "Perfil oficial legado"
        mat_ref = mat_ref or material
        bico_ref = bico_ref or bico
        imp_ref = imp_ref or _base_impressora(dados.get("impressora")) or impressora
        marca_ref = marca_ref or marca
        slicer = slicer or _marca_id(imp_ref)
        fonte_perfis = fonte_perfis or str(dados.get("fonte") or "Referência oficial legada")[:200]
    em_falta = [
        nome_campo for nome_campo, valor in (
            ("nome", nome), ("material", mat_ref), ("bico_mm", bico_ref),
            ("impressora", imp_ref), ("marca", marca_ref), ("slicer", slicer),
            ("fonte_perfis", fonte_perfis),
        ) if not valor
    ]
    if em_falta:
        raise _erro(
            "A referência oficial precisa de todos os metadados de proveniência: "
            + ", ".join(em_falta)
            + ". Usa novamente o botão do perfil oficial.",
            "referencia-oficial-invalida",
            {"campos_em_falta": em_falta},
        )
    if mat_ref != material:
        raise _erro("A referência oficial não corresponde ao material selecionado; usa o botão novamente.", "referencia-oficial-invalida")
    if bico_ref != bico:
        raise _erro("A referência oficial não corresponde ao bico selecionado; usa o botão novamente.", "referencia-oficial-invalida")
    if imp_ref != impressora:
        raise _erro("A referência oficial não corresponde à impressora selecionada; usa o botão novamente.", "referencia-oficial-invalida")
    if marca_ref != marca:
        raise _erro("A referência oficial não corresponde à marca da impressora selecionada; usa o botão novamente.", "referencia-oficial-invalida")
    perfil = {
        "nome": nome, "slicer": slicer, "marca": marca, "fonte_perfis": fonte_perfis,
        "material": material, "bico_mm": bico, "impressora": impressora,
    }
    if legado:
        perfil["legado"] = True
        perfil["legado_motivo"] = "metadados de proveniência incompletos na versão anterior"
    return perfil


def _validar_item(dados: dict, *, id_existente: str | None = None, criado_em: str | None = None,
                  permitir_legado: bool = False) -> dict:
    if not isinstance(dados, dict):
        raise _erro("A calibração tem de ser um objeto.")
    slot = dados.get("slot")
    if isinstance(slot, str) and slot.strip().isdigit():
        slot = int(slot.strip())
    if isinstance(slot, bool) or not isinstance(slot, int) or not (1 <= slot <= 4):
        raise _erro("O slot tem de ser um número inteiro entre 1 e 4.")
    material = str(dados.get("material") or "").strip().upper()
    if material not in MATERIAIS:
        raise _erro("O material da calibração tem de ser PLA, PLA+ ou PETG.")
    bico = str(dados.get("bico_mm") or "").replace(",", ".").strip().removesuffix("mm").strip()
    if bico not in BICOS:
        raise _erro("O bico da calibração tem de ser 0.25, 0.4 ou 0.6 mm.")
    imp_raw = dados.get("impressora")
    impressora = _base_impressora(imp_raw) if str(imp_raw or "").strip() else IMPRESSORA_PADRAO
    if not impressora:
        raise _erro("A impressora da calibração tem de ser de uma marca suportada.")
    marca_obj = marca_de_impressora(impressora, dados.get("marca") or dados.get("marca_id"))
    marca_pedida = normalizar_marca(dados.get("marca") or dados.get("marca_id"))
    if marca_pedida and marca_pedida != marca_obj.id:
        raise _erro("A marca da calibração não corresponde à impressora indicada.")
    origem = _origem(dados)
    aceite = dados.get("aceite") is True
    if not aceite:
        if origem == ORIGEM_REFERENCIA:
            raise _erro(
                "A referência só pode ser guardada depois de confirmares que aceitas usá-la nas propostas (não é uma medição desta bobina). Marca a confirmação explícita.",
                "calibracao-sem-aceitacao",
            )
        raise _erro(
            "A calibração só pode ser guardada depois de confirmares que os valores foram medidos nesta bobina e que aceitas usá-los. Marca a confirmação explícita.",
            "calibracao-sem-aceitacao",
        )
    nome = str(dados.get("nome") or "").strip()[:80] or f"Slot {slot}"
    fonte = str(dados.get("fonte") or "").strip()
    if not fonte:
        raise _erro("A fonte da calibração é obrigatória (por exemplo: torre de temperatura + teste de fluxo no Slicer Next).")
    if len(fonte) > 400:
        raise _erro("A fonte da calibração é demasiado longa (máximo 400 caracteres).")
    try:
        data_cal = date.fromisoformat(str(dados.get("data") or "")).isoformat()
    except ValueError as e:
        raise _erro("A data da calibração tem de estar no formato AAAA-MM-DD.") from e
    marca = str(dados.get("bobina_marca") or "").strip()[:80]
    cor = str(dados.get("bobina_cor") or "").strip()[:32]
    if cor:
        from .cores import normalizar_cor
        cor = normalizar_cor(cor) or cor
    item = {
        "id": id_existente or str(uuid.uuid4()),
        "slot": slot,
        "nome": nome,
        "material": material,
        "bico_mm": bico,
        "impressora": impressora,
        "marca": marca_obj.id,
        "marca_nome": marca_obj.nome,
        "backend": marca_obj.backend,
        "slicer": marca_obj.slicer_nome,
        "aceite": True,
        "origem": origem,
        "fonte": fonte,
        "data": data_cal,
        "perfil_base": _perfil_base_calibracao(material, bico, impressora, marca=marca_obj.id),
        "criado_em": criado_em or _agora(),
        "atualizado_em": _agora(),
        "bobina_marca": marca,
        "bobina_cor": cor,
        "bobina_nome": str(dados.get("bobina_nome") or "")[:80],
    }
    if dados.get("bobina_anterior") is not None:
        item["bobina_anterior"] = dados["bobina_anterior"]
    if dados.get("bobina_mudanca_confirmada_em"):
        item["bobina_mudanca_confirmada_em"] = str(dados["bobina_mudanca_confirmada_em"])[:40]
    if origem == ORIGEM_REFERENCIA:
        item["perfil_oficial"] = _perfil_oficial_referencia(
            dados, material, bico, impressora, marca_obj.id, permitir_legado=permitir_legado,
        )
    for campo in CAMPOS:
        item[campo] = _numero(dados, campo)
    return item


def _estrutura(calibracoes: list[dict]) -> dict:
    return {"schema": 3, "calibracoes": calibracoes}


def _ler_bruto(caminho: Path) -> dict:
    if not caminho.exists():
        return _estrutura([])
    try:
        bruto = json.loads(caminho.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as e:
        raise _erro(f"Não foi possível ler o ficheiro de calibrações: {caminho}", "calibracoes-ilegiveis") from e
    if not isinstance(bruto, dict) or bruto.get("schema") not in (1, 2, 3) or not isinstance(bruto.get("calibracoes"), list):
        raise _erro("O ficheiro de calibrações não tem o formato esperado (schema 1/2/3).", "calibracoes-invalidas")
    return bruto


def _gravar(caminho: Path, calibracoes: list[dict]) -> None:
    payload = _estrutura(calibracoes)
    payload["atualizado_em"] = _agora()
    texto = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    escrever_texto_atomico(caminho, texto)


def listar_calibracoes(caminho: str | Path | None = None) -> list[dict]:
    p = Path(caminho).expanduser().resolve() if caminho else caminho_calibracoes()
    bruto = _ler_bruto(p)
    saida = []
    vistos: set[tuple[int, str, str, str, str]] = set()
    for item in bruto["calibracoes"]:
        if not isinstance(item, dict):
            raise _erro("O ficheiro de calibrações contém um item que não é objeto.", "calibracoes-invalidas")
        id_existente = item.get("id") if isinstance(item.get("id"), str) and item.get("id") else None
        valido = _validar_item(item, id_existente=id_existente, criado_em=item.get("criado_em"),
                               permitir_legado=True)
        if "atualizado_em" in item and isinstance(item["atualizado_em"], str):
            valido["atualizado_em"] = item["atualizado_em"]
        chave = (valido["slot"], valido["material"], valido["bico_mm"], valido["impressora"], valido["marca"])
        if chave in vistos:
            raise _erro("Há mais de uma calibração para o mesmo slot, material, bico e impressora.", "calibracoes-duplicadas")
        vistos.add(chave)
        saida.append(valido)
    return sorted(saida, key=lambda x: (x["slot"], x["material"], x["bico_mm"]))


def obter_calibracao(slot: int, material: str, bico: str, caminho: str | Path | None = None,
                     marca: str | None = None, cor: str | None = None,
                     impressora: str | None = None) -> dict | None:
    material = str(material or "").strip().upper()
    bico = str(bico or "").replace(",", ".").strip()
    alvo_imp = _base_impressora(impressora) or IMPRESSORA_PADRAO
    alvo_m = _marca_id(alvo_imp)
    for c in listar_calibracoes(caminho):
        if (c["slot"] == slot and c["material"] == material and c["bico_mm"] == bico
                and c.get("impressora", IMPRESSORA_PADRAO) == alvo_imp
                and c.get("marca", "anycubic") == alvo_m and c["aceite"]):
            if marca is not None or cor is not None:
                from .cores import normalizar_cor
                cor_ok = normalizar_cor(str(cor or "")) == normalizar_cor(str(c.get("bobina_cor") or ""))
                marca_ok = str(marca or "").strip().casefold() == str(c.get("bobina_marca") or "").strip().casefold()
                if not (cor_ok and marca_ok):
                    return None
            return copy.deepcopy(c)
    return None


def estado_calibracao_slot(slot: dict, material: str, bico: str, caminho: str | Path | None = None,
                           impressora: str | None = None) -> dict:
    """Diz se há calibração para a bobina atual ou se a bobina mudou.

    A calibração só é aplicada quando marca e cor guardadas coincidem com as
    do slot. Se o utilizador trocar de bobina no mesmo slot, a UI tem de
    confirmar a mudança antes de a calibração voltar a ser usada.
    """
    from .cores import normalizar_cor
    indice = int(slot.get("indice") or 0)
    material = str(material or slot.get("material") or "").strip().upper()
    bico = str(bico or "").replace(",", ".").strip()
    alvo_imp = _base_impressora(impressora) or IMPRESSORA_PADRAO
    alvo_m = _marca_id(alvo_imp)
    atual = next((c for c in listar_calibracoes(caminho)
                  if (c["slot"] == indice and c["material"] == material and c["bico_mm"] == bico
                      and c.get("impressora", IMPRESSORA_PADRAO) == alvo_imp
                      and c.get("marca", "anycubic") == alvo_m)), None)
    if atual is None:
        return {"estado": "nenhuma", "calibracao": None}
    cor_atual = normalizar_cor(str(slot.get("cor") or "")) or str(slot.get("cor") or "")
    cor_cal = normalizar_cor(str(atual.get("bobina_cor") or "")) or str(atual.get("bobina_cor") or "")
    marca_atual = str(slot.get("marca") or "").strip()
    marca_cal = str(atual.get("bobina_marca") or "").strip()
    if (not marca_cal or not cor_cal or cor_atual.casefold() != cor_cal.casefold()
            or marca_atual.casefold() != marca_cal.casefold()):
        return {
            "estado": "bobina-alterada",
            "calibracao": copy.deepcopy(atual),
            "bobina_anterior": {"marca": marca_cal, "cor": cor_cal, "nome": atual.get("bobina_nome", "")},
            "bobina_atual": {"marca": marca_atual, "cor": cor_atual, "nome": slot.get("nome", "")},
            "mensagem": (
                f"A calibração do slot {indice} está ligada à bobina {marca_cal or 'sem marca'} {cor_cal or 'sem cor'}, "
                f"mas o slot está agora com {marca_atual or 'sem marca'} {cor_atual or 'sem cor'}. "
                "Confirma a mudança de bobina (ou completa a marca e a cor, se a calibração é antiga) antes de voltar a usar esta calibração."
            ),
        }
    return {"estado": "ativa", "calibracao": copy.deepcopy(atual), "bobina": {"marca": marca_atual, "cor": cor_atual}}


def guardar_calibracao(dados: dict, caminho: str | Path | None = None, slots: list[dict] | None = None) -> dict:
    """Cria ou substitui a calibração do mesmo slot+material+bico (requer aceite)."""
    p = Path(caminho).expanduser().resolve() if caminho else caminho_calibracoes()
    calibracoes = listar_calibracoes(p)
    dados = dict(dados) if isinstance(dados, dict) else dados
    alvo_imp = _base_impressora(dados.get("impressora")) if isinstance(dados, dict) else None
    alvo_imp = alvo_imp or IMPRESSORA_PADRAO
    alvo_m = _marca_id(alvo_imp, dados.get("marca") if isinstance(dados, dict) else None)
    chave = None
    id_pedido = dados.get("id") if isinstance(dados, dict) else None
    if id_pedido:
        for atual in calibracoes:
            if atual["id"] == id_pedido:
                chave = (atual["slot"], atual["material"], atual["bico_mm"],
                         atual.get("impressora", IMPRESSORA_PADRAO), atual.get("marca", "anycubic"))
                break
        if chave is None:
            raise _erro("A calibração a atualizar não existe. Recarrega a lista.", "calibracao-nao-encontrada")
    existente = None
    if chave is None:
        for atual in calibracoes:
            if (str(dados.get("slot")), str(dados.get("material", "")).upper(), str(dados.get("bico_mm", "")).replace(",", "."), alvo_imp, alvo_m) == (
                str(atual["slot"]), atual["material"], atual["bico_mm"],
                atual.get("impressora", IMPRESSORA_PADRAO), atual.get("marca", "anycubic")
            ):
                existente = atual
                break
    else:
        existente = next((x for x in calibracoes if x["id"] == id_pedido), None)
    if isinstance(dados, dict):
        if existente is not None and not str(dados.get("impressora") or "").strip():
            dados["impressora"] = existente.get("impressora", IMPRESSORA_PADRAO)
        # A ligação à bobina pode vir do formulário ou dos slots guardados.
        slot_atual = None
        if slots is None:
            try:
                sp = dados_dir() / "slots.json"
                if sp.is_file():
                    slots = json.loads(sp.read_text(encoding="utf-8-sig"))
            except (OSError, ValueError):
                slots = None
        if isinstance(slots, list):
            slot_atual = next((s for s in slots if isinstance(s, dict) and str(s.get("indice", "")) == str(dados.get("slot"))), None)
        if slot_atual:
            dados.setdefault("bobina_marca", slot_atual.get("marca", ""))
            dados.setdefault("bobina_cor", slot_atual.get("cor", ""))
            dados.setdefault("bobina_nome", slot_atual.get("nome", ""))
        dados.setdefault("bobina_marca", "")
        dados.setdefault("bobina_cor", "")
        if not str(dados.get("bobina_marca") or "").strip():
            raise _erro("A marca da bobina é obrigatória para ligar a calibração a uma bobina física.", "bobina-obrigatoria")
        if not str(dados.get("bobina_cor") or "").strip():
            raise _erro("A cor da bobina é obrigatória para ligar a calibração a uma bobina física.", "bobina-obrigatoria")
        if existente is not None:
            mesma_bobina = (
                str(existente.get("bobina_marca") or "").strip().casefold() == str(dados.get("bobina_marca") or "").strip().casefold()
                and str(existente.get("bobina_cor") or "").strip().casefold() == str(dados.get("bobina_cor") or "").strip().casefold()
            )
            if not mesma_bobina and dados.get("confirmar_mudanca_bobina") is not True:
                raise _erro(
                    f"A calibração existente está ligada a {existente.get('bobina_marca') or 'sem marca'} "
                    f"{existente.get('bobina_cor') or 'sem cor'}, mas estás a guardar para "
                    f"{dados.get('bobina_marca')} {dados.get('bobina_cor')}. Confirma explicitamente a mudança de bobina.",
                    "confirmar-mudanca-bobina",
                    {"bobina_anterior": {"marca": existente.get("bobina_marca", ""), "cor": existente.get("bobina_cor", "")},
                     "bobina_nova": {"marca": dados.get("bobina_marca", ""), "cor": dados.get("bobina_cor", "")}},
                )
            if not mesma_bobina:
                dados["bobina_anterior"] = {"marca": existente.get("bobina_marca", ""), "cor": existente.get("bobina_cor", "")}
                dados["bobina_mudanca_confirmada_em"] = _agora()
    item = _validar_item(dados, id_existente=existente["id"] if existente else None, criado_em=existente["criado_em"] if existente else None)
    if existente:
        # Atualizar a chave pode colidir com outra entrada.
        chave_item = (item["slot"], item["material"], item["bico_mm"], item["impressora"], item["marca"])
        if chave is not None and chave != chave_item:
            raise _erro("Não é possível alterar slot/material/bico/impressora de uma calibração existente. Remove-a e cria outra.")
        calibracoes = [x for x in calibracoes if x["id"] != existente["id"]]
    for outro in calibracoes:
        if ((outro["slot"], outro["material"], outro["bico_mm"],
             outro.get("impressora", IMPRESSORA_PADRAO), outro.get("marca", "anycubic"))
                == (item["slot"], item["material"], item["bico_mm"], item["impressora"], item["marca"])):
            calibracoes = [x for x in calibracoes if x["id"] != outro["id"]]
    calibracoes.append(item)
    _gravar(p, sorted(calibracoes, key=lambda x: x["id"]))
    return copy.deepcopy(item)


def remover_calibracao(id_calibracao: str, caminho: str | Path | None = None) -> dict:
    p = Path(caminho).expanduser().resolve() if caminho else caminho_calibracoes()
    calibracoes = listar_calibracoes(p)
    restantes = [x for x in calibracoes if x["id"] != id_calibracao]
    if len(restantes) == len(calibracoes):
        raise _erro("A calibração não existe.", "calibracao-nao-encontrada")
    _gravar(p, restantes)
    return {"id": id_calibracao, "removida": True}


def _num_perfil(valor):
    if isinstance(valor, (list, tuple)):
        valor = valor[0] if valor else None
    if valor is None or isinstance(valor, bool):
        return None
    try:
        n = float(str(valor).strip().replace(",", "."))
    except (TypeError, ValueError):
        return None
    return int(n) if n.is_integer() else n


def valores_perfil_oficial(material: str, bico: str, impressora: str | None = None) -> dict:
    """Lê os valores de referência do perfil oficial de filamento do slicer.

    Não grava nem altera perfis; só lê o perfil já instalado/incluído para a
    impressora, material e bico pedidos. Falha fechado se o perfil não existir
    ou não declarar todos os campos da calibração.
    """
    material = str(material or "").strip().upper()
    bico = str(bico or "").replace(",", ".").strip().removesuffix("mm").strip()
    if material not in MATERIAIS:
        raise _erro("O material da referência tem de ser PLA, PLA+ ou PETG.")
    if bico not in BICOS:
        raise _erro("O bico da referência tem de ser 0.25, 0.4 ou 0.6 mm.")
    imp = _base_impressora(impressora) or IMPRESSORA_PADRAO
    marca_obj = marca_de_impressora(imp)
    from .impressoras import filamento_para, maquina_para, marca_id as _mid
    from ponte_slicer import cli as slicer_cli
    filamento = filamento_para(imp, bico, material)
    if not filamento:
        raise _erro(
            f"Não há perfil oficial de filamento {material} para {imp} com bico {bico} mm. "
            "Usa o perfil oficial instalado, a ficha do filamento ou um teste de calibração.",
            "perfil-oficial-indisponivel",
        )
    chaves = [dados[0] for dados in CAMPOS.values()]
    lote = slicer_cli.consultar_lote(
        [{"kind": "filament", "name": filamento, "printer": maquina_para(imp, bico), "keys": chaves}],
        marca=_mid(imp),
    )
    resultados = lote.get("resultados") if isinstance(lote, dict) else None
    cfg = resultados[0] if isinstance(resultados, list) and resultados and isinstance(resultados[0], dict) else None
    if not cfg:
        raise _erro(f"O perfil oficial {filamento!r} não devolveu configuração legível.", "perfil-oficial-indisponivel")
    valores: dict[str, int | float] = {}
    em_falta: list[str] = []
    for campo, (chave, rotulo, _unidade, minimo, maximo) in CAMPOS.items():
        valor = _num_perfil(cfg.get(chave))
        if valor is None:
            em_falta.append(rotulo)
            continue
        if not (minimo <= float(valor) <= maximo):
            raise _erro(
                f"O perfil oficial {filamento!r} indica {rotulo} = {valor}, fora dos limites aceites ({minimo:g}–{maximo:g}).",
                "perfil-oficial-invalido",
            )
        valores[campo] = valor
    if em_falta:
        raise _erro(
            f"O perfil oficial {filamento!r} não define: {', '.join(em_falta)}. "
            "Não é possível obter uma referência completa deste perfil.",
            "perfil-oficial-incompleto",
            {"campos_em_falta": em_falta, "perfil": filamento},
        )
    return {
        "impressora": imp,
        "marca": marca_obj.id,
        "marca_nome": marca_obj.nome,
        "slicer": marca_obj.slicer_nome,
        "material": material,
        "bico_mm": bico,
        "nome_perfil": filamento,
        "fonte_perfis": lote.get("fonte_perfis") or "",
        "slicer_instalado": bool(lote.get("slicer_instalado")),
        "slicer_versao": str(lote.get("slicer_versao") or ""),
        "valores": valores,
    }


def _num_linha(valor) -> float | None:
    try:
        return float(str(valor).strip().rstrip("%"))
    except (TypeError, ValueError):
        return None


def aplicar_em_linhas(linhas: list[dict], calibracao: dict) -> tuple[list[dict], list[dict]]:
    """Copia as linhas da tabela e aplica uma calibração aceite, mostrando conflitos.

    O valor oficial nunca é apagado: ``oficial`` fica como veio do Slicer,
    ``sugerido`` recebe a medição/referência aceite, ``origem`` passa a
    ``calibracao_usuario`` e cada diferença aparece em ``conflitos``.
    """
    saida = copy.deepcopy(linhas)
    por_chave = {ln.get("chave"): ln for ln in saida}
    conflitos: list[dict] = []
    origem_cal = str(calibracao.get("origem") or ORIGEM_MEDICAO)
    referencia = origem_cal == ORIGEM_REFERENCIA
    perfil_ref = calibracao.get("perfil_oficial") if isinstance(calibracao.get("perfil_oficial"), dict) else {}
    perfil_nome = str((perfil_ref or {}).get("nome") or "").strip()
    for campo, (chave, rotulo, unidade, _min, _max) in CAMPOS.items():
        if campo not in calibracao:
            continue
        linha = por_chave.get(chave)
        if linha is None:
            continue
        valor = calibracao[campo]
        oficial = linha.get("oficial")
        linha["oficial_original"] = oficial
        linha["sugerido"] = valor
        linha["origem"] = "calibracao_usuario"
        linha["origem_calibracao"] = origem_cal
        linha["alterado"] = valor != oficial
        linha["revisar"] = False
        if referencia:
            origem_txt = perfil_nome or calibracao.get("fonte") or "perfil oficial"
            linha["motivo"] = (
                f"Referência do perfil oficial aceite para o slot {calibracao['slot']} "
                f"({calibracao['nome'] or 'sem apelido'}), {calibracao['data']}, perfil: {origem_txt}, fonte: {calibracao['fonte']}. "
                "O valor oficial apresentado é o do Slicer e não foi alterado; esta proposta usa a referência confirmada pelo utilizador (não é uma medição desta bobina)."
            )
        else:
            linha["motivo"] = (
                f"Calibração aceite do utilizador para o slot {calibracao['slot']} "
                f"({calibracao['nome'] or 'sem apelido'}), {calibracao['data']}, fonte: {calibracao['fonte']}. "
                "O valor oficial apresentado é o do Slicer e não foi alterado; esta proposta usa a medição porque o utilizador a confirmou."
            )
        of_num = _num_linha(oficial)
        if of_num is None or abs(float(valor) - of_num) > 1e-9:
            conflitos.append({
                "campo": campo, "chave": chave, "rotulo": rotulo, "unidade": unidade,
                "oficial": oficial, "calibracao": valor,
                "origem": "calibracao_usuario", "calibracao_id": calibracao["id"],
            })
    return saida, conflitos
