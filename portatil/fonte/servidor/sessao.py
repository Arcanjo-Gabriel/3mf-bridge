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
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

from motor.caminhos import dados_dir


def caminho() -> Path:
    return dados_dir() / "sessao.json"


def _agora() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _cola(texto: str) -> str:
    return (texto or "").split(";", 1)[0].strip()


def escrever(porta: int, token: str) -> Path:
    p = caminho()
    p.parent.mkdir(parents=True, exist_ok=True)
    obj = {"schema": 1, "pid": os.getpid(), "porta": int(porta), "token": token,
            "iniciado_em": _agora(), "versao": "0.7.0"}
    fd, tmp = tempfile.mkstemp(prefix=p.name + ".", suffix=".tmp", dir=str(p.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            json.dump(obj, f, ensure_ascii=False)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, p)
        try:
            os.chmod(p, 0o600)
        except OSError:
            pass
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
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


def remover() -> None:
    try:
        caminho().unlink()
    except OSError:
        pass


def viva(timeout: float = 2.0) -> dict | None:
    """Devolve a sessão se o servidor local responder e o PID ainda existir."""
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
    try:
        c = http.client.HTTPConnection("127.0.0.1", obj["porta"], timeout=timeout)
        c.request("GET", "/api/saude", headers={"Cookie": "p3mf_token=" + obj["token"]})
        r = c.getresponse()
        corpo = r.read(512 * 1024)
        c.close()
        if r.status != 200:
            return None
        dados = json.loads(corpo.decode("utf-8"))
        if not isinstance(dados, dict) or not dados.get("ok"):
            return None
        return obj
    except (OSError, ValueError, http.client.HTTPException):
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
