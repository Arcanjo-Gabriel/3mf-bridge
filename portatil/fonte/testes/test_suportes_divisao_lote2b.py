"""Regressões do Lote 2B: comparação de suportes em .3mf, G-code sem pintura na divisão e paint_color subdividido."""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from ambiente import copiar_dados_base, preparar_ambiente, slots_pla_anycubic  # noqa: E402

preparar_ambiente("p3mf-lote2b-")

from motor.divisao import analisar_corte, cortar_malha  # noqa: E402
from motor.malha import normalizar, escrever_stl, validar_malha  # noqa: E402
from motor.preparar import _sha_file  # noqa: E402
from motor.suportes import comparar_suportes  # noqa: E402


def _caixa_malha(dx: float, dy: float, dz: float, ox: float = 0.0, oy: float = 0.0, oz: float = 0.0):
    v = [(ox, oy, oz), (ox + dx, oy, oz), (ox + dx, oy + dy, oz), (ox, oy + dy, oz),
         (ox, oy, oz + dz), (ox + dx, oy, oz + dz), (ox + dx, oy + dy, oz + dz), (ox, oy + dy, oz + dz)]
    f = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4),
         (1, 2, 6), (1, 6, 5), (2, 3, 7), (2, 7, 6), (3, 0, 4), (3, 4, 7)]
    return normalizar(v, f)


def _plano_3mf_fake() -> dict:
    cfg_base = {
        "enable_support": "0", "support_type": "normal(auto)",
        "printer_settings_id": "M 0.4 nozzle", "print_settings_id": "P 0.20",
        "post_process": [],
    }
    cfg_final = {
        **cfg_base, "enable_support": "1", "support_type": "tree(auto)",
        "post_process": None, "magic_numbers": ["2", "0", "7"],
    }
    return {
        "schema": 1, "tipo": "3mf", "pode_aplicar": True, "opcoes": {},
        "_interno": {
            "identidades": {
                "maquina": "M 0.4 nozzle", "processo": "P 0.20",
                "filamentos": ["F1 PLA", "F2 PETG"], "marca_id": "anycubic",
            },
            "config_final": cfg_final, "config_base_oficial": cfg_base,
            "chaves": {
                "maquina": ["printer_settings_id"],
                "processo": ["enable_support", "support_type", "post_process"],
                "filamento": ["print_settings_id"],
            },
        },
    }


def _fatiar_fake(capturado: list):
    def _fatiar(stl, rot, var, overrides_base, maquina, processo, filamentos, marca_id, perfil_dir,
                timeout_s, tmp, avisos, diag, segundos, gramas):
        capturado.append({
            "maquina": maquina, "processo": processo, "filamentos": list(filamentos),
            "marca_id": marca_id, "overrides_base": dict(overrides_base), "variante": var["id"],
        })
        return {
            "orientacao": rot["id"], "descricao_orientacao": rot["descricao"],
            "variante": var["id"], "rotulo": var["rotulo"], "ok": True, "recomendada": False,
            "overrides": dict(var["overrides"]), "suporte_g": 0.0, "tempo_s": 1.0, "material_g": 1.0,
        }
    return _fatiar


class CompararSuportes3MF(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="p3mf-l2b-sup-")
        self.dir = Path(self.tmp.name)
        self.amostra = RAIZ / "amostras" / "bambu-multicor-pintado.3mf"
        self.ficheiro = self.dir / "pintado.3mf"
        shutil.copy2(self.amostra, self.ficheiro)

    def tearDown(self):
        self.tmp.cleanup()

    def test_comparar_suportes_usa_identidades_e_config_do_plano_3mf(self):
        capturado = []
        plano = _plano_3mf_fake()
        with patch("motor.preparar.propor", return_value=plano), \
             patch("motor.suportes._fatiar_variante", side_effect=_fatiar_fake(capturado)), \
             patch("ponte_slicer.cli._novo_store", return_value=SimpleNamespace(exe="C:/fake/slicer.exe")):
            res = comparar_suportes(str(self.ficheiro), [], "0.4", "funcional",
                                    orientacoes=["o0"], variantes=["sem_suportes"])
        self.assertTrue(res["disponivel"], res.get("motivo"))
        self.assertTrue(res["executado"])
        self.assertTrue(res["original_intacto"])
        self.assertEqual(res["printer"], "M 0.4 nozzle")
        self.assertEqual(res["process"], "P 0.20")
        self.assertEqual(res["filaments"], ["F1 PLA", "F2 PETG"])
        self.assertEqual(res["marca_id"], "anycubic")
        self.assertTrue(capturado)
        chamada = capturado[0]
        self.assertEqual(chamada["maquina"], "M 0.4 nozzle")
        self.assertEqual(chamada["processo"], "P 0.20")
        self.assertEqual(chamada["filamentos"], ["F1 PLA", "F2 PETG"])
        self.assertEqual(chamada["marca_id"], "anycubic")
        self.assertEqual(chamada["overrides_base"].get("enable_support"), "1")
        self.assertEqual(chamada["overrides_base"].get("support_type"), "tree(auto)")
        # Chaves que os perfis oficiais não aceitam (ou perigosas) não entram nos overrides.
        self.assertNotIn("post_process", chamada["overrides_base"])
        self.assertNotIn("magic_numbers", chamada["overrides_base"])

    def test_comparar_suportes_stl_continua_sem_regressao(self):
        stl = self.dir / "cubo.stl"
        escrever_stl(_caixa_malha(20, 20, 20), stl)
        capturado = []
        plano = {
            "tipo": "stl", "pode_aplicar": True, "opcoes": {"marca_id": "anycubic"},
            "_interno": {"maquina": "M", "processo": "P", "filamentos": ["F"], "overrides": {"brim_width": "5"}},
        }
        with patch("motor.preparar.propor", return_value=plano), \
             patch("motor.suportes._fatiar_variante", side_effect=_fatiar_fake(capturado)), \
             patch("ponte_slicer.cli._novo_store", return_value=SimpleNamespace(exe="C:/fake/slicer.exe")):
            res = comparar_suportes(str(stl), [], "0.4", "funcional",
                                    impressora="Anycubic Kobra S1 Max",
                                    orientacoes=["o0"], variantes=["tree_30"])
        self.assertTrue(res["disponivel"], res.get("motivo"))
        self.assertTrue(res["executado"])
        self.assertEqual(capturado[0]["maquina"], "M")
        self.assertEqual(capturado[0]["processo"], "P")
        self.assertEqual(capturado[0]["filamentos"], ["F"])
        self.assertEqual(capturado[0]["overrides_base"], {"brim_width": "5"})

    def test_plano_3mf_sem_identidades_devolve_motivo_especifico(self):
        plano = {"schema": 1, "tipo": "3mf", "pode_aplicar": True, "opcoes": {}, "_interno": {}}
        with patch("motor.preparar.propor", return_value=plano), \
             patch("ponte_slicer.cli._novo_store", side_effect=AssertionError("não deve chegar ao slicer")):
            res = comparar_suportes(str(self.ficheiro), [], "0.4", "funcional",
                                    orientacoes=["o0"], variantes=["sem_suportes"])
        self.assertFalse(res["disponivel"])
        self.assertFalse(res["executado"])
        self.assertIn("plano .3mf", res["motivo"])
        self.assertIn("identidades", res["motivo"])
        self.assertNotEqual(res["motivo"], "Faltam os perfis oficiais para fatiar.")

    def test_plano_3mf_sem_config_final_devolve_motivo_especifico(self):
        plano = _plano_3mf_fake()
        plano["_interno"]["config_final"] = None
        with patch("motor.preparar.propor", return_value=plano), \
             patch("ponte_slicer.cli._novo_store", side_effect=AssertionError("não deve chegar ao slicer")):
            res = comparar_suportes(str(self.ficheiro), [], "0.4", "funcional",
                                    orientacoes=["o0"], variantes=["sem_suportes"])
        self.assertFalse(res["disponivel"])
        self.assertIn("configuração final", res["motivo"])
        self.assertIn("base oficial", res["motivo"])


class DivisaoGcodeSemPintura(unittest.TestCase):
    def test_3mf_com_gcode_personalizado_sem_pintura_preserva_e_reporta(self):
        from servidor import divisao as svc_div
        from servidor import servico

        with tempfile.TemporaryDirectory(prefix="p3mf-l2b-gcode-") as d:
            base = Path(d)
            dados = base / "dados"
            copiar_dados_base(dados)
            origem = RAIZ / "amostras" / "bambu-multicor-pintado.3mf"
            sem_pintura = base / "sem-pintura-gcode.3mf"
            with zipfile.ZipFile(origem) as zin, zipfile.ZipFile(sem_pintura, "w", zipfile.ZIP_DEFLATED) as zout:
                for info in zin.infolist():
                    dados_m = zin.read(info)
                    if info.filename.lower().endswith(".model"):
                        dados_m = re.sub(rb' paint_color="[^"]*"', b"", dados_m)
                    zout.writestr(info, dados_m)
            with zipfile.ZipFile(sem_pintura) as z:
                gcode_original = z.read("Metadata/custom_gcode_per_layer.xml")
            sha_origem = _sha_file(sem_pintura)
            slots = [
                {"indice": 1, "nome": "vermelho", "marca": "X", "cor": "#c83232", "material": "PLA"},
                {"indice": 2, "nome": "azul", "marca": "X", "cor": "#2855d8", "material": "PETG"},
                {"indice": 3, "nome": "", "marca": "", "cor": "", "material": ""},
                {"indice": 4, "nome": "", "marca": "", "cor": "", "material": ""},
            ]
            with patch.dict(os.environ, {
                "PREPARAR3MF_DADOS": str(dados),
                "PREPARAR3MF_IGNORAR_SLICER": "1",
                "PREPARAR3MF_HOME": str(base / "home"),
            }):
                servico.guardar_slots(slots)
                tid, pasta = servico.novo_trabalho_dir()
                ficheiro = pasta / "sem-pintura-gcode.3mf"
                shutil.copy2(sem_pintura, ficheiro)
                plano = svc_div.planear({
                    "trabalho_id": tid, "bico_mm": "0.4", "objetivo": "funcional",
                    "eixo": "z", "posicao_mm": 10, "conectores": {"ativo": False},
                    "suporte_variante": "sem_suportes",
                })
                self.assertTrue(plano["pode_aplicar"], plano.get("bloqueios"))
                self.assertFalse(plano["corte"]["pintura"]["presente"])
                res = svc_div.aplicar_divisao({
                    "divisao_id": plano["divisao_id"], "confirmado": True,
                    "sha256_plano": plano["sha256_plano"],
                })
                div = res["divisao"]
                self.assertEqual(div["estado"], "aplicado")
                self.assertEqual(len(div["partes"]), 2)
                for p in div["partes"]:
                    self.assertFalse(p["pintura_preservada"])
                    self.assertTrue(p["gcode_personalizado_preservado"])
                    self.assertNotIn("arquivo_3mf_pintado", p)
                    self.assertTrue(p["validacao"]["estrutural"]["ok"],
                                    p["validacao"]["estrutural"].get("erros"))
                    fragmento = Path(p["arquivo_3mf_gcode"])
                    self.assertTrue(fragmento.is_file())
                    preparado = Path(p["arquivo_3mf"])
                    self.assertTrue(preparado.is_file())
                    for caminho_3mf in (fragmento, preparado):
                        with zipfile.ZipFile(caminho_3mf) as z:
                            self.assertEqual(z.read("Metadata/custom_gcode_per_layer.xml"), gcode_original)
                rel = json.loads(Path(div["relatorio"]).read_text(encoding="utf-8"))
                self.assertTrue(any("G-code personalizado por camada" in a for a in rel["avisos"]))
                self.assertFalse(any("Pintura/multicor preservada" in a for a in rel["avisos"]))
                self.assertEqual(_sha_file(ficheiro), sha_origem)


class CortePaintColor(unittest.TestCase):
    def _malha(self, codigo_por_triangulo):
        m = _caixa_malha(20, 20, 20)
        attrs = []
        for i, (a, b, c) in enumerate(m.triangulos):
            attr = codigo_por_triangulo(i, (m.vertices[a], m.vertices[b], m.vertices[c]))
            attrs.append({"paint_color": attr} if attr is not None else None)
        return normalizar(m.vertices, m.triangulos, atributos=attrs)

    def test_paint_color_uniforme_continua_sem_aviso(self):
        m = self._malha(lambda i, tri: "4")
        res = analisar_corte("", "z", 10.0, {"ativo": False}, origem_malha=m)["resultado"]
        self.assertFalse(res["pintura"]["subdividida"])
        self.assertFalse(any(a.get("codigo") == "pintura-subdividida-corte" for a in res["avisos"]))
        self.assertTrue(all(p["validacao"]["valida"] for p in res["partes"]))
        r = cortar_malha(m, "z", 10.0)
        for p in r["pecas"]:
            self.assertEqual(len(p.atributos or []), len(p.triangulos))
            pintados = [a for a in (p.atributos or []) if a]
            self.assertTrue(pintados)
            self.assertTrue(all(a.get("paint_color") == "4" for a in pintados))

    def test_paint_color_subdividido_em_triangulo_intersetado_avisa(self):
        split = "0C0C80C0C30C0C3"
        # Triângulos dos lados atravessam z=10; topo e base não são intersetados.
        m = self._malha(lambda i, tri: split if min(p[2] for p in tri) < 10.0 < max(p[2] for p in tri)
                        else "4")
        res = analisar_corte("", "z", 10.0, {"ativo": False}, origem_malha=m)["resultado"]
        self.assertTrue(res["pintura"]["subdividida"])
        avisos = [a for a in res["avisos"] if a.get("codigo") == "pintura-subdividida-corte"]
        self.assertEqual(len(avisos), 1)
        texto = avisos[0]["mensagem"].lower()
        self.assertIn("paint_color", texto)
        self.assertIn("subdividid", texto)
        self.assertIn("distorcida", texto)
        self.assertTrue(all(p["validacao"]["valida"] for p in res["partes"]))

    def test_paint_color_subdividido_fora_do_corte_nao_avisa(self):
        split = "0C0C80C0C30C0C3"
        # Código não uniforme apenas no topo/base (faces não intersetadas pelo plano z=10).
        m = self._malha(lambda i, tri: split if min(p[2] for p in tri) == max(p[2] for p in tri)
                        else "4")
        res = analisar_corte("", "z", 10.0, {"ativo": False}, origem_malha=m)["resultado"]
        self.assertFalse(res["pintura"]["subdividida"])
        self.assertFalse(any(a.get("codigo") == "pintura-subdividida-corte" for a in res["avisos"]))


if __name__ == "__main__":
    unittest.main(verbosity=2)
