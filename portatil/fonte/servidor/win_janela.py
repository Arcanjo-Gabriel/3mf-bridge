"""Leitura e controlo mínimos de processos/janelas do Windows.

Usado pelo launcher para garantir que a janela do browser isolado existe mesmo
depois de uma instância anterior ter sido encerrada à força no Gestor de
Tarefas. Não usa PowerShell para consultar processos: lê a lista via Toolhelp,
as linhas de comando via ``NtQueryInformationProcess`` e as janelas via
``EnumWindows``. A única operação destrutiva é ``encerrar_processo``, chamada
apenas para processos do browser do perfil isolado da aplicação.

Em sistemas que não são Windows todas as funções devolvem valores vazios/False.
"""

from __future__ import annotations

import ctypes
import os
import re
import subprocess
import time
from ctypes import wintypes
from pathlib import Path

_NT = os.name == "nt"
_k32 = None
_ntdll = None
_user32 = None


class _PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", wintypes.WCHAR * 260),
    ]


class _UNICODE_STRING(ctypes.Structure):
    _fields_ = [
        ("Length", wintypes.USHORT),
        ("MaximumLength", wintypes.USHORT),
        ("Buffer", wintypes.LPWSTR),
    ]


if _NT:  # pragma: no cover - inicialização específica do Windows
    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _ntdll = ctypes.WinDLL("ntdll")
    _user32 = ctypes.WinDLL("user32", use_last_error=True)

    _k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    _k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    _k32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
    _k32.Process32FirstW.restype = wintypes.BOOL
    _k32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
    _k32.Process32NextW.restype = wintypes.BOOL
    _k32.CloseHandle.argtypes = [wintypes.HANDLE]
    _k32.CloseHandle.restype = wintypes.BOOL
    _k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _k32.OpenProcess.restype = wintypes.HANDLE
    _k32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    _k32.GetExitCodeProcess.restype = wintypes.BOOL
    _k32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
    _k32.TerminateProcess.restype = wintypes.BOOL
    _ntdll.NtQueryInformationProcess.argtypes = [
        wintypes.HANDLE, wintypes.ULONG, ctypes.c_void_p,
        wintypes.ULONG, ctypes.POINTER(wintypes.ULONG),
    ]
    _ntdll.NtQueryInformationProcess.restype = ctypes.c_ulong
    _user32.IsWindowVisible.argtypes = [wintypes.HWND]
    _user32.IsWindowVisible.restype = wintypes.BOOL
    _user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    _user32.GetWindowTextLengthW.restype = ctypes.c_int
    _user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    _user32.GetWindowTextW.restype = ctypes.c_int
    _user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    _user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    _user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    _user32.ShowWindow.restype = wintypes.BOOL
    _user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    _user32.SetForegroundWindow.restype = wintypes.BOOL


def listar_processos() -> list[dict]:
    """Lista processos (pid, ppid, exe) via Toolhelp. Só leitura."""
    if not _NT:
        return []
    snap = _k32.CreateToolhelp32Snapshot(0x00000002, 0)
    if not snap or snap in (-1, ctypes.c_void_p(-1).value):
        return []
    out: list[dict] = []
    try:
        e = _PROCESSENTRY32W()
        e.dwSize = ctypes.sizeof(_PROCESSENTRY32W)
        if not _k32.Process32FirstW(snap, ctypes.byref(e)):
            return []
        while True:
            out.append({"pid": int(e.th32ProcessID), "ppid": int(e.th32ParentProcessID),
                        "exe": str(e.szExeFile)})
            if not _k32.Process32NextW(snap, ctypes.byref(e)):
                break
    finally:
        _k32.CloseHandle(snap)
    return out


def linha_comando(pid: int) -> str:
    """Linha de comando de um processo do mesmo utilizador, ou '' se indisponível."""
    if not _NT or int(pid) <= 0:
        return ""
    h = _k32.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ""
    try:
        size = 8192
        for _ in range(3):
            buf = ctypes.create_string_buffer(size)
            ret = wintypes.ULONG(0)
            status = _ntdll.NtQueryInformationProcess(
                wintypes.HANDLE(h), 60, buf, size, ctypes.byref(ret))
            if status == 0:
                us = _UNICODE_STRING.from_buffer(buf)
                if us.Buffer and us.Length:
                    return ctypes.wstring_at(us.Buffer, us.Length // 2)
                return ""
            if status in (0xC0000023, 0xC0000004) and ret.value > size:
                size = max(size * 2, int(ret.value) + 64)
                continue
            return ""
        return ""
    finally:
        _k32.CloseHandle(h)


def processo_vivo(pid: int) -> bool:
    if not _NT or int(pid) <= 0:
        return False
    h = _k32.OpenProcess(0x1000, False, int(pid))
    if not h:
        return False
    try:
        code = wintypes.DWORD()
        if not _k32.GetExitCodeProcess(h, ctypes.byref(code)):
            return False
        return int(code.value) == 259  # STILL_ACTIVE
    finally:
        _k32.CloseHandle(h)


def janelas_visiveis() -> list[dict]:
    """Janelas top-level visíveis com título, com o PID dono."""
    if not _NT:
        return []
    out: list[dict] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def _cb(hwnd, _lparam):
        if _user32.IsWindowVisible(hwnd):
            n = _user32.GetWindowTextLengthW(hwnd)
            if n:
                buf = ctypes.create_unicode_buffer(n + 1)
                _user32.GetWindowTextW(hwnd, buf, n + 1)
                pid = wintypes.DWORD()
                _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                out.append({"hwnd": int(hwnd), "pid": int(pid.value), "title": buf.value})
        return True

    _user32.EnumWindows(_cb, 0)
    return out


def janela_visivel(pid: int) -> bool:
    if not _NT or not processo_vivo(pid):
        return False
    return any(w["pid"] == int(pid) for w in janelas_visiveis())


def focar_janela(pid: int) -> bool:
    if not _NT or not processo_vivo(pid):
        return False
    for w in janelas_visiveis():
        if w["pid"] == int(pid):
            _user32.ShowWindow(wintypes.HWND(w["hwnd"]), 9)  # SW_RESTORE
            _user32.SetForegroundWindow(wintypes.HWND(w["hwnd"]))
            return True
    return False


def _extrair_user_data_dir(cmd: str) -> str:
    m = re.search(r'(?:^|\s)--user-data-dir\s*=\s*(?:"([^"]+)"|([^\s"]+))', cmd or "", re.I)
    if not m:
        return ""
    return (m.group(1) or m.group(2) or "").strip()


def _normalizar_caminho(p: str | Path) -> str:
    return os.path.normcase(os.path.normpath(os.path.abspath(str(p))))


def processos_do_perfil(perfil: str | Path, exe: str | Path | None = None,
                        *, incluir_subprocessos: bool = True) -> list[dict]:
    """Processos do browser cujo ``--user-data-dir`` é exatamente o perfil.

    Por omissão inclui também subprocessos (``--type=...``), que podem manter
    ficheiros de sessão/Preferences abertos. Nunca devolve o Edge pessoal do
    utilizador nem processos de outro perfil.
    """
    if not _NT:
        return []
    alvo = _normalizar_caminho(perfil)
    nome_exe = Path(str(exe)).name.lower() if exe else ""
    out: list[dict] = []
    for pr in listar_processos():
        exe_nome = pr["exe"].lower()
        if not exe_nome.endswith(".exe"):
            continue
        if nome_exe and exe_nome != nome_exe:
            continue
        if not nome_exe and exe_nome not in ("msedge.exe", "chrome.exe", "brave.exe"):
            continue
        cmd = linha_comando(pr["pid"])
        if not cmd:
            continue
        if not incluir_subprocessos and re.search(r"--type\s*=", cmd, re.I):
            continue
        ud = _extrair_user_data_dir(cmd)
        if not ud:
            continue
        try:
            if _normalizar_caminho(ud) != alvo:
                continue
        except (OSError, ValueError):
            continue
        out.append({"pid": pr["pid"], "cmd": cmd})
    return out


def browsers_do_perfil(perfil: str | Path, exe: str | Path | None = None) -> list[dict]:
    """Processos principais (sem ``--type``) do browser cujo ``--user-data-dir``
    é exatamente o perfil indicado. Nunca devolve o Edge pessoal do utilizador.
    """
    return processos_do_perfil(perfil, exe, incluir_subprocessos=False)


def encerrar_processo(pid: int, espera: float = 3.0) -> bool:
    """Termina o processo (e os seus filhos) e espera que desapareça."""
    if not _NT or int(pid) <= 0:
        return False
    if not processo_vivo(pid):
        return True
    try:
        subprocess.run(
            ["taskkill", "/PID", str(int(pid)), "/T", "/F"],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=10,
            check=False,
        )
    except Exception:
        h = _k32.OpenProcess(0x0001, False, int(pid))  # PROCESS_TERMINATE
        if h:
            try:
                _k32.TerminateProcess(h, 1)
            finally:
                _k32.CloseHandle(h)
    limite = time.monotonic() + max(0.0, float(espera))
    while time.monotonic() < limite:
        if not processo_vivo(pid):
            return True
        time.sleep(0.1)
    return not processo_vivo(pid)
