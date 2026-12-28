"""Acordar a janela do Preparar 3MF para confirmações pedidas pelo MCP.

O MCP nunca confirma nem aplica nada sozinho: escreve o pedido em
``dados/pendentes`` e precisa da janela aberta para o utilizador decidir. Este
módulo localiza o executável irmão da aplicação, inicia-o (ou reabre a janela
se já houver sessão viva) e espera que a sessão local apareça.

Regras:
- Nunca inicia um segundo servidor concorrente: a app reutiliza a sessão viva.
- Nunca passa ``--sem-browser`` nem ``--sem-reutilizar``.
- Passa ``--dados <pasta>`` para garantir que a app usa a mesma pasta de dados.
- Nunca deixa a app escrever no stdout do MCP (stdout/stderr do filho vão para
  o dispositivo nulo). O protocolo MCP fica só no stdout deste processo.
- Em produção (congelado) só usa o executável irmão; o fallback
  ``python principal.py`` existe apenas em código-fonte, para testes.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

from motor.caminhos import dados_dir
from servidor import sessao

MSG_APP_INDISPONIVEL = "Abre o Preparar 3MF e tenta outra vez."
_RAIZ = Path(__file__).resolve().parent


def _appimage_irmaos(pasta: Path) -> list[Path]:
    out: list[Path] = []
    try:
        for p in sorted(pasta.glob("Preparar3MF-*.AppImage")):
            if p.is_file() and p not in out:
                out.append(p)
    except OSError:
        pass
    return out


def _candidatos_app() -> list[Path]:
    """Candidatos a executável da app, por ordem de preferência."""
    candidatos: list[Path] = []
    bases: list[Path] = []
    exe = Path(sys.executable).resolve()
    # Incluir a pasta invocada (pode ser um symlink) e a pasta real.
    for base in (Path(sys.executable).absolute().parent, exe.parent):
        if base not in bases:
            bases.append(base)
    if os.name != "nt":
        try:
            from motor.caminhos import app_dir

            pasta_app = app_dir().resolve()
            if pasta_app not in bases:
                bases.append(pasta_app)
        except Exception:
            pass
    for base in bases:
        if os.name == "nt":
            candidatos.append(base / "Preparar3MF.exe")
        else:
            candidatos.append(base / "Preparar3MF")
            candidatos.extend(_appimage_irmaos(base))
    # Nunca tentar iniciar o próprio executável MCP.
    out: list[Path] = []
    for p in candidatos:
        try:
            if p.resolve() == exe:
                continue
        except OSError:
            pass
        if p not in out:
            out.append(p)
    return out


def localizar_comando_app() -> list[str] | None:
    """Devolve o comando para iniciar/reabrir a app, ou None se não a encontrar."""
    dados = str(dados_dir())
    if getattr(sys, "frozen", False):
        for p in _candidatos_app():
            try:
                if not p.is_file():
                    continue
                if os.name != "nt" and not os.access(p, os.X_OK):
                    continue
            except OSError:
                continue
            return [str(p), "--dados", dados]
        return None
    # Código-fonte: fallback só para desenvolvimento/testes.
    principal = _RAIZ / "principal.py"
    if principal.is_file():
        return [sys.executable, str(principal), "--dados", dados]
    return None


def _popen(cmd: list[str]) -> subprocess.Popen:
    # Em código-fonte o comando é [python, principal.py, ...]; o cwd deve ser a
    # pasta do principal.py, não a do interpretador. Em produção é o executável
    # irmão e o cwd é a pasta desse executável.
    alvo = Path(cmd[0])
    if len(cmd) > 1 and str(cmd[1]).lower().endswith("principal.py"):
        alvo = Path(cmd[1])
    kwargs: dict = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
        "cwd": str(alvo.resolve().parent),
    }
    if os.name != "nt":
        # Destaca a app do processo MCP; no Windows o Popen não aceita setsid.
        kwargs["start_new_session"] = True
    return subprocess.Popen(cmd, **kwargs)


def _sessao_pronta() -> bool:
    if sessao.viva() is not None:
        return True
    obj = sessao.ler()
    if obj is not None and sessao.esperar_servidor(obj["porta"], timeout=1.0):
        return sessao.viva() is not None
    return False


def acordar_app(timeout_s: float = 60.0, reabrir_timeout_s: float = 30.0) -> dict:
    """Garante a janela aberta para o pedido pendente.

    Devolve ``{"ok": True, ...}`` ou ``{"ok": False, "mensagem": MSG}``.
    """
    cmd = localizar_comando_app()
    if not cmd:
        return {"ok": False, "mensagem": MSG_APP_INDISPONIVEL}
    viva = sessao.viva()
    try:
        proc = _popen(cmd)
    except (OSError, ValueError):
        return {"ok": False, "mensagem": MSG_APP_INDISPONIVEL}

    if viva is not None:
        # Já havia sessão: a invocação serve para reabrir a janela.
        limite = max(1.0, min(float(reabrir_timeout_s), float(timeout_s)))
        try:
            codigo = proc.wait(timeout=limite)
        except subprocess.TimeoutExpired:
            codigo = None
        if codigo is not None and codigo != 0:
            # Mesmo que a sessão antiga continue viva, o processo de reabertura
            # falhou (o principal devolve 1 quando não consegue abrir a janela).
            return {"ok": False, "reaberta": False, "estado": "reabertura-falhou",
                    "codigo": codigo,
                    "motivo": f"o processo de reabertura terminou com código {codigo}",
                    "mensagem": MSG_APP_INDISPONIVEL}
        if _sessao_pronta():
            return {"ok": True, "reaberta": True, "estado": "reaberta",
                    "mensagem": "Janela do Preparar 3MF reaberta para a confirmação."}
        # A sessão antiga caiu; continua à espera de uma nova.

    # Sem sessão viva: esperar que a app arranque e registe a sessão local.
    inicio = time.monotonic()
    limite = inicio + max(1.0, float(timeout_s))
    while time.monotonic() < limite:
        if _sessao_pronta():
            return {"ok": True, "reaberta": False, "mensagem": "Preparar 3MF aberto para a confirmação."}
        try:
            codigo = proc.poll()
        except Exception:
            codigo = None
        if codigo is not None and codigo != 0:
            if _sessao_pronta():
                return {"ok": True, "reaberta": False, "estado": "aberta",
                        "mensagem": "Preparar 3MF aberto para a confirmação."}
            return {"ok": False, "estado": "arranque-falhou",
                    "motivo": f"o processo terminou com código {codigo}",
                    "mensagem": MSG_APP_INDISPONIVEL}
        if codigo == 0 and (time.monotonic() - inicio) > 2.0 and not _sessao_pronta():
            return {"ok": False, "estado": "arranque-falhou",
                    "motivo": "o processo terminou com código 0 sem registar sessão",
                    "mensagem": MSG_APP_INDISPONIVEL}
        time.sleep(0.25)
    return {"ok": False, "estado": "tempo-esgotado", "mensagem": MSG_APP_INDISPONIVEL}
