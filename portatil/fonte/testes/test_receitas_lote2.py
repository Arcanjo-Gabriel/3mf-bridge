"""Lote 2 — receitas determinísticas, S1 Max restrita, bloqueio entre famílias
 de slicer e explicações educativas (PT/EN/FR).

Tudo em diretórios temporários. Sem slicer (PREPARAR3MF_IGNORAR_SLICER=1) usa
os perfis incluídos da Anycubic; os testes de Orca/Bambu usam perfis
sintéticos e não chamam o CLI.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from ambiente import copiar_dados_base, slots_pla_anycubic  # noqa: E402
from motor.erros import ErroPreparacao  # noqa: E402

WEB = RAIZ / "recursos" / "web"


def _familia_3mf(cfg: dict) -> dict:
    """project_settings.config mínimo para um 3MF de autor de uma família."""
    base = {
        "app_full_name": "AnycubicSlicerNext", "app_version": "2.0.0.7",
        "printer_settings_id": "Anycubic Kobra S1 Max 0.4 nozzle",
        "printer_model": "Anycubic Kobra S1 Max",
        "print_settings_id": "0.20mm Standard @Anycubic Kobra S1 Max 0.4 nozzle",
        "filament_colour": ["#000000"], "filament_type": ["PLA"],
        "filament_settings_id": ["Anycubic PLA @Anycubic Kobra S1 Max 0.4 nozzle"],
        "wall_loops": "7",
    }
    base.update(cfg)
    return base


class _ComPerfis(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="p3mf-receitas-lote2-")
        self.addCleanup(self._tmp.cleanup)
        self._tempdir_antes = tempfile.tempdir
        self.addCleanup(self._restaurar_tempdir)
        self.raiz = Path(self._tmp.name).resolve()
        self.dados = self.raiz / "dados"
        copiar_dados_base(self.dados)
        self.env = patch.dict(os.environ, {
            "PREPARAR3MF_DADOS": str(self.dados),
            "PREPARAR3MF_DADOS_ANTIGOS": "",
            "PREPARAR3MF_HOME": str(self.raiz / "home"),
            "DSH_HOME": str(self.raiz / "dsh"),
            "PREPARAR3MF_IGNORAR_SLICER": "1",
            "PREPARAR3MF_MCP_EXE": str(self.raiz / "sem-mcp.exe"),
        })
        self.env.start()
        self.addCleanup(self.env.stop)
        from servidor import servico

        self.servico = servico
        servico.guardar_slots(slots_pla_anycubic(indexados=True))

    def _restaurar_tempdir(self):
        tempfile.tempdir = getattr(self, "_tempdir_antes", None)

    def _propor_stl(self, **kw):
        from motor.preparar import propor

        return propor(str(RAIZ / "amostras" / "cubo.stl"), slots_pla_anycubic(), "0.4", "funcional", **kw)

    def _propor_3mf(self, **kw):
        from motor.preparar import propor

        return propor(str(RAIZ / "amostras" / "so-malha.3mf"), slots_pla_anycubic(), "0.4", "funcional", **kw)


class S1MaxRestrita(unittest.TestCase):
    def test_ajustes_locais_ativos_so_na_s1_max(self):
        from ponte_slicer import adaptadores

        self.assertTrue(adaptadores.ajustes_locais_ativos("Anycubic Kobra S1 Max"))
        self.assertTrue(adaptadores.ajustes_locais_ativos("Anycubic Kobra S1 Max Combo + ACE 2 Pro"))
        for outra in (
            "Anycubic Kobra S1", "Anycubic Kobra 3", "Anycubic Kobra 3 Max",
            "Anycubic Kobra X", "Anycubic Kobra 2 Pro", "Bambu Lab A1",
            "Creality K2 Plus", "Prusa MK4", "Elegoo Centauri Carbon", "Voron 2.4 350", None, "",
        ):
            with self.subTest(outra=outra):
                self.assertFalse(adaptadores.ajustes_locais_ativos(outra))

    def test_regras_tem_alvo_explicito_e_s1_max_nos_limites(self):
        from motor.regras import carregar_regras

        ajustes = carregar_regras(RAIZ / "dados-base" / "regras.yaml")["stl"]["ajustes"]
        self.assertEqual(ajustes["impressoras"], ["Anycubic Kobra S1 Max"])
        self.assertEqual(ajustes["acrescimo_mesa_c"], 5)
        self.assertEqual(ajustes["mesa_maxima_c"], 85)
        self.assertEqual(ajustes["brim_minimo_mm"], 8)
        self.assertEqual(ajustes["teto_fluxo_mm3_s"]["PLA"], 12)
        self.assertEqual(ajustes["teto_fluxo_mm3_s"]["PLA+"], 12)
        self.assertEqual(ajustes["teto_fluxo_mm3_s"]["PETG"], 10)

    def test_outra_anycubic_nao_recebe_ajustes_da_s1_max(self):
        from motor.impressoras import ajustes_locais_ativos

        self.assertTrue(ajustes_locais_ativos("Anycubic Kobra S1 Max"))
        self.assertFalse(ajustes_locais_ativos("Anycubic Kobra 3"))
        self.assertFalse(ajustes_locais_ativos("Anycubic Kobra S1"))


class FamiliaSlicer(unittest.TestCase):
    def test_familia_detectada_pelo_slicer_real(self):
        from motor.preparar import _familia_origem

        self.assertEqual(_familia_origem(_familia_3mf({})), "anycubic")
        self.assertEqual(_familia_origem(_familia_3mf({
            "app_full_name": "BambuStudio", "printer_settings_id": "Bambu Lab P1S 0.4 nozzle",
            "printer_model": "Bambu Lab P1S", "print_settings_id": "0.20mm Standard @BBL P1S",
        })), "bambu")
        self.assertEqual(_familia_origem(_familia_3mf({
            "app_full_name": "OrcaSlicer", "printer_settings_id": "Creality K2 Plus 0.4 nozzle",
            "printer_model": "Creality K2 Plus",
        })), "orca")
        # Identidade misturada (app Anycubic + impressora Bambu): indeterminada.
        self.assertIsNone(_familia_origem(_familia_3mf({
            "app_full_name": "AnycubicSlicerNext",
            "printer_settings_id": "Bambu Lab P1S 0.4 nozzle",
            "printer_model": "Anycubic Kobra S1 Max",
        })))
        self.assertIsNone(_familia_origem({}))

    def test_familia_destino(self):
        from motor.preparar import _familia_destino

        self.assertEqual(_familia_destino("anycubic"), "anycubic")
        self.assertEqual(_familia_destino("bambu"), "bambu")
        for mid in ("creality", "prusa", "elegoo", "voron"):
            self.assertEqual(_familia_destino(mid), "orca")
        self.assertIsNone(_familia_destino("desconhecida"))


class TransposicaoEntreFamilias(_ComPerfis):
    def _3mf_com_config(self, cfg: dict, config: dict) -> Path:
        import zipfile

        destino = self.raiz / f"autor-{len(list(self.raiz.glob('autor-*.3mf')))}.3mf"
        with zipfile.ZipFile(RAIZ / "amostras" / "so-malha.3mf") as zi, \
                zipfile.ZipFile(destino, "w", zipfile.ZIP_DEFLATED) as zo:
            for info in zi.infolist():
                zo.writestr(info, zi.read(info))
            zo.writestr("Metadata/project_settings.config", json.dumps(config))
        return destino

    def test_3mf_bambu_para_anycubic_nao_transpoe_processo(self):
        from motor.preparar import propor

        caminho = self._3mf_com_config({}, _familia_3mf({
            "app_full_name": "BambuStudio",
            "printer_settings_id": "Bambu Lab P1S 0.4 nozzle",
            "printer_model": "Bambu Lab P1S",
            "print_settings_id": "0.20mm Standard @BBL P1S 0.4 nozzle",
        }))
        plano = propor(str(caminho), slots_pla_anycubic(), "0.4", "funcional")
        self.assertTrue(plano["pode_aplicar"], plano["bloqueios"])
        cfg = plano["_interno"]["config_final"]
        codigos = {a.get("codigo") for a in plano.get("avisos", [])}
        self.assertIn("autor-processo-nao-transposto", codigos)
        self.assertNotEqual(cfg.get("wall_loops"), "7")
        self.assertNotIn("wall_loops", cfg["different_settings_to_system"][0])
        self.assertNotIn("post_process", cfg)
        self.assertEqual(cfg["printer_settings_id"], "Anycubic Kobra S1 Max 0.4 nozzle")
        self.assertEqual(cfg["print_settings_id"], "0.20mm Standard @Anycubic Kobra S1 Max 0.4 nozzle")
        aviso = next(a for a in plano["avisos"] if a.get("codigo") == "autor-processo-nao-transposto")
        self.assertIn("explicacao", aviso)
        self.assertTrue(aviso["explicacao"].get("porque"))

    def test_3mf_bambu_para_anycubic_preserva_geometria_pintura_gcode_modificadores(self):
        from motor.preparar import _ler_membros, propor
        from servidor import servico

        caminho = RAIZ / "amostras" / "bambu-multicor-pintado.3mf"
        servico.guardar_slots([
            {"indice": 1, "nome": "vermelho", "marca": "Anycubic", "cor": "#c83232", "material": "PLA"},
            {"indice": 2, "nome": "azul", "marca": "Anycubic", "cor": "#2855d8", "material": "PETG"},
            {"indice": 3, "nome": "", "marca": "", "cor": "", "material": ""},
            {"indice": 4, "nome": "", "marca": "", "cor": "", "material": ""},
        ])
        plano = propor(str(caminho), servico.ler_slots(), "0.4", "funcional")
        self.assertTrue(plano["pode_aplicar"], plano.get("bloqueios"))
        protegidos = {m["nome"] for m in plano["_interno"]["membros_protegidos"]}
        origem = {info.filename for info, _data in _ler_membros(caminho)}
        for nome in protegidos:
            self.assertIn(nome, origem)
        self.assertTrue(any("Objects/" in n for n in protegidos))
        self.assertIn("Metadata/custom_gcode_per_layer.xml", protegidos)
        self.assertTrue(plano["resultado_previsto"]["pintura_preservada"])
        self.assertTrue(plano["resultado_previsto"]["gcode_personalizado_preservado"])
        self.assertTrue(plano["resultado_previsto"]["modificadores_preservados"])

    def test_mesma_familia_anycubic_mantem_processo_do_autor(self):
        from motor.preparar import propor

        caminho = self._3mf_com_config({}, _familia_3mf({}))
        plano = propor(str(caminho), slots_pla_anycubic(), "0.4", "funcional")
        self.assertTrue(plano["pode_aplicar"], plano["bloqueios"])
        cfg = plano["_interno"]["config_final"]
        self.assertEqual(cfg["wall_loops"], "7")
        codigos = {a.get("codigo") for a in plano.get("avisos", [])}
        self.assertNotIn("autor-processo-nao-transposto", codigos)

    def test_orca_para_anycubic_nao_transpoe_e_mesma_familia_orca_transpoe(self):
        from motor.preparar import propor

        cfg_orca = _familia_3mf({
            "app_full_name": "OrcaSlicer",
            "printer_settings_id": "Creality K2 Plus 0.4 nozzle",
            "printer_model": "Creality K2 Plus",
            "print_settings_id": "0.20mm Standard @Creality K2 Plus 0.4 nozzle",
        })
        cross = self._3mf_com_config({}, cfg_orca)
        plano = propor(str(cross), slots_pla_anycubic(), "0.4", "funcional")
        self.assertIn("autor-processo-nao-transposto", {a.get("codigo") for a in plano["avisos"]})
        self.assertNotEqual(plano["_interno"]["config_final"].get("wall_loops"), "7")

    def test_indeterminada_falha_fechado(self):
        from motor.preparar import propor

        caminho = self._3mf_com_config({}, {"wall_loops": "7", "filament_colour": ["#000000"]})
        plano = propor(str(caminho), slots_pla_anycubic(), "0.4", "funcional")
        self.assertIn("autor-processo-nao-transposto", {a.get("codigo") for a in plano["avisos"]})
        self.assertNotEqual(plano["_interno"]["config_final"].get("wall_loops"), "7")

    def test_3mf_prusa_sem_app_orca_nao_transpoe_processo(self):
        from motor.preparar import propor

        # 3MF com nomes Prusa e sem app_full_name (origem possivelmente
        # PrusaSlicer): falha fechado e não transpõe o processo do autor.
        cfg = {
            "printer_settings_id": "Prusa MK4 0.4 nozzle",
            "printer_model": "Prusa MK4",
            "filament_colour": ["#000000"], "filament_type": ["PLA"],
            "wall_loops": "7",
        }
        caminho = self._3mf_com_config({}, cfg)
        plano = propor(str(caminho), slots_pla_anycubic(), "0.4", "funcional")
        self.assertIn("autor-processo-nao-transposto", {a.get("codigo") for a in plano["avisos"]})
        final = plano["_interno"]["config_final"]
        self.assertNotEqual(final.get("wall_loops"), "7")
        self.assertEqual(final["printer_settings_id"], "Anycubic Kobra S1 Max 0.4 nozzle")
        self.assertNotIn("post_process", final)


class ReceitasPorTipo(_ComPerfis):
    def setUp(self):
        super().setUp()
        from ponte_slicer.catalogo import PresetStore

        self.store = PresetStore("anycubic")
        proc = self.store.resolve("process", "0.20mm Standard @Anycubic Kobra S1 Max 0.4 nozzle")
        maq = self.store.resolve("machine", "Anycubic Kobra S1 Max 0.4 nozzle")
        self.perfil = {
            "oficial": {k: proc.get(k) for k in (
                "layer_height", "wall_loops", "top_shell_layers", "bottom_shell_layers",
                "sparse_infill_density", "sparse_infill_pattern", "outer_wall_speed",
                "inner_wall_speed", "initial_layer_speed", "brim_type", "brim_width",
                "enable_support", "support_type", "seam_position", "ironing_type",
                "spiral_mode", "elefant_foot_compensation") if k in proc},
            "maquina": {k: maq.get(k) for k in ("min_layer_height", "max_layer_height",
                                                 "nozzle_diameter") if k in maq},
            "marca_id": "anycubic",
        }

    def _efetivos(self, r):
        """Valor efetivo depois da receita (oficial quando não há alteração)."""
        efetivo = dict(self.perfil["oficial"])
        for c in r["alteracoes"]:
            efetivo[c["chave"]] = c["valor"]
        return efetivo

    def test_todas_as_receitas_estao_nas_regras(self):
        from motor.regras import obter_regras

        rec = obter_regras()["receitas"]
        for tipo in ("escultura", "vaso", "caixa", "funcional", "articulada"):
            self.assertIn(tipo, rec)
            self.assertIn("camada_mm", rec[tipo])

    def test_auto_nao_muda_nada(self):
        from motor.receitas import calcular_receita

        r = calcular_receita("auto", "funcional", "PLA", "0.4", self.perfil)
        self.assertEqual(r["alteracoes"], [])
        self.assertEqual(r["criterios"].get("auto"), "comportamento v0.7.5 mantido")

    def test_escultura_valores_permitidos(self):
        from motor.receitas import calcular_receita

        r = calcular_receita("escultura", "funcional", "PLA", "0.4", self.perfil)
        por = self._efetivos(r)
        self.assertLessEqual(float(por["layer_height"]), 0.12)
        self.assertIn(int(por["wall_loops"]), (2, 3))
        self.assertEqual(int(por["top_shell_layers"]), 4)
        self.assertEqual(int(por["bottom_shell_layers"]), 3)
        self.assertTrue(10 <= int(por["sparse_infill_density"]) <= 15)
        self.assertEqual(por["sparse_infill_pattern"], "gyroid")
        self.assertLess(int(por["outer_wall_speed"]), 200)
        self.assertEqual(por["seam_position"], "back")
        # Sem métricas de saliência: suportes não são ligados às cegas.
        self.assertNotEqual(por.get("enable_support"), "1")

    def test_vaso_sem_espiral_sem_elegibilidade(self):
        from motor.receitas import calcular_receita

        r = calcular_receita("vaso", "funcional", "PLA", "0.4", self.perfil)
        por = self._efetivos(r)
        self.assertNotEqual(por.get("spiral_mode"), "1")
        self.assertIn(int(por["sparse_infill_density"]), (0,))
        self.assertTrue(1 <= int(por["wall_loops"]) <= 2)
        self.assertIn("vaso-espiral-nao-confirmado", {a["codigo"] for a in r["avisos"]})
        # Nem sequer aparece a chave spiral_mode nas alterações da receita.
        self.assertNotIn("spiral_mode", {c["chave"] for c in r["alteracoes"]})
        aviso = next(a for a in r["avisos"] if a["codigo"] == "vaso-espiral-nao-confirmado")
        self.assertTrue(aviso["explicacao"]["porque"])

    def test_vaso_espiral_so_com_metricas_seguras(self):
        from motor.receitas import calcular_receita

        metricas = {
            "disponivel": True, "volume_mm3": 20000.0, "area_superficie_mm2": 10000.0,
            "percentagem_contacto_mesa": 40.0,
            "dimensoes_mm": {"x": 50, "y": 50, "z": 80},
            "saliencias": {"percentagem_superficie": 0.0},
            "paredes_finas": {"disponivel": True, "espessura_p10_mm": 1.5, "cobertura_area_pct": 80.0},
            "malha": {"aberta_ou_orientacao_invertida": False},
        }
        r = calcular_receita("vaso", "funcional", "PLA", "0.4", self.perfil, metricas)
        por = self._efetivos(r)
        self.assertEqual(por.get("spiral_mode"), "1")
        self.assertEqual(por.get("enable_support"), "0")

    def test_caixa_valores_permitidos(self):
        from motor.receitas import calcular_receita

        r = calcular_receita("caixa", "funcional", "PLA", "0.4", self.perfil)
        por = self._efetivos(r)
        self.assertTrue(0.20 <= float(por["layer_height"]) <= 0.28)
        self.assertIn(int(por["wall_loops"]), (2, 3))
        self.assertEqual(int(por["top_shell_layers"]), 4)
        self.assertEqual(int(por["bottom_shell_layers"]), 3)
        self.assertTrue(15 <= int(por["sparse_infill_density"]) <= 20)
        self.assertIn(por["sparse_infill_pattern"], ("grid", "gyroid"))
        self.assertEqual(por["seam_position"], "back")
        self.assertEqual(por.get("enable_support"), "0")

    def test_funcional_valores_permitidos(self):
        from motor.receitas import calcular_receita

        r = calcular_receita("funcional", "funcional", "PLA", "0.4", self.perfil)
        por = self._efetivos(r)
        self.assertGreaterEqual(int(por["wall_loops"]), 4)
        self.assertEqual(int(por["top_shell_layers"]), 5)
        self.assertEqual(int(por["bottom_shell_layers"]), 4)
        self.assertTrue(25 <= int(por["sparse_infill_density"]) <= 40)
        self.assertIn(por["sparse_infill_pattern"], ("gyroid", "cubic"))
        self.assertEqual(por["seam_position"], "back")

    def test_articulada_suportes_desligados_e_aviso_de_saliencias(self):
        from motor.receitas import calcular_receita

        metricas = {"disponivel": True, "saliencias": {"percentagem_superficie": 12.0}}
        r = calcular_receita("articulada", "funcional", "PLA", "0.4", self.perfil, metricas)
        por = self._efetivos(r)
        self.assertEqual(por.get("enable_support"), "0")
        self.assertTrue(0.16 <= float(por["layer_height"]) <= 0.24)
        self.assertEqual(por["seam_position"], "back")
        codigos = {a["codigo"] for a in r["avisos"]}
        self.assertIn("articulada-saliências", codigos)
        aviso = next(a for a in r["avisos"] if a["codigo"] == "articulada-saliências")
        self.assertTrue(aviso["explicacao"]["porque"])

    def test_articulada_suportes_desligados_por_omissao_sem_metricas(self):
        from motor.receitas import calcular_receita

        r = calcular_receita("articulada", "funcional", "PLA", "0.4", self.perfil)
        por = self._efetivos(r)
        self.assertEqual(por.get("enable_support"), "0")

    def test_chaves_desconhecidas_sao_ignoradas_com_nota(self):
        from motor.receitas import calcular_receita

        perfil = dict(self.perfil)
        perfil["oficial"] = {k: v for k, v in self.perfil["oficial"].items() if k != "seam_position"}
        r = calcular_receita("escultura", "funcional", "PLA", "0.4", perfil)
        ignoradas = {i["chave"] for i in r["ignoradas"]}
        self.assertIn("seam_position", ignoradas)
        self.assertIn("receita-chave-ignorada", {a["codigo"] for a in r["avisos"]})
        self.assertNotIn("seam_position", {c["chave"] for c in r["alteracoes"]})

    def test_camada_limitada_pelo_bico(self):
        from motor.receitas import calcular_receita

        perfil = dict(self.perfil)
        perfil["maquina"] = {"min_layer_height": ["0.12"], "max_layer_height": ["0.2"]}
        for tipo in ("escultura", "caixa", "funcional", "articulada", "vaso"):
            r = calcular_receita(tipo, "funcional", "PLA", "0.4", perfil)
            camada = next((c["valor"] for c in r["alteracoes"] if c["chave"] == "layer_height"), None)
            if camada is not None:
                self.assertGreaterEqual(camada, 0.12, tipo)
                self.assertLessEqual(camada, 0.2, tipo)


class ReceitasEmPlanos(_ComPerfis):
    def test_seis_tipos_em_stl_com_origens_e_explicacoes(self):
        from motor.tipos_peca import TIPOS_PECA

        for tipo in TIPOS_PECA:
            with self.subTest(tipo=tipo):
                p = self._propor_stl(tipo_peca=tipo)
                self.assertTrue(p["pode_aplicar"], p.get("bloqueios"))
                origens = {a.get("origem") for a in p["diff"]["alteracoes"]}
                self.assertTrue(origens <= {"perfil_oficial", "regra_receita", "calibracao_bobina", "ia_validada"}, origens)
                self.assertNotIn("tipo_peca", p["_interno"]["overrides"])
                self.assertNotIn("nota_utilizador", p["_interno"]["overrides"])
                if tipo != "auto":
                    alt = next((a for a in p["diff"]["alteracoes"] if a.get("origem") == "regra_receita"), None)
                    self.assertIsNotNone(alt, tipo)
                    exp = alt.get("explicacao") or {}
                    self.assertTrue(exp.get("o_que"))
                    self.assertTrue(exp.get("porque"))
                    self.assertTrue(exp.get("compromisso"))
                    self.assertIn("→", exp["o_que"])

    def test_seis_tipos_em_3mf_com_origens_e_explicacoes(self):
        from motor.tipos_peca import TIPOS_PECA

        for tipo in TIPOS_PECA:
            with self.subTest(tipo=tipo):
                p = self._propor_3mf(tipo_peca=tipo)
                self.assertTrue(p["pode_aplicar"], p.get("bloqueios"))
                origens = {a.get("origem") for a in p["diff"]["alteracoes"]}
                self.assertTrue(origens <= {"perfil_oficial", "regra_receita", "calibracao_bobina", "ia_validada"}, origens)
                self.assertNotIn("tipo_peca", p["_interno"]["config_final"])
                self.assertNotIn("nota_utilizador", p["_interno"]["config_final"])
                self.assertNotIn("post_process", p["_interno"]["config_final"])
                if tipo != "auto":
                    alt = next((a for a in p["diff"]["alteracoes"] if a.get("origem") == "regra_receita"), None)
                    self.assertIsNotNone(alt, tipo)
                    self.assertTrue((alt.get("explicacao") or {}).get("porque"))

    def test_articulada_stl_e_3mf_desligam_suportes(self):
        for plano in (self._propor_stl(tipo_peca="articulada"), self._propor_3mf(tipo_peca="articulada")):
            with self.subTest(tipo=plano["tipo"]):
                if plano["tipo"] == "stl":
                    self.assertEqual(plano["_interno"]["overrides"].get("enable_support", "0"), "0")
                else:
                    self.assertEqual(plano["_interno"]["config_final"].get("enable_support"), "0")

    def test_calibracao_prevalece_sobre_receita(self):
        from motor.calibracoes import guardar_calibracao
        from motor.receitas import calcular_receita

        cal = guardar_calibracao({
            "slot": 1, "nome": "PLA medido", "material": "PLA", "bico_mm": "0.4",
            "temperatura_c": 215, "temperatura_primeira_camada_c": 220,
            "flow_ratio": 0.95, "fluxo_maximo_mm3_s": 9.5, "pressure_advance": 0.04,
            "fonte": "Teste Lote 2", "data": "2026-12-31", "aceite": True,
            "bobina_marca": "Anycubic", "bobina_cor": "#000000",
        })
        p = self._propor_stl(tipo_peca="funcional")
        o = p["_interno"]["overrides"]
        self.assertEqual(o.get("nozzle_temperature"), 215)
        self.assertEqual(o.get("nozzle_temperature_initial_layer"), 220)
        self.assertEqual(o.get("filament_flow_ratio"), 0.95)
        self.assertEqual(o.get("filament_max_volumetric_speed"), 9.5)
        self.assertEqual(o.get("pressure_advance"), 0.04)
        alt = {a["chave"]: a for a in p["diff"]["alteracoes"]}
        for k in ("nozzle_temperature", "filament_flow_ratio", "filament_max_volumetric_speed", "pressure_advance"):
            if k in alt:
                self.assertEqual(alt[k]["origem"], "calibracao_bobina", k)
        # A receita nunca devolve chaves de calibração.
        r = calcular_receita("funcional", "funcional", "PLA", "0.4", {
            "oficial": {"nozzle_temperature": "220", "wall_loops": "2"},
            "maquina": {"min_layer_height": "0.08", "max_layer_height": "0.28"},
        })
        self.assertNotIn("nozzle_temperature", {c["chave"] for c in r["alteracoes"]})

    def test_nenhuma_chave_de_maquina_identidade_ou_execucao_muda(self):
        p = self._propor_3mf(tipo_peca="funcional")
        cfg = p["_interno"]["config_final"]
        for k in ("printer_settings_id", "print_settings_id", "filament_colour",
                  "nozzle_diameter", "min_layer_height", "max_layer_height"):
            self.assertIn(k, cfg)
        self.assertNotIn("post_process", cfg)
        self.assertNotIn("tipo_peca", cfg)
        self.assertNotIn("nota_utilizador", cfg)


class ExplicacoesNoRelatorioUI(_ComPerfis):
    def test_relatorio_html_e_pdf_tem_alteracoes_explicacoes_e_origem(self):
        from motor.preparar import propor

        plano = propor(str(RAIZ / "amostras" / "cubo.stl"), slots_pla_anycubic(), "0.4", "funcional",
                       tipo_peca="funcional", nota_utilizador="Ação <script>alert('x')</script>")
        self.servico.salvar_plano(plano)
        pid = plano["plano_id"]
        corpo, _, _ = self.servico.relatorio_plano(pid, "html")
        self.assertIn("Alterações e explicações", corpo)
        self.assertIn("Receita determinística", corpo)
        self.assertIn("Porquê", corpo)
        self.assertNotIn("<script>alert", corpo)
        pdf, _, _ = self.servico.relatorio_plano(pid, "pdf")
        self.assertIn("Alterações e explicações".encode("cp1252"), pdf)
        self.assertIn("Receita determinística".encode("cp1252"), pdf)

    def test_app_mostra_origem_e_explicacao_sem_innerhtml(self):
        app = (WEB / "app.js").read_text(encoding="utf-8")
        self.assertIn("rotuloOrigemAlteracao", app)
        self.assertIn("x.explicacao.o_que", app)
        self.assertIn("x.explicacao.porque", app)
        self.assertIn("x.explicacao.compromisso", app)
        self.assertIn("x.origem ?", app)
        inicio = app.index("function construirTabelaDiff(")
        fim = app.index("function resumoPlacasValidacao(", inicio)
        bloco = app[inicio:fim]
        self.assertNotIn("innerHTML", bloco)
        self.assertNotIn("insertAdjacentHTML", bloco)

    def test_traducoes_pt_en_fr_das_novas_chaves(self):
        catalogo = (WEB / "idiomas.js").read_text(encoding="utf-8")
        a = catalogo.index("const TEXTOS = ") + len("const TEXTOS = ")
        b = catalogo.index(";\n  const REGRAS", a)
        textos = json.loads(catalogo[a:b])
        self.assertEqual(set(textos["en"]), set(textos["fr"]))
        chaves = (
            "Receita determinística", "Perfil oficial", "Calibração aceite da bobina", "IA validada",
            "Origem: ", "Paredes", "Preenchimento", "Alterações e explicações",
            "O que muda", "Porquê", "O que esperar",
            "As paredes são as camadas que contornam a peça; mais paredes dão mais força a peças que aguentam carga.",
            "Usa mais filamento e demora um pouco mais a imprimir.",
            "O modo vaso imprime a peça com uma única parede contínua em espiral, sem movimentos de deslocação, e só é seguro em formas finas e sem partes no ar.",
            "Os suportes são estruturas temporárias que seguram partes no ar; desligados evitam marcas e, nas peças articuladas, evitam colar as juntas móveis.",
        )
        for chave in chaves:
            for lang in ("en", "fr"):
                with self.subTest(chave=chave, lang=lang):
                    self.assertIn(chave, textos[lang])
                    self.assertTrue(textos[lang][chave].strip())
                    self.assertNotEqual(textos[lang][chave], chave)

    def test_frases_simples_sem_jargao_solto_em_explicacoes_da_receita(self):
        from motor.receitas import AVISOS_EXPLICACOES, EXPLICACOES

        for chave, exp in list(EXPLICACOES.items()) + [("aviso:" + k, v) for k, v in AVISOS_EXPLICACOES.items()]:
            with self.subTest(chave=chave):
                porque = exp["porque"].lower()
                compromisso = exp["compromisso"].lower()
                self.assertGreater(len(porque), 40)
                self.assertGreater(len(compromisso), 15)
                for jargao in ("gyroid", "infill", "spiral_mode", "pressure_advance"):
                    if jargao in porque:
                        self.assertTrue(any(p in porque for p in ("grelha", "espiral", "cauda", "preenchimento")))


if __name__ == "__main__":
    unittest.main(verbosity=2)
