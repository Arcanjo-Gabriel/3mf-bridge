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
from pathlib import Path
from unittest.mock import patch

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from ambiente import preparar_ambiente  # noqa: E402

preparar_ambiente("p3mf-divisao-")

from motor.divisao import analisar_corte, cortar_malha, normalizar_conectores, planear_corte  # noqa: E402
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

    def test_3mf_simples_cortavel_e_3mf_pintado_bloqueado(self):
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
                with self.assertRaises(ErroPreparacao) as ctx:
                    analisar_corte(str(pintado), "z", 10)
                self.assertIn(ctx.exception.codigo, ("3mf-composto-nao-suportado", "3mf-cores-nao-suportadas"))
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


if __name__ == "__main__":
    unittest.main(verbosity=2)
