"""Bloqueio exclusivo entre processos, baseado em ficheiro temporário do sistema."""

from __future__ import annotations

import hashlib
import os
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

from .erros import ErroPreparacao

if os.name == "nt":
    import msvcrt
else:
    import fcntl


@contextmanager
def bloquear(chave: str | Path, timeout: float = 30.0, descricao: str = "operação"):
    """Adquire um lock exclusivo por chave; o SO liberta-o se o processo morrer."""
    pasta = Path(tempfile.gettempdir()) / "preparar3mf-locks"
    pasta.mkdir(parents=True, exist_ok=True)
    ident = hashlib.sha256(str(chave).encode("utf-8")).hexdigest()[:40]
    caminho = pasta / f"{ident}.lock"
    fh = open(caminho, "a+b")
    try:
        fh.seek(0, os.SEEK_END)
        if fh.tell() == 0:
            fh.write(b"\0")
            fh.flush()
        limite = time.monotonic() + max(0.0, float(timeout))
        while True:
            try:
                fh.seek(0)
                if os.name == "nt":
                    msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() >= limite:
                    raise ErroPreparacao(
                        "bloqueio-ocupado",
                        f"Não foi possível obter o bloqueio para {descricao}; tenta outra vez dentro de momentos.",
                    )
                time.sleep(0.02)
        try:
            yield
        finally:
            try:
                fh.seek(0)
                if os.name == "nt":
                    msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
    finally:
        fh.close()
