"""Janela da aplicação no browser do sistema, com perfil isolado.

A 0.6.0 mantém a interface web já testada, mas abre-a como uma janela própria
(modo app do Edge/Chromium) em vez de um separador normal. O perfil do browser
fica dentro de ``dados/navegador`` para que cache, cookies e histórico da
aplicação não se misturem com o browser pessoal do utilizador.

Se não houver um browser compatível, tenta o browser por omissão do sistema
(nesse caso o perfil pode não ser isolado). Nada disto é necessário para o
servidor local funcionar; é só a janela.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import webbrowser
from pathlib import Path

from motor.caminhos import navegador_dir

_STDIO = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "stdin": subprocess.DEVNULL}


def _paths_win() -> list[tuple[str, Path, str]]:
    pf = Path(os.environ.get("ProgramFiles") or "C:/Program Files")
    pf86 = Path(os.environ.get("ProgramFiles(x86)") or "C:/Program Files (x86)")
    local = Path(os.environ.get("LOCALAPPDATA") or "")
    candidatos = [
        ("edge", pf86 / "Microsoft" / "Edge" / "Application" / "msedge.exe", "chromium"),
        ("edge", pf / "Microsoft" / "Edge" / "Application" / "msedge.exe", "chromium"),
        ("edge", local / "Microsoft" / "Edge" / "Application" / "msedge.exe", "chromium"),
        ("chrome", pf / "Google" / "Chrome" / "Application" / "chrome.exe", "chromium"),
        ("chrome", pf86 / "Google" / "Chrome" / "Application" / "chrome.exe", "chromium"),
        ("chrome", local / "Google" / "Chrome" / "Application" / "chrome.exe", "chromium"),
        ("brave", pf / "BraveSoftware" / "Brave-Browser" / "Application" / "brave.exe", "chromium"),
        ("brave", local / "BraveSoftware" / "Brave-Browser" / "Application" / "brave.exe", "chromium"),
        ("firefox", pf / "Mozilla Firefox" / "firefox.exe", "firefox"),
        ("firefox", pf86 / "Mozilla Firefox" / "firefox.exe", "firefox"),
    ]
    return [(n, p, k) for n, p, k in candidatos if p.is_file()]


def _paths_linux() -> list[tuple[str, Path, str]]:
    saida = []
    for nome, binarios, motor in (
        ("chromium", ("chromium", "chromium-browser"), "chromium"),
        ("chrome", ("google-chrome", "google-chrome-stable"), "chromium"),
        ("edge", ("microsoft-edge", "microsoft-edge-stable"), "chromium"),
        ("brave", ("brave-browser", "brave"), "chromium"),
        ("firefox", ("firefox",), "firefox"),
    ):
        for b in binarios:
            p = shutil.which(b)
            if p:
                saida.append((nome, Path(p), motor))
                break
    # Fallbacks para instalações Fedora/Nobara em que o binário não está no
    # PATH do utilizador (por exemplo /usr/sbin/chromium-browser).
    for nome, caminhos, motor in (
        ("chromium", ("/usr/bin/chromium", "/usr/bin/chromium-browser", "/usr/sbin/chromium-browser",
                      "/usr/lib64/chromium-browser/chromium-browser"), "chromium"),
        ("chrome", ("/usr/bin/google-chrome", "/usr/bin/google-chrome-stable"), "chromium"),
        ("firefox", ("/usr/bin/firefox", "/usr/lib/firefox/firefox", "/usr/lib64/firefox/firefox"), "firefox"),
    ):
        if any(x[0] == nome for x in saida):
            continue
        for c in caminhos:
            p = Path(c)
            if p.is_file():
                saida.append((nome, p, motor))
                break
    return saida


def _candidatos() -> list[tuple[str, Path, str]]:
    env = (os.environ.get("PREPARAR3MF_NAVEGADOR") or "").strip()
    if env:
        p = Path(env).expanduser()
        if p.is_file():
            nome = p.stem.lower()
            motor = "firefox" if "firefox" in nome else "chromium"
            return [(nome, p, motor)]
    if os.name == "nt":
        return _paths_win()
    if sys.platform == "darwin":
        return []
    return _paths_linux()


def _perfil(nome: str) -> Path:
    p = (navegador_dir() / nome).resolve()
    p.mkdir(parents=True, exist_ok=True)
    return p


def _popen(cmd: list[str]) -> subprocess.Popen:
    kwargs = dict(_STDIO)
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    else:
        kwargs["start_new_session"] = True
    return subprocess.Popen(cmd, **kwargs)


def abrir_janela(url: str) -> dict:
    """Abre a janela da app. Devolve o browser e o perfil usado (para diagnóstico)."""
    if not url:
        return {"ok": False, "mensagem": "URL local inválido."}
    for nome, exe, motor in _candidatos():
        try:
            if motor == "chromium":
                perfil = _perfil(nome)
                cmd = [str(exe), f"--app={url}", f"--user-data-dir={perfil}", "--no-first-run",
                       "--no-default-browser-check", "--disable-sync", "--disable-extensions",
                       "--disable-features=Translate,TranslateUI", "--disable-translate",
                       "--lang=pt-PT", "--accept-lang=pt-PT,pt"]
            else:
                perfil = _perfil("firefox")
                cmd = [str(exe), "-no-remote", "-profile", str(perfil), "-new-window", url]
            _popen(cmd)
            return {"ok": True, "browser": nome, "motor": motor, "perfil": str(perfil), "isolado": True}
        except Exception:
            continue
    # Fallback: browser por omissão. Pode não isolar o perfil.
    try:
        abriu = webbrowser.open(url)
        return {"ok": bool(abriu), "browser": "sistema", "motor": "default", "perfil": "", "isolado": False}
    except Exception as e:
        return {"ok": False, "browser": "", "motor": "", "perfil": "", "isolado": False,
                "mensagem": f"Não consegui abrir a janela ({type(e).__name__})."}
