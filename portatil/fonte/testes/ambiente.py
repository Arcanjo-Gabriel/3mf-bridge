"""Ambiente temporário de testes: dados isolados, nunca a pasta do utilizador."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
_TEMPORARIOS: list[tempfile.TemporaryDirectory] = []


def preparar_ambiente(prefixo: str = "p3mf-test-") -> Path:
    tmp = tempfile.TemporaryDirectory(prefix=prefixo)
    _TEMPORARIOS.append(tmp)
    d = Path(tmp.name)
    for nome in ("slots.json", "regras.yaml", "calibracoes.json"):
        origem = RAIZ / "dados-base" / nome
        if origem.is_file():
            shutil.copy2(origem, d / nome)
    os.environ["PREPARAR3MF_DADOS"] = str(d)
    os.environ.pop("PREPARAR3MF_CALIBRACOES", None)
    os.environ.pop("DSH_3MF_CALIBRACOES", None)
    os.environ.pop("PREPARAR3MF_REGRAS", None)
    os.environ.pop("DSH_3MF_REGRAS", None)
    return d


def confirmar(plano_path: str | Path) -> dict:
    raw = Path(plano_path).read_bytes()
    plano = json.loads(raw.decode("utf-8"))
    return {"aplicar": True, "plano_id": plano.get("plano_id"), "sha256_plano": hashlib.sha256(raw).hexdigest()}
