"""Testes de suportes/divisão: corte, manifold, conectores, preservação e slicers reais."""

from __future__ import annotations

import hashlib
import json
import math
import os
import shutil
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from ambiente import preparar_ambiente  # noqa: E402

preparar_ambiente("p3mf-divisao-")

from motor.divisao import (  # noqa: E402
    MAX_CORTES, MAX_PARTES, analisar_corte, cortar_malha, normalizar_conectores,
    normalizar_cortes, planear_corte, presets_conectores,
)
from motor.earcut import triangulate_loops  # noqa: E402
from motor.erros import ErroPreparacao  # noqa: E402
from motor.malha import (  # noqa: E402
    caixa, escrever_3mf, escrever_stl, ler_3mf_simples, ler_malha, ler_stl, normalizar,
    validar_malha, volume_assinado,
)
from motor.preparar import _sha_file  # noqa: E402
from motor.suportes import (  # noqa: E402
    ANGULO_PADRAO, comparar_suportes, diagnosticar_suportes, rotacoes_orientacao, volume_impressao,
)
from ponte_slicer.marcas import localizar_dados, localizar_exe  # noqa: E402


def caixa_malha(dx: float, dy: float, dz: float, ox: float = 0.0, oy: float = 0.0, oz: float = 0.0):
    v = [(ox, oy, oz), (ox + dx, oy, oz), (ox + dx, oy + dy, oz), (ox, oy + dy, oz),
         (ox, oy, oz + dz), (ox + dx, oy, oz + dz), (ox + dx, oy + dy, oz + dz), (ox, oy + dy, oz + dz)]
    f = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4),
         (1, 2, 6), (1, 6, 5), (2, 3, 7), (2, 7, 6), (3, 0, 4), (3, 4, 7)]
    return normalizar(v, f)


def cilindro_malha(raio: float, altura: float, n: int = 36, oz: float = 0.0):
    v = []
    for i in range(n):
        a = 2 * math.pi * i / n
        v.append((raio * math.cos(a), raio * math.sin(a), oz))
        v.append((raio * math.cos(a), raio * math.sin(a), oz + altura))
    f = []
    for i in range(n):
        j = (i + 1) % n
        b0, b1, c0, c1 = 2 * i, 2 * i + 1, 2 * j, 2 * j + 1
        f += [(b0, c0, c1), (b0, c1, b1), (2 * n, c0, b0), (2 * n + 1, b1, c1)]
    v += [(0.0, 0.0, oz), (0.0, 0.0, oz + altura)]
    return normalizar(v, f)


def prisma_L_malha(largura: float = 15.0, braco: float = 30.0, base: float = 10.0,
                   altura: float = 30.0, espessura_braco: float = 5.0):
    """Prisma em L (coluna + braço superior) extrudo em Y: tem sobrehang real."""
    poly = [(0, 0), (base, 0), (base, altura - espessura_braco), (braco, altura - espessura_braco),
            (braco, altura), (0, altura)]
    n = len(poly)
    tris = []
    for ia, ib, ic in triangulate_loops(poly):
        a, b, c = poly[ia], poly[ib], poly[ic]
        tris.append(((a[0], 0.0, a[1]), (b[0], 0.0, b[1]), (c[0], 0.0, c[1])))
        tris.append(((a[0], largura, a[1]), (c[0], largura, c[1]), (b[0], largura, b[1])))
    for i in range(n):
        x1, z1 = poly[i]
        x2, z2 = poly[(i + 1) % n]
        p00, p10, p11, p01 = (x1, 0, z1), (x2, 0, z2), (x2, largura, z2), (x1, largura, z1)
        tris += [(p00, p11, p10), (p00, p01, p11)]
    verts, faces = [], []
    for t in tris:
        i = len(verts)
        verts.extend(t)
        faces.append((i, i + 1, i + 2))
    m = normalizar(verts, faces)
    if not validar_malha(m)["valida"]:
        m = normalizar(verts, [(c, b, a) for a, b, c in faces])
    return m


SLOTS_PLA = [
    {"indice": 1, "nome": "preto", "marca": "Anycubic", "cor": "#000000", "material": "PLA"},
    {"indice": 2, "nome": "", "marca": "", "cor": "", "material": ""},
    {"indice": 3, "nome": "", "marca": "", "cor": "", "material": ""},
    {"indice": 4, "nome": "", "marca": "", "cor": "", "material": ""},
]


def _slicer_exe(mid: str) -> bool:
    if os.environ.get("PREPARAR3MF_IGNORAR_SLICER") == "1":
        return False
    try:
        return localizar_exe(mid) is not None
    except Exception:
        return False


def _bambu_real() -> bool:
    if not _slicer_exe("bambu"):
        return False
    try:
        return localizar_dados("bambu") is not None
    except Exception:
        return False


def _anycubic_real() -> bool:
    if not _slicer_exe("anycubic"):
        return False
    try:
        from ponte_slicer.catalogo import PresetStore
        st = PresetStore("anycubic")
        return bool(st.exe) and bool(st.presets["machine"])
    except Exception:
        return False


BAMBU_REAL = _bambu_real()
ANYCUBIC_REAL = _anycubic_real()


class CorteGeometria(unittest.TestCase):
    def test_caixa_corta_em_duas_partes_fechadas_manifold(self):
        m = caixa_malha(20, 12, 10)
        self.assertTrue(validar_malha(m)["valida"])
        res = cortar_malha(m, "x", 10)
        a, b = res["pecas"]
        va, vb = validar_malha(a), validar_malha(b)
        self.assertTrue(va["valida"] and vb["valida"], (va["erros"], vb["erros"]))
        self.assertTrue(va["estanque"] and va["manifold"] and vb["estanque"] and vb["manifold"])
        self.assertAlmostEqual(va["volume_mm3"] + vb["volume_mm3"], 2400.0, places=1)
        self.assertEqual(caixa(a)[0][0], 0.0)
        self.assertEqual(caixa(a)[1][0], 10.0)
        self.assertEqual(caixa(b)[0][0], 10.0)
        self.assertEqual(caixa(b)[1][0], 20.0)
        self.assertAlmostEqual(va["volume_mm3"], 1200.0, places=1)
        self.assertAlmostEqual(vb["volume_mm3"], 1200.0, places=1)

    def test_cilindro_corta_por_z_em_duas_partes(self):
        m = cilindro_malha(10, 30, 36)
        original = validar_malha(m)["volume_mm3"]
        res = cortar_malha(m, "z", 15)
        a, b = res["pecas"]
        va, vb = validar_malha(a), validar_malha(b)
        self.assertTrue(va["valida"] and vb["valida"], (va["erros"], vb["erros"]))
        self.assertAlmostEqual(va["volume_mm3"] + vb["volume_mm3"], original, delta=0.5)
        self.assertAlmostEqual(caixa(a)[1][2], 15.0, places=3)
        self.assertAlmostEqual(caixa(b)[0][2], 15.0, places=3)

    def test_stl_binario_simples_e_original_preservado(self):
        with tempfile.TemporaryDirectory(prefix="p3mf-corte-stl-") as d:
            d = Path(d)
            stl = d / "caixa.stl"
            escrever_stl(caixa_malha(20, 12, 10), stl)
            sha = _sha_file(stl)
            res = analisar_corte(str(stl), "y", 6)
            self.assertEqual(_sha_file(stl), sha)
            self.assertTrue(all(p["validacao"]["valida"] for p in res["resultado"]["partes"]))
            self.assertAlmostEqual(res["resultado"]["soma_volumes_partes_mm3"], 2400.0, delta=0.5)
            for i, malha in enumerate(res["malhas"], 1):
                escrever_stl(malha, d / f"parte_{i}.stl")
                lida = ler_stl(d / f"parte_{i}.stl")
                self.assertTrue(validar_malha(lida)["valida"])
            self.assertEqual(_sha_file(stl), sha)

    def test_3mf_simples_cortavel_e_3mf_pintado_preservado_quando_seguro(self):
        with tempfile.TemporaryDirectory(prefix="p3mf-corte-3mf-") as d:
            d = Path(d)
            f = d / "simples.3mf"
            escrever_3mf(caixa_malha(20, 12, 10), f, "caixa")
            malha, meta = ler_3mf_simples(f)
            self.assertTrue(validar_malha(malha)["valida"])
            self.assertFalse(meta["pintura"])
            res = analisar_corte(str(f), "x", 10)
            self.assertEqual(len(res["malhas"]), 2)
            sha = _sha_file(f)
            self.assertEqual(_sha_file(f), sha)
            pintado = RAIZ / "amostras" / "bambu-multicor-pintado.3mf"
            if pintado.is_file():
                from motor.pintura3mf import ler_3mf_divisivel

                sha_pintado = _sha_file(pintado)
                malha_p, meta_p = ler_3mf_divisivel(pintado)
                self.assertTrue(meta_p["pintura"])
                self.assertFalse(meta_p["composto"])
                self.assertIsNotNone(malha_p.atributos)
                self.assertEqual(len(malha_p.atributos), len(malha_p.triangulos))
                self.assertGreaterEqual(sum(1 for a in malha_p.atributos if a), 60)
                self.assertTrue(validar_malha(malha_p)["valida"])
                rp = analisar_corte(str(pintado), "z", 10, {"ativo": False})
                self.assertEqual(len(rp["malhas"]), 2)
                self.assertTrue(all(p["validacao"]["valida"] for p in rp["resultado"]["partes"]))
                self.assertTrue(rp["resultado"]["pintura"]["presente"])
                self.assertGreaterEqual(sum(p["atributos_pintura"] for p in rp["resultado"]["partes"]), 60)
                self.assertEqual(_sha_file(pintado), sha_pintado)

    def test_fragmentos_3mf_pintado_preservam_membros_e_atributos(self):
        from motor.pintura3mf import escrever_fragmento_3mf, ler_3mf_divisivel

        pintado = RAIZ / "amostras" / "bambu-multicor-pintado.3mf"
        if not pintado.is_file():
            self.skipTest("amostra pintada ausente")
        sha = _sha_file(pintado)
        r = analisar_corte(str(pintado), "z", 10, {"ativo": False})
        self.assertEqual(len(r["malhas"]), 2)
        with zipfile.ZipFile(pintado) as zo:
            original = {i.filename: zo.read(i) for i in zo.infolist() if not i.is_dir()}
        arquivo_malha = "3D/Objects/XYZ 20mm Calibration Cube.stl_1.model"
        with tempfile.TemporaryDirectory(prefix="p3mf-pint-frag-") as d:
            for i, malha in enumerate(r["malhas"], 1):
                out = Path(d) / f"parte_{i}.3mf"
                escrever_fragmento_3mf(pintado, malha, out)
                volta, meta = ler_3mf_divisivel(out)
                self.assertAlmostEqual(validar_malha(volta)["volume_mm3"],
                                       validar_malha(malha)["volume_mm3"], delta=0.05)
                self.assertTrue(meta["pintura"])
                self.assertTrue(meta["gcode_personalizado_preservado"])
                self.assertEqual(sum(1 for a in (volta.atributos or []) if a),
                                 sum(1 for a in (malha.atributos or []) if a))
                with zipfile.ZipFile(out) as zf:
                    novo = {n: zf.read(n) for n in zf.namelist()}
                self.assertEqual(sorted(novo), sorted(original))
                mudaveis = {arquivo_malha, "3D/3dmodel.model", "Metadata/model_settings.config",
                            "Metadata/plate_1.json"}
                for nome, dados in original.items():
                    if nome not in mudaveis:
                        self.assertEqual(novo[nome], dados, nome)
                for nome in mudaveis:
                    self.assertIn(nome, novo)
                self.assertEqual(novo["Metadata/custom_gcode_per_layer.xml"],
                                 original["Metadata/custom_gcode_per_layer.xml"])
                self.assertNotIn(b'transform="', novo["3D/3dmodel.model"])
                self.assertIn(b'paint_color="4"', novo[arquivo_malha])
                self.assertNotEqual(novo[arquivo_malha], original[arquivo_malha])
                self.assertEqual(_sha_file(out), _sha_file(out))
        self.assertEqual(_sha_file(pintado), sha)

    def test_3mf_composto_com_modificador_ou_varios_objetos_continua_bloqueado(self):
        from motor.pintura3mf import ler_3mf_divisivel

        pintado = RAIZ / "amostras" / "bambu-multicor-pintado.3mf"
        if not pintado.is_file():
            self.skipTest("amostra pintada ausente")
        with tempfile.TemporaryDirectory(prefix="p3mf-composto-") as d:
            for variante in ("modificador", "segundo_objeto"):
                alvo = Path(d) / f"{variante}.3mf"
                with zipfile.ZipFile(pintado) as zin, zipfile.ZipFile(alvo, "w") as zout:
                    for info in zin.infolist():
                        dados = zin.read(info)
                        if info.filename == "Metadata/model_settings.config":
                            texto = dados.decode("utf-8")
                            if variante == "modificador":
                                texto = texto.replace('subtype="normal_part"', 'subtype="modifier_part"')
                            else:
                                texto = texto.replace(
                                    "  <plate>",
                                    '  <object id="99">\n    <metadata key="name" value="modificador"/>\n'
                                    '    <part id="99" subtype="modifier_part">\n      <metadata key="name" value="mod"/>\n'
                                    '    </part>\n  </object>\n  <plate>',
                                    1,
                                )
                            dados = texto.encode("utf-8")
                        zout.writestr(info, dados)
                with self.assertRaises(ErroPreparacao) as ctx:
                    ler_3mf_divisivel(alvo)
                self.assertEqual(ctx.exception.codigo, "3mf-composto-nao-suportado", variante)
                self.assertTrue(ctx.exception.mensagem)

    def test_cortes_inseguros_sao_bloqueados_com_mensagem(self):
        m = caixa_malha(20, 12, 10)
        for pos in (0, 20, -1, 25):
            with self.assertRaises(ErroPreparacao) as ctx:
                cortar_malha(m, "x", pos)
            self.assertEqual(ctx.exception.codigo, "corte-fora-limites")
            self.assertTrue(ctx.exception.mensagem)
        # Malha aberta: remover um triângulo.
        aberta = normalizar(m.vertices, m.triangulos[:-1])
        self.assertFalse(validar_malha(aberta)["valida"])
        with self.assertRaises(ErroPreparacao) as ctx:
            analisar_corte("", "x", 10, origem_malha=aberta)
        self.assertEqual(ctx.exception.codigo, "corte-inseguro")
        self.assertTrue(ctx.exception.mensagem)

    def test_pin_e_buraco_com_folga_explicita_e_volumes(self):
        m = caixa_malha(20, 12, 10)
        base = cortar_malha(m, "x", 10)
        vol_base = [validar_malha(p)["volume_mm3"] for p in base["pecas"]]
        res = analisar_corte("", "x", 10, {"ativo": True, "numero": 2, "diametro_mm": 3.0,
                                           "folga_mm": 0.2, "profundidade_mm": 2.0}, bico="0.4", origem_malha=m)["resultado"]
        con = res["conectores"]
        self.assertTrue(con["aplicados"])
        self.assertEqual(con["diametro_pino_mm"], 3.0)
        self.assertEqual(con["diametro_buraco_mm"], 3.4)
        self.assertEqual(con["folga_radial_mm"], 0.2)
        self.assertEqual(con["folga_diametral_mm"], 0.4)
        self.assertEqual(con["profundidade_pino_mm"], 2.0)
        self.assertEqual(con["profundidade_buraco_mm"], 2.2)
        self.assertEqual(con["pinos_na_parte"], 1)
        self.assertEqual(con["buracos_na_parte"], 2)
        self.assertEqual([p["papel_conectores"] for p in res["partes"]], ["pinos", "buracos"])
        self.assertTrue(all(p["validacao"]["valida"] for p in res["partes"]))
        p1, p2 = res["partes"]
        self.assertAlmostEqual(p1["volume_mm3"], vol_base[0] + con["volume_pinos_estimado_mm3"], delta=1.0)
        self.assertAlmostEqual(p2["volume_mm3"], vol_base[1] - con["volume_buracos_estimado_mm3"], delta=1.0)
        self.assertLess(p2["volume_mm3"], vol_base[1])
        self.assertGreater(p1["volume_mm3"], vol_base[0])
        self.assertAlmostEqual(p1["dimensoes_mm"]["x"], 12.0, delta=0.01)
        self.assertIn("fisicamente", " ".join(a["mensagem"] for a in res["avisos"]).lower())

    def test_um_conector_em_cilindro_e_manifold(self):
        m = cilindro_malha(10, 30, 36)
        res = analisar_corte("", "z", 15, {"ativo": True, "numero": 1, "diametro_mm": 2.0,
                                           "folga_mm": 0.2, "profundidade_mm": 3.0}, bico="0.4", origem_malha=m)["resultado"]
        self.assertTrue(all(p["validacao"]["valida"] for p in res["partes"]))
        self.assertEqual(res["conectores"]["profundidade_buraco_mm"], 3.2)
        self.assertGreaterEqual(res["conectores"]["espessura_local_minima_mm"], 15.0 - 0.01)

    def test_parede_fina_bloqueia_ou_ajusta_profundidade(self):
        fina = caixa_malha(20, 12, 1.0)
        with self.assertRaises(ErroPreparacao) as ctx:
            analisar_corte("", "z", 0.5, {"ativo": True, "numero": 1, "diametro_mm": 3.0,
                                          "folga_mm": 0.2, "profundidade_mm": 5.0}, bico="0.4", origem_malha=fina)
        self.assertEqual(ctx.exception.codigo, "conectores-parede-fina")
        media = caixa_malha(20, 12, 4.0)
        res = analisar_corte("", "z", 2.0, {"ativo": True, "numero": 1, "diametro_mm": 3.0,
                                            "folga_mm": 0.2, "profundidade_mm": 5.0}, bico="0.4", origem_malha=media)["resultado"]
        con = res["conectores"]
        self.assertTrue(con["profundidade_ajustada"])
        self.assertLess(con["profundidade_pino_mm"], 2.0)
        self.assertLess(con["profundidade_buraco_mm"] + con["margem_parede_mm"], 2.0 + 0.01)
        self.assertTrue(all(p["validacao"]["valida"] for p in res["partes"]))
        self.assertIn("conector-profundidade-ajustada", {a["codigo"] for a in res["avisos"]})

    def test_normalizar_conectores_valida_opcoes(self):
        self.assertEqual(normalizar_conectores(None)["ativo"], False)
        self.assertEqual(normalizar_conectores(True)["numero"], 2)
        with self.assertRaises(ErroPreparacao):
            normalizar_conectores({"numero": 0})
        with self.assertRaises(ErroPreparacao):
            normalizar_conectores({"diametro_mm": 0.2})
        with self.assertRaises(ErroPreparacao):
            normalizar_conectores({"folga_mm": 2})

    def test_plano_obliquo_produz_duas_pecas_fechadas_e_manifold(self):
        m = caixa_malha(20, 12, 10)
        normal = [1, 1, 0]
        comp = math.sqrt(2)
        rel = (20 + 12) / (2 * comp)
        res = analisar_corte("", None, None, None, "0.4", origem_malha=m,
                             cortes=[{"normal": normal, "posicao_mm": rel, "conectores": {"ativo": False}}])["resultado"]
        self.assertEqual(len(res["partes"]), 2)
        self.assertFalse(res["multiplo"])
        self.assertEqual(res["eixo"], "personalizado")
        self.assertTrue(all(p["validacao"]["valida"] for p in res["partes"]))
        self.assertAlmostEqual(res["soma_volumes_partes_mm3"], 2400.0, delta=0.5)
        for p in res["partes"]:
            self.assertAlmostEqual(p["volume_mm3"], 1200.0, delta=0.5)
        # oblíquo com conectores pin/buraco e cauda de andorinha
        grande = caixa_malha(30, 20, 20)
        rel_grande = (30 + 20) / (2 * comp)
        for con in ({"ativo": True, "numero": 1, "diametro_mm": 3.0, "folga_mm": 0.2, "profundidade_mm": 1.5},
                    {"preset": "cauda_andorinha_8", "profundidade_mm": 2.0}):
            r2 = analisar_corte("", None, None, con, "0.4", origem_malha=grande,
                                cortes=[{"normal": normal, "posicao_mm": rel_grande}])["resultado"]
            self.assertTrue(all(p["validacao"]["valida"] for p in r2["partes"]),
                            [p["validacao"]["erros"] for p in r2["partes"]])
            self.assertTrue(r2["conectores"]["aplicados"])

    def test_varios_cortes_tres_e_quatro_fragmentos_com_original_intacto(self):
        with tempfile.TemporaryDirectory(prefix="p3mf-corte-multi-") as d:
            stl = Path(d) / "caixa.stl"
            escrever_stl(caixa_malha(30, 20, 12), stl)
            sha = _sha_file(stl)
            r3 = analisar_corte(str(stl), None, None, None, "0.4", cortes=[
                {"eixo": "x", "posicao_mm": 10}, {"eixo": "x", "posicao_mm": 20},
            ])
            res3 = r3["resultado"]
            self.assertEqual(len(res3["partes"]), 3)
            self.assertEqual(len(r3["malhas"]), 3)
            self.assertTrue(res3["multiplo"])
            self.assertEqual(len(res3["cortes"]), 2)
            self.assertTrue(all(p["validacao"]["valida"] for p in res3["partes"]))
            self.assertAlmostEqual(res3["soma_volumes_partes_mm3"], 7200.0, delta=0.5)
            for p in res3["partes"]:
                self.assertAlmostEqual(p["volume_mm3"], 2400.0, delta=0.5)
            r4 = analisar_corte(str(stl), None, None, None, "0.4", cortes=[
                {"eixo": "x", "posicao_mm": 15}, {"eixo": "y", "posicao_mm": 10},
            ])["resultado"]
            self.assertEqual(len(r4["partes"]), 4)
            self.assertTrue(all(p["validacao"]["valida"] for p in r4["partes"]))
            self.assertAlmostEqual(r4["soma_volumes_partes_mm3"], 7200.0, delta=0.5)
            self.assertEqual(_sha_file(stl), sha)

    def test_cortes_com_conectores_em_todas_as_superficies(self):
        m = caixa_malha(30, 20, 12)
        con = {"ativo": True, "preset": "pino_pla", "numero": 1, "profundidade_mm": 2.0}
        res = analisar_corte("", None, None, None, "0.4", origem_malha=m, cortes=[
            {"eixo": "x", "posicao_mm": 10, "conectores": con},
            {"eixo": "x", "posicao_mm": 20, "conectores": con},
        ])["resultado"]
        self.assertEqual(len(res["partes"]), 3)
        self.assertEqual([p["papel_conectores"] for p in res["partes"]], ["pinos", "misto", "buracos"])
        self.assertTrue(all(p["validacao"]["valida"] for p in res["partes"]))
        meio = res["partes"][1]
        self.assertEqual([x["papel"] for x in meio["papeis_conectores"]], ["buracos", "pinos"])
        self.assertEqual([x["corte"] for x in meio["papeis_conectores"]], [1, 2])
        self.assertEqual(len(res["conectores"]["cortes"]), 2)

    def test_cortes_inseguros_duplicados_limites_e_demasiados_fragmentos(self):
        m = caixa_malha(30, 20, 12)
        with self.assertRaises(ErroPreparacao) as ctx:
            analisar_corte("", None, None, None, "0.4", origem_malha=m,
                           cortes=[{"eixo": "x", "posicao_mm": 10}, {"eixo": "x", "posicao_mm": 10}])
        self.assertEqual(ctx.exception.codigo, "corte-sem-seccao")
        with self.assertRaises(ErroPreparacao) as ctx:
            analisar_corte("", None, None, None, "0.4", origem_malha=m,
                           cortes=[{"eixo": "x", "posicao_mm": 0.2}])
        self.assertEqual(ctx.exception.codigo, "corte-fora-limites")
        with self.assertRaises(ErroPreparacao) as ctx:
            analisar_corte("", None, None, None, "0.4", origem_malha=m,
                           cortes=[{"eixo": "x", "posicao_mm": 35}])
        self.assertEqual(ctx.exception.codigo, "corte-fora-limites")
        with self.assertRaises(ErroPreparacao) as ctx:
            normalizar_cortes([{"eixo": "x", "posicao_mm": i + 1} for i in range(MAX_CORTES + 1)])
        self.assertEqual(ctx.exception.codigo, "demasiados-cortes")
        with self.assertRaises(ErroPreparacao) as ctx:
            analisar_corte("", None, None, None, "0.4", origem_malha=m, cortes=[
                {"eixo": "x", "posicao_mm": 7.5}, {"eixo": "x", "posicao_mm": 15},
                {"eixo": "x", "posicao_mm": 22.5}, {"eixo": "y", "posicao_mm": 5},
                {"eixo": "y", "posicao_mm": 10}, {"eixo": "y", "posicao_mm": 15},
            ])
        self.assertEqual(ctx.exception.codigo, "demasiados-fragmentos")
        self.assertGreater(16, MAX_PARTES)

    def test_conectores_adicionais_presets_e_volumes(self):
        m = caixa_malha(30, 20, 12)
        original = validar_malha(m)["volume_mm3"]
        esperado = (
            ("cauda_andorinha_8", ("pinos", "buracos")),
            ("encaixe_l_4", ("pinos", "buracos")),
            ("iman_6x2", ("bolsos", "bolsos")),
            ("parafuso_m3_inserto", ("alojamentos", "alojamentos")),
        )
        for preset, papeis in esperado:
            res = analisar_corte("", "x", 15, {"preset": preset}, "0.4", origem_malha=m)["resultado"]
            con = res["conectores"]
            self.assertTrue(con["aplicados"], preset)
            self.assertEqual(con["opcoes"]["preset"] if "preset" in con["opcoes"] else preset, preset)
            self.assertEqual(tuple(p["papel_conectores"] for p in res["partes"]), papeis)
            self.assertTrue(all(p["validacao"]["valida"] for p in res["partes"]), preset)
            for p in res["partes"]:
                self.assertIsNotNone(p["volumes_esperados_mm3"])
                self.assertAlmostEqual(p["volume_mm3"], p["volumes_esperados_mm3"], delta=0.6, msg=preset)
            if preset in ("cauda_andorinha_8", "encaixe_l_4"):
                self.assertGreater(con["volume_pinos_estimado_mm3"], 0)
                self.assertGreater(con["volume_buracos_estimado_mm3"], 0)
                self.assertGreater(con["profundidade_pino_mm"], 0)
            else:
                self.assertEqual(con["volume_pinos_estimado_mm3"], 0.0)
                self.assertGreaterEqual(con["profundidade_alojamento_mm"], 0.8)
                self.assertGreater(con["volume_removido_neg_mm3"], 0)
                self.assertEqual(con["volume_removido_neg_mm3"], con["volume_removido_pos_mm3"])
            if preset == "iman_6x2":
                self.assertEqual(con["profundidade_alojamento_mm"], 2.0)
                self.assertEqual(con["diametro_buraco_mm"], 6.2)
            if preset == "parafuso_m3_inserto":
                self.assertEqual(con["profundidade_alojamento_mm"], 4.0)
                self.assertEqual(con["diametro_buraco_mm"], 4.2)
        # presets: sobreposição de opções e validação
        ops = normalizar_conectores({"preset": "cauda_andorinha_8", "profundidade_mm": 2.5})
        self.assertEqual(ops["tipo"], "cauda_andorinha")
        self.assertEqual(ops["profundidade_mm"], 2.5)
        self.assertEqual(normalizar_conectores({"tipo": "dovetail"})["tipo"], "cauda_andorinha")
        with self.assertRaises(ErroPreparacao) as ctx:
            normalizar_conectores({"preset": "nao_existe"})
        self.assertEqual(ctx.exception.codigo, "conectores-invalidos")
        with self.assertRaises(ErroPreparacao) as ctx:
            normalizar_conectores({"tipo": "outro"})
        self.assertEqual(ctx.exception.codigo, "conectores-invalidos")
        ids = {p["id"] for p in presets_conectores("PETG")}
        self.assertTrue({"pino_pla", "pino_petg", "cauda_andorinha_8", "encaixe_l_4",
                         "iman_6x2", "parafuso_m3_inserto"} <= ids)
        self.assertEqual(presets_conectores("PETG")[[p["id"] for p in presets_conectores("PETG")].index("pino_petg")]["recomendado"], True)

    def test_paredes_finas_nos_novos_conectores(self):
        fina = caixa_malha(20, 12, 1.0)
        for con in ({"preset": "cauda_andorinha_8", "profundidade_mm": 5.0},
                    {"preset": "encaixe_l_4", "profundidade_mm": 5.0},
                    {"preset": "iman_6x2", "profundidade_mm": 5.0},
                    {"preset": "parafuso_m3_inserto", "profundidade_mm": 5.0}):
            with self.assertRaises(ErroPreparacao) as ctx:
                analisar_corte("", "z", 0.5, con, "0.4", origem_malha=fina)
            self.assertEqual(ctx.exception.codigo, "conectores-parede-fina", con)
        media = caixa_malha(20, 12, 8.0)
        for con in ({"preset": "iman_6x2", "profundidade_mm": 5.0},
                    {"preset": "parafuso_m3_inserto", "profundidade_mm": 5.0},
                    {"preset": "cauda_andorinha_8", "profundidade_mm": 5.0},
                    {"preset": "encaixe_l_4", "profundidade_mm": 5.0}):
            res = analisar_corte("", "z", 4.0, con, "0.4", origem_malha=media)["resultado"]
            self.assertTrue(res["conectores"]["profundidade_ajustada"], con)
            self.assertTrue(all(p["validacao"]["valida"] for p in res["partes"]), con)
            self.assertIn("conector-profundidade-ajustada", {a["codigo"] for a in res["avisos"]}, con)


class DiagnosticoSemSlicer(unittest.TestCase):
    def test_volume_dos_perfis_anycubic_e_bambu_se_disponiveis(self):
        ac = volume_impressao("Anycubic Kobra S1 Max", "0.4")
        self.assertTrue(ac["disponivel"], ac.get("motivo"))
        self.assertEqual((ac["x_mm"], ac["y_mm"], ac["z_mm"]), (350.0, 350.0, 350.0))
        if BAMBU_REAL:
            bb = volume_impressao("Bambu Lab A1", "0.4")
            self.assertTrue(bb["disponivel"], bb.get("motivo"))
            self.assertEqual((bb["x_mm"], bb["y_mm"], bb["z_mm"]), (256.0, 256.0, 256.0))

    def test_nao_cabe_recomenda_divisao_obrigatoria(self):
        with tempfile.TemporaryDirectory(prefix="p3mf-diag-") as d:
            f = Path(d) / "grande.stl"
            escrever_stl(caixa_malha(400, 50, 20), f)
            diag = diagnosticar_suportes(str(f), "0.4", "funcional", impressora="Anycubic Kobra S1 Max")
            self.assertFalse(diag["cabe"])
            self.assertFalse(diag["cabe_em_alguma_orientacao"])
            self.assertIn("nao-cabe-nenhuma-orientacao", diag["motivos"])
            self.assertTrue(diag["corte_sugerido"]["necessario"])
            self.assertEqual(diag["corte_sugerido"]["planos"][0]["eixo"], "X")
            self.assertFalse(diag["garantia"])

    def test_pouca_saliencia_nao_excessiva_e_excesso_sugere_acao(self):
        with tempfile.TemporaryDirectory(prefix="p3mf-diag2-") as d:
            d = Path(d)
            pequeno = d / "cubo.stl"
            escrever_stl(caixa_malha(20, 20, 20), pequeno)
            diag = diagnosticar_suportes(str(pequeno), "0.4", "funcional", impressora="Anycubic Kobra S1 Max")
            self.assertTrue(diag["cabe"])
            self.assertFalse(diag["suporte_excessivo"])
            self.assertTrue(any(a["tipo"] == "comparar-no-slicer" for a in diag["acoes"]))
            L = d / "L.stl"
            escrever_stl(prisma_L_malha(), L)
            diagL = diagnosticar_suportes(str(L), "0.4", "funcional", impressora="Anycubic Kobra S1 Max")
            self.assertTrue(diagL["cabe"])
            self.assertTrue(diagL["suporte_excessivo"])
            self.assertIn("suporte-excessivo", diagL["motivos"])
            self.assertTrue(diagL["corte_sugerido"] is not None or any(a["tipo"] == "orientar" for a in diagL["acoes"]))
            self.assertEqual(len(rotacoes_orientacao()), 24)

    def test_planear_divisao_sem_confirmacao_nao_cria_saida(self):
        from servidor import divisao as svc_div
        from servidor import servico

        with tempfile.TemporaryDirectory(prefix="p3mf-svc-") as d:
            dados = Path(d)
            for n in ("slots.json", "regras.yaml", "calibracoes.json"):
                shutil.copy2(RAIZ / "dados-base" / n, dados / n)
            with patch.dict(os.environ, {"PREPARAR3MF_DADOS": str(dados)}):
                servico.guardar_slots(SLOTS_PLA)
                tid, pasta = servico.novo_trabalho_dir()
                stl = pasta / "caixa.stl"
                escrever_stl(caixa_malha(20, 12, 10), stl)
                sha = _sha_file(stl)
                plano = svc_div.planear({
                    "trabalho_id": tid, "bico_mm": "0.4", "objetivo": "funcional",
                    "impressora": "Anycubic Kobra S1 Max", "eixo": "x", "posicao_mm": 10,
                    "conectores": {"ativo": True, "numero": 2, "diametro_mm": 3.0, "folga_mm": 0.2, "profundidade_mm": 2.0},
                    "suporte_variante": "sem_suportes",
                })
                self.assertEqual(plano["estado"], "planeado")
                self.assertTrue(plano["pode_aplicar"])
                self.assertEqual(_sha_file(stl), sha)
                self.assertFalse((dados / "saidas").exists())
                with self.assertRaises(ErroPreparacao) as ctx:
                    svc_div.aplicar_divisao({"divisao_id": plano["divisao_id"], "confirmado": False,
                                             "sha256_plano": plano["sha256_plano"]})
                self.assertEqual(ctx.exception.codigo, "confirmacao-em-falta")
                with self.assertRaises(ErroPreparacao) as ctx:
                    svc_div.aplicar_divisao({"divisao_id": plano["divisao_id"], "confirmado": True,
                                             "sha256_plano": "0" * 64})
                self.assertEqual(ctx.exception.codigo, "confirmacao-desatualizada")
                with self.assertRaises(ErroPreparacao) as ctx:
                    svc_div.abrir_parte({"divisao_id": plano["divisao_id"], "parte": 1})
                self.assertEqual(ctx.exception.codigo, "nao-aplicado")
                self.assertFalse((dados / "saidas").exists())
                self.assertEqual(_sha_file(stl), sha)

    def test_planear_multiplos_cortes_confirmacao_sha_e_deteccao_de_torcao(self):
        from servidor import divisao as svc_div
        from servidor import servico

        with tempfile.TemporaryDirectory(prefix="p3mf-svc-multi-") as d:
            dados = Path(d)
            for n in ("slots.json", "regras.yaml", "calibracoes.json"):
                shutil.copy2(RAIZ / "dados-base" / n, dados / n)
            with patch.dict(os.environ, {"PREPARAR3MF_DADOS": str(dados)}):
                servico.guardar_slots(SLOTS_PLA)
                tid, pasta = servico.novo_trabalho_dir()
                stl = pasta / "caixa.stl"
                escrever_stl(caixa_malha(30, 20, 12), stl)
                sha = _sha_file(stl)
                con = {"ativo": True, "preset": "pino_pla", "numero": 1, "profundidade_mm": 2.0}
                plano = svc_div.planear({
                    "trabalho_id": tid, "bico_mm": "0.4", "objetivo": "funcional",
                    "impressora": "Anycubic Kobra S1 Max",
                    "cortes": [
                        {"eixo": "x", "posicao_mm": 10, "conectores": con},
                        {"eixo": "x", "posicao_mm": 20, "conectores": con},
                    ],
                    "suporte_variante": "sem_suportes",
                })
                self.assertEqual(plano["estado"], "planeado")
                self.assertTrue(plano["pode_aplicar"])
                self.assertEqual(len(plano["corte"]["partes"]), 3)
                self.assertTrue(plano["opcoes"]["multiplo"])
                self.assertEqual(len(plano["opcoes"]["cortes"]), 2)
                self.assertTrue(any(p["id"] == "cauda_andorinha_8" for p in plano["opcoes"]["presets_conectores"]))
                self.assertEqual([p["papel_conectores"] for p in plano["corte"]["partes"]],
                                 ["pinos", "misto", "buracos"])
                self.assertEqual(_sha_file(stl), sha)
                self.assertFalse((dados / "saidas").exists())
                with self.assertRaises(ErroPreparacao) as ctx:
                    svc_div.aplicar_divisao({"divisao_id": plano["divisao_id"], "confirmado": False,
                                             "sha256_plano": plano["sha256_plano"]})
                self.assertEqual(ctx.exception.codigo, "confirmacao-em-falta")
                with self.assertRaises(ErroPreparacao) as ctx:
                    svc_div.aplicar_divisao({"divisao_id": plano["divisao_id"], "confirmado": True,
                                             "sha256_plano": "0" * 64})
                self.assertEqual(ctx.exception.codigo, "confirmacao-desatualizada")
                # Plano adulterado (mesmo com SHA novo) não é reprodutível → bloqueado antes de fatiar.
                caminho = dados / "divisoes" / f"{plano['divisao_id']}.json"
                obj = json.loads(caminho.read_text(encoding="utf-8"))
                obj["corte"]["partes"][0]["volume_mm3"] = float(obj["corte"]["partes"][0]["volume_mm3"]) + 123.0
                caminho.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
                with self.assertRaises(ErroPreparacao) as ctx:
                    svc_div.aplicar_divisao({"divisao_id": plano["divisao_id"], "confirmado": True,
                                             "sha256_plano": _sha_file(caminho)})
                self.assertEqual(ctx.exception.codigo, "corte-instavel")
                self.assertEqual(_sha_file(stl), sha)
                self.assertFalse((dados / "saidas").exists())


class PreviewRelatorio(unittest.TestCase):
    @staticmethod
    def _plano(slots=None, cortes=True, ficheiro_stl=None, **extra):
        from servidor import divisao as svc_div
        from servidor import servico

        dados = Path(tempfile.mkdtemp(prefix="p3mf-prev-"))
        for n in ("slots.json", "regras.yaml", "calibracoes.json"):
            shutil.copy2(RAIZ / "dados-base" / n, dados / n)
        env = patch.dict(os.environ, {"PREPARAR3MF_DADOS": str(dados)})
        env.start()
        servico.guardar_slots(slots or SLOTS_PLA)
        tid, pasta = servico.novo_trabalho_dir()
        stl = pasta / (Path(ficheiro_stl).name if ficheiro_stl is not None else "caixa.stl")
        if ficheiro_stl is not None:
            shutil.copy2(ficheiro_stl, stl)
        else:
            escrever_stl(caixa_malha(30, 20, 12), stl)
        sha = _sha_file(stl)
        con = {"ativo": True, "preset": "pino_pla", "numero": 1, "profundidade_mm": 2.0}
        pedido = {
            "trabalho_id": tid, "bico_mm": "0.4", "objetivo": "funcional",
            "impressora": "Anycubic Kobra S1 Max", "suporte_variante": "sem_suportes",
        }
        if cortes:
            pedido["cortes"] = [
                {"eixo": "x", "posicao_mm": 10, "conectores": con},
                {"eixo": "x", "posicao_mm": 20, "conectores": con},
            ]
        else:
            pedido.update({"eixo": "z", "posicao_mm": 10, "conectores": {"ativo": False}})
        pedido.update(extra)
        plano = svc_div.planear(pedido)
        return dados, env, stl, sha, plano

    def test_preview_svg_das_partes_e_encaixes(self):
        from servidor import divisao as svc_div

        dados, env, stl, sha, plano = self._plano()
        try:
            pv = svc_div.preview(plano["divisao_id"])
            self.assertTrue(pv["svg"].startswith("<svg"))
            self.assertIn("<polygon", pv["svg"])
            self.assertIn("<circle", pv["svg"])
            self.assertIn("Parte 1", pv["svg"])
            self.assertNotIn("<script", pv["svg"].lower())
            self.assertNotIn("onload", pv["svg"].lower())
            self.assertEqual(len(pv["partes"]), 3)
            self.assertEqual(len(pv["marcadores"]), 2)
            self.assertEqual(_sha_file(stl), sha)
            self.assertFalse((dados / "saidas").exists())
        finally:
            env.stop()
            shutil.rmtree(dados, ignore_errors=True)

    def test_relatorio_html_e_pdf_com_hashes_perfis_e_checklist(self):
        from servidor import divisao as svc_div

        dados, env, stl, sha, plano = self._plano()
        try:
            html, ct, nome = svc_div.relatorio_preparacao(plano["divisao_id"], "html")
            self.assertIn("text/html", ct)
            self.assertTrue(nome.endswith(".html"))
            self.assertIn("Relatório de preparação", html)
            self.assertIn(plano["sha256_original"], html)
            self.assertIn(plano["sha256_plano"], html)
            self.assertIn("Checklist", html)
            self.assertIn("Perfis", html)
            self.assertIn("Planos de corte", html)
            self.assertIn("@media print", html)
            self.assertIn("<svg", html)
            self.assertNotIn("<script", html.lower())
            self.assertIn("nunca imprime", html.lower())
            pdf, ct2, nome2 = svc_div.relatorio_preparacao(plano["divisao_id"], "pdf")
            self.assertIn("application/pdf", ct2)
            self.assertTrue(nome2.endswith(".pdf"))
            self.assertTrue(pdf.startswith(b"%PDF-1.4"))
            self.assertTrue(pdf.rstrip().endswith(b"%%EOF"))
            self.assertGreaterEqual(pdf.count(b"/Type /Page"), 1)
            self.assertIn(b"Checklist", pdf)
            import re
            m = re.search(rb"startxref\s+(\d+)\s+%%EOF", pdf)
            self.assertIsNotNone(m)
            off = int(m.group(1))
            self.assertEqual(pdf[off:off + 4], b"xref")
            linhas = pdf[off:].split(b"trailer")[0].decode("ascii").splitlines()
            for i, linha in enumerate(linhas[2:], 0):
                partes = linha.split()
                if len(partes) >= 3 and partes[2] == "n":
                    o = int(partes[0])
                    self.assertRegex(pdf[o:o + 30], rb"^%d 0 obj" % i)
            self.assertEqual(_sha_file(stl), sha)
        finally:
            env.stop()
            shutil.rmtree(dados, ignore_errors=True)

    def test_preview_e_relatorio_recusam_original_alterado(self):
        from servidor import divisao as svc_div

        dados, env, stl, sha, plano = self._plano()
        try:
            stl.write_bytes(stl.read_bytes() + b"x")
            for chamada in (lambda: svc_div.preview(plano["divisao_id"]),
                            lambda: svc_div.relatorio_preparacao(plano["divisao_id"], "html")):
                with self.assertRaises(ErroPreparacao) as ctx:
                    chamada()
                self.assertEqual(ctx.exception.codigo, "original-alterado")
        finally:
            env.stop()
            shutil.rmtree(dados, ignore_errors=True)

    def test_relatorio_divisao_pintada_menciona_pintura_e_novas_faces(self):
        from servidor import divisao as svc_div

        slots2 = [
            {"indice": 1, "nome": "preto", "marca": "X", "cor": "#000000", "material": "PLA"},
            {"indice": 2, "nome": "azul", "marca": "X", "cor": "#2855d8", "material": "PETG"},
            {"indice": 3, "nome": "", "marca": "", "cor": "", "material": ""},
            {"indice": 4, "nome": "", "marca": "", "cor": "", "material": ""},
        ]
        pintado = RAIZ / "amostras" / "bambu-multicor-pintado.3mf"
        if not pintado.is_file():
            self.skipTest("amostra pintada ausente")
        dados, env, stl, sha, plano = self._plano(slots=slots2, cortes=False, ficheiro_stl=pintado)
        try:
            self.assertTrue(plano["corte"]["pintura"]["presente"])
            pv = svc_div.preview(plano["divisao_id"])
            self.assertEqual(len(pv["partes"]), 2)
            self.assertIn("<svg", pv["svg"])
            html = svc_div.relatorio_preparacao(plano["divisao_id"], "html")[0]
            self.assertIn("Pintura/multicor", html)
            self.assertIn("novas faces", html)
            self.assertEqual(_sha_file(stl), sha)
        finally:
            env.stop()
            shutil.rmtree(dados, ignore_errors=True)


@unittest.skipUnless(BAMBU_REAL, "Bambu Studio e perfis oficiais BBL não estão instalados")
class BambuStudioReal(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="p3mf-div-bambu-")
        cls.dir = Path(cls.tmp.name)
        cls.dados = cls.dir / "dados"
        cls.dados.mkdir()
        for n in ("slots.json", "regras.yaml", "calibracoes.json"):
            shutil.copy2(RAIZ / "dados-base" / n, cls.dados / n)
        cls.env = patch.dict(os.environ, {"PREPARAR3MF_DADOS": str(cls.dados)})
        cls.env.start()
        from servidor import servico
        servico.guardar_slots(SLOTS_PLA)
        cls.caixa = cls.dir / "caixa.stl"
        escrever_stl(caixa_malha(20, 12, 10), cls.caixa)
        cls.L = cls.dir / "L.stl"
        escrever_stl(prisma_L_malha(), cls.L)

    @classmethod
    def tearDownClass(cls):
        cls.env.stop()
        cls.tmp.cleanup()

    def test_comparacao_real_bambu_a1_04(self):
        diag = diagnosticar_suportes(str(self.L), "0.4", "funcional", impressora="Bambu Lab A1")
        self.assertTrue(diag["volume_impressao"]["disponivel"])
        self.assertEqual(diag["volume_impressao"]["perfil"], "Bambu Lab A1 0.4 nozzle")
        self.assertTrue(diag["suporte_excessivo"])
        sha = _sha_file(self.L)
        res = comparar_suportes(str(self.L), SLOTS_PLA, "0.4", "funcional", impressora="Bambu Lab A1",
                                orientacoes=["o0"], variantes=["sem_suportes", "tree_30", "normal_30"], timeout_s=240)
        self.assertTrue(res["disponivel"], res.get("motivo"))
        self.assertTrue(res["executado"])
        self.assertTrue(res["original_intacto"])
        self.assertEqual(_sha_file(self.L), sha)
        self.assertTrue(res["resultados"])
        self.assertTrue(all(r["ok"] for r in res["resultados"]))
        self.assertIn("Bambu Lab A1", str(res["printer"]))
        self.assertIn("Bambu PLA Basic", str(res["filaments"]))
        self.assertEqual({r["variante"] for r in res["resultados"]}, {"sem_suportes", "tree_30", "normal_30"})
        self.assertTrue(any((r.get("suporte_g") or 0) > 0 for r in res["resultados"]))
        self.assertTrue(any(r.get("recomendada") for r in res["resultados"]))
        self.assertIsNotNone(res["melhor_variante"])

    def test_divisao_real_bambu_a1_corta_prepara_valida_e_exige_confirmacao(self):
        from servidor import divisao as svc_div
        from servidor import servico

        tid, pasta = servico.novo_trabalho_dir()
        stl = pasta / "caixa.stl"
        shutil.copy2(self.caixa, stl)
        sha = _sha_file(stl)
        plano = svc_div.planear({
            "trabalho_id": tid, "bico_mm": "0.4", "objetivo": "funcional",
            "impressora": "Bambu Lab A1", "eixo": "x", "posicao_mm": 10,
            "conectores": {"ativo": True, "numero": 2, "diametro_mm": 3.0, "folga_mm": 0.2, "profundidade_mm": 2.0},
            "suporte_variante": "sem_suportes",
        })
        self.assertEqual(plano["opcoes"]["marca_id"], "bambu")
        self.assertTrue(plano["pode_aplicar"])
        with self.assertRaises(ErroPreparacao):
            svc_div.aplicar_divisao({"divisao_id": plano["divisao_id"], "confirmado": False,
                                     "sha256_plano": plano["sha256_plano"]})
        self.assertEqual(_sha_file(stl), sha)
        res = svc_div.aplicar_divisao({"divisao_id": plano["divisao_id"], "confirmado": True,
                                       "sha256_plano": plano["sha256_plano"]})
        div = res["divisao"]
        self.assertEqual(div["estado"], "aplicado")
        self.assertTrue(div["resumo"]["todas_validadas"])
        self.assertEqual(len(div["partes"]), 2)
        self.assertTrue(Path(div["relatorio"]).is_file())
        self.assertEqual(_sha_file(stl), sha)
        for p in div["partes"]:
            self.assertTrue(p["validacao"]["valido"], p["validacao"])
            self.assertTrue(Path(p["arquivo_3mf"]).is_file())
            self.assertIn("Bambu Lab A1", str(p["validacao"]["fatiamento"].get("printer")))
            self.assertIsNotNone(p["suporte_estimado_gcode"])
            self.assertEqual(p["papel_conectores"] in ("pinos", "buracos"), True)
        self.assertEqual(sorted(p["papel_conectores"] for p in div["partes"]), ["buracos", "pinos"])
        plano_lido = json.loads((Path(div["pasta_saida"]) / "parte_1" / "plano_parte.json").read_text(encoding="utf-8"))
        self.assertEqual(plano_lido["caminho_entrada"], str(Path(div["pasta_saida"]) / "parte_1.stl"))
        rev = svc_div.validar_divisao({"divisao_id": div["divisao_id"]})
        self.assertTrue(rev["divisao"]["resumo"]["todas_validadas"])
        self.assertEqual(_sha_file(stl), sha)

    def test_divisao_real_3mf_pintado_preserva_pintura_gcode_e_config(self):
        from servidor import divisao as svc_div
        from servidor import servico

        slots2 = [
            {"indice": 1, "nome": "preto", "marca": "X", "cor": "#000000", "material": "PLA"},
            {"indice": 2, "nome": "azul", "marca": "X", "cor": "#2855d8", "material": "PETG"},
            {"indice": 3, "nome": "", "marca": "", "cor": "", "material": ""},
            {"indice": 4, "nome": "", "marca": "", "cor": "", "material": ""},
        ]
        with tempfile.TemporaryDirectory(prefix="p3mf-div-pintado-") as d:
            dados = Path(d)
            for n in ("slots.json", "regras.yaml", "calibracoes.json"):
                shutil.copy2(RAIZ / "dados-base" / n, dados / n)
            with patch.dict(os.environ, {"PREPARAR3MF_DADOS": str(dados)}):
                servico.guardar_slots(slots2)
                tid, pasta = servico.novo_trabalho_dir()
                src = RAIZ / "amostras" / "bambu-multicor-pintado.3mf"
                pintado = pasta / "pintado.3mf"
                shutil.copy2(src, pintado)
                sha = _sha_file(pintado)
                plano = svc_div.planear({
                    "trabalho_id": tid, "bico_mm": "0.4", "objetivo": "funcional",
                    "impressora": "Bambu Lab A1", "eixo": "z", "posicao_mm": 10,
                    "conectores": {"ativo": False}, "suporte_variante": "sem_suportes",
                })
                self.assertTrue(plano["pode_aplicar"], plano.get("bloqueios"))
                self.assertTrue(plano["corte"]["pintura"]["presente"])
                self.assertEqual(len(plano["corte"]["partes"]), 2)
                res = svc_div.aplicar_divisao({"divisao_id": plano["divisao_id"], "confirmado": True,
                                               "sha256_plano": plano["sha256_plano"]})
                div = res["divisao"]
                self.assertEqual(div["estado"], "aplicado")
                self.assertEqual(len(div["partes"]), 2)
                self.assertTrue(div["resumo"]["todas_validadas"],
                                [p["validacao"].get("fatiamento") for p in div["partes"]])
                for p in div["partes"]:
                    self.assertTrue(p["pintura_preservada"])
                    self.assertGreater(p["atributos_pintura"], 0)
                    self.assertTrue(p["gcode_personalizado_preservado"])
                    self.assertTrue(p["validacao"]["estrutural"]["ok"], p["validacao"]["estrutural"])
                    self.assertTrue(p["validacao"]["estrutural"]["membros_protegidos_iguais"])
                    hashes = p["validacao"]["estrutural"].get("hashes") or {}
                    self.assertIsNotNone(hashes.get("pintura_antes"))
                    self.assertEqual(hashes.get("pintura_antes"), hashes.get("pintura_depois"))
                    self.assertIn("Bambu Lab A1", str(p["validacao"]["fatiamento"].get("printer")))
                    self.assertTrue(Path(p["arquivo_3mf"]).is_file())
                    self.assertTrue(Path(p["arquivo_3mf_pintado"]).is_file())
                self.assertEqual(_sha_file(pintado), sha)
                rel = json.loads(Path(div["relatorio"]).read_text(encoding="utf-8"))
                self.assertTrue(any("Pintura/multicor preservada" in a for a in rel["avisos"]))
                self.assertTrue(any("G-code personalizado por camada" in a for a in rel["avisos"]))


@unittest.skipUnless(ANYCUBIC_REAL, "Anycubic Slicer Next não está instalado (CLI real)")
class AnycubicSlicerReal(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="p3mf-div-ac-")
        cls.dir = Path(cls.tmp.name)
        cls.dados = cls.dir / "dados"
        cls.dados.mkdir()
        for n in ("slots.json", "regras.yaml", "calibracoes.json"):
            shutil.copy2(RAIZ / "dados-base" / n, cls.dados / n)
        cls.env = patch.dict(os.environ, {"PREPARAR3MF_DADOS": str(cls.dados)})
        cls.env.start()
        from servidor import servico
        servico.guardar_slots(SLOTS_PLA)
        cls.caixa = cls.dir / "caixa.stl"
        escrever_stl(caixa_malha(20, 12, 10), cls.caixa)

    @classmethod
    def tearDownClass(cls):
        cls.env.stop()
        cls.tmp.cleanup()

    def test_anycubic_s1_max_continua_a_planear_cortar_e_fatiar(self):
        from servidor import divisao as svc_div
        from servidor import servico

        vol = volume_impressao("Anycubic Kobra S1 Max", "0.4")
        self.assertTrue(vol["disponivel"])
        self.assertEqual(vol["x_mm"], 350.0)
        tid, pasta = servico.novo_trabalho_dir()
        stl = pasta / "caixa.stl"
        shutil.copy2(self.caixa, stl)
        sha = _sha_file(stl)
        plano = svc_div.planear({
            "trabalho_id": tid, "bico_mm": "0.4", "objetivo": "funcional",
            "impressora": "Anycubic Kobra S1 Max", "eixo": "x", "posicao_mm": 10,
            "conectores": {"ativo": True, "numero": 2, "diametro_mm": 3.0, "folga_mm": 0.2, "profundidade_mm": 2.0},
            "suporte_variante": "sem_suportes",
        })
        self.assertEqual(plano["opcoes"]["marca_id"], "anycubic")
        self.assertTrue(plano["pode_aplicar"])
        res = svc_div.aplicar_divisao({"divisao_id": plano["divisao_id"], "confirmado": True,
                                       "sha256_plano": plano["sha256_plano"]})
        div = res["divisao"]
        self.assertEqual(div["opcoes"]["marca_id"], "anycubic")
        self.assertTrue(div["resumo"]["todas_validadas"], [p["validacao"].get("estrutural", {}).get("erros") for p in div["partes"]])
        for p in div["partes"]:
            self.assertIn("Anycubic Kobra S1 Max", str(p["validacao"]["fatiamento"].get("printer")))
            self.assertTrue(p["validacao"]["valido"])
        self.assertEqual(_sha_file(stl), sha)

    def test_divisao_multipla_tres_partes_com_conectores_e_relatorio(self):
        from servidor import divisao as svc_div
        from servidor import servico

        tid, pasta = servico.novo_trabalho_dir()
        stl = pasta / "caixa_multi.stl"
        escrever_stl(caixa_malha(30, 20, 12), stl)
        sha = _sha_file(stl)
        con = {"ativo": True, "preset": "pino_pla", "numero": 1, "profundidade_mm": 2.0}
        plano = svc_div.planear({
            "trabalho_id": tid, "bico_mm": "0.4", "objetivo": "funcional",
            "impressora": "Anycubic Kobra S1 Max",
            "cortes": [
                {"eixo": "x", "posicao_mm": 10, "conectores": con},
                {"eixo": "x", "posicao_mm": 20, "conectores": con},
            ],
            "suporte_variante": "sem_suportes",
        })
        self.assertTrue(plano["pode_aplicar"])
        self.assertEqual(len(plano["corte"]["partes"]), 3)
        res = svc_div.aplicar_divisao({"divisao_id": plano["divisao_id"], "confirmado": True,
                                       "sha256_plano": plano["sha256_plano"]})
        div = res["divisao"]
        self.assertEqual(div["estado"], "aplicado")
        self.assertEqual(len(div["partes"]), 3)
        self.assertTrue(div["resumo"]["todas_validadas"])
        self.assertEqual([p["papel_conectores"] for p in div["partes"]], ["pinos", "misto", "buracos"])
        for p in div["partes"]:
            self.assertTrue(p["validacao"]["valido"], p["validacao"])
            self.assertTrue(Path(p["arquivo_3mf"]).is_file())
            self.assertTrue(p["validacao"]["estrutural"]["ok"])
            self.assertEqual(_sha_file(Path(p["arquivo_3mf"])), p["arquivo_3mf_sha256"])
        self.assertEqual(_sha_file(stl), sha)
        rel = json.loads(Path(div["relatorio"]).read_text(encoding="utf-8"))
        self.assertEqual(len(rel["corte"]["cortes"]), 2)
        self.assertTrue(rel["corte"]["multiplo"])
        self.assertTrue(rel["original_nao_alterado"])
        self.assertTrue(rel["slicer_profiles_nao_escritos"])
        # abrir exige validação; parte inexistente é recusada sem abrir o slicer
        with self.assertRaises(ErroPreparacao) as ctx:
            svc_div.abrir_parte({"divisao_id": div["divisao_id"], "parte": 4})
        self.assertEqual(ctx.exception.codigo, "parte-invalida")
        rev = svc_div.validar_divisao({"divisao_id": div["divisao_id"]})
        self.assertTrue(rev["divisao"]["resumo"]["todas_validadas"])
        self.assertEqual(_sha_file(stl), sha)


if __name__ == "__main__":
    unittest.main(verbosity=2)
