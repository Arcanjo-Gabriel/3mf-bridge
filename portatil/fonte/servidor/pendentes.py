"""Pedidos de confirmação do MCP para a janela do programa.

O MCP nunca altera slots nem aplica planos sozinho. Para essas duas ações:

1. escreve um pedido em ``dados/pendentes`` e garante que a janela da aplicação
   está aberta;
2. a aplicação mostra o pedido e espera por um clique humano;
3. só depois o clique é que a aplicação executa a ação e grava a resposta;
4. o MCP lê a resposta e arquiva o pedido.

Os ficheiros ficam dentro de ``dados``. Os pedidos expiram ao fim de
``TTL_SEGUNDOS`` e nunca são confirmados automaticamente. Não passam por aqui
chaves nem valores de calibrações.
"""

from __future__ import annotations

import json
import os
import re
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from motor.bloqueio import bloquear
from motor.caminhos import pendentes_dir
from motor.erros import ErroPreparacao
from motor.ficheiro import escrever_json_atomico

_ID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
TIPOS = ("alterar_slots", "aplicar")
TTL_SEGUNDOS = 900


def _agora() -> datetime:
    return datetime.now(timezone.utc)


def _iso(d: datetime) -> str:
    return d.isoformat(timespec="seconds")


def _validar_id(pid: str) -> str:
    if not isinstance(pid, str) or not _ID.fullmatch(pid.strip()):
        raise ErroPreparacao("id-invalido", "Pedido de confirmação inválido.")
    return pid.strip()


def _pasta() -> Path:
    p = pendentes_dir()
    p.mkdir(parents=True, exist_ok=True)
    return p


def _pasta_arquivo() -> Path:
    p = _pasta() / "arquivo"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _caminho(pid: str) -> Path:
    return (_pasta() / (_validar_id(pid) + ".json")).resolve()


def _ler(p: Path) -> dict | None:
    try:
        obj = json.loads(p.read_text(encoding="utf-8-sig"))
        return obj if isinstance(obj, dict) else None
    except (OSError, ValueError):
        return None


def _escrever(p: Path, obj: dict) -> None:
    escrever_json_atomico(p, obj, indent=2)


def _expirado(obj: dict) -> bool:
    """True se expirou ou se o prazo não é válido (fail-closed).

    Sem ``expira_em``, vazio, com tipo errado ou data inválida, o pedido é
    tratado como expirado. Datas sem fuso são interpretadas como UTC e todas
    são normalizadas para UTC antes de comparar com o instante atual.
    """
    exp = obj.get("expira_em")
    if not isinstance(exp, str) or not exp.strip():
        return True
    try:
        quando = datetime.fromisoformat(exp.strip().replace("Z", "+00:00"))
    except (ValueError, TypeError, OverflowError):
        return True
    try:
        if quando.tzinfo is None:
            quando = quando.replace(tzinfo=timezone.utc)
        quando = quando.astimezone(timezone.utc)
    except (ValueError, TypeError, OverflowError):
        return True
    return quando <= _agora()


def _arquivar(pid: str) -> None:
    src = _pasta() / (_validar_id(pid) + ".json")
    if src.is_file():
        try:
            os.replace(src, _pasta_arquivo() / src.name)
        except FileNotFoundError:
            pass


def _publico(obj: dict) -> dict:
    return {k: v for k, v in obj.items() if k not in ("resposta_interna",)}


def novo(tipo: str, dados: dict, origem: str = "MCP", ttl_segundos: int = TTL_SEGUNDOS) -> dict:
    if tipo not in TIPOS:
        raise ErroPreparacao("pedido-invalido", "Tipo de pedido de confirmação inválido.")
    if not isinstance(dados, dict):
        raise ErroPreparacao("pedido-invalido", "Dados do pedido de confirmação inválidos.")
    if tipo == "alterar_slots":
        sha = dados.get("slots_sha256")
        if not isinstance(sha, str) or not _SHA256.fullmatch(sha):
            raise ErroPreparacao(
                "pedido-invalido",
                "O pedido de slots tem de incluir slots_sha256 válido (SHA-256 do estado atual dos slots).",
            )
    pid = str(uuid.uuid4())
    agora = _agora()
    obj = {
        "schema": 1, "id": pid, "tipo": tipo, "origem": str(origem or "MCP")[:60],
        "dados": dados, "estado": "pendente", "criado_em": _iso(agora),
        "expira_em": _iso(agora + timedelta(seconds=max(30, int(ttl_segundos)))),
    }
    _escrever(_caminho(pid), obj)
    return _publico(obj)


def obter(pid: str) -> dict:
    p = _pasta() / (_validar_id(pid) + ".json")
    obj = _ler(p)
    if obj is None:
        arq = _pasta_arquivo() / (_validar_id(pid) + ".json")
        obj = _ler(arq)
    if obj is None:
        raise ErroPreparacao("pedido-inexistente", "Esse pedido de confirmação já não existe.")
    return obj


def listar() -> list[dict]:
    """Pedidos ainda pendentes e dentro do prazo. Os expirados são arquivados."""
    saida = []
    for p in sorted(_pasta().glob("*.json"), key=lambda x: x.stat().st_mtime):
        pid = p.stem
        try:
            with _bloqueio_pedido(pid):
                obj = _ler(p)
                if not obj:
                    continue
                obj = _recuperar_interrompido(obj, p)
                if obj.get("estado") != "pendente":
                    continue
                if _expirado(obj):
                    _expirar(obj, p)
                    continue
                saida.append(_publico(obj))
        except ErroPreparacao:
            # Um pedido em execução mantém o lock; listar não deve expirá-lo.
            continue
        except OSError:
            # Um ficheiro instável não deve impedir a listagem dos restantes.
            continue
    return saida


def _bloqueio_pedido(pid: str):
    return bloquear(
        f"pendente:{_pasta().resolve()}:{_validar_id(pid)}",
        timeout=30.0,
        descricao="pedido de confirmação",
    )


def _resposta_expirado() -> dict:
    return {"ok": False, "estado": "expirado",
            "mensagem": "O pedido expirou sem confirmação. Nada foi alterado."}


def _expirar(obj: dict, p: Path) -> dict:
    obj["estado"] = "expirado"
    obj["respondido_em"] = _iso(_agora())
    obj["resposta"] = _resposta_expirado()
    _escrever(p, obj)
    _arquivar(str(obj.get("id") or p.stem))
    return obj


def _recuperar_interrompido(obj: dict, p: Path) -> dict:
    """Com o lock adquirido, ``em_execucao`` só pode vir de um processo que caiu."""
    if obj.get("estado") != "em_execucao":
        return obj
    obj["estado"] = "erro"
    obj["respondido_em"] = _iso(_agora())
    obj["resposta"] = {
        "ok": False, "estado": "erro", "codigo": "execucao-interrompida",
        "mensagem": "A execução anterior foi interrompida antes de concluir. Nada foi repetido automaticamente; pede uma nova proposta se necessário.",
    }
    _escrever(p, obj)
    return obj


def _marcar(obj: dict, estado: str, resposta: dict) -> dict:
    obj["estado"] = estado
    obj["respondido_em"] = _iso(_agora())
    obj["resposta"] = resposta
    _escrever(_caminho(str(obj.get("id") or "")), obj)
    return obj


def _executar(obj: dict) -> dict:
    """Executa a ação confirmada pela janela. Importa o serviço só aqui."""
    from . import servico

    tipo = obj.get("tipo")
    dados = obj.get("dados") if isinstance(obj.get("dados"), dict) else {}
    if tipo == "alterar_slots":
        slots = dados.get("slots")
        if not isinstance(slots, list):
            raise ErroPreparacao("pedido-invalido", "O pedido de slots não tem a lista proposta.")
        sha_esperado = dados.get("slots_sha256")
        if not isinstance(sha_esperado, str) or not _SHA256.fullmatch(sha_esperado):
            raise ErroPreparacao(
                "pedido-invalido",
                "O pedido de slots não tem o hash do estado atual (slots_sha256). Nada foi guardado; pede uma nova proposta.",
            )
        if servico.hash_slots(servico.ler_slots()) != sha_esperado:
            raise ErroPreparacao(
                "confirmacao-desatualizada",
                "Os slots mudaram desde que o pedido foi feito. Nada foi guardado; pede uma nova proposta.",
            )
        salvos = servico.guardar_slots(slots)
        return {"ok": True, "estado": "confirmado", "tipo": tipo,
                "mensagem": "Slots guardados.", "slots": salvos}
    if tipo == "aplicar":
        pid = str(dados.get("plano_id") or "")
        sha = str(dados.get("sha256_plano") or "")
        plano = servico.obter_plano_publico(pid)
        if not sha or plano.get("sha256_plano") != sha:
            raise ErroPreparacao("confirmacao-desatualizada",
                                 "O plano mudou desde que o pedido foi feito. Nada foi aplicado; pede uma nova proposta.")
        res = servico.aplicar_plano(pid, True, sha)
        return {"ok": True, "estado": "confirmado", "tipo": tipo, "mensagem": "Ficheiro novo criado.",
                "plano_id": pid, "saida_3mf": res["resultado"].get("arquivo_saida"),
                "pasta_saida": res["resultado"].get("pasta_saida"),
                "sha256_saida": res["resultado"].get("arquivo_saida_sha256")}
    raise ErroPreparacao("pedido-invalido", "Tipo de pedido de confirmação desconhecido.")


def decidir(pid: str, decisao: str) -> dict:
    """Chamado apenas pela rota autenticada da janela, depois de um clique."""
    pid = _validar_id(pid)
    p = _caminho(pid)
    with _bloqueio_pedido(pid):
        obj = _ler(p)
        if obj is None:
            arquivado = _ler(_pasta_arquivo() / p.name)
            if arquivado is not None:
                raise ErroPreparacao("pedido-ja-respondido", "Esse pedido já foi respondido. Nada foi alterado.")
            raise ErroPreparacao("pedido-inexistente", "Esse pedido de confirmação já não existe.")
        if obj.get("estado") == "em_execucao":
            return _publico(_recuperar_interrompido(obj, p))
        if obj.get("estado") != "pendente":
            raise ErroPreparacao("pedido-ja-respondido", "Esse pedido já foi respondido. Nada foi alterado.")
        if _expirado(obj):
            _expirar(obj, p)
            raise ErroPreparacao("pedido-expirado", "O pedido expirou sem confirmação. Nada foi alterado.")
        if decisao == "rejeitar":
            obj = _marcar(obj, "rejeitado", {"ok": False, "estado": "rejeitado",
                                             "mensagem": "O utilizador rejeitou o pedido. Nada foi alterado."})
            return _publico(obj)
        if decisao != "confirmar":
            raise ErroPreparacao("decisao-invalida", "Decisão inválida.")
        # Reserva atómica antes de executar: o lock fica detido até gravar o
        # estado terminal, pelo que listar/aguardar não podem expirar o pedido.
        obj["estado"] = "em_execucao"
        obj["iniciado_em"] = _iso(_agora())
        _escrever(p, obj)
        try:
            resposta = _executar(obj)
            obj = _marcar(obj, "confirmado", resposta)
        except ErroPreparacao as e:
            obj = _marcar(obj, "erro", {"ok": False, "estado": "erro", "codigo": e.codigo, "mensagem": e.mensagem})
        except Exception as e:  # a janela nunca deve mostrar uma pilha
            obj = _marcar(obj, "erro", {"ok": False, "estado": "erro", "codigo": "erro-interno",
                                        "mensagem": f"O pedido falhou ({type(e).__name__}). Nada foi enviado para a impressora."})
        return _publico(obj)


def aguardar(pid: str, timeout_s: float = TTL_SEGUNDOS, intervalo: float = 0.25, arquivar: bool = True) -> dict:
    """Espera pela decisão humana. Usado apenas pelo processo MCP."""
    pid = _validar_id(pid)
    limite = time.monotonic() + max(1.0, float(timeout_s))
    while True:
        try:
            with _bloqueio_pedido(pid):
                p = _caminho(pid)
                obj = _ler(p)
                if obj is None:
                    arquivado = _ler(_pasta_arquivo() / p.name)
                    if arquivado is not None:
                        return arquivado
                    raise ErroPreparacao("pedido-inexistente", "Esse pedido de confirmação já não existe.")
                if obj.get("estado") == "em_execucao":
                    obj = _recuperar_interrompido(obj, p)
                if obj.get("estado") != "pendente":
                    if arquivar:
                        _arquivar(pid)
                    return obj
                if time.monotonic() >= limite:
                    _expirar(obj, p)
                    return obj
        except ErroPreparacao as e:
            if e.codigo != "bloqueio-ocupado":
                raise
            # O pedido está a ser executado por outro processo: continuar à
            # espera do estado terminal em vez de o expirar.
        time.sleep(max(0.05, intervalo))


def limpar_expirados() -> int:
    n = 0
    for p in list(_pasta().glob("*.json")):
        pid = p.stem
        try:
            with _bloqueio_pedido(pid):
                obj = _ler(p)
                if not obj:
                    continue
                obj = _recuperar_interrompido(obj, p)
                if obj.get("estado") != "pendente":
                    continue
                if _expirado(obj):
                    _expirar(obj, p)
                    n += 1
        except ErroPreparacao:
            continue
        except OSError:
            continue
    return n
