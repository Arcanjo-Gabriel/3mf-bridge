"""Testes da Fase 2: Propor/Aplicar/Validar com o Slicer Next instalado."""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from ambiente import (  # noqa: E402
    confirmar, preparar_ambiente, slots_pla_anycubic, slots_pla_quatro_cores_anycubic,
    slots_vermelho_azul_anycubic,
)

preparar_ambiente("p3mf-preparar-")

from motor.erros import ErroPreparacao  # noqa: E402
from motor.preparar import _ler_config_3mf, _sha_file, aplicar, propor, validar  # noqa: E402

class Multi3MF(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="dsh3mf-f2-")
        cls.dir = Path(cls.tmp.name)
        cls.amostra = RAIZ / "amostras" / "bambu-multicor-pintado.3mf"
        cls.hash_antes = _sha_file(cls.amostra)
        cls.plano = propor(str(cls.amostra),
                           slots_vermelho_azul_anycubic(vazios_com_chaves=True), "0.4", "funcional")
        cls.plano_path = cls.dir / "plano.json"
        cls.plano_path.write_text(json.dumps(cls.plano, ensure_ascii=False), encoding="utf-8")
        cls.saida = cls.dir / "saida"
        cls.aplicacao = aplicar(str(cls.plano_path), str(cls.saida), confirmacao=confirmar(cls.plano_path))
        cls.validacao = validar(str(cls.plano_path), cls.aplicacao["arquivo_saida"], str(cls.dir / "validacao"))
        cls.cfg = _ler_config_3mf(Path(cls.aplicacao["arquivo_saida"]))

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_propor_nao_altera_original_e_associa_slots(self):
        self.assertTrue(self.plano["pode_aplicar"])
        self.assertEqual(_sha_file(self.amostra), self.hash_antes)
        m = self.plano["mapeamento_filamentos"]
        self.assertEqual([x["slot"] for x in m], [1, 2])
        self.assertEqual([x["slot_material"] for x in m], ["PLA", "PETG"])
        self.assertTrue(all(x["delta_e"] == 0 for x in m))
        self.assertFalse((self.amostra.parent / "bambu-multicor-pintado_preparado.3mf").exists())
        self.assertIn("post_process", [r["chave"] for r in self.plano["diff"]["removidas"]])
        self.assertGreater(len(self.plano["diff"]["mantidas"]), 100)
        self.assertIn("printer_settings_id", [a["chave"] for a in self.plano["diff"]["alteracoes"]])

    def test_aplicar_cria_3mf_novo_e_perfis(self):
        self.assertTrue(Path(self.aplicacao["arquivo_saida"]).is_file())
        self.assertEqual(_sha_file(self.amostra), self.hash_antes)
        for nome in ("maquina.json", "processo.json", "filamento_1.json", "filamento_2.json", "indice.json"):
            self.assertTrue((Path(self.aplicacao["perfis_dir"]) / nome).is_file(), nome)
        self.assertTrue(Path(self.aplicacao["relatorio"]).is_file())
        self.assertEqual(self.cfg["printer_settings_id"], "Anycubic Kobra S1 Max 0.4 nozzle")
        self.assertEqual(self.cfg["print_settings_id"], "0.20mm Standard @Anycubic Kobra S1 Max 0.4 nozzle")
        self.assertEqual(self.cfg["filament_settings_id"], [
            "Anycubic PLA @Anycubic Kobra S1 Max 0.4 nozzle",
            "Anycubic PETG @Anycubic Kobra S1 Max 0.4 nozzle",
        ])
        self.assertEqual(self.cfg["filament_colour"], ["#c83232", "#2855d8"])
        self.assertNotIn("post_process", self.cfg)
        self.assertIsInstance(self.cfg["different_settings_to_system"], list)
        self.assertEqual(len(self.cfg["different_settings_to_system"]), 4)

    def test_validar_hashes_pintura_e_gcode(self):
        v = self.validacao
        self.assertTrue(v["valido"], v["estrutural"]["erros"] + [v["fatiamento"].get("mensagem", "")])
        e = v["estrutural"]
        self.assertTrue(e["original_intacto"])
        self.assertEqual(e["hashes"]["geometria_antes"], e["hashes"]["geometria_depois"])
        self.assertEqual(e["hashes"]["pintura_antes"], e["hashes"]["pintura_depois"])
        self.assertTrue(e["membros_protegidos_iguais"])
        self.assertEqual(e["gcode_personalizado_total"], 3)
        self.assertEqual(e["pintura_atributos"], 68)
        self.assertEqual(e["identidade"]["printer_settings_id"], "Anycubic Kobra S1 Max 0.4 nozzle")
        self.assertTrue(v["fatiamento"]["ok"])
        p = v["fatiamento"]["plates"][0]
        self.assertEqual(p["printer"], "Anycubic Kobra S1 Max 0.4 nozzle")
        self.assertIn("Anycubic PLA", p["filament"])
        self.assertIn("Anycubic PETG", p["filament"])
        self.assertGreater(float(str(p["filament_g"]).split(",")[0]), 0)
        self.assertGreater(p["layers"], 1)

    def test_membros_protegidos_byte_a_byte(self):
        with zipfile.ZipFile(self.amostra) as a, zipfile.ZipFile(self.aplicacao["arquivo_saida"]) as b:
            for info in a.infolist():
                if info.filename != "Metadata/project_settings.config":
                    self.assertEqual(a.read(info), b.read(info.filename), info.filename)
            self.assertEqual(json.loads(b.read("Metadata/project_settings.config"))["filament_colour"], ["#c83232", "#2855d8"])


class BloqueiosEConservacao(unittest.TestCase):
    def test_sem_slots_bloqueia_aplicar(self):
        plano = propor(str(RAIZ / "amostras" / "bambu-multicor-pintado.3mf"), [], "0.4", "funcional")
        self.assertFalse(plano["pode_aplicar"])
        self.assertIn("sem-cores-nos-slots", [b["codigo"] for b in plano["bloqueios"]])
        with tempfile.TemporaryDirectory() as d:
            pp = Path(d) / "p.json"; pp.write_text(json.dumps(plano, ensure_ascii=False), encoding="utf-8")
            with self.assertRaises(ErroPreparacao) as cm:
                aplicar(str(pp), str(Path(d) / "saida"), confirmacao=confirmar(pp))
            self.assertEqual(cm.exception.codigo, "plano-bloqueado")
            self.assertFalse((Path(d) / "saida").exists())

    def test_material_incompativel_bloqueia(self):
        base = slots_vermelho_azul_anycubic(vazios_com_chaves=True)
        slots = [dict(base[0], material="PLA"), dict(base[1], material="PLA")]
        plano = propor(str(RAIZ / "amostras" / "bambu-multicor-pintado.3mf"), slots, "0.4", "funcional")
        self.assertFalse(plano["pode_aplicar"])
        self.assertIn("material-incompativel-2", [b["codigo"] for b in plano["bloqueios"]])

    def test_original_alterado_depois_do_plano_e_recusado(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            fonte = d / "original.stl"
            shutil.copy2(RAIZ / "amostras" / "cubo.stl", fonte)
            plano = propor(str(fonte), slots_pla_quatro_cores_anycubic(), "0.4", "funcional")
            self.assertTrue(plano["pode_aplicar"], plano["bloqueios"])
            pp = d / "plano.json"; pp.write_text(json.dumps(plano, ensure_ascii=False), encoding="utf-8")
            with fonte.open("ab") as f:
                f.write(b"\0")
            with self.assertRaises(ErroPreparacao) as cm:
                aplicar(str(pp), str(d / "saida"), confirmacao=confirmar(pp))
            self.assertEqual(cm.exception.codigo, "original-alterado")
            self.assertFalse((d / "saida").exists())

    def test_post_process_do_autor_e_removido_com_justificacao(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            src = RAIZ / "amostras" / "bambu-multicor-pintado.3mf"
            bad = d / "com-script.3mf"
            with zipfile.ZipFile(src) as zi, zipfile.ZipFile(bad, "w", zipfile.ZIP_DEFLATED) as zo:
                for info in zi.infolist():
                    data = zi.read(info)
                    if info.filename == "Metadata/project_settings.config":
                        c = json.loads(data.decode("utf-8-sig")); c["post_process"] = ["calc.exe"]
                        data = json.dumps(c).encode("utf-8")
                    zo.writestr(info, data)
            plano = propor(str(bad), slots_vermelho_azul_anycubic(vazios_com_chaves=True), "0.4", "funcional")
            self.assertTrue(plano["pode_aplicar"])
            self.assertNotIn("post_process", plano["_interno"]["config_final"])
            rem = [r for r in plano["diff"]["removidas"] if r["chave"] == "post_process"]
            self.assertEqual(len(rem), 1)
            self.assertIn("segurança", rem[0]["motivo"])

    def test_definicao_de_processo_do_autor_nao_e_transposta_entre_familias(self):
        """Lote 2: Bambu -> Anycubic não transpõe processo do autor, mas preserva o resto."""
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            src = RAIZ / "amostras" / "bambu-multicor-pintado.3mf"
            custom = d / "com-parede-7.3mf"
            with zipfile.ZipFile(src) as zi, zipfile.ZipFile(custom, "w", zipfile.ZIP_DEFLATED) as zo:
                for info in zi.infolist():
                    data = zi.read(info)
                    if info.filename == "Metadata/project_settings.config":
                        c = json.loads(data.decode("utf-8-sig")); c["wall_loops"] = "7"
                        data = json.dumps(c).encode("utf-8")
                    zo.writestr(info, data)
            plano = propor(str(custom), slots_vermelho_azul_anycubic(vazios_com_chaves=True), "0.4", "funcional")
            self.assertTrue(plano["pode_aplicar"], plano["bloqueios"])
            cfg = plano["_interno"]["config_final"]
            # A parede 7 do autor (Bambu) não é transposta; fica o valor oficial.
            self.assertEqual(cfg["wall_loops"], "2")
            self.assertNotIn("wall_loops", plano["diff"]["mantidas"])
            self.assertNotIn("wall_loops", cfg["different_settings_to_system"][0])
            codigos = {a.get("codigo") for a in plano.get("avisos", [])}
            self.assertIn("autor-processo-nao-transposto", codigos)
            aviso = next(a for a in plano["avisos"] if a.get("codigo") == "autor-processo-nao-transposto")
            self.assertTrue(aviso.get("explicacao", {}).get("porque"))
            self.assertEqual(cfg["print_settings_id"], "0.20mm Standard @Anycubic Kobra S1 Max 0.4 nozzle")
            # Geometria, pintura e G-code personalizado continuam preservados.
            self.assertTrue(plano["resultado_previsto"]["pintura_preservada"])
            self.assertTrue(plano["resultado_previsto"]["gcode_personalizado_preservado"])
            self.assertTrue(plano["resultado_previsto"]["modificadores_preservados"])
            self.assertEqual(plano["analise"]["pintura"]["atributos"], 68)
            self.assertEqual(plano["analise"]["gcode_personalizado"]["total"], 3)

    def test_definicao_de_processo_da_mesma_familia_e_mantida_e_marcada(self):
        """Lote 2: Anycubic -> Anycubic continua a transpor processo compatível."""
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            src = RAIZ / "amostras" / "so-malha.3mf"
            custom = d / "anycubic-parede-7.3mf"
            with zipfile.ZipFile(src) as zi, zipfile.ZipFile(custom, "w", zipfile.ZIP_DEFLATED) as zo:
                for info in zi.infolist():
                    zo.writestr(info, zi.read(info))
                cfg = {
                    "app_full_name": "AnycubicSlicerNext", "app_version": "2.0.0.7",
                    "printer_settings_id": "Anycubic Kobra S1 Max 0.4 nozzle",
                    "printer_model": "Anycubic Kobra S1 Max",
                    "print_settings_id": "0.20mm Standard @Anycubic Kobra S1 Max 0.4 nozzle",
                    "filament_colour": ["#000000"], "filament_type": ["PLA"],
                    "filament_settings_id": ["Anycubic PLA @Anycubic Kobra S1 Max 0.4 nozzle"],
                    "wall_loops": "7",
                }
                zo.writestr("Metadata/project_settings.config", json.dumps(cfg))
            plano = propor(str(custom), slots_pla_anycubic(), "0.4", "funcional")
            self.assertTrue(plano["pode_aplicar"], plano["bloqueios"])
            cfg = plano["_interno"]["config_final"]
            self.assertEqual(cfg["wall_loops"], "7")
            self.assertIn("wall_loops", plano["diff"]["mantidas"])
            self.assertIn("wall_loops", cfg["different_settings_to_system"][0])
            codigos = {a.get("codigo") for a in plano.get("avisos", [])}
            self.assertNotIn("autor-processo-nao-transposto", codigos)


class STLEndToEnd(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="dsh3mf-stl-")
        cls.dir = Path(cls.tmp.name)
        cls.amostra = RAIZ / "amostras" / "cubo.stl"
        cls.hash_antes = _sha_file(cls.amostra)
        cls.plano = propor(str(cls.amostra), slots_pla_quatro_cores_anycubic(), "0.4", "funcional")
        cls.plano_path = cls.dir / "plano.json"
        cls.plano_path.write_text(json.dumps(cls.plano, ensure_ascii=False), encoding="utf-8")
        cls.aplicacao = aplicar(str(cls.plano_path), str(cls.dir / "saida"), confirmacao=confirmar(cls.plano_path))
        cls.validacao = validar(str(cls.plano_path), cls.aplicacao["arquivo_saida"], str(cls.dir / "validacao"))
        cls.cfg = _ler_config_3mf(Path(cls.aplicacao["arquivo_saida"]))

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_plano_afina_o_que_e_estimativa_e_mantem_o_resto(self):
        self.assertTrue(self.plano["pode_aplicar"])
        o = self.plano["_interno"]["overrides"]
        self.assertEqual(o["textured_plate_temp"], 65)
        self.assertEqual(o["textured_plate_temp_initial_layer"], 65)
        self.assertEqual(o["filament_max_volumetric_speed"], 12)
        self.assertEqual(o["wall_loops"], 4)
        self.assertEqual(o["sparse_infill_density"], "25%")
        self.assertEqual(o["brim_width"], 8)
        self.assertEqual(o["nozzle_temperature_initial_layer"], 230)
        alteradas = {a["chave"]: a for a in self.plano["diff"]["alteracoes"]}
        self.assertIn("textured_plate_temp", alteradas)
        self.assertEqual(alteradas["textured_plate_temp"]["de"], 60)
        self.assertEqual(alteradas["textured_plate_temp"]["para"], 65)
        self.assertTrue(any("estimativa" in (a.get("motivo") or "").lower() or "estimativa" in (a.get("origem") or "") for a in alteradas.values()))

    def test_stl_gera_projeto_oficial_com_perfis_e_fatia(self):
        self.assertTrue(Path(self.aplicacao["arquivo_saida"]).is_file())
        self.assertEqual(_sha_file(self.amostra), self.hash_antes)
        for nome in ("maquina.json", "processo.json", "filamento_1.json", "indice.json"):
            self.assertTrue((Path(self.aplicacao["perfis_dir"]) / nome).is_file())
        self.assertEqual(self.cfg["printer_settings_id"], "Anycubic Kobra S1 Max 0.4 nozzle")
        self.assertEqual(self.cfg["filament_colour"], ["#000000"])
        self.assertEqual(self.cfg["textured_plate_temp"], ["65"])
        self.assertEqual(self.cfg["textured_plate_temp_initial_layer"], ["65"])
        self.assertEqual(self.cfg["filament_max_volumetric_speed"], ["12"])
        self.assertEqual(self.cfg["wall_loops"], "4")
        self.assertEqual(self.cfg["sparse_infill_density"], "25%")
        self.assertEqual(self.cfg["nozzle_temperature_initial_layer"], ["230"])
        v = self.validacao
        self.assertTrue(v["valido"], v["estrutural"]["erros"] + [v["fatiamento"].get("mensagem", "")])
        self.assertTrue(v["estrutural"]["ok"])
        self.assertTrue(v["fatiamento"]["ok"])
        p = v["fatiamento"]["plates"][0]
        self.assertEqual(p["printer"], "Anycubic Kobra S1 Max 0.4 nozzle")
        self.assertEqual(p["bed_temperature"], 65)
        self.assertEqual(p["wall_loops"], 4)
        self.assertEqual(p["sparse_infill_density"], "25%")
        self.assertIn("PLA", p["filament"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
