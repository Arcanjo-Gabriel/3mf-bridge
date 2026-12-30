"""Testes 0.7.4 — leitura (só leitura) das cores dos filamentos do Slicer Next."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

from servidor import cores_slicer  # noqa: E402


def _conf(tmp: Path, objetos) -> Path:
    p = tmp / "AnycubicSlicerNext.conf"
    # Tal como o ficheiro real: JSON + comentário MD5 no fim.
    p.write_text(json.dumps(objetos, ensure_ascii=False, indent=2) + "\n# MD5 checksum ABC\n", encoding="utf-8")
    return p


class LeituraConfTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="p3mf-cores-")
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)

    def test_le_as_quatro_cores_do_preset_certo(self):
        conf = _conf(self.tmp, {"anycubic_presets": [
            {"machine": "Anycubic Kobra S1 Max 0.25 nozzle", "filament_colors": "#111111,#222222",
             "filament_01": "Anycubic PLA @x"},
            {"machine": "Anycubic Kobra S1 Max 0.4 nozzle", "filament_colors": "#89A84F,#FFFFFF,#EC008C,#AFAFAF",
             "filament_01": "Anycubic PLA @x", "filament_02": "Anycubic PETG @x",
             "filament_03": "Anycubic PLA+ @x", "filament_04": "Anycubic PLA @x"},
            {"machine": "Bambu Lab A1 mini 0.4 nozzle", "filament_colors": "#000000,#FFFFFF"},
        ]})
        r = cores_slicer.ler_cores_slicer(impressora="Anycubic Kobra S1 Max", bico="0.4", conf_path=conf)
        self.assertTrue(r["disponivel"], r)
        self.assertEqual(r["maquina"], "Anycubic Kobra S1 Max 0.4 nozzle")
        cores = [s["cor"] for s in r["slots"]]
        self.assertEqual(cores, ["#89a84f", "#ffffff", "#ec008c", "#afafaf"])
        mats = [s["material"] for s in r["slots"]]
        self.assertEqual(mats, ["PLA", "PETG", "PLA+", "PLA"])

    def test_escolhe_preset_da_maquina_pedida(self):
        conf = _conf(self.tmp, {"anycubic_presets": [
            {"machine": "Anycubic Kobra S1 Max 0.4 nozzle", "filament_colors": "#FFFFFF,#000000"},
            {"machine": "Anycubic Kobra S1 Max 0.25 nozzle", "filament_colors": "#89A84F,#FFFFFF,#EC008C,#AFAFAF"},
        ]})
        r = cores_slicer.ler_cores_slicer(impressora="Anycubic Kobra S1 Max", bico="0.4", conf_path=conf)
        self.assertEqual([s["cor"] for s in r["slots"]], ["#ffffff", "#000000"])
        r25 = cores_slicer.ler_cores_slicer(impressora="Anycubic Kobra S1 Max", bico="0.25", conf_path=conf)
        self.assertEqual(len(r25["slots"]), 4)

    def test_nunca_devolve_mais_de_quatro_slots(self):
        conf = _conf(self.tmp, {"anycubic_presets": [
            {"machine": "Anycubic Kobra S1 Max 0.4 nozzle",
             "filament_colors": "#111111,#222222,#333333,#444444,#555555,#666666"},
        ]})
        r = cores_slicer.ler_cores_slicer(impressora="Anycubic Kobra S1 Max", bico="0.4", conf_path=conf)
        self.assertEqual(len(r["slots"]), 4)

    def test_cores_invalidas_ignoradas_e_cores_sem_hex_normalizadas(self):
        conf = _conf(self.tmp, {"anycubic_presets": [
            {"machine": "Anycubic Kobra S1 Max 0.4 nozzle",
             "filament_colors": "#FFF,zzz,preto"},
        ]})
        r = cores_slicer.ler_cores_slicer(impressora="Anycubic Kobra S1 Max", bico="0.4", conf_path=conf)
        cores = [s["cor"] for s in r["slots"]]
        self.assertEqual(cores, ["#ffffff", "#000000"])

    def test_conf_ausente_nao_levanta_e_explica(self):
        r = cores_slicer.ler_cores_slicer(impressora="Anycubic Kobra S1 Max", bico="0.4",
                                          conf_path=self.tmp / "nao-existe.conf")
        self.assertFalse(r["disponivel"])
        self.assertIn("motivo", r)
        self.assertEqual(r["slots"], [])

    def test_conf_invalido_nao_levanta(self):
        p = self.tmp / "AnycubicSlicerNext.conf"
        p.write_text("{isto nao e json", encoding="utf-8")
        r = cores_slicer.ler_cores_slicer(impressora="Anycubic Kobra S1 Max", bico="0.4", conf_path=p)
        self.assertFalse(r["disponivel"])
        self.assertEqual(r["slots"], [])

    def test_sem_presets_explica_motivo(self):
        conf = _conf(self.tmp, {"app": {"x": 1}})
        r = cores_slicer.ler_cores_slicer(impressora="Anycubic Kobra S1 Max", bico="0.4", conf_path=conf)
        self.assertFalse(r["disponivel"])
        self.assertIn("presets", r["motivo"].lower())

    def test_bambu_le_presets_filament_colors_e_filaments(self):
        conf = _conf(self.tmp, {"presets": {
            "machine": "Bambu Lab A1 0.4 nozzle",
            "filament_colors": "#c83232,#2855d8",
            "filaments": ["Bambu PLA Basic @BBL A1", "Bambu PETG Basic @BBL A1"],
        }})
        r = cores_slicer.ler_cores_slicer(impressora="Bambu Lab A1", bico="0.4", marca="bambu", conf_path=conf)
        self.assertTrue(r["disponivel"], r)
        self.assertEqual(r["fonte"], "Bambu Studio")
        self.assertEqual([s["cor"] for s in r["slots"]], ["#c83232", "#2855d8"])
        self.assertEqual([s["material"] for s in r["slots"]], ["PLA", "PETG"])

    def test_orca_le_orca_presets_e_escolhe_maquina(self):
        conf = _conf(self.tmp, {"orca_presets": [
            {"machine": "Creality K2 Plus 0.4 nozzle", "filament_colors": "#000000,#FFFFFF",
             "filament": "Anycubic PLA @x"},
            {"machine": "Prusa MK4 0.4 nozzle", "filament_colors": "#26A69A",
             "filament": "Prusa PETG @x"},
        ]})
        r = cores_slicer.ler_cores_slicer(impressora="Prusa MK4", bico="0.4", marca="prusa", conf_path=conf)
        self.assertTrue(r["disponivel"], r)
        self.assertEqual(r["fonte"], "OrcaSlicer")
        self.assertEqual([s["cor"] for s in r["slots"]], ["#26a69a"])
        self.assertEqual(r["slots"][0]["material"], "PETG")
        r2 = cores_slicer.ler_cores_slicer(impressora="Creality K2 Plus", bico="0.4", marca="creality", conf_path=conf)
        self.assertEqual([s["cor"] for s in r2["slots"]], ["#000000", "#ffffff"])

    def test_backend_da_marca_mapeia_creality_prusa_elegoo_voron_para_orca(self):
        for m in ("creality", "prusa", "elegoo", "voron"):
            self.assertEqual(cores_slicer.backend_da_marca(m), "orca", m)
        self.assertEqual(cores_slicer.backend_da_marca("Bambu Lab"), "bambu")
        self.assertEqual(cores_slicer.backend_da_marca("anycubic"), "anycubic")

    def test_variavel_de_ambiente_aponta_para_o_conf(self):
        conf = _conf(self.tmp, {"anycubic_presets": [
            {"machine": "Anycubic Kobra S1 Max 0.4 nozzle", "filament_colors": "#123456"},
        ]})
        with patch.dict(os.environ, {"PREPARAR3MF_SLICER_NEXT_CONF": str(conf)}):
            r = cores_slicer.ler_cores_slicer(impressora="Anycubic Kobra S1 Max", bico="0.4")
        self.assertTrue(r["disponivel"], r)
        self.assertEqual(r["slots"][0]["cor"], "#123456")

    def test_leitura_nao_escreve_em_slots_nem_no_conf(self):
        conf = _conf(self.tmp, {"anycubic_presets": [
            {"machine": "Anycubic Kobra S1 Max 0.4 nozzle", "filament_colors": "#89A84F,#FFFFFF"},
        ]})
        antes = conf.read_bytes()
        cores_slicer.ler_cores_slicer(impressora="Anycubic Kobra S1 Max", bico="0.4", conf_path=conf)
        self.assertEqual(conf.read_bytes(), antes)
        self.assertEqual(sorted(p.name for p in self.tmp.iterdir()), ["AnycubicSlicerNext.conf"])

    def test_conf_real_do_utilizador_se_existir(self):
        cfg = Path(os.environ.get("APPDATA", "")) / "AnycubicSlicerNext" / "AnycubicSlicerNext.conf"
        if not cfg.is_file():
            self.skipTest("Slicer Next não instalado nesta máquina")
        r = cores_slicer.ler_cores_slicer(impressora="Anycubic Kobra S1 Max", bico="0.4")
        self.assertIsInstance(r, dict)
        if r.get("disponivel"):
            self.assertTrue(1 <= len(r["slots"]) <= 4)
            for s in r["slots"]:
                self.assertRegex(s["cor"], r"^#[0-9a-f]{6}$")


class RotaServidorTests(unittest.TestCase):
    def test_rota_leitura_nao_grava_slots(self):
        fuente = (RAIZ / "servidor" / "http.py").read_text(encoding="utf-8")
        self.assertIn('"/api/slots/do-slicer"', fuente)
        self.assertIn("ler_cores_do_slicer", fuente)
        self.assertIn("cores_slicer", (RAIZ / "servidor" / "servico.py").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
