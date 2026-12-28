"""Testes das regras YAML e das calibrações por bobina (P2)."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

RAIZ = Path(__file__).resolve().parent.parent
DADOS = RAIZ / "dados-base"
sys.path.insert(0, str(RAIZ))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from ambiente import confirmar, preparar_ambiente  # noqa: E402

preparar_ambiente("p3mf-regras-")

from motor.analisar import analisar  # noqa: E402
from motor.calibracoes import (  # noqa: E402
    aplicar_em_linhas, guardar_calibracao, listar_calibracoes, remover_calibracao,
    valores_perfil_oficial,
)
from motor.erros import ErroPreparacao  # noqa: E402
from motor.preparar import _compat_material, _ler_config_3mf, _sha_file, aplicar, propor, validar  # noqa: E402
from motor.regras import carregar_regras, ler_yaml  # noqa: E402

SLOTS_CERTOS = [
    {"nome": "vermelho", "marca": "Anycubic", "cor": "#c83232", "material": "PLA"},
    {"nome": "azul", "marca": "Anycubic", "cor": "#2855d8", "material": "PETG"},
    {"nome": "", "cor": "", "material": ""}, {"nome": "", "cor": "", "material": ""},
]
SLOTS_PLA_PLUS_025 = [
    {"nome": "PLA+ calibrado", "marca": "Anycubic", "cor": "#000000", "material": "PLA+"},
    {"nome": "", "cor": "", "material": ""}, {"nome": "", "cor": "", "material": ""}, {"nome": "", "cor": "", "material": ""},
]
CALIBRACAO = {
    "slot": 1, "nome": "PLA+ preto 0.25 medido", "material": "PLA+", "bico_mm": "0.25",
    "temperatura_c": 225, "temperatura_primeira_camada_c": 230, "flow_ratio": 0.95,
    "fluxo_maximo_mm3_s": 9.5, "pressure_advance": 0.052,
    "fonte": "Teste automatizado: torre de temperatura e fluxo", "data": "2026-12-26", "aceite": True,
    "bobina_marca": "Anycubic", "bobina_cor": "#000000",
}


class RegrasYAML(unittest.TestCase):
    def test_yaml_padrao_e_valores_do_motor(self):
        r = carregar_regras()
        self.assertEqual(r["schema"], 1)
        self.assertEqual(r["cor"]["delta_e_maximo"], 10)
        self.assertEqual(r["materiais"]["compatibilidade"]["PLA"], ["PLA", "PLA+"])
        self.assertEqual(r["stl"]["objetivos"]["funcional"]["paredes_min"], 4)
        self.assertEqual(r["prioridades"][0], "calibracao_usuario")

    def test_listas_e_mapas_inline_e_comentarios(self):
        r = ler_yaml("a: [1, 2.5, 'três'] # comentário\nb:\n  - x\n  - 'y z'\nc: {d: true, e: null}\n")
        self.assertEqual(r, {"a": [1, 2.5, "três"], "b": ["x", "y z"], "c": {"d": True, "e": None}})

    def test_delta_e_editavel_muda_a_classificacao(self):
        with tempfile.TemporaryDirectory(prefix="dsh3mf-regras-") as d:
            f = Path(d) / "regras.yaml"
            texto = (DADOS / "regras.yaml").read_text(encoding="utf-8")
            f.write_text(texto.replace("delta_e_maximo: 10", "delta_e_maximo: 3"), encoding="utf-8")
            slots = [dict(SLOTS_CERTOS[0], cor="#d84040"), SLOTS_CERTOS[1], SLOTS_CERTOS[2], SLOTS_CERTOS[3]]
            with patch.dict(os.environ, {"DSH_3MF_REGRAS": str(f)}):
                r = analisar(str(RAIZ / "amostras" / "bambu-multicor-pintado.3mf"), slots, "0.4", "funcional")
            self.assertFalse(r["cores"]["correspondencias"][0]["correspondencia_suficiente"])
            self.assertIn("cor-pouco-proxima", {a["codigo"] for a in r["avisos"]})
            self.assertEqual(r["cores"]["limite_delta_e_provisorio"], 3)
        r = analisar(str(RAIZ / "amostras" / "bambu-multicor-pintado.3mf"), slots, "0.4", "funcional")
        self.assertTrue(r["cores"]["correspondencias"][0]["correspondencia_suficiente"])

    def test_compatibilidade_editavel(self):
        self.assertTrue(_compat_material("PLA", "PLA+")[0])
        with tempfile.TemporaryDirectory(prefix="dsh3mf-regras-") as d:
            f = Path(d) / "regras.yaml"
            texto = (DADOS / "regras.yaml").read_text(encoding="utf-8")
            texto = texto.replace("PLA: [PLA, PLA+]", "PLA: [PLA]", 1)
            f.write_text(texto, encoding="utf-8")
            with patch.dict(os.environ, {"DSH_3MF_REGRAS": str(f)}):
                ok, nota = _compat_material("PLA", "PLA+")
        self.assertFalse(ok)
        self.assertIn("origem PLA", nota)

    def test_regras_invalidas_sao_recusadas(self):
        with tempfile.TemporaryDirectory(prefix="dsh3mf-regras-") as d:
            f = Path(d) / "regras.yaml"
            f.write_text("schema: 1\ncor: [isto não é um mapa]\n", encoding="utf-8")
            with self.assertRaises(ErroPreparacao) as cm:
                carregar_regras(f)
            self.assertEqual(cm.exception.codigo, "regras-invalidas")


class Calibracoes(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="dsh3mf-cal-")
        self.dir = Path(self.tmp.name)
        self.arquivo = self.dir / "calibracoes.json"

    def tearDown(self):
        self.tmp.cleanup()

    def test_guardar_listar_atualizar_remover(self):
        with patch.dict(os.environ, {"DSH_3MF_CALIBRACOES": str(self.arquivo)}):
            c = guardar_calibracao(CALIBRACAO)
            self.assertTrue(c["aceite"])
            self.assertEqual(c["perfil_base"], "Anycubic PLA @Anycubic Kobra S1 Max 0.25 nozzle")
            self.assertEqual(len(listar_calibracoes()), 1)
            c2 = guardar_calibracao({**CALIBRACAO, "temperatura_c": 226})
            self.assertEqual(c2["id"], c["id"])
            self.assertEqual(len(listar_calibracoes()), 1)
            self.assertEqual(listar_calibracoes()[0]["temperatura_c"], 226)
            self.assertTrue(remover_calibracao(c["id"])["removida"])
            self.assertEqual(listar_calibracoes(), [])
            self.assertNotIn("226", self.arquivo.read_text(encoding="utf-8"))

    def test_sem_aceitacao_nao_guarda(self):
        with patch.dict(os.environ, {"DSH_3MF_CALIBRACOES": str(self.arquivo)}):
            with self.assertRaises(ErroPreparacao) as cm:
                guardar_calibracao({**CALIBRACAO, "aceite": False})
            self.assertEqual(cm.exception.codigo, "calibracao-sem-aceitacao")
            self.assertFalse(self.arquivo.exists())

    def test_conflito_mantem_oficial_e_mostra_calibracao(self):
        linhas = [
            {"chave": "nozzle_temperature", "rotulo": "Bico", "oficial": 220, "sugerido": 220, "unidade": "°C", "origem": "oficial"},
            {"chave": "filament_flow_ratio", "rotulo": "Flow ratio", "oficial": 0.98, "sugerido": 0.98, "unidade": "×", "origem": "oficial"},
        ]
        c = {"id": "x", "slot": 1, "nome": "bobina", "data": "2026-12-26", "fonte": "teste", "material": "PLA", "bico_mm": "0.4",
             "temperatura_c": 215, "temperatura_primeira_camada_c": 220, "flow_ratio": 0.95,
             "fluxo_maximo_mm3_s": 12, "pressure_advance": 0.04, "aceite": True}
        novas, conflitos = aplicar_em_linhas(linhas, c)
        self.assertEqual(novas[0]["oficial"], 220)
        self.assertEqual(novas[0]["sugerido"], 215)
        self.assertEqual(novas[0]["origem"], "calibracao_usuario")
        self.assertEqual(novas[1]["sugerido"], 0.95)
        self.assertEqual(len(conflitos), 2)
        self.assertEqual(conflitos[0]["oficial"], 220)

    def _referencia(self, material="PLA", bico="0.4", **extra):
        with patch.dict(os.environ, {"PREPARAR3MF_IGNORAR_SLICER": "1"}):
            perfil = valores_perfil_oficial(material, bico, "Anycubic Kobra S1 Max")
        base = {
            "slot": 1, "nome": f"Referência {material} {bico}", "material": material, "bico_mm": bico,
            **perfil["valores"],
            "fonte": f"Perfil oficial: {perfil['nome_perfil']} — referência, não medição",
            "data": "2026-12-28", "aceite": True, "bobina_marca": "Anycubic", "bobina_cor": "#000000",
            "origem": "referencia_oficial",
            "perfil_oficial": {
                "nome": perfil["nome_perfil"], "slicer": perfil["slicer"], "marca": perfil["marca"],
                "material": perfil["material"], "bico_mm": perfil["bico_mm"],
                "impressora": perfil["impressora"], "fonte_perfis": perfil["fonte_perfis"],
            },
        }
        base.update(extra)
        return base

    def test_referencia_oficial_le_perfil_e_guarda_origem(self):
        with patch.dict(os.environ, {"DSH_3MF_CALIBRACOES": str(self.arquivo), "PREPARAR3MF_IGNORAR_SLICER": "1"}):
            perfil = valores_perfil_oficial("PLA", "0.4", "Anycubic Kobra S1 Max")
            self.assertEqual(perfil["nome_perfil"], "Anycubic PLA @Anycubic Kobra S1 Max 0.4 nozzle")
            self.assertEqual(perfil["valores"], {
                "temperatura_c": 220, "temperatura_primeira_camada_c": 230, "flow_ratio": 0.98,
                "fluxo_maximo_mm3_s": 15, "pressure_advance": 0.034,
            })
            medicao = guardar_calibracao(CALIBRACAO)
            self.assertEqual(medicao["origem"], "medicao")
            ref = guardar_calibracao(self._referencia(slot=2, bobina_cor="#2855d8"))
            self.assertEqual(ref["origem"], "referencia_oficial")
            self.assertEqual(ref["perfil_oficial"]["nome"], perfil["nome_perfil"])
            self.assertTrue(ref["aceite"])
            bruto = json.loads(self.arquivo.read_text(encoding="utf-8"))
            self.assertEqual(bruto["schema"], 3)
            self.assertEqual({x["origem"] for x in bruto["calibracoes"]}, {"medicao", "referencia_oficial"})
            self.assertEqual(listar_calibracoes()[1]["origem"], "referencia_oficial")

    def test_referencia_oficial_exige_aceitacao_e_metadados_coerentes(self):
        with patch.dict(os.environ, {"DSH_3MF_CALIBRACOES": str(self.arquivo), "PREPARAR3MF_IGNORAR_SLICER": "1"}):
            with self.assertRaises(ErroPreparacao) as cm:
                guardar_calibracao(self._referencia(slot=2, aceite=False))
            self.assertEqual(cm.exception.codigo, "calibracao-sem-aceitacao")
            self.assertIn("referência", cm.exception.mensagem.lower())
            ref = self._referencia(slot=2)
            ref["perfil_oficial"]["material"] = "PETG"
            with self.assertRaises(ErroPreparacao) as cm:
                guardar_calibracao(ref)
            self.assertEqual(cm.exception.codigo, "referencia-oficial-invalida")
            ref = self._referencia(slot=2)
            ref["perfil_oficial"]["nome"] = ""
            with self.assertRaises(ErroPreparacao) as cm:
                guardar_calibracao(ref)
            self.assertEqual(cm.exception.codigo, "referencia-oficial-invalida")
            self.assertFalse(self.arquivo.exists())

    def test_perfil_oficial_incompleto_falha_fechado(self):
        with patch("ponte_slicer.cli.consultar_lote", return_value={
            "resultados": [{
                "nozzle_temperature": ["220"], "nozzle_temperature_initial_layer": ["230"],
                "filament_flow_ratio": ["0.98"], "filament_max_volumetric_speed": ["15"],
            }],
            "fonte_perfis": "teste", "slicer_instalado": False,
        }):
            with self.assertRaises(ErroPreparacao) as cm:
                valores_perfil_oficial("PLA", "0.4", "Anycubic Kobra S1 Max")
            self.assertEqual(cm.exception.codigo, "perfil-oficial-incompleto")
            self.assertEqual(cm.exception.detalhes.get("campos_em_falta"), ["Pressure advance"])
        with patch("motor.impressoras.filamento_para", return_value=None):
            with self.assertRaises(ErroPreparacao) as cm:
                valores_perfil_oficial("PETG", "0.4", "Anycubic Kobra S1 Max")
            self.assertEqual(cm.exception.codigo, "perfil-oficial-indisponivel")

    def test_referencia_oficial_aplica_em_linhas_sem_dizer_medicao(self):
        ref = {**self._referencia(), "id": "ref-teste"}
        linhas = [
            {"chave": "nozzle_temperature", "rotulo": "Bico", "oficial": 215, "sugerido": 215, "unidade": "°C", "origem": "oficial"},
            {"chave": "filament_flow_ratio", "rotulo": "Flow ratio", "oficial": 0.98, "sugerido": 0.98, "unidade": "×", "origem": "oficial"},
        ]
        novas, conflitos = aplicar_em_linhas(linhas, ref)
        self.assertEqual(novas[0]["sugerido"], 220)
        self.assertEqual(novas[0]["origem"], "calibracao_usuario")
        self.assertEqual(novas[0]["origem_calibracao"], "referencia_oficial")
        self.assertIn("Referência do perfil oficial aceite", novas[0]["motivo"])
        self.assertIn("não é uma medição desta bobina", novas[0]["motivo"])
        self.assertEqual(len(conflitos), 1)
        self.assertEqual(conflitos[0]["oficial"], 215)

    def test_referencia_oficial_desbloqueia_plaper_025_com_mensagem_propria(self):
        with patch.dict(os.environ, {"DSH_3MF_CALIBRACOES": str(self.arquivo), "PREPARAR3MF_IGNORAR_SLICER": "1"}):
            ref = self._referencia(material="PLA+", bico="0.25")
            ref["bobina_cor"] = "#000000"
            guardar_calibracao(ref)
            r = analisar(str(RAIZ / "amostras" / "cubo.stl"), SLOTS_PLA_PLUS_025, "0.25", "funcional")
            self.assertNotIn("plaper-025-bloqueado", {b["codigo"] for b in r["bloqueios"]})
            rec = r["recomendacoes_stl"]
            self.assertTrue(rec["disponivel"], rec.get("motivo"))
            self.assertEqual(rec["calibracao"]["origem"], "referencia_oficial")
            codigos = {a["codigo"] for a in rec["avisos"]}
            self.assertIn("plaper-025-calibrado", codigos)
            self.assertIn("calibracao-aplicada", codigos)
            mensagens = " ".join(a["mensagem"] for a in rec["avisos"])
            self.assertIn("referência oficial aceite", mensagens)
            self.assertIn("Não é uma medição desta bobina", mensagens)

    def test_plaper_025_so_desbloqueia_com_calibracao_aceite_do_slot(self):
        with patch.dict(os.environ, {"DSH_3MF_CALIBRACOES": str(self.arquivo)}):
            r0 = analisar(str(RAIZ / "amostras" / "cubo.stl"), SLOTS_PLA_PLUS_025, "0.25", "funcional")
            self.assertIn("plaper-025-bloqueado", {b["codigo"] for b in r0["bloqueios"]})
            self.assertFalse(r0["recomendacoes_stl"]["disponivel"])
            c = guardar_calibracao(CALIBRACAO)
            r1 = analisar(str(RAIZ / "amostras" / "cubo.stl"), SLOTS_PLA_PLUS_025, "0.25", "funcional")
            self.assertNotIn("plaper-025-bloqueado", {b["codigo"] for b in r1["bloqueios"]})
            rec = r1["recomendacoes_stl"]
            self.assertTrue(rec["disponivel"], rec.get("motivo"))
            self.assertEqual(rec["fonte"]["material_base"], "PLA")
            self.assertEqual(rec["calibracao"]["id"], c["id"])
            linhas = {x["chave"]: x for x in rec["linhas"]}
            self.assertEqual(linhas["nozzle_temperature"]["oficial"], 205)
            self.assertEqual(linhas["nozzle_temperature"]["sugerido"], 225)
            self.assertEqual(linhas["filament_flow_ratio"]["sugerido"], 0.95)
            self.assertIn("calibracao-difere-do-oficial", {a["codigo"] for a in rec["avisos"]})


class PLAplus025FimAFim(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="dsh3mf-plaper-")
        cls.dir = Path(cls.tmp.name)
        cls.env = patch.dict(os.environ, {"DSH_3MF_CALIBRACOES": str(cls.dir / "calibracoes.json")})
        cls.env.start()
        cls.amostra = RAIZ / "amostras" / "cubo.stl"
        cls.hash_antes = _sha_file(cls.amostra)
        cls.calibracao = guardar_calibracao(CALIBRACAO)
        cls.plano = propor(str(cls.amostra), SLOTS_PLA_PLUS_025, "0.25", "funcional")
        cls.plano_path = cls.dir / "plano.json"
        cls.plano_path.write_text(json.dumps(cls.plano, ensure_ascii=False), encoding="utf-8")
        cls.aplicacao = aplicar(str(cls.plano_path), str(cls.dir / "saida"), confirmacao=confirmar(cls.plano_path))
        cls.cfg = _ler_config_3mf(Path(cls.aplicacao["arquivo_saida"]))
        cls.validacao = validar(str(cls.plano_path), cls.aplicacao["arquivo_saida"], str(cls.dir / "validacao"))

    @classmethod
    def tearDownClass(cls):
        cls.env.stop()
        cls.tmp.cleanup()

    def test_plano_usa_base_pla_e_calibracao_medida(self):
        self.assertTrue(self.plano["pode_aplicar"], self.plano.get("bloqueios"))
        self.assertEqual(self.plano["fonte"]["material_base"], "PLA")
        self.assertEqual(self.plano["fonte"]["material_efetivo"], "PLA+")
        o = self.plano["_interno"]["overrides"]
        self.assertEqual(o["filament_type"], "PLA+")
        self.assertEqual(o["nozzle_temperature"], 225)
        self.assertEqual(o["filament_flow_ratio"], 0.95)
        self.assertEqual(o["filament_max_volumetric_speed"], 9.5)
        self.assertEqual(o["pressure_advance"], 0.052)
        self.assertEqual(_sha_file(self.amostra), self.hash_antes)
        self.assertFalse(any(b["codigo"] == "plaper-025-bloqueado" for b in self.plano["bloqueios"]))

    def test_aplicar_guarda_identidade_calibrada_e_fatia(self):
        self.assertEqual(self.cfg["filament_type"], ["PLA+"])
        self.assertIn("calibração do utilizador", self.cfg["filament_settings_id"][0])
        self.assertEqual(self.cfg["nozzle_temperature"], ["225"])
        self.assertEqual(self.cfg["filament_flow_ratio"], ["0.95"])
        self.assertEqual(self.cfg["filament_max_volumetric_speed"], ["9.5"])
        self.assertEqual(self.cfg["pressure_advance"], ["0.052"])
        self.assertTrue(self.validacao["valido"], self.validacao["estrutural"]["erros"] + [self.validacao["fatiamento"].get("mensagem", "")])
        p = self.validacao["fatiamento"]["plates"][0]
        self.assertEqual(p["printer"], "Anycubic Kobra S1 Max 0.25 nozzle")
        self.assertEqual(p["filament_type"], "PLA+")
        self.assertEqual(p["nozzle_temperature"], 225)
        self.assertEqual(p["layers"], 249)
        self.assertEqual(len(self.validacao["arquivo_saida_sha256"]), 64)


class Calibracao3MF(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="dsh3mf-cal3mf-")
        cls.dir = Path(cls.tmp.name)
        cls.env = patch.dict(os.environ, {"DSH_3MF_CALIBRACOES": str(cls.dir / "calibracoes.json")})
        cls.env.start()
        cls.amostra = RAIZ / "amostras" / "bambu-multicor-pintado.3mf"
        cls.hash_antes = _sha_file(cls.amostra)
        cls.calibracao = guardar_calibracao({
            "slot": 1, "nome": "vermelho PLA medido", "material": "PLA", "bico_mm": "0.4",
            "temperatura_c": 215, "temperatura_primeira_camada_c": 230, "flow_ratio": 0.96,
            "fluxo_maximo_mm3_s": 11, "pressure_advance": 0.04,
            "fonte": "Teste automatizado de calibração 3MF", "data": "2026-12-26", "aceite": True,
            "bobina_marca": "Anycubic", "bobina_cor": "#c83232",
        })
        cls.plano = propor(str(cls.amostra), SLOTS_CERTOS, "0.4", "funcional")
        cls.plano_path = cls.dir / "plano.json"
        cls.plano_path.write_text(json.dumps(cls.plano, ensure_ascii=False), encoding="utf-8")
        cls.aplicacao = aplicar(str(cls.plano_path), str(cls.dir / "saida"), confirmacao=confirmar(cls.plano_path))
        cls.cfg = _ler_config_3mf(Path(cls.aplicacao["arquivo_saida"]))
        cls.validacao = validar(str(cls.plano_path), cls.aplicacao["arquivo_saida"], str(cls.dir / "validacao"))

    @classmethod
    def tearDownClass(cls):
        cls.env.stop()
        cls.tmp.cleanup()

    def test_calibracao_so_no_filamento_mapeado_e_oficial_continua_visivel(self):
        self.assertTrue(self.plano["pode_aplicar"], self.plano.get("bloqueios"))
        self.assertEqual(_sha_file(self.amostra), self.hash_antes)
        m = self.plano["mapeamento_filamentos"]
        self.assertEqual(m[0]["calibracao"]["id"], self.calibracao["id"])
        self.assertNotIn("calibracao", m[1])
        conflitos = self.plano["conflitos_calibracao"]
        self.assertTrue(any(c["slot"] == 1 and c["campo"] == "temperatura_c" for c in conflitos))
        self.assertFalse(any(c["slot"] == 2 for c in conflitos))
        self.assertEqual(self.cfg["nozzle_temperature"][0], "215")
        self.assertEqual(self.cfg["filament_flow_ratio"][0], "0.96")
        self.assertEqual(self.cfg["filament_max_volumetric_speed"][0], "11")
        self.assertEqual(self.cfg["pressure_advance"][0], "0.04")
        self.assertIn("calibração do utilizador", self.cfg["filament_settings_id"][0])
        self.assertEqual(self.cfg["filament_settings_id"][1], "Anycubic PETG @Anycubic Kobra S1 Max 0.4 nozzle")
        self.assertEqual(self.cfg["filament_type"], ["PLA", "PETG"])
        self.assertTrue(self.validacao["valido"], self.validacao["estrutural"]["erros"] + [self.validacao["fatiamento"].get("mensagem", "")])
        self.assertTrue(self.validacao["estrutural"]["membros_protegidos_iguais"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
