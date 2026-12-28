"""Escrita atómica comum com preservação explícita de formato e permissões (D1)."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path


def _aplicar_modo(tmp: str, modo: int | None) -> None:
    if modo is None or os.name == "nt":
        return
    try:
        os.chmod(tmp, modo)
    except OSError:
        pass


def escrever_texto_atomico(path: str | Path, texto: str, *, encoding: str = "utf-8",
                           newline: str | None = "\n", fsync: bool = True, modo: int | None = None) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=p.name + ".", suffix=".tmp", dir=str(p.parent))
    try:
        with os.fdopen(fd, "w", encoding=encoding, newline=newline) as f:
            f.write(texto)
            f.flush()
            if fsync:
                os.fsync(f.fileno())
        _aplicar_modo(tmp, modo)
        os.replace(tmp, p)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def escrever_bytes_atomico(path: str | Path, dados: bytes, *, fsync: bool = True,
                           modo: int | None = None) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=p.name + ".", suffix=".tmp", dir=str(p.parent))
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(dados)
            f.flush()
            if fsync:
                os.fsync(f.fileno())
        _aplicar_modo(tmp, modo)
        os.replace(tmp, p)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def escrever_json_atomico(path: str | Path, obj, *, indent: int | None = 2, ensure_ascii: bool = False,
                          sort_keys: bool = False, newline: str | None = "\n", fsync: bool = True,
                          modo: int | None = None) -> None:
    texto = json.dumps(obj, ensure_ascii=ensure_ascii, indent=indent, sort_keys=sort_keys) + "\n"
    escrever_texto_atomico(path, texto, encoding="utf-8", newline=newline, fsync=fsync, modo=modo)
