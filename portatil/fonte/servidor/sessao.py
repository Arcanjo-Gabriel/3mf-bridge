"""Sessão local única da aplicação.

A aplicação normal (janela) regista em ``dados/sessao.json`` a porta, o token
de sessão e o PID do servidor. O ficheiro é criado com permissões de utilizador
e apagado no fecho. Serve para:

- um segundo clique no programa reabrir a janela em vez de criar outro servidor;
- o MCP acordar a janela para mostrar um pedido de confirmação quando ela está
  fechada, sem criar um servidor concorrente.

O token é de sessão e só existe localmente. Nunca é incluído em logs, respostas
à API ou documentos. O ``--url-file`` de diagnóstico continua separado.
"""

from __future__ import annotations

import http.client
import json
import os
import time
from pathlib import Path

from motor import VERSAO
from motor.bloqueio import bloquear
from motor.caminhos import dados_dir
from motor.ficheiro import escrever_json_atomico
from motor.tempo import agora_iso


def caminho() -> Path:
    return dados_dir() / "sessao.json"


def _agora() -> str:
    return agora_iso()


def _cola(texto: str) -> str:
    return (texto or "").split(";", 1)[0].strip()


def lock_instancia(timeout: float = 30.0, descricao: str = "arranque da aplicação"):
    """Lock exclusivo por pasta de dados para decidir quem arranca/reutiliza a app."""
    return bloquear(f"instancia:{dados_dir().resolve()}", timeout=timeout, descricao=descricao)


def escrever(porta: int, token: str) -> Path:
    p = caminho()
    p.parent.mkdir(parents=True, exist_ok=True)
    obj = {"schema": 1, "pid": os.getpid(), "porta": int(porta), "token": token,
            "iniciado_em": _agora(), "versao": VERSAO}
    escrever_json_atomico(p, obj, indent=None, modo=0o600)
    return p


def ler() -> dict | None:
    p = caminho()
    try:
        obj = json.loads(p.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    if not isinstance(obj, dict):
        return None
    try:
        obj["porta"] = int(obj.get("porta") or 0)
        obj["pid"] = int(obj.get("pid") or 0)
    except (TypeError, ValueError):
        return None
    if obj["porta"] <= 0 or not isinstance(obj.get("token"), str) or not obj["token"]:
        return None
    return obj


def remover(porta=None, token=None, pid=None) -> bool:
    """Remove ``sessao.json``; com identidade, só se for exatamente a indicada.

    Sem qualquer argumento mantém o comportamento histórico de remoção
    incondicional (limpeza explícita). A aplicação passa sempre porta, token e
    PID para nunca apagar a sessão de outra instância.
    """
    p = caminho()
    if porta is None and token is None and pid is None:
        try:
            p.unlink()
            return True
        except OSError:
            return False
    obj = ler()
    if obj is None:
        return False
    if porta is not None:
        try:
            if int(obj.get("porta") or 0) != int(porta):
                return False
        except (TypeError, ValueError):
            return False
    if token is not None and str(obj.get("token") or "") != str(token):
        return False
    if pid is not None:
        try:
            if int(obj.get("pid") or 0) != int(pid):
                return False
        except (TypeError, ValueError):
            return False
    try:
        p.unlink()
        return True
    except OSError:
        return False


def viva(timeout: float = 2.0, tentativas: int = 3, intervalo: float = 0.2) -> dict | None:
    """Devolve a sessão se o servidor local responder à saúde leve e o PID existir.

    Usa ``/api/saude?leve=1`` (não depende de deteção de slicers nem de
    listagens pesadas) e repete a tentativa em falhas transitórias de rede/HTTP.
    """
    obj = ler()
    if obj is None:
        return None
    if os.name != "nt" and obj.get("pid"):
        try:
            # No POSIX, signal 0 só testa existência. No Windows, os.kill não
            # deve ser usado com 0 (não é um teste de existência seguro).
            os.kill(obj["pid"], 0)
        except OSError:
            # Pode ser um processo de outro utilizador ou já morto; confirma-se
            # pela saúde HTTP antes de decidir.
            pass
    n_tentativas = max(1, int(tentativas))
    limite_espera = max(0.0, float(timeout))
    for tentativa in range(n_tentativas):
        c = None
        try:
            c = http.client.HTTPConnection("127.0.0.1", obj["porta"], timeout=limite_espera)
            c.request("GET", "/api/saude?leve=1", headers={"Cookie": "p3mf_token=" + obj["token"]})
            r = c.getresponse()
            corpo = r.read(512 * 1024)
            if r.status == 200:
                dados = json.loads(corpo.decode("utf-8"))
                if isinstance(dados, dict) and dados.get("ok"):
                    return obj
        except (OSError, ValueError, http.client.HTTPException):
            pass
        finally:
            if c is not None:
                try:
                    c.close()
                except OSError:
                    pass
        if tentativa + 1 < n_tentativas:
            time.sleep(max(0.0, float(intervalo)))
    return None


def url(obj: dict) -> str:
    return f"http://127.0.0.1:{int(obj['porta'])}/"


def url_arranque(obj: dict) -> str:
    return f"{url(obj)}?token={obj['token']}"


def esperar_servidor(porta: int, timeout: float = 12.0) -> bool:
    """Usado pelo MCP ao acordar a aplicação; não precisa do token."""
    limite = time.monotonic() + timeout
    while time.monotonic() < limite:
        try:
            c = http.client.HTTPConnection("127.0.0.1", int(porta), timeout=1.0)
            c.request("GET", "/")
            r = c.getresponse(); r.read(); c.close()
            # 401 também prova que o servidor local está de pé.
            if r.status in (200, 401, 303):
                return True
        except OSError:
            pass
        time.sleep(0.2)
    return False
