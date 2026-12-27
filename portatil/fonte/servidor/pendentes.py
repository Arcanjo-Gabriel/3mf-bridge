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
import shutil
import tempfile
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from motor.caminhos import pendentes_dir
from motor.erros import ErroPreparacao

_ID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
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
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=p.name + ".", suffix=".tmp", dir=str(p.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            json.dump(obj, f, ensure_ascii=False, indent=2)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, p)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _expirado(obj: dict) -> bool:
    exp = str(obj.get("expira_em") or "")
    if not exp:
        return False
    try:
        return datetime.fromisoformat(exp.replace("Z", "+00:00")) <= _agora()
    except ValueError:
        return False


def _arquivar(pid: str) -> None:
    src = _pasta() / (_validar_id(pid) + ".json")
    if src.is_file():
        try:
            shutil.move(str(src), str(_pasta_arquivo() / src.name))
        except OSError:
            pass


def _publico(obj: dict) -> dict:
    return {k: v for k, v in obj.items() if k not in ("resposta_interna",)}


def novo(tipo: str, dados: dict, origem: str = "MCP", ttl_segundos: int = TTL_SEGUNDOS) -> dict:
    if tipo not in TIPOS:
        raise ErroPreparacao("pedido-invalido", "Tipo de pedido de confirmação inválido.")
    if not isinstance(dados, dict):
        raise ErroPreparacao("pedido-invalido", "Dados do pedido de confirmação inválidos.")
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
        obj = _ler(p)
        if not obj or obj.get("estado") != "pendente":
            continue
        if _expirado(obj):
            obj["estado"] = "expirado"
            obj["respondido_em"] = _iso(_agora())
            obj["resposta"] = {"ok": False, "estado": "expirado",
                               "mensagem": "O pedido expirou sem confirmação. Nada foi alterado."}
            try:
                _escrever(p, obj)
                _arquivar(str(obj.get("id") or p.stem))
            except OSError:
                pass
            continue
        saida.append(_publico(obj))
    return saida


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
    p = _caminho(pid)
    obj = _ler(p)
    if obj is None:
        raise ErroPreparacao("pedido-inexistente", "Esse pedido de confirmação já não existe.")
    if obj.get("estado") != "pendente":
        raise ErroPreparacao("pedido-ja-respondido", "Esse pedido já foi respondido. Nada foi alterado.")
    if _expirado(obj):
        _marcar(obj, "expirado", {"ok": False, "estado": "expirado",
                                  "mensagem": "O pedido expirou sem confirmação. Nada foi alterado."})
        _arquivar(pid)
        raise ErroPreparacao("pedido-expirado", "O pedido expirou sem confirmação. Nada foi alterado.")
    if decisao == "rejeitar":
        obj = _marcar(obj, "rejeitado", {"ok": False, "estado": "rejeitado",
                                         "mensagem": "O utilizador rejeitou o pedido. Nada foi alterado."})
        return _publico(obj)
    if decisao != "confirmar":
        raise ErroPreparacao("decisao-invalida", "Decisão inválida.")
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
        obj = obter(pid)
        if obj.get("estado") != "pendente":
            if arquivar:
                _arquivar(pid)
            return obj
        if time.monotonic() >= limite:
            obj["estado"] = "expirado"
            obj["respondido_em"] = _iso(_agora())
            obj["resposta"] = {"ok": False, "estado": "expirado",
                               "mensagem": "O pedido expirou sem confirmação. Nada foi alterado."}
            try:
                _escrever(_caminho(pid), obj)
                if arquivar:
                    _arquivar(pid)
            except OSError:
                pass
            return obj
        time.sleep(max(0.05, intervalo))


def limpar_expirados() -> int:
    n = 0
    for p in list(_pasta().glob("*.json")):
        obj = _ler(p)
        if not obj or obj.get("estado") != "pendente":
            continue
        if _expirado(obj):
            obj["estado"] = "expirado"
            obj["respondido_em"] = _iso(_agora())
            obj["resposta"] = {"ok": False, "estado": "expirado",
                               "mensagem": "O pedido expirou sem confirmação. Nada foi alterado."}
            try:
                _escrever(p, obj)
                _arquivar(str(obj.get("id") or p.stem))
                n += 1
            except OSError:
                pass
    return n
