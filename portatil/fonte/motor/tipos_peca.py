"""Metadados do tipo de peça e nota de contexto (Lote 1, apenas plumbing).

Nesta versão os valores são guardados e mostrados; ainda não alteram regras,
overrides nem o payload enviado à IA. A validação estrita é usada nas entradas
novas (motor, HTTP, MCP e presets); a leitura tolerante permite abrir planos e
presets antigos sem migração e sem subir o schema.
"""

from __future__ import annotations

import unicodedata

from .erros import ErroPreparacao

TIPOS_PECA = ("auto", "escultura", "vaso", "caixa", "funcional", "articulada")
TIPO_PECA_PADRAO = "auto"
NOTA_UTILIZADOR_MAX = 300

MSG_TIPO_INVALIDO = "Tipo de peça inválido. Usa auto, escultura, vaso, caixa, funcional ou articulada."
MSG_NOTA_LONGA = "A nota de contexto tem de ter no máximo 300 caracteres."
MSG_NOTA_INVALIDA = "A nota de contexto tem de ser texto."

ROTULOS_PT = {
    "auto": "Geral / automático",
    "escultura": "Escultura / figura / miniatura",
    "vaso": "Vaso / decorativa oca",
    "caixa": "Caixa / tampa / organizador",
    "funcional": "Peça funcional / mecânica / suporte",
    "articulada": "Articulada / print-in-place",
}


def _sem_controlo(texto: str) -> str:
    return "".join(
        ch for ch in texto
        if ch in "\n\t" or unicodedata.category(ch) not in ("Cc", "Cf", "Cs")
    )


def validar_tipo_peca(valor) -> str:
    """Validação estrita; ausente/vazio assume ``auto``."""
    if valor is None or (isinstance(valor, str) and not valor.strip()):
        return TIPO_PECA_PADRAO
    if not isinstance(valor, str):
        raise ErroPreparacao("tipo-peca-invalido", MSG_TIPO_INVALIDO)
    normalizado = valor.strip().lower()
    if normalizado not in TIPOS_PECA:
        raise ErroPreparacao("tipo-peca-invalido", MSG_TIPO_INVALIDO)
    return normalizado


def ler_tipo_peca(valor) -> str:
    """Leitura retrocompatível: valor ausente/desconhecido cai em ``auto``."""
    try:
        return validar_tipo_peca(valor)
    except ErroPreparacao:
        return TIPO_PECA_PADRAO


def validar_nota_utilizador(valor) -> str:
    """Validação estrita: remove controlos, faz trim e rejeita >300 (não trunca)."""
    if valor is None:
        return ""
    if not isinstance(valor, str):
        raise ErroPreparacao("nota-utilizador-invalida", MSG_NOTA_INVALIDA)
    limpa = _sem_controlo(valor).strip()
    if len(limpa) > NOTA_UTILIZADOR_MAX:
        raise ErroPreparacao("nota-utilizador-demasiado-longa", MSG_NOTA_LONGA)
    return limpa


def ler_nota_utilizador(valor) -> str:
    """Leitura retrocompatível: não-texto vira ``""``; >300 é cortada."""
    if not isinstance(valor, str):
        return ""
    limpa = _sem_controlo(valor).strip()
    return limpa[:NOTA_UTILIZADOR_MAX]


def normalizar_metadados(tipo_peca=None, nota_utilizador=None) -> tuple[str, str]:
    """Normaliza os dois metadados com validação estrita."""
    return validar_tipo_peca(tipo_peca), validar_nota_utilizador(nota_utilizador)


def rotulo_tipo_peca(valor) -> str:
    return ROTULOS_PT[ler_tipo_peca(valor)]


# ---- sugestão heurística do tipo provável (Lote 3) -------------------------
# Apenas métricas geométricas já medidas no ficheiro. A sugestão é opcional:
# nunca altera ``tipo_peca``, nunca substitui a escolha do utilizador e nunca
# ativa sozinha uma receita ou o modo vaso. A decisão continua a ser do
# utilizador no seletor ``Tipo de peça``.
_EXPLICACOES_SUGESTAO = {
    "vaso": {
        "o_que": "Tipo provável: vaso decorativo (sugestão).",
        "porque": "A peça é vertical, fechada e tem paredes finas medidas, com pouco balanço no ar; isto é típico de um vaso.",
        "compromisso": "É só uma sugestão: confirma a forma e, se quiseres, escolhe «Vaso» para o modo espiral ser avaliado no slicer.",
    },
    "caixa": {
        "o_que": "Tipo provável: caixa ou tampa (sugestão).",
        "porque": "A base é larga, a peça é relativamente baixa e tem paredes espessas, com poucos balanços no ar.",
        "compromisso": "É só uma sugestão: confirma as medidas e escolhe «Caixa» se quiseres a receita própria de caixa.",
    },
    "escultura": {
        "o_que": "Tipo provável: escultura, figura ou miniatura (sugestão).",
        "porque": "A peça é mais alta do que larga e tem balanços com aspeto orgânico, como figuras e miniaturas.",
        "compromisso": "É só uma sugestão: confirma a orientação e os suportes no slicer antes de escolher «Escultura».",
    },
    "funcional": {
        "o_que": "Tipo provável: peça funcional ou suporte (sugestão).",
        "porque": "A peça tem paredes espessas e uma base de apoio, com balanços moderados; isto é típico de peças de uso ou suportes.",
        "compromisso": "É só uma sugestão: confirma a carga, os encaixes e escolhe «Funcional» se for esse o objetivo.",
    },
    "articulada": {
        "o_que": "Tipo provável: peça articulada ou conjunto de peças (sugestão).",
        "porque": "O ficheiro tem várias partes separadas; pode ser uma peça articulada de imprimir montada ou apenas várias peças na mesma placa.",
        "compromisso": "É só uma sugestão: confirma no slicer se as partes se movem e se os suportes ficam desligados como a receita articulada propõe.",
    },
    "indeterminado": {
        "o_que": "Sem sugestão de tipo (indeterminado).",
        "porque": "Não há medidas geométricas suficientes para sugerir um tipo com segurança; não foi forçado nenhum tipo.",
        "compromisso": "Escolhe o tipo manualmente se souberes o que é a peça; o modo «auto» mantém o comportamento normal.",
    },
}


def explicacao_sugestao_tipo(tipo) -> dict:
    """Explicação educativa, em PT, da sugestão de tipo provável."""
    chave = tipo if tipo in _EXPLICACOES_SUGESTAO else "indeterminado"
    return dict(_EXPLICACOES_SUGESTAO[chave])


def _sug_num(valor):
    if isinstance(valor, bool) or valor is None:
        return None
    try:
        n = float(str(valor).strip().rstrip("%").replace(",", "."))
    except (TypeError, ValueError):
        return None
    return n if n == n and abs(n) != float("inf") else None


def _sug_metricas(metricas: dict) -> dict:
    """Normaliza métricas geométricas reais da análise ou do diagnóstico."""
    m = metricas if isinstance(metricas, dict) else {}
    if isinstance(m.get("medicoes"), dict):
        m = m["medicoes"]
    dims = m.get("dimensoes_mm")
    if isinstance(dims, dict):
        if isinstance(dims.get("lista"), (list, tuple)) and len(dims["lista"]) >= 3:
            xyz = list(dims["lista"][:3])
        else:
            xyz = [dims.get("x"), dims.get("y"), dims.get("z")]
    elif isinstance(dims, (list, tuple)) and len(dims) >= 3:
        xyz = list(dims[:3])
    else:
        xyz = [None, None, None]
    x, y, z = (_sug_num(v) for v in xyz)
    sal = m.get("saliencias") if isinstance(m.get("saliencias"), dict) else {}
    paredes = m.get("paredes_finas") if isinstance(m.get("paredes_finas"), dict) else {}
    malha = m.get("malha") if isinstance(m.get("malha"), dict) else {}
    contacto = _sug_num(m.get("percentagem_contacto_mesa"))
    sal_pct = _sug_num(m.get("saliencias_pct"))
    if sal_pct is None:
        sal_pct = _sug_num(sal.get("percentagem_superficie"))
    p10 = _sug_num(m.get("paredes_p10_mm"))
    if p10 is None:
        p10 = _sug_num(paredes.get("espessura_p10_mm"))
    paredes_ok = m.get("paredes_disponivel")
    if paredes_ok is None:
        paredes_ok = paredes.get("disponivel") is True
    aberta = m.get("malha_aberta")
    if aberta is None and "aberta_ou_orientacao_invertida" in malha:
        aberta = bool(malha.get("aberta_ou_orientacao_invertida"))
    volume = _sug_num(m.get("volume_mm3"))
    disponivel = m.get("disponivel") is True or (x is not None and z is not None and y is not None)
    return {
        "disponivel": bool(disponivel and x is not None and y is not None and z is not None),
        "x": x, "y": y, "z": z, "volume_mm3": volume,
        "contacto_pct": contacto, "saliencias_pct": sal_pct,
        "paredes_disponivel": bool(paredes_ok and p10 is not None),
        "paredes_p10_mm": p10,
        "malha_aberta": aberta if aberta is not None else None,
    }


def sugerir_tipo_provavel(metricas: dict, *, componentes=None, objetos=None) -> dict:
    """Sugere um tipo provável só com geometria real; nunca força um tipo.

    Devolve ``disponivel`` (se houve evidência), ``tipo``/``tipo_provavel``
    (``None`` se indeterminado), ``confianca`` (``alta``/``media``/``baixa``/
    ``indeterminada``), ``motivo``, ``explicacao`` e as métricas usadas.
    A escolha explícita do utilizador não é tocada por esta função.
    """
    m = _sug_metricas(metricas)
    comp = None
    for valor in (componentes, objetos):
        try:
            n = int(valor)
        except (TypeError, ValueError):
            continue
        if n >= 2:
            comp = max(comp or 0, n)
    metricas_usadas = {
        k: (round(v, 3) if isinstance(v, float) else v)
        for k, v in m.items() if k != "disponivel"
    }
    metricas_usadas["componentes"] = comp

    def resultado(tipo, confianca):
        exp = explicacao_sugestao_tipo(tipo)
        return {
            "disponivel": tipo is not None,
            "tipo": tipo, "tipo_provavel": tipo,
            "confianca": confianca,
            "motivo": exp["porque"],
            "explicacao": exp,
            "metricas": metricas_usadas,
            "nota": "Sugestão geométrica; não altera o tipo escolhido nem o modo auto.",
        }

    if not m["disponivel"]:
        return resultado(None, "indeterminada")
    x, y, z = m["x"], m["y"], m["z"]
    volume = m["volume_mm3"]
    contacto = m["contacto_pct"]
    sal = m["saliencias_pct"]
    p10 = m["paredes_p10_mm"]
    paredes_ok = m["paredes_disponivel"]
    aberta = m["malha_aberta"]
    if x <= 0 or y <= 0 or z <= 0 or (volume is not None and volume <= 0) or aberta is True:
        return resultado(None, "indeterminada")
    base_max = max(x, y)
    boxy = min(x, y) / base_max if base_max else 0.0
    conf = "indeterminada"
    tipo = None
    # Vaso: vertical, fechado, parede fina medida e quase sem balanços.
    if (aberta is False and volume is not None and volume > 0 and contacto is not None and sal is not None
            and paredes_ok and p10 is not None and z >= 20.0 and contacto >= 12.0 and sal <= 0.1
            and p10 <= 2.5 and z >= base_max * 0.8):
        tipo = "vaso"
        conf = ("alta" if z >= base_max * 1.2 and p10 <= 1.8 and sal <= 0.05 and contacto >= 15.0
                else "media")
    # Articulada: várias partes separadas no ficheiro (pode ser um conjunto).
    if tipo is None and comp and comp >= 2:
        tipo = "articulada"
        conf = "media" if comp >= 3 else "baixa"
    # Caixa: base larga, claramente mais baixa do que larga e poucos balanços.
    if (tipo is None and volume is not None and volume > 0 and contacto is not None and sal is not None
            and contacto >= 10.0 and sal <= 1.0 and boxy >= 0.6 and z <= base_max * 0.9
            and paredes_ok and p10 is not None and p10 >= 1.2):
        tipo = "caixa"
        if p10 >= 1.5 and contacto >= 18.0 and sal <= 0.2 and z < base_max * 0.85:
            conf = "alta"
        elif contacto >= 15.0:
            conf = "media"
        else:
            conf = "baixa"
    # Funcional: paredes espessas medidas, base de apoio e balanços moderados.
    if (tipo is None and volume is not None and volume > 0 and contacto is not None and sal is not None
            and paredes_ok and p10 is not None and p10 >= 1.5 and contacto >= 10.0
            and sal <= 10.0 and z <= base_max * 1.25):
        tipo = "funcional"
        conf = "media" if p10 >= 1.8 and sal <= 5.0 and contacto >= 12.0 else "baixa"
    # Escultura: mais alta do que larga, com balanços orgânicos e base pequena.
    if (tipo is None and volume is not None and volume > 0 and contacto is not None and sal is not None
            and z >= base_max * 0.9 and 1.5 <= sal <= 30.0 and contacto <= 15.0):
        tipo = "escultura"
        conf = ("media" if sal >= 3.0 and z >= base_max * 1.15 and contacto <= 10.0
                else "baixa")
    # Funcional com paredes mais finas (fallback mais conservador).
    if (tipo is None and volume is not None and volume > 0 and contacto is not None and sal is not None
            and paredes_ok and p10 is not None and p10 >= 1.2 and contacto >= 10.0 and sal <= 10.0):
        tipo = "funcional"
        conf = "baixa"
    if tipo is None:
        return resultado(None, "indeterminada")
    return resultado(tipo, conf)
