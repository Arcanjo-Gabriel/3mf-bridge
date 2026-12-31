"""Resumo de valores do diff para tabelas e relatórios.

Valores muito longos ou tabelas internas do perfil oficial (por exemplo
``adaptive_pressure_advance_model``) não devem ser despejados nas células do
diff nem nos relatórios. Aqui decide-se o texto curto (``resumo``) e o texto
integral (``completo``), para que a UI e o relatório HTML possam mostrá-lo num
controlo recolhido e o PDF use apenas o resumo.
"""

from __future__ import annotations

import json

LIMITE_TEXTO = 160

ROTULOS_TABELA_INTERNA = {
    "adaptive_pressure_advance_model": "Tabela interna de calibração do perfil oficial",
    "filament_ramming_parameters": "Tabela interna de limpeza do perfil oficial",
    "different_settings_to_system": "Lista interna de definições alteradas face ao perfil oficial",
}

MOTIVOS_TABELA_INTERNA = {
    "adaptive_pressure_advance_model": (
        "Valor do perfil oficial que regula o fluxo de plástico nas acelerações e curvas; "
        "é guardado como está."),
    "filament_ramming_parameters": (
        "Tabela do perfil oficial com os parâmetros de limpeza do bico; é guardada como está."),
    "different_settings_to_system": (
        "Lista interna do slicer que marca as definições diferentes do perfil oficial; "
        "é recalculada ao guardar e não precisa de ser lida."),
}


def motivo_tabela_interna(chave) -> str:
    return MOTIVOS_TABELA_INTERNA.get(str(chave or ""), MOTIVOS_TABELA_INTERNA["adaptive_pressure_advance_model"])


def eh_tabela_interna(chave) -> bool:
    return str(chave or "") in ROTULOS_TABELA_INTERNA


def rotulo_tabela_interna(chave) -> str:
    return ROTULOS_TABELA_INTERNA.get(str(chave or ""), "Tabela interna do perfil oficial")


def _texto_simples(valor) -> str:
    if valor is None:
        return ""
    if isinstance(valor, bool):
        return "true" if valor else "false"
    if isinstance(valor, float) and valor.is_integer():
        return str(int(valor))
    if isinstance(valor, (list, tuple)):
        return ", ".join(_texto_simples(x) for x in valor)
    if isinstance(valor, dict):
        try:
            return json.dumps(valor, ensure_ascii=False, sort_keys=True)
        except (TypeError, ValueError):
            return str(valor)
    return str(valor)


def _completo(valor) -> str:
    if valor is None:
        return "—"
    if isinstance(valor, (list, tuple)):
        if len(valor) == 0:
            return "[]"
        if len(valor) == 1:
            return _texto_simples(valor[0])
        return "\n".join(f"[{i + 1}] {_texto_simples(x)}" for i, x in enumerate(valor))
    if isinstance(valor, dict):
        try:
            return json.dumps(valor, ensure_ascii=False, sort_keys=True, indent=2)
        except (TypeError, ValueError):
            return str(valor)
    return _texto_simples(valor)


def resumir_valor(chave, valor) -> dict:
    """Devolve ``{"resumo", "completo", "longo", "tabela_interna"}``.

    - Chaves conhecidas de tabelas internas: o resumo é uma frase simples e o
      valor integral fica disponível em ``completo`` (para um controlo recolhido).
    - Valores com mais de :data:`LIMITE_TEXTO` caracteres: resumo genérico curto.
    - Restantes: o resumo é o próprio valor formatado.
    """
    chave_s = str(chave or "")
    completo = _completo(valor)
    interna = eh_tabela_interna(chave_s)
    if interna:
        return {"resumo": rotulo_tabela_interna(chave_s), "completo": completo,
                "longo": True, "tabela_interna": True}
    longo = len(completo) > LIMITE_TEXTO
    if not longo:
        return {"resumo": completo, "completo": completo, "longo": False,
                "tabela_interna": False}
    if isinstance(valor, (list, tuple)):
        resumo = "Lista de valores (mostrar por resumo)"
    elif isinstance(valor, dict):
        resumo = "Estrutura de valores (mostrar por resumo)"
    else:
        resumo = "Texto longo (mostrar por resumo)"
    return {"resumo": resumo, "completo": completo, "longo": True,
            "tabela_interna": False}