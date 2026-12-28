"""Testes das fábricas de fixtures de ``ambiente.py`` (D11).

Fixam o contrato: ``copiar_dados_base`` copia os bytes de ``dados-base`` sem
mexer no ambiente nem no lifetime, e as fábricas de slots devolvem sempre
listas/objetos novos (mutar uma chamada não contamina a seguinte).
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from ambiente import (  # noqa: E402
    DADOS_BASE, copiar_dados_base, preparar_ambiente, slots_pla_anycubic,
    slots_pla_plus_025_anycubic, slots_pla_quatro_cores_anycubic,
    slots_vermelho_azul_anycubic,
)


class CopiarDadosBase(unittest.TestCase):
    def test_copia_bytes_e_permite_subconjunto_sem_mexer_no_ambiente(self):
        chaves = ("PREPARAR3MF_DADOS", "PREPARAR3MF_CALIBRACOES", "DSH_3MF_CALIBRACOES")
        antes = {k: os.environ.get(k) for k in chaves}
        with tempfile.TemporaryDirectory(prefix="p3mf-ambiente-") as d:
            destino = copiar_dados_base(Path(d) / "dados")
            for nome in DADOS_BASE:
                self.assertEqual(
                    (destino / nome).read_bytes(), (RAIZ / "dados-base" / nome).read_bytes(),
                )
            outro = copiar_dados_base(Path(d) / "parcial", ("regras.yaml",))
            self.assertEqual([p.name for p in outro.iterdir()], ["regras.yaml"])
        self.assertEqual({k: os.environ.get(k) for k in chaves}, antes)

    def test_pasta_existente_e_outros_ficheiros_preservados(self):
        with tempfile.TemporaryDirectory(prefix="p3mf-ambiente-") as d:
            destino = Path(d)
            (destino / "custom.json").write_text("{}", encoding="utf-8")
            self.assertEqual(copiar_dados_base(destino), destino)
            self.assertEqual(
                sorted(p.name for p in destino.iterdir()),
                sorted([*DADOS_BASE, "custom.json"]),
            )

    def test_preparar_ambiente_continua_igual_e_usa_pasta_temporaria(self):
        with patch.dict(os.environ, {}, clear=False):
            d = preparar_ambiente("p3mf-ambiente-teste-")
            for nome in DADOS_BASE:
                self.assertEqual(
                    (d / nome).read_bytes(), (RAIZ / "dados-base" / nome).read_bytes(),
                )
            self.assertEqual(os.environ["PREPARAR3MF_DADOS"], str(d))
            self.assertNotEqual(d.resolve(), (RAIZ / "dados").resolve())


class FixturesNovas(unittest.TestCase):
    def test_slots_pla_anycubic_devolve_lista_nova_cada_chamada(self):
        a = slots_pla_anycubic()
        a[0]["cor"] = "#123456"
        a.append({"nome": "extra"})
        b = slots_pla_anycubic()
        self.assertEqual(len(b), 4)
        self.assertEqual(b[0]["cor"], "#000000")
        self.assertIsNot(a[0], b[0])
        self.assertEqual([s["indice"] for s in slots_pla_anycubic(indexados=True)], [1, 2, 3, 4])
        self.assertEqual(
            slots_pla_anycubic(indexados=True)[1],
            {"indice": 2, "nome": "", "marca": "", "cor": "", "material": ""},
        )

    def test_vermelho_e_azul_materiais_e_vazios(self):
        a = slots_vermelho_azul_anycubic()
        self.assertEqual([s.get("material") for s in a], ["PLA", "PETG", None, None])
        self.assertEqual(a[2], {})
        a[0]["nome"] = "mudou"
        a[2]["nome"] = "novo"
        b = slots_vermelho_azul_anycubic()
        self.assertEqual([s.get("nome") for s in b], ["vermelho", "azul", None, None])
        self.assertIsNot(a[0], b[0])
        self.assertIsNot(a[2], b[2])
        petg = slots_vermelho_azul_anycubic(material_1="PETG", material_2="PETG")
        self.assertEqual([s.get("material") for s in petg], ["PETG", "PETG", None, None])
        chaves = slots_vermelho_azul_anycubic(vazios_com_chaves=True)
        self.assertEqual(chaves[2], {"nome": "", "cor": "", "material": ""})
        chaves[2]["nome"] = "x"
        self.assertEqual(slots_vermelho_azul_anycubic(vazios_com_chaves=True)[2]["nome"], "")

    def test_pla_plus_e_quatro_cores_sao_listas_novas(self):
        a = slots_pla_plus_025_anycubic()
        a[0]["material"] = "X"
        b = slots_pla_plus_025_anycubic()
        self.assertEqual(b[0]["material"], "PLA+")
        self.assertEqual(len(b), 4)
        self.assertIsNot(a[0], b[0])
        c = slots_pla_quatro_cores_anycubic()
        c[1]["cor"] = "#000000"
        d = slots_pla_quatro_cores_anycubic()
        self.assertEqual(d[1]["cor"], "#0000ff")
        self.assertEqual([s["nome"] for s in d], ["preto", "azul", "dourado", "amarelo"])
        self.assertIsNot(c[1], d[1])


if __name__ == "__main__":
    unittest.main(verbosity=2)