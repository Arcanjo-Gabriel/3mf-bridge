"""Testes multi-marca: registo, catálogo dinâmico, migração e Bambu Studio real."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from ambiente import confirmar, preparar_ambiente  # noqa: E402

preparar_ambiente("p3mf-marcas-")

from motor import impressoras  # noqa: E402
from motor.calibracoes import estado_calibracao_slot, guardar_calibracao, listar_calibracoes  # noqa: E402
from motor.erros import ErroPreparacao  # noqa: E402
from motor.preparar import _ler_config_3mf, _sha_file, aplicar, propor, validar  # noqa: E402
from ponte_slicer import adaptadores, cli  # noqa: E402
from ponte_slicer.catalogo import PresetStore  # noqa: E402
from ponte_slicer.marcas import localizar_dados, localizar_exe, obter_marca  # noqa: E402

SLOTS_2 = [
    {"nome": "vermelho", "marca": "Bambu Lab", "cor": "#c83232", "material": "PLA"},
    {"nome": "azul", "marca": "Bambu Lab", "cor": "#2855d8", "material": "PETG"},
    {"nome": "", "cor": "", "material": ""},
    {"nome": "", "cor": "", "material": ""},
]
SLOT_PLA = [{"nome": "preto", "marca": "Bambu Lab", "cor": "#000000", "material": "PLA"}, {}, {}, {}]


def _bambu_real() -> bool:
    if os.environ.get("PREPARAR3MF_IGNORAR_SLICER") == "1":
        return False
    try:
        return localizar_exe("bambu") is not None and localizar_dados("bambu") is not None
    except Exception:
        return False


BAMBU_REAL = _bambu_real()


def _perfis_bambu_sinteticos(raiz: Path) -> None:
    """Cria uma mini instalação Bambu (não são perfis oficiais reais)."""
    base = raiz / "system" / "BBL"
    for kind in ("machine", "process", "filament"):
        (base / kind).mkdir(parents=True, exist_ok=True)
    machine = "Bambu Lab Test 0.4 nozzle"
    (base / "machine" / "base_machine.json").write_text(json.dumps({
        "type": "machine", "name": "base_machine", "instantiation": "false",
        "nozzle_diameter": ["0.4"], "printable_height": "100", "max_layer_height": ["0.4"],
        "min_layer_height": ["0.04"], "machine_start_gcode": "",
    }), encoding="utf-8")
    (base / "machine" / "template.json").write_text(json.dumps({
        "name": "Bambu Lab Test 0.4 nozzle template machine_start_gcode",
        "instantiation": "false", "machine_start_gcode": ";TEST_START_GCODE",
    }), encoding="utf-8")
    (base / "machine" / f"{machine}.json").write_text(json.dumps({
        "type": "machine", "name": machine, "inherits": "base_machine", "instantiation": "true",
        "include": ["Bambu Lab Test 0.4 nozzle template machine_start_gcode"],
        "printer_model": "Bambu Lab Test", "printer_variant": "0.4",
        "default_filament_profile": ["Bambu PLA Basic @BBL Test"],
        "default_print_profile": "0.20mm Standard @BBL Test 0.4 nozzle",
    }), encoding="utf-8")
    (base / "process" / "base_process.json").write_text(json.dumps({
        "type": "process", "name": "base_process", "instantiation": "false",
        "layer_height": "0.2", "wall_loops": "2", "compatible_printers": [machine],
    }), encoding="utf-8")
    for camada, tipo in (("0.20", "Standard"), ("0.12", "Fine"), ("0.28", "Extra Draft")):
        nome = f"{camada}mm {tipo} @BBL Test 0.4 nozzle"
        (base / "process" / f"{nome}.json").write_text(json.dumps({
            "type": "process", "name": nome, "inherits": "base_process", "instantiation": "true",
            "layer_height": camada.lstrip("0") if camada.startswith("0.") else camada,
            "compatible_printers": [machine],
        }), encoding="utf-8")
    (base / "filament" / "base_filament.json").write_text(json.dumps({
        "type": "filament", "name": "base_filament", "instantiation": "false",
        "nozzle_temperature": ["220"], "textured_plate_temp": ["65"],
    }), encoding="utf-8")
    for material, sufixo in (("PLA Basic", "PLA"), ("PLA Tough+", "PLA+"), ("PETG Basic", "PETG")):
        nome = f"Bambu {material} @BBL Test"
        (base / "filament" / f"{nome}.json").write_text(json.dumps({
            "type": "filament", "name": nome, "inherits": "base_filament", "instantiation": "true",
            "filament_type": [sufixo], "compatible_printers": [machine],
        }), encoding="utf-8")


class CatalogoBambuComFixtures(unittest.TestCase):
    def test_registo_marcas_e_omissao_anycubic(self):
        self.assertEqual(impressoras.base_slicer(impressoras.IMPRESSORA_PADRAO_ROTULO), "Anycubic Kobra S1 Max")
        self.assertEqual(impressoras.marca_id(None), "anycubic")
        self.assertEqual(impressoras.marca_id("Anycubic Kobra S1 Max"), "anycubic")
        self.assertEqual(impressoras.marca_id("Bambu Lab A1"), "bambu")
        self.assertEqual(impressoras.base_slicer("Bambu Lab A1 0.4 nozzle"), "Bambu Lab A1")
        self.assertEqual(obter_marca("bambu-studio").slicer_nome, "Bambu Studio")
        self.assertEqual(impressoras.tem_ace_2_pro("Bambu Lab A1"), False)
        self.assertTrue(impressoras.tem_ace_2_pro("Anycubic Kobra S1 Max"))

    def test_catalogo_dinamico_bambu_e_nomes_por_marca_com_perfis_sinteticos(self):
        with tempfile.TemporaryDirectory(prefix="p3mf-bambu-fix-") as d:
            d = Path(d)
            _perfis_bambu_sinteticos(d)
            exe = d / "bambu-studio.exe"
            exe.write_bytes(b"fake")
            env = {"PREPARAR3MF_BAMBU_DATA": str(d), "PREPARAR3MF_BAMBU_EXE": str(exe)}
            with patch.dict(os.environ, env, clear=False):
                os.environ.pop("PREPARAR3MF_IGNORAR_SLICER", None)
                store = PresetStore("bambu")
                self.assertEqual(store.marca, "bambu")
                resolvido = store.resolve("machine", "Bambu Lab Test 0.4 nozzle")
                self.assertIn(";TEST_START_GCODE", resolvido.get("machine_start_gcode", ""))
                self.assertNotIn("include", resolvido)
                nomes = adaptadores.nomes_perfis("bambu", "Bambu Lab Test", "0.4", "PLA+", "0.20")
                self.assertEqual(nomes["processo"], "0.20mm Standard @BBL Test 0.4 nozzle")
                self.assertEqual(nomes["filamento"], "Bambu PLA Tough+ @BBL Test")
                nomes_dec = adaptadores.nomes_perfis("bambu", "Bambu Lab Test", "0.4", "PLA", "0.12")
                self.assertEqual(nomes_dec["processo"], "0.12mm Fine @BBL Test 0.4 nozzle")
                nomes_rap = adaptadores.nomes_perfis("bambu", "Bambu Lab Test", "0.4", "PETG", "0.28")
                self.assertEqual(nomes_rap["processo"], "0.28mm Extra Draft @BBL Test 0.4 nozzle")
                lista = adaptadores.listar_impressoras("bambu", store)
                self.assertEqual([x["id"] for x in lista], ["Bambu Lab Test"])
                self.assertEqual(lista[0]["bicos"], ["0.4"])
                self.assertEqual(lista[0]["marca_id"], "bambu")
                # Anycubic não é contaminada pela marca Bambu.
                self.assertEqual(adaptadores.listar_impressoras("bambu", store)[0]["backend"], "bambu-studio")

    def test_gcode_stats_le_cabecalho_bambu(self):
        with tempfile.TemporaryDirectory(prefix="p3mf-gcode-bambu-") as d:
            p = Path(d) / "plate_1.gcode"
            p.write_text(
                "; model printing time: 14m 28s; total estimated time: 20m 44s\n"
                "; total layer number: 100\n"
                "; total filament length [mm] : 1337.83\n"
                "; total filament weight [g] : 4.05\n"
                "; CONFIG_BLOCK_START\n"
                "; printer_settings_id = Bambu Lab A1 0.4 nozzle\n"
                "; print_settings_id = 0.20mm Standard @BBL A1\n"
                "; filament_settings_id = Bambu PLA Basic @BBL A1\n"
                "; filament_type = PLA\n"
                "; curr_bed_type = Textured PEI Plate\n"
                "; textured_plate_temp = 65\n"
                "; wall_loops = 4\n"
                "; sparse_infill_density = 25%\n"
                "; CONFIG_BLOCK_END\n",
                encoding="utf-8",
            )
            st = cli.gcode_stats(p)
            self.assertEqual(st["filament_g"], "4.05")
            self.assertEqual(st["filament_mm"], "1337.83")
            self.assertEqual(st["layers"], 100)
            self.assertEqual(st["time_normal"], "20m 44s")
            self.assertEqual(st["printer"], "Bambu Lab A1 0.4 nozzle")
            self.assertEqual(st["bed_temperature"], 65)


class MigracaoMultiMarca(unittest.TestCase):
    def test_dados_antigos_sem_marca_continuam_anycubic_s1_max(self):
        with tempfile.TemporaryDirectory(prefix="p3mf-migra-marca-") as d:
            d = Path(d)
            (d / "regras.yaml").write_bytes((RAIZ / "dados-base" / "regras.yaml").read_bytes())
            (d / "slots.json").write_text(json.dumps([
                {"nome": "preto", "marca": "Anycubic", "cor": "#000000", "material": "PLA"}, {}, {}, {},
            ]), encoding="utf-8")
            (d / "assistente.json").write_text(json.dumps({
                "schema": 1, "concluido": True,
                "impressora": impressoras.IMPRESSORA_PADRAO_ROTULO,
                "impressora_id": "Anycubic Kobra S1 Max", "bico_mm": "0.4",
                "slicer_exe": "", "criado_em": "2026-12-26T00:00:00+00:00",
            }), encoding="utf-8")
            (d / "calibracoes.json").write_text(json.dumps({"schema": 1, "calibracoes": [{
                "id": "antiga-1", "slot": 1, "nome": "PLA antigo", "material": "PLA", "bico_mm": "0.4",
                "temperatura_c": 215, "temperatura_primeira_camada_c": 220, "flow_ratio": 0.96,
                "fluxo_maximo_mm3_s": 10, "pressure_advance": 0.04, "fonte": "teste",
                "data": "2026-12-20", "aceite": True, "bobina_marca": "Anycubic", "bobina_cor": "#000000",
            }]}), encoding="utf-8")
            with patch.dict(os.environ, {"PREPARAR3MF_DADOS": str(d), "PREPARAR3MF_HOME": str(d / "home")}):
                from servidor.migracao import migrar_dados

                rel = migrar_dados()
                self.assertEqual(rel["modo"], "dados-existentes")
                self.assertEqual(rel["atualizacao_assistente"]["marca_id"], "anycubic")
                assist = json.loads((d / "assistente.json").read_text(encoding="utf-8"))
                self.assertEqual(assist["marca_id"], "anycubic")
                self.assertEqual(assist["marca"], "Anycubic")
                self.assertEqual(assist["backend"], "anycubic-slicer-next")
                self.assertEqual(assist["slicer"], "Anycubic Slicer Next")
                self.assertEqual(assist["impressora_id"], "Anycubic Kobra S1 Max")
                self.assertTrue(assist["concluido"])
                cals = json.loads((d / "calibracoes.json").read_text(encoding="utf-8"))
                self.assertEqual(cals["schema"], 3)
                c = cals["calibracoes"][0]
                self.assertEqual(c["origem"], "medicao")
                self.assertEqual(c["marca"], "anycubic")
                self.assertEqual(c["impressora"], "Anycubic Kobra S1 Max")
                self.assertTrue(c["aceite"])
                self.assertEqual(len(listar_calibracoes(d / "calibracoes.json")), 1)


@unittest.skipUnless(BAMBU_REAL, "Bambu Studio e perfis oficiais BBL não estão instalados")
class BambuStudioReal(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="p3mf-bambu-real-")
        cls.dir = Path(cls.tmp.name)
        cls.dados = cls.dir / "dados"
        cls.dados.mkdir()
        for n in ("slots.json", "regras.yaml", "calibracoes.json"):
            shutil.copy2(RAIZ / "dados-base" / n, cls.dados / n)
        cls.env = patch.dict(os.environ, {"PREPARAR3MF_DADOS": str(cls.dados)})
        cls.env.start()
        cls.amostra3mf = RAIZ / "amostras" / "bambu-multicor-pintado.3mf"
        cls.amostra_stl = RAIZ / "amostras" / "cubo.stl"
        cls.sha3mf = _sha_file(cls.amostra3mf)
        cls.shastl = _sha_file(cls.amostra_stl)

        # STL com PLA, sem calibração.
        cls.plano_stl = propor(str(cls.amostra_stl), SLOT_PLA, "0.4", "funcional", impressora="Bambu Lab A1")
        cls.pp_stl = cls.dir / "plano-stl.json"
        cls.pp_stl.write_text(json.dumps(cls.plano_stl, ensure_ascii=False), encoding="utf-8")
        cls.app_stl = aplicar(str(cls.pp_stl), str(cls.dir / "saida-stl"), confirmacao=confirmar(cls.pp_stl))
        cls.val_stl = validar(str(cls.pp_stl), cls.app_stl["arquivo_saida"], str(cls.dir / "valid-stl"))
        cls.cfg_stl = _ler_config_3mf(Path(cls.app_stl["arquivo_saida"]))

        # 3MF multicor pintado da amostra Bambu.
        cls.plano_3mf = propor(str(cls.amostra3mf), SLOTS_2, "0.4", "funcional", impressora="Bambu Lab A1")
        cls.pp_3mf = cls.dir / "plano-3mf.json"
        cls.pp_3mf.write_text(json.dumps(cls.plano_3mf, ensure_ascii=False), encoding="utf-8")
        cls.app_3mf = aplicar(str(cls.pp_3mf), str(cls.dir / "saida-3mf"), confirmacao=confirmar(cls.pp_3mf))
        cls.val_3mf = validar(str(cls.pp_3mf), cls.app_3mf["arquivo_saida"], str(cls.dir / "valid-3mf"))
        cls.cfg_3mf = _ler_config_3mf(Path(cls.app_3mf["arquivo_saida"]))

    @classmethod
    def tearDownClass(cls):
        cls.env.stop()
        cls.tmp.cleanup()

    def test_catalogo_bambu_real_e_anycubic_omissao(self):
        lista = impressoras.listar_disponiveis()
        self.assertTrue(lista)
        self.assertEqual(lista[0]["id"], "Anycubic Kobra S1 Max")
        self.assertEqual(lista[0]["marca_id"], "anycubic")
        bambu = [x for x in lista if x["marca_id"] == "bambu"]
        self.assertTrue(bambu)
        a1 = next((x for x in bambu if x["id"] == "Bambu Lab A1"), None)
        self.assertIsNotNone(a1)
        self.assertEqual(a1["bicos"], ["0.4", "0.6"])
        self.assertEqual(a1["backend"], "bambu-studio")
        self.assertEqual(a1["slicer"], "Bambu Studio")
        st = cli.slicker_status(marca="bambu")
        self.assertTrue(st["slicer_instalado"])
        self.assertTrue(st["versao"])
        self.assertGreater(st["perfis"]["machine"], 0)
        self.assertGreaterEqual(st["perfis"]["filament"], 100)

    def test_assistente_guarda_marca_bambu(self):
        with tempfile.TemporaryDirectory(prefix="p3mf-bambu-assist-") as d:
            d = Path(d)
            for n in ("slots.json", "regras.yaml", "calibracoes.json"):
                shutil.copy2(RAIZ / "dados-base" / n, d / n)
            with patch.dict(os.environ, {"PREPARAR3MF_DADOS": str(d)}):
                from servidor import assistente

                out = assistente.guardar({"impressora": "Bambu Lab A1", "bico_mm": "0.4", "marca": "bambu"})
                self.assertEqual(out["assistente"]["marca_id"], "bambu")
                self.assertEqual(out["assistente"]["backend"], "bambu-studio")
                self.assertEqual(out["assistente"]["slicer"], "Bambu Studio")
                self.assertEqual(out["assistente"]["perfil_id"], "Bambu Lab A1")
                self.assertEqual(out["deteccao"]["impressora_id"], "Bambu Lab A1")
                self.assertEqual(out["deteccao"]["marca_id"], "bambu")
                # O catálogo continua a incluir a Anycubic e a omissão não foi alterada.
                ids = {x["id"] for x in out["deteccao"]["impressoras"]}
                self.assertIn("Anycubic Kobra S1 Max", ids)
                with self.assertRaises(ErroPreparacao):
                    assistente.guardar({"impressora": "Bambu Lab Nao Existe"})

    def test_stl_bambu_gera_aplica_valida_e_fatia(self):
        p = self.plano_stl
        self.assertTrue(p["pode_aplicar"], p.get("bloqueios"))
        self.assertEqual(p["opcoes"]["marca_id"], "bambu")
        self.assertEqual(p["opcoes"]["backend"], "bambu-studio")
        self.assertEqual(p["fonte"]["slicer_nome"], "Bambu Studio")
        self.assertIn("impressora-nao-padrao", {a.get("codigo") for a in p.get("avisos", [])})
        o = p["_interno"]["overrides"]
        self.assertEqual(o.get("wall_loops"), 4)
        self.assertEqual(o.get("sparse_infill_density"), "25%")
        # Ajustes conservadores da Anycubic S1 Max não são aplicados à Bambu.
        self.assertNotIn("textured_plate_temp", o)
        self.assertNotIn("filament_max_volumetric_speed", o)
        self.assertNotIn("brim_width", o)
        self.assertEqual(self.cfg_stl["printer_settings_id"], "Bambu Lab A1 0.4 nozzle")
        self.assertEqual(self.cfg_stl["print_settings_id"], "0.20mm Standard @BBL A1")
        self.assertEqual(self.cfg_stl["filament_settings_id"], ["Bambu PLA Basic @BBL A1"])
        self.assertEqual(self.cfg_stl["textured_plate_temp"], ["65"])
        self.assertEqual(self.cfg_stl["wall_loops"], "4")
        self.assertEqual(self.cfg_stl["sparse_infill_density"], "25%")
        v = self.val_stl
        self.assertTrue(v["valido"], v["estrutural"].get("erros", []) + [v["fatiamento"].get("mensagem", "")])
        plate = v["fatiamento"]["plates"][0]
        self.assertEqual(plate["printer"], "Bambu Lab A1 0.4 nozzle")
        self.assertEqual(plate["bed_temperature"], 65)
        self.assertEqual(plate["wall_loops"], 4)
        self.assertEqual(plate["sparse_infill_density"], "25%")
        self.assertIn("Bambu PLA Basic", plate["filament"])
        self.assertGreater(plate["layers"], 1)
        self.assertGreater(float(str(plate["filament_g"]).split(",")[0]), 0)
        self.assertEqual(_sha_file(self.amostra_stl), self.shastl)

    def test_3mf_bambu_pintado_gera_aplica_valida_e_fatia(self):
        p = self.plano_3mf
        self.assertTrue(p["pode_aplicar"], p.get("bloqueios"))
        codigos = {a.get("codigo") for a in p.get("avisos", [])}
        self.assertIn("multicolor-ams-por-confirmar", codigos)
        self.assertIn("autor-processo-nao-transposto", codigos)
        self.assertEqual(p["opcoes"]["marca_id"], "bambu")
        self.assertEqual(p["resultado_previsto"]["printer_settings_id"], "Bambu Lab A1 0.4 nozzle")
        self.assertEqual(p["resultado_previsto"]["print_settings_id"], "0.20mm Standard @BBL A1")
        self.assertEqual(p["resultado_previsto"]["filament_settings_id"], [
            "Bambu PLA Basic @BBL A1", "Bambu PETG Basic @BBL A1",
        ])
        cfg = self.cfg_3mf
        self.assertEqual(cfg["printer_settings_id"], "Bambu Lab A1 0.4 nozzle")
        self.assertEqual(cfg["filament_type"], ["PLA", "PETG"])
        self.assertEqual(cfg["filament_colour"], ["#c83232", "#2855d8"])
        self.assertEqual(cfg["print_compatible_printers"], ["Bambu Lab A1 0.4 nozzle"])
        self.assertNotIn("post_process", cfg)
        self.assertIsInstance(cfg["different_settings_to_system"], list)
        self.assertEqual(len(cfg["different_settings_to_system"]), 4)
        v = self.val_3mf
        self.assertTrue(v["valido"], v["estrutural"].get("erros", []) + [v["fatiamento"].get("mensagem", "")])
        e = v["estrutural"]
        self.assertEqual(e["hashes"]["geometria_antes"], e["hashes"]["geometria_depois"])
        self.assertEqual(e["hashes"]["pintura_antes"], e["hashes"]["pintura_depois"])
        self.assertTrue(e["membros_protegidos_iguais"])
        self.assertEqual(e["gcode_personalizado_total"], 3)
        self.assertEqual(e["pintura_atributos"], 68)
        plate = v["fatiamento"]["plates"][0]
        self.assertEqual(plate["printer"], "Bambu Lab A1 0.4 nozzle")
        self.assertIn("Bambu PLA Basic", plate["filament"])
        self.assertIn("Bambu PETG Basic", plate["filament"])
        self.assertGreater(plate["layers"], 1)
        self.assertGreater(float(str(plate["filament_g"]).split(",")[0]), 0)
        self.assertTrue(plate.get("time_normal"))
        self.assertEqual(_sha_file(self.amostra3mf), self.sha3mf)
        # Original nunca é alterado: geometria/pintura/metadados ficam iguais.
        self.assertEqual(self.sha3mf, _sha_file(self.amostra3mf))

    def test_calibracao_bambu_fica_ligada_a_impressora_e_brand(self):
        cal = {
            "slot": 1, "nome": "PLA preto Bambu 0.4 medido", "material": "PLA", "bico_mm": "0.4",
            "impressora": "Bambu Lab A1", "temperatura_c": 215, "temperatura_primeira_camada_c": 220,
            "flow_ratio": 0.96, "fluxo_maximo_mm3_s": 11, "pressure_advance": 0.03,
            "fonte": "Teste automatizado Bambu", "data": "2026-12-27", "aceite": True,
            "bobina_marca": "Bambu Lab", "bobina_cor": "#000000",
        }
        guardada = guardar_calibracao(cal)
        self.assertEqual(guardada["impressora"], "Bambu Lab A1")
        self.assertEqual(guardada["marca"], "bambu")
        self.assertEqual(guardada["backend"], "bambu-studio")
        self.assertEqual(guardada["slicer"], "Bambu Studio")
        self.assertEqual(guardada["perfil_base"], "Bambu PLA Basic @BBL A1")
        slot = {"indice": 1, "marca": "Bambu Lab", "cor": "#000000", "nome": "preto"}
        self.assertEqual(estado_calibracao_slot(slot, "PLA", "0.4", impressora="Bambu Lab A1")["estado"], "ativa")
        self.assertEqual(estado_calibracao_slot(slot, "PLA", "0.4", impressora="Anycubic Kobra S1 Max")["estado"], "nenhuma")
        self.assertIsNone(adaptadores.perfil_base_calibracao("PLA", "0.4", "Anycubic Kobra S1 Max"))
        self.assertEqual(len([c for c in listar_calibracoes() if c["marca"] == "bambu"]), 1)

        plano = propor(str(self.amostra_stl), [{**slot, "material": "PLA"}, {}, {}, {}], "0.4", "funcional",
                       impressora="Bambu Lab A1")
        self.assertTrue(plano["pode_aplicar"], plano.get("bloqueios"))
        o = plano["_interno"]["overrides"]
        self.assertEqual(o["nozzle_temperature"], 215)
        self.assertEqual(o["nozzle_temperature_initial_layer"], 220)
        self.assertEqual(o["filament_flow_ratio"], 0.96)
        self.assertEqual(o["filament_max_volumetric_speed"], 11)
        self.assertEqual(o["pressure_advance"], 0.03)
        self.assertEqual(o["enable_pressure_advance"], 1)
        pp = self.dir / "plano-cal.json"
        pp.write_text(json.dumps(plano, ensure_ascii=False), encoding="utf-8")
        app = aplicar(str(pp), str(self.dir / "saida-cal"), confirmacao=confirmar(pp))
        cfg = _ler_config_3mf(Path(app["arquivo_saida"]))
        self.assertEqual(cfg["filament_type"], ["PLA"])
        self.assertIn("calibração do utilizador", cfg["filament_settings_id"][0])
        self.assertEqual(cfg["nozzle_temperature"], ["215"])
        self.assertEqual(cfg["filament_flow_ratio"], ["0.96"])
        self.assertEqual(cfg["filament_max_volumetric_speed"], ["11"])
        self.assertEqual(cfg["pressure_advance"], ["0.03"])
        self.assertEqual(cfg["enable_pressure_advance"], ["1"])
        val = validar(str(pp), app["arquivo_saida"], str(self.dir / "valid-cal"))
        self.assertTrue(val["valido"], val["estrutural"].get("erros", []) + [val["fatiamento"].get("mensagem", "")])
        plate = val["fatiamento"]["plates"][0]
        self.assertEqual(plate["printer"], "Bambu Lab A1 0.4 nozzle")
        self.assertEqual(plate["nozzle_temperature"], 215)
        self.assertEqual(plate["filament_flow_ratio"], 0.96)
        self.assertEqual(plate["filament_max_volumetric_speed"], 11)
        self.assertEqual(plate["pressure_advance"], 0.03)
        self.assertEqual(plate["layers"], 100)


if __name__ == "__main__":
    unittest.main(verbosity=2)
