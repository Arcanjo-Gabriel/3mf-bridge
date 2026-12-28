"""Interface de processo do motor: um pedido JSON por stdin, uma resposta JSON.

A IA e o separador usam esta mesma entrada. Não há chamadas de rede nem
escrita no ficheiro original.
"""

from __future__ import annotations

import json
import platform
import sys
import traceback

from . import VERSAO
from .analisar import analisar
from .erros import ErroPreparacao


def executar(pedido: dict) -> dict:
    acao = pedido.get("acao")
    if acao == "versao":
        return {"motor": VERSAO, "python": platform.python_version(), "sistema": platform.system()}
    if acao == "analisar":
        return analisar(pedido.get("caminho", ""), pedido.get("slots") or [], pedido.get("bico") or "0.4", pedido.get("objetivo") or "funcional", pedido.get("perfil_dir"), impressora=pedido.get("impressora"))
    if acao == "compatibilidade":
        from ponte_slicer import cli as slicer_cli
        return slicer_cli.verificar(pedido.get("perfil_dir"), marca=pedido.get("marca"))
    if acao == "propor":
        from .preparar import propor
        return propor(pedido.get("caminho", ""), pedido.get("slots") or [], pedido.get("bico") or "0.4", pedido.get("objetivo") or "funcional", pedido.get("perfil_dir"), impressora=pedido.get("impressora"))
    if acao == "aplicar":
        from .preparar import aplicar
        return aplicar(pedido.get("plano_path", ""), pedido.get("saida_dir", ""), pedido.get("perfil_dir"))
    if acao == "validar":
        from .preparar import validar
        return validar(pedido.get("plano_path", ""), pedido.get("arquivo_saida", ""), pedido.get("validacao_dir", ""), pedido.get("perfil_dir"))
    if acao == "regras":
        from .regras import resumo_regras
        return resumo_regras()
    if acao == "calibracoes":
        from .calibracoes import listar_calibracoes
        from .regras import resumo_regras
        return {"calibracoes": listar_calibracoes(), "regras": resumo_regras()}
    if acao == "guardar-calibracao":
        from .calibracoes import guardar_calibracao
        return guardar_calibracao(pedido.get("calibracao") or {})
    if acao == "remover-calibracao":
        from .calibracoes import remover_calibracao
        return remover_calibracao(str(pedido.get("id") or ""))
    if acao == "abrir":
        from .abrir import abrir_plano
        return abrir_plano(pedido.get("plano_path", ""), pedido.get("perfil_dir"))
    if acao == "diagnosticar-suportes":
        from .suportes import diagnosticar_suportes
        return diagnosticar_suportes(
            pedido.get("caminho", ""), pedido.get("bico") or "0.4", pedido.get("objetivo") or "funcional",
            pedido.get("impressora"), pedido.get("marca"), float(pedido.get("angulo_suporte_graus") or 45))
    if acao == "comparar-suportes":
        from .suportes import comparar_suportes
        return comparar_suportes(
            pedido.get("caminho", ""), pedido.get("slots") or [], pedido.get("bico") or "0.4",
            pedido.get("objetivo") or "funcional", pedido.get("perfil_dir"), pedido.get("impressora"),
            pedido.get("marca"), pedido.get("orientacoes"), pedido.get("variantes"),
            int(pedido.get("max_orientacoes") or 2), float(pedido.get("angulo_suporte_graus") or 45))
    if acao == "planear-corte":
        from .divisao import planear_corte
        return planear_corte(
            pedido.get("caminho", ""), pedido.get("eixo") or "z",
            pedido.get("posicao_mm"), pedido.get("conectores"), pedido.get("bico") or "0.4",
            cortes=pedido.get("cortes"))
    raise ErroPreparacao("acao-desconhecida", f"Ação desconhecida: {acao!r}. Nada foi alterado.")


def main() -> int:
    try:
        sys.stdin.reconfigure(encoding="utf-8")
        sys.stdout.reconfigure(encoding="utf-8")
        pedido = json.load(sys.stdin)
        if not isinstance(pedido, dict):
            raise ErroPreparacao("pedido-invalido", "O pedido tem de ser um objeto JSON.")
        resposta = {"ok": True, "resultado": executar(pedido)}
        codigo = 0
    except ErroPreparacao as e:
        resposta = {"ok": False, "erro": e.como_dict()}
        codigo = 2
    except Exception as e:  # nunca devolver uma pilha ao utilizador
        print(traceback.format_exc(), file=sys.stderr)
        resposta = {"ok": False, "erro": {"codigo": "erro-interno", "mensagem": "O motor encontrou um erro inesperado; nenhum ficheiro de saída foi criado.", "detalhes": {"tipo": type(e).__name__}}}
        codigo = 1
    print(json.dumps(resposta, ensure_ascii=False, separators=(",", ":")))
    return codigo


if __name__ == "__main__":
    raise SystemExit(main())
