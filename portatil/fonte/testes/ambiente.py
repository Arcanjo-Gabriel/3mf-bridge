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
DADOS_BASE = ("slots.json", "regras.yaml", "calibracoes.json")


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


def copiar_dados_base(destino: str | Path, nomes: tuple[str, ...] = DADOS_BASE) -> Path:
    """Copia ficheiros de ``dados-base`` para ``destino`` (criado se faltar).

    Não cria temporários nem mexe em variáveis de ambiente: o chamador mantém
    o lifetime e o ``patch.dict`` atuais.
    """
    destino = Path(destino)
    destino.mkdir(parents=True, exist_ok=True)
    for nome in nomes:
        shutil.copy2(RAIZ / "dados-base" / nome, destino / nome)
    return destino


# Fixtures partilhadas: cada chamada devolve listas/objetos novos, nunca uma
# constante mutável de módulo (os testes podem alterá-las sem contaminar outros).
def slots_pla_anycubic(*, indexados: bool = False) -> list[dict]:
    """Slot 1: preto Anycubic PLA; slots 2..4 vazios."""
    if indexados:
        return [
            {"indice": 1, "nome": "preto", "marca": "Anycubic", "cor": "#000000", "material": "PLA"},
            {"indice": 2, "nome": "", "marca": "", "cor": "", "material": ""},
            {"indice": 3, "nome": "", "marca": "", "cor": "", "material": ""},
            {"indice": 4, "nome": "", "marca": "", "cor": "", "material": ""},
        ]
    return [
        {"nome": "preto", "marca": "Anycubic", "cor": "#000000", "material": "PLA"},
        {}, {}, {},
    ]


def slots_vermelho_azul_anycubic(
    *, material_1: str = "PLA", material_2: str = "PETG", vazios_com_chaves: bool = False,
) -> list[dict]:
    """Slots 1/2 vermelho e azul (Anycubic) com materiais escolhidos; 3/4 vazios."""
    vazio = {"nome": "", "cor": "", "material": ""} if vazios_com_chaves else {}
    return [
        {"nome": "vermelho", "marca": "Anycubic", "cor": "#c83232", "material": material_1},
        {"nome": "azul", "marca": "Anycubic", "cor": "#2855d8", "material": material_2},
        dict(vazio), dict(vazio),
    ]


def slots_pla_plus_025_anycubic() -> list[dict]:
    """Slot 1: PLA+ calibrado (0.25 mm) Anycubic; slots 2..4 vazios."""
    return [
        {"nome": "PLA+ calibrado", "marca": "Anycubic", "cor": "#000000", "material": "PLA+"},
        {"nome": "", "cor": "", "material": ""},
        {"nome": "", "cor": "", "material": ""},
        {"nome": "", "cor": "", "material": ""},
    ]


def slots_pla_quatro_cores_anycubic() -> list[dict]:
    """Quatro slots cheios de PLA Anycubic (preto, azul, dourado, amarelo)."""
    return [
        {"nome": "preto", "marca": "Anycubic", "cor": "#000000", "material": "PLA"},
        {"nome": "azul", "marca": "Anycubic", "cor": "#0000ff", "material": "PLA"},
        {"nome": "dourado", "marca": "Anycubic", "cor": "#ffd700", "material": "PLA"},
        {"nome": "amarelo", "marca": "Anycubic", "cor": "#ffff00", "material": "PLA"},
    ]


def confirmar(plano_path: str | Path) -> dict:
    raw = Path(plano_path).read_bytes()
    plano = json.loads(raw.decode("utf-8"))
    return {"aplicar": True, "plano_id": plano.get("plano_id"), "sha256_plano": hashlib.sha256(raw).hexdigest()}
