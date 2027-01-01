"""Janela da aplicação no browser do sistema, com perfil isolado.

A 0.7.1 mantém a interface web já testada, mas abre-a como uma janela própria
(modo app do Edge/Chromium) em vez de um separador normal. O perfil do browser
fica dentro de ``dados/navegador`` para que cache, cookies e histórico da
aplicação não se misturem com o browser pessoal do utilizador.

Se não houver um browser compatível, tenta o browser por omissão do sistema
(nesse caso o perfil pode não ser isolado). Nada disto é necessário para o
servidor local funcionar; é só a janela.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import webbrowser
from pathlib import Path

from motor.ficheiro import escrever_texto_atomico

from motor.caminhos import navegador_dir

_STDIO = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "stdin": subprocess.DEVNULL}
_WIN = os.name == "nt"


# ---------------------------------------------------------------------------
# Linux: rastreio do browser dedicado pelo perfil (--user-data-dir / -profile)
# ---------------------------------------------------------------------------

def _normalizar_caminho(p) -> str:
    try:
        return str(Path(str(p)).expanduser().resolve())
    except (OSError, RuntimeError):
        return str(p)


def _ler_proc_cmdline(pid: int) -> str:
    """Linha de comando de um processo Linux (vazio se já não existir)."""
    try:
        return Path(f"/proc/{int(pid)}/cmdline").read_bytes().replace(b"\x00", b" ").decode("utf-8", "replace").strip()
    except (OSError, ValueError):
        return ""


def _ler_proc_estado(pid: int) -> str:
    """Estado do processo Linux (R/S/D/T/Z...); vazio se já não existir."""
    try:
        txt = Path(f"/proc/{int(pid)}/stat").read_text(encoding="utf-8", errors="replace")
        pos = txt.rfind(")")
        if pos < 0:
            return ""
        partes = txt[pos + 2:].split()
        return partes[0] if partes else ""
    except (OSError, ValueError):
        return ""


def _linux_processos() -> list[dict]:
    """Processos vivos do sistema (exclui zombies e o próprio processo)."""
    saida: list[dict] = []
    proc = Path("/proc")
    if not proc.is_dir():
        return saida
    proprio = os.getpid()
    try:
        entradas = list(proc.iterdir())
    except OSError:
        return saida
    for d in entradas:
        if not d.name.isdigit():
            continue
        pid = int(d.name)
        if pid == proprio:
            continue
        cmd = _ler_proc_cmdline(pid)
        if not cmd:
            continue
        if _ler_proc_estado(pid) in ("Z", "X", "x"):
            continue
        saida.append({"pid": pid, "cmd": cmd})
    return saida


def _perfil_na_linha(cmd: str, perfil: str) -> bool:
    """True se a linha de comando referencia exatamente o perfil indicado."""
    alvo = _normalizar_caminho(perfil)
    if not alvo:
        return False
    low = (cmd or "").lower()
    if "--type=" in low or "--no-startup-window" in low:
        return False
    for padrao in (r'--user-data-dir(?:=|\s+)(?:"([^"]+)"|(\S+))',
                   r'(?:^|\s)-profile\s+(?:"([^"]+)"|(\S+))'):
        m = re.search(padrao, cmd or "", re.I)
        if m:
            valor = m.group(1) or m.group(2) or ""
            if valor and _normalizar_caminho(valor) == alvo:
                return True
    return False


def _browsers_perfil_linux(perfil: str, exe) -> list[dict]:
    """Processos principais do browser cujo perfil é exatamente ``perfil``.

    O filtro é o perfil isolado exato (``--user-data-dir``/``-profile``) e a
    exclusão de subprocessos (--type=...); não se filtra pelo nome do
    executável porque wrappers (ex.: google-chrome -> chrome) reexecutam com
    outro binário e continuam a ser o browser dedicado do mesmo perfil.
    """
    _ = exe
    saida: list[dict] = []
    for pr in _linux_processos():
        cmd = pr.get("cmd") or ""
        if not _perfil_na_linha(cmd, perfil):
            continue
        primeiro = cmd.split()[0] if cmd.split() else ""
        saida.append({"pid": int(pr["pid"]), "cmd": cmd, "exe": primeiro})
    return saida


def _linux_janela_visivel(pid: int) -> bool | None:
    """Confirma janela visível via xdotool/wmctrl; ``None`` se não for possível saber."""
    if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        return None
    xdotool = shutil.which("xdotool")
    if xdotool:
        try:
            r = subprocess.run([xdotool, "search", "--onlyvisible", "--pid", str(int(pid))],
                               capture_output=True, timeout=5)
            if r.returncode == 0:
                return bool((r.stdout or b"").strip())
            if r.returncode == 1:
                return False
        except (OSError, subprocess.SubprocessError):
            pass
    wmctrl = shutil.which("wmctrl")
    if wmctrl:
        try:
            r = subprocess.run([wmctrl, "-lp"], capture_output=True, text=True, timeout=5,
                               encoding="utf-8", errors="replace")
            if r.returncode == 0:
                alvo = str(int(pid))
                for ln in (r.stdout or "").splitlines():
                    campos = ln.split()
                    if len(campos) >= 3 and campos[2] == alvo:
                        return True
                return False
        except (OSError, subprocess.SubprocessError):
            pass
    return None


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
    if _WIN:
        return _paths_win()
    if sys.platform == "darwin":
        return []
    return _paths_linux()


def _perfil(nome: str) -> Path:
    """Perfil isolado do browser, com recurso a pasta temporária gravável.

    Tenta primeiro o perfil normal (``%LOCALAPPDATA%`` no Windows, XDG/home no
    Linux). Se a pasta não puder ser criada ou escrita (PermissionError/OSError),
    cria uma pasta temporária nova do utilizador. Só se ambas falharem levanta
    o erro, para o chamador cair no browser predefinido do sistema.
    """
    problemas: list[str] = []
    p = (navegador_dir() / nome).resolve()
    try:
        p.mkdir(parents=True, exist_ok=True)
        teste = p / f".escrita-{os.getpid()}.tmp"
        teste.write_text("ok", encoding="utf-8")
        teste.unlink()
        return p
    except OSError as e:
        problemas.append(f"{type(e).__name__}: {e}")
    try:
        base = Path(tempfile.mkdtemp(prefix="PrintPilot-navegador-"))
        alt = (base / nome).resolve()
        alt.mkdir(parents=True, exist_ok=True)
        return alt
    except OSError as e:
        problemas.append(f"{type(e).__name__}: {e}")
        raise PermissionError("; ".join(problemas)) from e


def _abrir_no_browser_do_sistema(url: str) -> dict:
    """Fallback final: abre o URL no browser predefinido do sistema.

    No Windows usa ``os.startfile`` (ShellExecute, browser predefinido); nos
    outros sistemas usa ``webbrowser.open``. Pode não isolar o perfil. Nunca
    levanta exceção: devolve sempre ``ok``/``mensagem``/``url``.
    """
    if not url:
        return {"ok": False, "browser": "", "motor": "", "perfil": "", "isolado": False,
                "mensagem": "URL local inválido.", "url": ""}
    detalhe = ""
    if _WIN and hasattr(os, "startfile"):
        try:
            os.startfile(url)  # type: ignore[attr-defined]
            return {"ok": True, "browser": "sistema", "motor": "startfile",
                    "perfil": "", "isolado": False, "fallback": "sistema"}
        except Exception as e:
            detalhe = f"{type(e).__name__}: {e}"
    try:
        abriu = webbrowser.open(url)
        if abriu:
            return {"ok": True, "browser": "sistema", "motor": "webbrowser",
                    "perfil": "", "isolado": False, "fallback": "sistema"}
        return {"ok": False, "browser": "sistema", "motor": "webbrowser",
                "perfil": "", "isolado": False, "fallback": "sistema",
                "mensagem": "O browser do sistema não aceitou o URL." + (f" ({detalhe})" if detalhe else ""),
                "url": url}
    except Exception as e:
        return {"ok": False, "browser": "sistema", "motor": "webbrowser",
                "perfil": "", "isolado": False, "fallback": "sistema",
                "mensagem": f"Não consegui abrir o URL no browser do sistema ({type(e).__name__})."
                            + (f" Antes: {detalhe}" if detalhe else ""),
                "url": url}


def _popen(cmd: list[str]) -> subprocess.Popen:
    kwargs = dict(_STDIO)
    # Nunca arrancar o browser com o cwd numa pasta protegida (pacote só de
    # leitura/baixa integridade): usa a pasta do utilizador ou os temporários.
    try:
        cwd = str(Path.home())
        if not Path(cwd).is_dir():
            cwd = tempfile.gettempdir()
        kwargs["cwd"] = cwd
    except Exception:
        pass
    if _WIN:
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    else:
        kwargs["start_new_session"] = True
    return subprocess.Popen(cmd, **kwargs)


def _url_app_de_cmd(cmd: str) -> str:
    """Extrai o valor de ``--app=`` de uma linha de comando do browser."""
    m = re.search(r'(?:^|\s)--app\s*=\s*(?:"([^"]+)"|([^\s"]+))', cmd or "", re.I)
    if not m:
        return ""
    return (m.group(1) or m.group(2) or "").strip()


def _browsers_perfil(perfil: Path, exe: Path) -> list[dict]:
    if _WIN:
        from . import win_janela
        return win_janela.browsers_do_perfil(str(perfil), str(exe))
    if sys.platform.startswith("linux"):
        return _browsers_perfil_linux(str(perfil), str(exe))
    return []


def janela_visivel(pid: int) -> bool:
    """True se o processo ainda existe e tem uma janela top-level visível.

    Em Linux confirma a janela por xdotool/wmctrl quando existem; se não for
    possível saber (por exemplo sessão sem ferramentas X11), considera vivo o
    processo que não seja zombie (fallback seguro).
    """
    try:
        pid = int(pid or 0)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if _WIN:
        from . import win_janela
        return win_janela.janela_visivel(pid)
    if sys.platform.startswith("linux"):
        estado = _ler_proc_estado(pid)
        if not estado or estado in ("Z", "X", "x"):
            return False
        jan = _linux_janela_visivel(pid)
        return True if jan is None else bool(jan)
    return False


def janela_da_app_visivel(perfil: str, exe: str, url: str = "", pid: int = 0) -> bool:
    """True se existe uma janela visível de um browser do perfil isolado.

    Quando ``url`` é indicado, só conta uma janela desse perfil cujo ``--app``
    seja esse URL (a sessão HTTP atual) ou cuja linha de comando contenha o
    URL (Firefox). Se não for possível listar processos do perfil mas houver
    um PID vivo, usa esse PID como fallback.
    """
    try:
        browsers = _browsers_perfil(Path(perfil), Path(exe))
    except Exception:
        browsers = []
    for b in browsers:
        bpid = int(b.get("pid") or 0)
        if bpid <= 0 or not janela_visivel(bpid):
            continue
        cmd = str(b.get("cmd") or "")
        if not url or _url_app_de_cmd(cmd) == url or url in cmd:
            return True
    if not browsers:
        # Sem lista de processos (ex.: Firefox no Windows ou ferramenta
        # indisponível): o PID vivo é o fallback seguro.
        try:
            pid_i = int(pid or 0)
        except (TypeError, ValueError):
            pid_i = 0
        return janela_visivel(pid_i) if pid_i > 0 else False
    return False


def encerrar_browser(pid: int, espera: float = 2.0, perfil: str | None = None) -> bool:
    """Termina o browser do perfil isolado (nunca o browser pessoal).

    Em Linux termina só o PID indicado (SIGTERM e, se preciso, SIGKILL) e,
    quando ``perfil`` é dado, confirma que a linha de comando referencia
    exatamente esse perfil antes de o fazer.
    """
    try:
        pid = int(pid or 0)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if _WIN:
        from . import win_janela
        return win_janela.encerrar_processo(pid, espera=espera)
    if not sys.platform.startswith("linux"):
        return False
    try:
        import signal
    except Exception:
        return False
    estado = _ler_proc_estado(pid)
    if not estado or estado in ("Z", "X", "x"):
        return True
    if perfil and not _perfil_na_linha(_ler_proc_cmdline(pid), perfil):
        return False
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError:
        return False
    limite = time.monotonic() + max(0.1, float(espera))
    while time.monotonic() < limite:
        if _ler_proc_estado(pid) in ("", "Z", "X", "x"):
            return True
        time.sleep(0.1)
    try:
        os.kill(pid, getattr(signal, "SIGKILL", signal.SIGTERM))
    except OSError:
        pass
    limite = time.monotonic() + 1.5
    while time.monotonic() < limite:
        if _ler_proc_estado(pid) in ("", "Z", "X", "x"):
            return True
        time.sleep(0.1)
    return False


def focar_janela(pid: int) -> bool:
    """Traz a janela para a frente quando possível (best effort)."""
    try:
        pid = int(pid or 0)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if _WIN:
        from . import win_janela
        return win_janela.focar_janela(pid)
    if sys.platform.startswith("linux"):
        xdotool = shutil.which("xdotool")
        if not xdotool:
            return False
        try:
            r = subprocess.run([xdotool, "search", "--onlyvisible", "--pid", str(pid)],
                               capture_output=True, timeout=5)
            ids = [x for x in (r.stdout or b"").decode("utf-8", "replace").split() if x]
            if not ids:
                return False
            subprocess.run([xdotool, "windowactivate", "--sync", ids[0]],
                           capture_output=True, timeout=5)
            return True
        except (OSError, subprocess.SubprocessError):
            return False
    return False


def _preparar_preferencias_win(perfil: Path) -> None:
    """Normaliza o perfil isolado, se o ficheiro Preferences for seguro.

    Desliga o modo de fundo e força ``profile.exit_type="Normal"`` e
    ``profile.exited_cleanly=true`` para o Edge/Chromium nunca tentar restaurar
    o separador da porta antiga. Preserva todas as restantes chaves. A escrita
    é atómica (temporário no mesmo diretório + substituição) e fail-safe: se o
    ficheiro não existir, ou contiver JSON inválido/corrompido (ou não for um
    objeto), não é criado nem sobrescrito.
    """
    if not _WIN:
        return
    try:
        pref = perfil / "Default" / "Preferences"
        if not pref.is_file():
            return
        try:
            parsed = json.loads(pref.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(parsed, dict):
            return
        obj = parsed
        bg = obj.get("background_mode")
        if not isinstance(bg, dict):
            bg = {}
        bg["enabled"] = False
        obj["background_mode"] = bg
        perfil_obj = obj.get("profile")
        if not isinstance(perfil_obj, dict):
            perfil_obj = {}
        perfil_obj["exit_type"] = "Normal"
        perfil_obj["exited_cleanly"] = True
        obj["profile"] = perfil_obj
        # Algumas variantes/versões guardam também estas chaves no nível raiz;
        # normaliza-as apenas quando já existem, sem inventar estrutura.
        if "exit_type" in obj:
            obj["exit_type"] = "Normal"
        if "exited_cleanly" in obj:
            obj["exited_cleanly"] = True
        escrever_texto_atomico(pref, json.dumps(obj, ensure_ascii=False, separators=(",", ":")))
    except OSError:
        pass


def _terminar_residuos_win(perfil: Path, exe: Path | None = None, timeout: float = 6.0) -> bool:
    """Termina todos os processos do browser do perfil e espera o fecho real.

    Inclui subprocessos (``--type=...``), que também podem manter ficheiros de
    sessão/Preferences bloqueados. Só atua em Windows e apenas em processos
    cujo ``--user-data-dir``/``-profile`` seja exatamente ``perfil``. Devolve
    True quando não resta nenhum processo do perfil, False se o timeout esgota.
    """
    if not _WIN:
        return True
    try:
        from . import win_janela
    except Exception:
        return False
    limite = time.monotonic() + max(0.2, float(timeout))
    while True:
        try:
            processos = win_janela.processos_do_perfil(str(perfil), str(exe) if exe else None)
        except Exception:
            return False
        if not processos:
            return True
        for b in processos:
            pid = int(b.get("pid") or 0)
            if pid <= 0:
                continue
            restante = max(0.2, min(2.0, limite - time.monotonic()))
            try:
                win_janela.encerrar_processo(pid, espera=restante)
            except Exception:
                pass
        if time.monotonic() >= limite:
            break
        time.sleep(0.1)
    try:
        return not win_janela.processos_do_perfil(str(perfil), str(exe) if exe else None)
    except Exception:
        return False


_FICHEIROS_SESSAO = (
    "Current Session", "Current Tabs", "Last Session", "Last Tabs",
    "Sessions", "Sessions_Encrypted", "EdgeSessions",
)


def _limpar_sessao_win(perfil: Path) -> None:
    """Remove ficheiros de sessão/restauro do perfil isolado antes de abrir.

    O Edge/Chromium pode guardar separadores de execuções anteriores (com a
    porta antiga do servidor local) e, ao arrancar depois de um fecho abrupto,
    restaurar essa sessão em vez da janela nova. Só se apagam ficheiros de
    sessão dentro do perfil da aplicação; o resto do perfil fica intacto. É
    chamado apenas quando não há processos do perfil vivos.
    """
    try:
        default = perfil / "Default"
        if not default.is_dir():
            return
        for nome in _FICHEIROS_SESSAO:
            p = default / nome
            if p.is_dir():
                shutil.rmtree(p, ignore_errors=True)
            elif p.exists():
                try:
                    p.unlink()
                except OSError:
                    pass
        # Também ficheiros ``Tabs_*``/``Session_*`` soltos na raiz de Default
        # (algumas versões/Edge antigas) — nunca toca noutros ficheiros.
        for padrao in ("Tabs_*", "Session_*"):
            for p in default.glob(padrao):
                try:
                    if p.is_dir():
                        shutil.rmtree(p, ignore_errors=True)
                    else:
                        p.unlink()
                except OSError:
                    pass
    except OSError:
        pass


_FLAGS_SEM_RESTAURO = (
    "--disable-restore-session-state",
    "--disable-session-crashed-bubble",
    "--hide-crash-restore-bubble",
)


def _abrir_chromium_windows(url: str, nome: str, exe: Path, perfil: Path,
                           timeout: float = 15.0, tentativas: int = 2) -> dict:
    """Abre a janela Chromium num perfil isolado e confirma que ela existe.

    - Se já houver uma janela visível deste perfil com o MESMO URL, reutiliza-a.
    - Processos antigos do mesmo perfil (URL antigo/de servidor morto, ou em
      segundo plano sem janela) são terminados antes de lançar.
    - O processo lançado pode delegar a um browser já existente e sair com 0;
      por isso o sucesso é decidido pela janela visível, nunca pelo Popen.
    """
    perfil = Path(perfil)
    ultima_msg = ""
    for _ in range(max(1, int(tentativas))):
        existentes = _browsers_perfil(perfil, exe)
        # 1) Mesma sessão/URL com janela visível: reutilizar e trazer para a frente.
        for b in existentes:
            pid = int(b.get("pid") or 0)
            if pid > 0 and _url_app_de_cmd(str(b.get("cmd") or "")) == url and janela_visivel(pid):
                try:
                    focar_janela(pid)
                except Exception:
                    pass
                return {"ok": True, "browser": nome, "motor": "chromium", "perfil": str(perfil),
                        "exe": str(exe), "isolado": True, "pid": pid, "reutilizada": True}
        # Se há um browser do perfil com o mesmo URL mas a janela ainda não está
        # visível, dar uma pequena espera (arranque em curso) antes de o tratar
        # como resíduo.
        espera_existente = min(2.0, max(0.0, float(timeout) / 4.0))
        for b in existentes:
            pid = int(b.get("pid") or 0)
            if pid <= 0 or _url_app_de_cmd(str(b.get("cmd") or "")) != url:
                continue
            limite = time.monotonic() + espera_existente
            while time.monotonic() < limite:
                if janela_visivel(pid):
                    try:
                        focar_janela(pid)
                    except Exception:
                        pass
                    return {"ok": True, "browser": nome, "motor": "chromium",
                            "perfil": str(perfil), "exe": str(exe), "isolado": True, "pid": pid,
                            "reutilizada": True}
                time.sleep(0.15)
        # 2) Resíduos do perfil isolado: terminar só estes processos.
        for b in existentes:
            pid = int(b.get("pid") or 0)
            if pid > 0:
                try:
                    encerrar_browser(pid, espera=2.0)
                except Exception:
                    pass
        # Esperar que os processos antigos do perfil desapareçam para evitar
        # que o novo lançamento seja entregue a um processo a morrer.
        limite_limpeza = time.monotonic() + 3.0
        while time.monotonic() < limite_limpeza:
            try:
                if not _browsers_perfil(perfil, exe):
                    break
            except Exception:
                break
            time.sleep(0.1)
        # 3) Antes de tocar em Preferences/sessões, garantir que TODOS os
        # processos deste perfil (incluindo subprocessos) fecharam de facto.
        # Se não fecharem dentro do timeout seguro, não limpar nada agora.
        if not _terminar_residuos_win(perfil, exe):
            ultima_msg = ("Há processos do browser ainda a fechar este perfil; não limpei as sessões e vou tentar outra vez.")
            continue
        _preparar_preferencias_win(perfil)
        _limpar_sessao_win(perfil)
        cmd = [str(exe), f"--app={url}", f"--user-data-dir={perfil}", "--no-first-run",
               "--no-default-browser-check", "--disable-sync", "--disable-extensions",
               "--disable-features=Translate,TranslateUI", "--disable-translate",
               "--lang=pt-PT", "--accept-lang=pt-PT,pt",
               "--disable-background-mode", *_FLAGS_SEM_RESTAURO]
        try:
            proc = _popen(cmd)
        except Exception as e:
            return {"ok": False, "browser": nome, "motor": "chromium", "perfil": str(perfil),
                    "exe": str(exe), "isolado": True,
                    "permissao": isinstance(e, OSError),
                    "erro_tipo": type(e).__name__,
                    "mensagem": f"Não consegui lançar o browser ({type(e).__name__})."}
        lancado = int(getattr(proc, "pid", 0) or 0)
        limite = time.monotonic() + max(0.2, float(timeout))
        rc = None
        while time.monotonic() < limite:
            if lancado > 0 and janela_visivel(lancado):
                return {"ok": True, "browser": nome, "motor": "chromium", "perfil": str(perfil),
                        "exe": str(exe), "isolado": True, "pid": lancado, "reutilizada": False}
            # O Edge/Chromium pode re-executar-se noutro processo: procurar a
            # janela visível entre os browsers deste perfil com o URL pedido.
            for b in _browsers_perfil(perfil, exe):
                pid = int(b.get("pid") or 0)
                if pid > 0 and _url_app_de_cmd(str(b.get("cmd") or "")) == url and janela_visivel(pid):
                    return {"ok": True, "browser": nome, "motor": "chromium",
                            "perfil": str(perfil), "exe": str(exe), "isolado": True, "pid": pid,
                            "reutilizada": False}
            try:
                rc = proc.poll() if rc is None else rc
            except Exception:
                pass
            time.sleep(0.15)
        # Falhou esta tentativa: limpar apenas processos do perfil isolado.
        try:
            rc = proc.poll() if rc is None else rc
        except Exception:
            pass
        if lancado > 0 and rc is None:
            try:
                encerrar_browser(lancado, espera=1.0)
            except Exception:
                pass
        for b in _browsers_perfil(perfil, exe):
            pid = int(b.get("pid") or 0)
            if pid > 0 and pid != lancado:
                try:
                    encerrar_browser(pid, espera=1.0)
                except Exception:
                    pass
        ultima_msg = ("O browser fechou sem abrir a janela do PrintPilot." if rc == 0
                      else f"O browser não abriu a janela do PrintPilot a tempo (código {rc}).")
    return {"ok": False, "browser": nome, "motor": "chromium", "perfil": str(perfil),
            "exe": str(exe), "isolado": True,
            "mensagem": ultima_msg + " Fecha os processos do PrintPilot no Gestor de Tarefas e tenta outra vez."}


def _cmd_chromium(url: str, exe: Path, perfil: Path) -> list[str]:
    return [str(exe), f"--app={url}", f"--user-data-dir={perfil}", "--no-first-run",
            "--no-default-browser-check", "--disable-sync", "--disable-extensions",
            "--disable-features=Translate,TranslateUI", "--disable-translate",
            "--lang=pt-PT", "--accept-lang=pt-PT,pt",
            "--disable-background-mode", *_FLAGS_SEM_RESTAURO]


def _abrir_chromium_linux(url: str, nome: str, exe: Path, perfil: Path,
                          timeout: float = 15.0, tentativas: int = 2) -> dict:
    """Abre a janela Chromium em Linux num perfil isolado e confirma que existe.

    Acompanha o processo/browser dedicado tal como no Windows: reutiliza uma
    janela viva do mesmo perfil/URL, termina resíduos do perfil, limpa
    sessões antigas do perfil isolado e, se o browser delegar noutra
    instância (o Popen sai com 0), procura a janela entre os processos do
    perfil. Se não for possível confirmar a janela por ferramentas X11 mas o
    processo continuar vivo, aceita-o como fallback seguro.
    """
    perfil = Path(perfil)
    ultima_msg = ""
    for _ in range(max(1, int(tentativas))):
        existentes = _browsers_perfil(perfil, exe)
        # 1) Mesma sessão/URL com janela visível: reutilizar e focar.
        for b in existentes:
            pid = int(b.get("pid") or 0)
            if pid > 0 and (_url_app_de_cmd(str(b.get("cmd") or "")) == url or url in str(b.get("cmd") or "")) \
                    and janela_visivel(pid):
                try:
                    focar_janela(pid)
                except Exception:
                    pass
                return {"ok": True, "browser": nome, "motor": "chromium", "perfil": str(perfil),
                        "exe": str(exe), "isolado": True, "pid": pid, "reutilizada": True}
        # 2) Resíduos do perfil isolado: terminar só estes processos.
        for b in existentes:
            pid = int(b.get("pid") or 0)
            if pid > 0:
                try:
                    encerrar_browser(pid, espera=2.0, perfil=str(perfil))
                except Exception:
                    pass
        limite_limpeza = time.monotonic() + 3.0
        while time.monotonic() < limite_limpeza:
            try:
                if not _browsers_perfil(perfil, exe):
                    break
            except Exception:
                break
            time.sleep(0.1)
        _preparar_preferencias_win(perfil)
        _limpar_sessao_win(perfil)
        cmd = _cmd_chromium(url, exe, perfil)
        try:
            proc = _popen(cmd)
        except Exception as e:
            return {"ok": False, "browser": nome, "motor": "chromium", "perfil": str(perfil),
                    "exe": str(exe), "isolado": True,
                    "permissao": isinstance(e, OSError),
                    "erro_tipo": type(e).__name__,
                    "mensagem": f"Não consegui lançar o browser ({type(e).__name__})."}
        lancado = int(getattr(proc, "pid", 0) or 0)
        limite = time.monotonic() + max(0.2, float(timeout))
        rc = None
        delegou = False
        while time.monotonic() < limite:
            if lancado > 0 and janela_visivel(lancado):
                return {"ok": True, "browser": nome, "motor": "chromium", "perfil": str(perfil),
                        "exe": str(exe), "isolado": True, "pid": lancado, "reutilizada": False}
            for b in _browsers_perfil(perfil, exe):
                pid = int(b.get("pid") or 0)
                c = str(b.get("cmd") or "")
                if pid > 0 and (_url_app_de_cmd(c) == url or url in c) and janela_visivel(pid):
                    return {"ok": True, "browser": nome, "motor": "chromium",
                            "perfil": str(perfil), "exe": str(exe), "isolado": True, "pid": pid,
                            "reutilizada": False}
            try:
                rc = proc.poll() if rc is None else rc
            except Exception:
                pass
            if rc is not None and rc == 0:
                # Popen saiu com 0: pode ter delegado noutra instância. Dar
                # uma pequena janela para a janela aparecer nos processos.
                delegou = True
                if time.monotonic() + 0.6 > limite:
                    break
            time.sleep(0.15)
        # Fallback seguro: não foi possível confirmar a janela por X11, mas o
        # processo do perfil está vivo -> considerar aberta (o servidor
        # continua e o fecho é acompanhado por esse processo).
        vivos = _browsers_perfil(perfil, exe)
        if vivos and (_linux_janela_visivel(int(vivos[0].get("pid") or 0)) is None) and not delegou:
            return {"ok": True, "browser": nome, "motor": "chromium", "perfil": str(perfil),
                    "exe": str(exe), "isolado": True, "pid": int(vivos[0].get("pid") or 0),
                    "reutilizada": False, "verificacao": "processo-vivo"}
        if delegou and vivos:
            return {"ok": True, "browser": nome, "motor": "chromium", "perfil": str(perfil),
                    "exe": str(exe), "isolado": True, "pid": int(vivos[0].get("pid") or 0),
                    "reutilizada": False}
        # Falhou esta tentativa: limpar apenas processos do perfil isolado.
        try:
            rc = proc.poll() if rc is None else rc
        except Exception:
            pass
        if lancado > 0 and rc is None:
            try:
                encerrar_browser(lancado, espera=1.0, perfil=str(perfil))
            except Exception:
                pass
        for b in _browsers_perfil(perfil, exe):
            pid = int(b.get("pid") or 0)
            if pid > 0 and pid != lancado:
                try:
                    encerrar_browser(pid, espera=1.0, perfil=str(perfil))
                except Exception:
                    pass
        ultima_msg = ("O browser fechou sem abrir a janela do PrintPilot." if rc == 0
                      else f"O browser não abriu a janela do PrintPilot a tempo (código {rc}).")
    return {"ok": False, "browser": nome, "motor": "chromium", "perfil": str(perfil),
            "exe": str(exe), "isolado": True,
            "mensagem": ultima_msg + " Fecha os processos do PrintPilot e tenta outra vez."}


def abrir_janela(url: str) -> dict:
    """Abre a janela da app no browser do sistema.

    Tenta o browser dedicado (Edge/Chrome/Brave/Firefox) com perfil isolado.
    Se o perfil ou o lançamento falharem com PermissionError/OSError (por
    exemplo um processo com integridade baixa ou uma pasta protegida), tenta
    uma pasta temporária nova gravável e, se ainda falhar, abre o URL no
    browser predefinido do sistema (os.startfile no Windows / webbrowser.open).
    Em falha devolve sempre ``ok=False``, ``mensagem`` e ``url``.
    """
    if not url:
        return {"ok": False, "browser": "", "motor": "", "perfil": "", "isolado": False,
                "mensagem": "URL local inválido.", "url": ""}
    ultimo_erro = ""
    problemas: list[str] = []
    for nome, exe, motor in _candidatos():
        perfil = None
        try:
            if motor == "chromium":
                try:
                    perfil = _perfil(nome)
                except OSError as e:
                    problemas.append(f"{type(e).__name__}: {e}")
                    ultimo_erro = f"Não consegui preparar o perfil do browser ({type(e).__name__})."
                    continue
                abrir_dedicado = _abrir_chromium_windows if _WIN else _abrir_chromium_linux
                res = abrir_dedicado(url, nome, Path(exe), perfil)
                if not res.get("ok") and res.get("permissao"):
                    # Segunda tentativa com uma pasta temporária nova.
                    problemas.append(str(res.get("mensagem") or ""))
                    try:
                        base = Path(tempfile.mkdtemp(prefix="PrintPilot-navegador-"))
                        perfil2 = (base / nome).resolve()
                        perfil2.mkdir(parents=True, exist_ok=True)
                        res = abrir_dedicado(url, nome, Path(exe), perfil2)
                        perfil = perfil2
                    except OSError as e:
                        problemas.append(f"{type(e).__name__}: {e}")
                if res.get("ok"):
                    return res
                ultimo_erro = str(res.get("mensagem") or "")
                continue
            else:
                try:
                    perfil = _perfil("firefox")
                except OSError as e:
                    problemas.append(f"{type(e).__name__}: {e}")
                    ultimo_erro = f"Não consegui preparar o perfil do browser ({type(e).__name__})."
                    continue
                cmd = [str(exe), "-no-remote", "-profile", str(perfil), "-new-window", url]
            _popen(cmd)
            return {"ok": True, "browser": nome, "motor": motor,
                    "perfil": str(perfil), "isolado": True}
        except Exception as e:
            problemas.append(f"{type(e).__name__}: {e}")
            ultimo_erro = f"Não consegui lançar o browser ({type(e).__name__})."
            continue
    # Fallback final: browser predefinido do sistema. Pode não isolar o perfil,
    # mas a página continua protegida pelo token de sessão.
    sistema = _abrir_no_browser_do_sistema(url)
    if sistema.get("ok"):
        return sistema
    detalhe = "; ".join(p for p in problemas[:3] if p)
    mensagem = (ultimo_erro or str(sistema.get("mensagem") or "")
                or "Não consegui abrir a janela do browser.")
    if detalhe and detalhe not in mensagem:
        mensagem += " Detalhe: " + detalhe[:300]
    return {"ok": False, "browser": "", "motor": "", "perfil": "", "isolado": False,
            "mensagem": mensagem, "url": url}
