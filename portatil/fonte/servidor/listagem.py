"""Listagem recente e pesquisa em texto para os históricos de planos e divisões."""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path


def listar_recentes(
    pasta: Path, limite: int, q: str | None, campos: tuple[str, ...],
    criar: Callable[[Path], dict | None],
) -> list[dict]:
    """Lê ``*.json`` por mtime decrescente, sem ultrapassar ``limite`` (1..100).

    ``criar`` devolve o item público do ficheiro ou ``None`` para o ignorar; as
    excepções que levantar são propagadas (cada histórico mantém a sua política
    de falha fechado ou de salto silencioso). A pesquisa compara ``q`` sem
    maiúsculas/minúsculas nem espaços nas pontas, nos campos indicados.
    """
    limite = max(1, min(100, int(limite or 30)))
    consulta = str(q or "").strip().casefold()
    itens: list[dict] = []
    for p in sorted(pasta.glob("*.json"), key=lambda x: x.stat().st_mtime, reverse=True):
        item = criar(p)
        if item is None:
            continue
        if consulta:
            alvo = " ".join(str(item.get(k) or "") for k in campos).casefold()
            if consulta not in alvo:
                continue
        itens.append(item)
        if len(itens) >= limite:
            break
    return itens