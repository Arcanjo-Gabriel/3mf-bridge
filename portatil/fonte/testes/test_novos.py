"""Testes das lacunas da 0.4.0: medições, pintura, placas, códigos reais, PLA+ 0.25 em 3MF."""

from __future__ import annotations

import json
import os
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

RAIZ = Path(__file__).resolve().parent.parent
FIX = RAIZ / "testes" / "fixtures"
sys.path.insert(0, str(RAIZ))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from ambiente import (  # noqa: E402
    confirmar, copiar_dados_base, preparar_ambiente, slots_vermelho_azul_anycubic,
)

_dados = preparar_ambiente("p3mf-novos-")

from motor.analisar import analisar  # noqa: E402
from motor.calibracoes import estado_calibracao_slot, guardar_calibracao, listar_calibracoes  # noqa: E402
from motor.comparacao import comparar_plano  # noqa: E402
from motor.erros import ErroPreparacao  # noqa: E402
from motor.geometria import analisar_malha  # noqa: E402
from motor.preparar import _ler_config_3mf, _sha_file, aplicar, propor, validar  # noqa: E402
from ponte_slicer import cli  # noqa: E402
from servidor.migracao import migrar_dados  # noqa: E402


def _executar(plano: dict, d: Path):
    pp = d / "plano.json"
    pp.write_text(json.dumps(plano, ensure_ascii=False), encoding="utf-8")
    app = aplicar(str(pp), str(d / "saida"), confirmacao=confirmar(pp))
    val = validar(str(pp), app["arquivo_saida"], str(d / "validacao"))
    return pp, app, val


def _caixa_stl(largura: float, altura: float, espessura: float) -> bytes:
    # Caixa fechada: X=largura, Y=altura, Z=espessura (paredes finas em Z).
    v = [(x, y, z) for z in (0.0, espessura) for x in (0.0, largura) for y in (0.0, altura)]
    # índice: bit0=x, bit1=y, bit2=z (x*1 + y*2 + z*4)
    faces = [(0, 2, 3), (0, 3, 1), (4, 5, 7), (4, 7, 6), (0, 1, 5), (0, 5, 4),
             (2, 6, 7), (2, 7, 3), (0, 4, 6), (0, 6, 2), (1, 3, 7), (1, 7, 5)]
    tris = [(0.0, 0.0, 0.0, *v[a], *v[b], *v[c], 0) for a, b, c in faces]
    return b"caixa fina".ljust(80, b"\0") + struct.pack("<I", len(tris)) + b"".join(struct.pack("<12fH", *t) for t in tris)


class MedicoesGeometricas(unittest.TestCase):
    def test_caixa_fina_mede_dimensoes_contacto_e_paredes(self):
        # 8 vértices e 12 triângulos fechados.
        verts = [(x, y, z) for z in (0.0, 0.6) for x in (0.0, 20.0) for y in (0.0, 20.0)]
        faces = [(0, 2, 3), (0, 3, 1), (4, 5, 7), (4, 7, 6), (0, 1, 5), (0, 5, 4),
                 (2, 6, 7), (2, 7, 3), (0, 4, 6), (0, 6, 2), (1, 3, 7), (1, 7, 5)]
        m = analisar_malha(verts, faces, "0.4")
        self.assertTrue(m["disponivel"])
        self.assertEqual(m["dimensoes_mm"]["lista"], [20.0, 20.0, 0.6])
        self.assertEqual(m["area_contacto_mesa_mm2"], 400.0)
        self.assertTrue(m["paredes_finas"]["disponivel"])
        self.assertGreater(m["paredes_finas"]["percentagem_amostras_abaixo_limite"], 0.0)
        self.assertLessEqual(m["paredes_finas"]["espessura_min_mm"], 0.7)

    def test_stl_fino_pelo_analisador(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "fina.stl"; p.write_bytes(_caixa_stl(20.0, 20.0, 0.6))
            r = analisar(str(p), [], "0.4")
            self.assertEqual(r["geometria"]["dimensoes_mm"], [20.0, 20.0, 0.6])
            self.assertEqual(r["medicoes"]["area_contacto_mesa_mm2"], 400.0)
            self.assertTrue(r["medicoes"]["paredes_finas"]["disponivel"])
            self.assertGreater(r["medicoes"]["paredes_finas"]["percentagem_amostras_abaixo_limite"], 0.0)

    def test_saliencia_medida_numa_piramide_invertida(self):
        # Teto 20x20 em z=10 e vértice em z=4: as faces laterais viradas para
        # baixo têm inclinação inferior a 45° face à vertical e contam como saliência.
        verts = [(0, 0, 10), (20, 0, 10), (20, 20, 10), (0, 20, 10), (10, 10, 4)]
        faces = [(0, 1, 2), (0, 2, 3), (0, 4, 1), (1, 4, 2), (2, 4, 3), (3, 4, 0)]
        m = analisar_malha(verts, faces, "0.4")
        self.assertTrue(m["disponivel"])
        self.assertGreater(m["saliencias"]["area_mm2"], 0.0)
        self.assertEqual(m["area_contacto_mesa_mm2"], 0.0)


class FixturesReais(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="p3mf-fix-")
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_pintura_de_costuras_e_suportes_preservada_e_fatiada(self):
        amostra = FIX / "pintura-costuras-suportes.3mf"
        h0 = _sha_file(amostra)
        a = analisar(str(amostra), slots_vermelho_azul_anycubic(), "0.4", "funcional")
        por_tipo = a["pintura"]["por_tipo"]
        self.assertGreaterEqual(por_tipo.get("paint_seam", 0), 2, por_tipo)
        self.assertGreaterEqual(por_tipo.get("paint_supports", 0), 1, por_tipo)
        self.assertGreaterEqual(por_tipo.get("paint_color", 0), 1, por_tipo)
        p = propor(str(amostra), slots_vermelho_azul_anycubic(), "0.4", "funcional")
        self.assertTrue(p["pode_aplicar"], p.get("bloqueios"))
        pp, app, val = _executar(p, self.dir)
        self.assertEqual(_sha_file(amostra), h0)
        self.assertTrue(val["valido"], val["estrutural"]["erros"] + [val["fatiamento"].get("mensagem", "")])
        self.assertTrue(val["estrutural"]["membros_protegidos_iguais"])
        self.assertEqual(val["estrutural"]["pintura_atributos"], a["pintura"]["atributos"])
        self.assertEqual(len(val["estrutural"]["hashes"]["pintura_antes"]), 64)

    def test_varias_placas_analisadas_preservadas_e_fatiadas(self):
        amostra = FIX / "varias-placas.3mf"
        h0 = _sha_file(amostra)
        a = analisar(str(amostra), slots_vermelho_azul_anycubic(), "0.4", "funcional")
        self.assertEqual(a["placas"]["quantidade"], 2)
        p = propor(str(amostra), slots_vermelho_azul_anycubic(), "0.4", "funcional")
        self.assertTrue(p["pode_aplicar"], p.get("bloqueios"))
        pp, app, val = _executar(p, self.dir)
        self.assertEqual(_sha_file(amostra), h0)
        self.assertTrue(val["valido"], val["estrutural"]["erros"] + [val["fatiamento"].get("mensagem", "")])
        self.assertEqual(len(val["fatiamento"]["plates"]), 2)
        self.assertTrue(val["estrutural"]["membros_protegidos_iguais"])

    def test_codigos_reais_de_pausa_e_troca_de_cor(self):
        amostra = FIX / "pausas-trocas-reais.3mf"
        a = analisar(str(amostra), slots_vermelho_azul_anycubic(), "0.4", "funcional")
        g = a["gcode_personalizado"]
        self.assertTrue(g["presente"])
        self.assertEqual(g["total"], 3)
        self.assertEqual(g["pausas"], 1)
        self.assertEqual(g["trocas_cor"], 1)
        self.assertEqual(g["trocas_ferramenta"], 1)
        self.assertEqual(g["outros"], 0)
        # 0=ColorChange, 1=PausePrint, 2=ToolChange (CustomGCode.hpp do BambuStudio/Orca).
        self.assertEqual([x["tipo"] for x in g["itens"]], ["1", "0", "2"])
        p = propor(str(amostra), slots_vermelho_azul_anycubic(), "0.4", "funcional")
        self.assertTrue(p["pode_aplicar"], p.get("bloqueios"))
        pp, app, val = _executar(p, self.dir)
        self.assertTrue(val["valido"], val["estrutural"]["erros"] + [val["fatiamento"].get("mensagem", "")])
        self.assertEqual(val["estrutural"]["gcode_personalizado_total"], 3)
        self.assertTrue(val["estrutural"]["membros_protegidos_iguais"])

    def test_3mf_pla_plus_025_calibrado_fim_a_fim(self):
        amostra = FIX / "cubo-pla-025-para-pla-plus.3mf"
        cal_dir = self.dir / "cal"; cal_dir.mkdir()
        slots = [{"nome": "vermelho", "marca": "Anycubic", "cor": "#c83232", "material": "PLA+"}, {}, {}, {}]
        cal = {
            "slot": 1, "nome": "PLA+ vermelho 0.25 medido", "material": "PLA+", "bico_mm": "0.25",
            "temperatura_c": 225, "temperatura_primeira_camada_c": 230, "flow_ratio": 0.95,
            "fluxo_maximo_mm3_s": 9.5, "pressure_advance": 0.052,
            "fonte": "Teste automatizado com fixture real 3MF", "data": "2026-12-27", "aceite": True,
            "bobina_marca": "Anycubic", "bobina_cor": "#c83232",
        }
        with patch.dict(os.environ, {"PREPARAR3MF_CALIBRACOES": str(cal_dir / "cal.json")}):
            p0 = propor(str(amostra), slots, "0.25", "funcional")
            self.assertFalse(p0["pode_aplicar"])
            self.assertIn("plaper-025-bloqueado", {b["codigo"] for b in p0["bloqueios"]})
            guardar_calibracao(cal)
            p = propor(str(amostra), slots, "0.25", "funcional")
            self.assertTrue(p["pode_aplicar"], p.get("bloqueios"))
            cfg_prev = p["_interno"]["config_final"]
            self.assertEqual(cfg_prev["filament_type"], ["PLA+"])
            self.assertEqual(cfg_prev["nozzle_temperature"], ["225"])
            self.assertEqual(cfg_prev["filament_flow_ratio"], ["0.95"])
            self.assertEqual(cfg_prev["filament_max_volumetric_speed"], ["9.5"])
            self.assertIn("calibração do utilizador", cfg_prev["filament_settings_id"][0])
            pp, app, val = _executar(p, self.dir)
            self.assertTrue(val["valido"], val["estrutural"]["erros"] + [val["fatiamento"].get("mensagem", "")])
            cfg = _ler_config_3mf(Path(app["arquivo_saida"]))
            self.assertEqual(cfg["filament_type"], ["PLA+"])
            self.assertEqual(cfg["nozzle_temperature"], ["225"])
            self.assertEqual(cfg["layer_height"], "0.08")
            self.assertEqual(val["fatiamento"]["plates"][0]["layers"], 249)

    def test_petg_025_em_3mf_bloqueado_e_desbloqueado_so_com_bobinas_atuais(self):
        amostra = FIX / "duas-cores-petg.3mf"
        cal_dir = self.dir / "cal"; cal_dir.mkdir()
        base_cal = {
            "nome": "PETG 0.25 medido", "material": "PETG", "bico_mm": "0.25",
            "temperatura_c": 240, "temperatura_primeira_camada_c": 240, "flow_ratio": 0.95,
            "fluxo_maximo_mm3_s": 8, "pressure_advance": 0.04, "fonte": "Teste automatizado PETG 0.25",
            "data": "2026-12-27", "aceite": True, "bobina_marca": "Anycubic",
        }
        with patch.dict(os.environ, {"PREPARAR3MF_CALIBRACOES": str(cal_dir / "cal.json")}):
            p0 = propor(str(amostra), slots_vermelho_azul_anycubic(material_1="PETG", material_2="PETG"), "0.25", "funcional")
            self.assertFalse(p0["pode_aplicar"])
            self.assertIn("petg-025-bloqueado", {b["codigo"] for b in p0["bloqueios"]})
            guardar_calibracao({**base_cal, "slot": 1, "bobina_cor": "#c83232"})
            p1 = propor(str(amostra), slots_vermelho_azul_anycubic(material_1="PETG", material_2="PETG"), "0.25", "funcional")
            self.assertFalse(p1["pode_aplicar"])
            self.assertIn("petg-025-bloqueado", {b["codigo"] for b in p1["bloqueios"]})
            guardar_calibracao({**base_cal, "slot": 2, "bobina_cor": "#2855d8"})
            p2 = propor(str(amostra), slots_vermelho_azul_anycubic(material_1="PETG", material_2="PETG"), "0.25", "funcional")
            self.assertTrue(p2["pode_aplicar"], p2.get("bloqueios"))
            self.assertEqual(p2["_interno"]["config_final"]["nozzle_temperature"], ["240", "240"])
            pp, app, val = _executar(p2, self.dir)
            self.assertTrue(val["valido"], val["estrutural"]["erros"] + [val["fatiamento"].get("mensagem", "")])

    def test_mais_de_4_cores_e_duas_cores_no_mesmo_slot(self):
        amostra = FIX / "seis-cores.3mf"
        slots = [
            {"nome": "vermelho", "marca": "X", "cor": "#c83232", "material": "PLA"},
            {"nome": "azul", "marca": "X", "cor": "#2855d8", "material": "PLA"},
            {"nome": "dourado", "marca": "X", "cor": "#ffd700", "material": "PLA"},
            {"nome": "preto", "marca": "X", "cor": "#000000", "material": "PLA"},
        ]
        p = propor(str(amostra), slots, "0.4", "funcional")
        self.assertTrue(p["pode_aplicar"], p.get("bloqueios"))
        m = p["mapeamento_filamentos"]
        self.assertEqual(len(m), 6)
        self.assertTrue(all(1 <= x["slot"] <= 4 for x in m))
        reutil = [x["indice_origem"] for x in m if x.get("slot_reutilizado")]
        self.assertTrue(reutil, m)
        codigos = {a["codigo"] for a in p["avisos"]}
        self.assertIn("mais-de-4-cores", codigos)
        # Cada slot partilhado gera UM só aviso (slot-com-varias-cores, nunca
        # também o slot-reutilizado para o mesmo slot). Declarar os dois com o
        # código "slot-com-varias-cores" é aceite quando são slots diferentes.
        partilhados = [a for a in p["avisos"] if a.get("codigo") in ("slot-reutilizado", "slot-com-varias-cores")]
        self.assertTrue(partilhados)
        slots = {a["mensagem"].split("slot físico configurado ")[1][0] for a in partilhados if "configurado " in a["mensagem"]}
        self.assertEqual(len(partilhados), len(slots), partilhados)
        self.assertTrue({a["codigo"] for a in partilhados} <= {"slot-com-varias-cores", "slot-reutilizado"})
        self.assertIn("mistura-pla-petg", {a["codigo"] for a in propor(str(FIX / "pintura-costuras-suportes.3mf"), slots_vermelho_azul_anycubic(), "0.4", "funcional")["avisos"]})


class BobinasECalibracoes(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="p3mf-bobina-")
        self.dir = Path(self.tmp.name)
        self.cal = self.dir / "cal.json"
        self.env = patch.dict(os.environ, {"PREPARAR3MF_CALIBRACOES": str(self.cal)})
        self.env.start()

    def tearDown(self):
        self.env.stop(); self.tmp.cleanup()

    def _cal(self, **extra):
        base = {"slot": 1, "nome": "PETG azul 0.25", "material": "PETG", "bico_mm": "0.25",
                "temperatura_c": 240, "temperatura_primeira_camada_c": 240, "flow_ratio": 0.95,
                "fluxo_maximo_mm3_s": 8, "pressure_advance": 0.04, "fonte": "teste", "data": "2026-12-27",
                "aceite": True, "bobina_marca": "Anycubic", "bobina_cor": "#2855d8"}
        base.update(extra); return base

    def test_ligacao_a_bobina_e_confirmacao_de_mudanca(self):
        c = guardar_calibracao(self._cal())
        slot_azul = {"indice": 1, "nome": "azul", "marca": "Anycubic", "cor": "#2855d8", "material": "PETG"}
        slot_vermelho = {"indice": 1, "nome": "vermelho", "marca": "OutraMarca", "cor": "#c83232", "material": "PETG"}
        self.assertEqual(estado_calibracao_slot(slot_azul, "PETG", "0.25")["estado"], "ativa")
        alterada = estado_calibracao_slot(slot_vermelho, "PETG", "0.25")
        self.assertEqual(alterada["estado"], "bobina-alterada")
        # A calibração antiga não é aplicada ao portátil/slot com outra bobina.
        with self.assertRaises(ErroPreparacao) as cm:
            guardar_calibracao(self._cal(bobina_marca="OutraMarca", bobina_cor="#c83232"))
        self.assertEqual(cm.exception.codigo, "confirmar-mudanca-bobina")
        self.assertEqual(listar_calibracoes()[0]["bobina_cor"], "#2855d8")
        c2 = guardar_calibracao(self._cal(bobina_marca="OutraMarca", bobina_cor="#c83232", confirmar_mudanca_bobina=True))
        self.assertEqual(c2["id"], c["id"])
        self.assertEqual(c2["bobina_marca"], "OutraMarca")
        self.assertEqual(c2["bobina_anterior"]["cor"], "#2855d8")
        self.assertEqual(estado_calibracao_slot(slot_vermelho, "PETG", "0.25")["estado"], "ativa")
        self.assertEqual(estado_calibracao_slot(slot_azul, "PETG", "0.25")["estado"], "bobina-alterada")

    def test_sem_marca_ou_cor_nao_guarda_nova_calibracao(self):
        with self.assertRaises(ErroPreparacao) as cm:
            guardar_calibracao(self._cal(bobina_marca=""))
        self.assertEqual(cm.exception.codigo, "bobina-obrigatoria")

    def test_calibracao_legada_sem_marca_nao_ativa_sem_confirmacao(self):
        # Simula uma calibração importada de 0.3.0, antes de a ligar à bobina.
        legacy = {
            "schema": 1, "calibracoes": [{
                "id": "legado-1", "slot": 1, "nome": "PETG antigo", "material": "PETG", "bico_mm": "0.25",
                "temperatura_c": 240, "temperatura_primeira_camada_c": 240, "flow_ratio": 0.95,
                "fluxo_maximo_mm3_s": 8, "pressure_advance": 0.04, "fonte": "teste", "data": "2026-12-27", "aceite": True,
            }],
        }
        self.cal.write_text(json.dumps(legacy), encoding="utf-8")
        slot = {"indice": 1, "nome": "azul", "marca": "Anycubic", "cor": "#2855d8", "material": "PETG"}
        e = estado_calibracao_slot(slot, "PETG", "0.25")
        self.assertEqual(e["estado"], "bobina-alterada")
        with self.assertRaises(ErroPreparacao) as cm:
            guardar_calibracao(self._cal(confirmar_mudanca_bobina=False))
        self.assertEqual(cm.exception.codigo, "confirmar-mudanca-bobina")
        guardar_calibracao(self._cal(confirmar_mudanca_bobina=True))
        self.assertEqual(estado_calibracao_slot(slot, "PETG", "0.25")["estado"], "ativa")

    def test_plano_bloqueia_quando_a_bobina_mudou_e_nao_aplica_calibracao_antiga(self):
        guardar_calibracao(self._cal())
        slots = [{"nome": "vermelho", "marca": "OutraMarca", "cor": "#c83232", "material": "PETG"}, {}, {}, {}]
        p = propor(str(RAIZ / "amostras" / "cubo.stl"), slots, "0.25", "funcional")
        self.assertFalse(p["pode_aplicar"])
        self.assertIn("petg-025-bloqueado", {b["codigo"] for b in p["bloqueios"]})
        self.assertIn("calibracao-bobina-alterada", {a["codigo"] for a in p["avisos"]})


class SemSlicerEFallback(unittest.TestCase):
    def test_sem_slicer_prepara_mas_nao_fatia_nem_abre(self):
        with tempfile.TemporaryDirectory(prefix="p3mf-sem-slicer-") as d:
            d = Path(d)
            with patch.dict(os.environ, {"PREPARAR3MF_IGNORAR_SLICER": "1"}):
                st = cli.slicker_status()
                self.assertFalse(st["slicer_instalado"])
                self.assertGreater(st["perfis"]["machine"], 0)
                self.assertGreater(st["perfis"]["process"], 0)
                p = propor(str(RAIZ / "amostras" / "cubo.stl"), [{"nome": "preto", "marca": "X", "cor": "#000000", "material": "PLA"}], "0.4", "equilibrado")
                self.assertTrue(p["pode_aplicar"], p.get("bloqueios"))
                self.assertIn("sem slicer", p["fonte"]["slicer"].lower())
                pp, app, val = _executar(p, d)
                self.assertTrue(Path(app["arquivo_saida"]).is_file())
                self.assertTrue(val["estrutural"]["ok"], val["estrutural"]["erros"])
                self.assertFalse(val["fatiamento"]["ok"])
                self.assertTrue(val["fatiamento"]["sem_slicer"])
                self.assertFalse(val["valido"])
                with self.assertRaises(ErroPreparacao) as cm:
                    cli.abrir_no_slicer(app["arquivo_saida"])
                self.assertEqual(cm.exception.codigo, "slicer-ausente")
                comp = comparar_plano(p)
                self.assertFalse(comp["disponivel"])
                self.assertIn("Sem Slicer", comp["motivo"])

    def test_sem_slicer_3mf_mantem_geometria_e_remove_post_process(self):
        with tempfile.TemporaryDirectory(prefix="p3mf-sem-slicer-3mf-") as d:
            d = Path(d)
            with patch.dict(os.environ, {"PREPARAR3MF_IGNORAR_SLICER": "1"}):
                p = propor(str(FIX / "pintura-costuras-suportes.3mf"), slots_vermelho_azul_anycubic(), "0.4", "equilibrado")
                self.assertTrue(p["pode_aplicar"], p.get("bloqueios"))
                pp, app, val = _executar(p, d)
                self.assertTrue(val["estrutural"]["ok"], val["estrutural"]["erros"])
                self.assertTrue(val["estrutural"]["membros_protegidos_iguais"])
                self.assertFalse(val["fatiamento"]["ok"])
                self.assertTrue(val["fatiamento"]["sem_slicer"])


class MigracaoDados030(unittest.TestCase):
    def test_migra_so_configuracoes_e_liga_calibracoes_a_bobina(self):
        with tempfile.TemporaryDirectory(prefix="p3mf-migra-") as d:
            d = Path(d)
            antigo = d / "antigo"; antigo.mkdir()
            novo = d / "novo"
            (antigo / "slots.json").write_text(json.dumps([
                {"nome": "vermelho", "cor": "#c83232", "material": "PLA"},
                {"nome": "azul", "cor": "#2855d8", "material": "PETG"},
                {"nome": "dourado", "cor": "#ffd700", "material": "PLA"},
                {"nome": "amarelo", "cor": "#ffff00", "material": "PLA"},
            ]), encoding="utf-8")
            copiar_dados_base(antigo, ("regras.yaml",))
            (antigo / "calibracoes.json").write_text(json.dumps({"schema": 1, "calibracoes": [{
                "id": "antiga-1", "slot": 2, "nome": "PETG azul antigo", "material": "PETG", "bico_mm": "0.4",
                "temperatura_c": 240, "temperatura_primeira_camada_c": 240, "flow_ratio": 0.95,
                "fluxo_maximo_mm3_s": 8, "pressure_advance": 0.04, "fonte": "teste", "data": "2026-12-20", "aceite": True,
            }]}), encoding="utf-8")
            # Ficheiros que nunca podem ser migrados nem entrar no pacote.
            (antigo / "token.txt").write_text("TOKEN-SECRETO-NAO-MIGRAR", encoding="utf-8")
            (antigo / "planos").mkdir(); (antigo / "planos" / "x.json").write_text("{}", encoding="utf-8")
            (antigo / "logs").mkdir(); (antigo / "logs" / "host.log").write_text("token=nao-migrar", encoding="utf-8")
            with patch.dict(os.environ, {"PREPARAR3MF_DADOS": str(novo), "PREPARAR3MF_DADOS_ANTIGOS": str(antigo)}):
                rel = migrar_dados(antigo, forcar=True)
                self.assertEqual(rel["modo"], "migracao")
                self.assertEqual(rel["slots"], 4)
                self.assertEqual(rel["calibracoes"], 1)
                nomes = sorted(p.name for p in novo.iterdir())
                self.assertEqual(nomes, ["calibracoes.json", "migracao.json", "regras.yaml", "slots.json"])
                slots = json.loads((novo / "slots.json").read_text(encoding="utf-8"))
                self.assertEqual([s["indice"] for s in slots], [1, 2, 3, 4])
                self.assertIn("marca", slots[0])
                cals = json.loads((novo / "calibracoes.json").read_text(encoding="utf-8"))
                self.assertEqual(cals["schema"], 3)
                c = cals["calibracoes"][0]
                self.assertEqual(c["origem"], "medicao")
                self.assertEqual(c["bobina_cor"], "#2855d8")
                self.assertEqual(c["bobina_marca"], "")
                self.assertEqual(c["migrada_de"], "0.3.0")
                from motor.calibracoes import estado_calibracao_slot
                self.assertEqual(estado_calibracao_slot({"indice": 2, "marca": "", "cor": "#2855d8", "nome": "azul"}, "PETG", "0.4")["estado"], "bobina-alterada")
                for p in novo.rglob("*"):
                    if p.is_file():
                        texto = p.read_text(encoding="utf-8", errors="replace")
                        self.assertNotIn("TOKEN-SECRETO-NAO-MIGRAR", texto)
                        self.assertNotIn("token=nao-migrar", texto)


if __name__ == "__main__":
    unittest.main(verbosity=2)
