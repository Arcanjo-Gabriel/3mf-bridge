"""Testes de regressão dos achados P2 do ciclo pós-revisão 8 (0.7.1).

Cobrem SEC-02/SEC-03 e MOT-02 a MOT-11. Cada teste fixa o contrato corrigido;
contra a fonte 0.7.1 original os cenários confirmados no relatório
REVISAO-CODIGO-0.7.1.md falham, e depois das correções passam.
"""

from __future__ import annotations

import codecs
import math
import os
import re
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from xml.etree import ElementTree as ET

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from ambiente import preparar_ambiente  # noqa: E402

# Isolamento: nunca usar a pasta de dados nem o HOME reais nos testes.
_TMP_HOME = tempfile.TemporaryDirectory(prefix="p3mf-p2-home-")
os.environ["HOME"] = _TMP_HOME.name
os.environ["DSH_HOME"] = str(Path(_TMP_HOME.name) / "dsh")
_DADOS = preparar_ambiente("p3mf-p2-071-")

from motor.erros import ErroPreparacao  # noqa: E402

NS_3MF = 'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02"'
NS_PROD = 'xmlns:p="http://schemas.microsoft.com/3dmanufacturing/production/2015/06"'
CONTENT_TYPES = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    '<Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>'
    "</Types>"
)
RELS = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Target="/3D/3dmodel.model" Id="rel0" '
    'Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/></Relationships>'
)
XML_DECL = '<?xml version="1.0" encoding="UTF-8"?>'


# ---- utilidades de geometria/3MF -------------------------------------------

def _cubo(lado: float = 2.0):
    v = [(0, 0, 0), (lado, 0, 0), (lado, lado, 0), (0, lado, 0),
         (0, 0, lado), (lado, 0, lado), (lado, lado, lado), (0, lado, lado)]
    f = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4),
         (1, 2, 6), (1, 6, 5), (2, 3, 7), (2, 7, 6), (3, 0, 4), (3, 4, 7)]
    return v, f


def _triplos_cubo(lado: float = 20.0):
    v, f = _cubo(lado)
    return [(v[a], v[b], v[c]) for a, b, c in f]


def _mesh_xml(lado: float = 2.0) -> str:
    v, f = _cubo(lado)
    vertices = "".join(f'<vertex x="{x:g}" y="{y:g}" z="{z:g}"/>' for x, y, z in v)
    triangulos = "".join(f'<triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in f)
    return f"<mesh><vertices>{vertices}</vertices><triangles>{triangulos}</triangles></mesh>"


def _modelo_malha_xml(lado: float = 2.0, unit: str = "millimeter", decl: str = XML_DECL,
                      extra_antes: str = "", object_attrs: str = "", build_transform: str | None = None) -> str:
    transform = f' transform="{build_transform}"' if build_transform else ""
    return (
        f'{decl}{extra_antes}<model unit="{unit}" {NS_3MF}><resources>'
        f'<object id="1" type="model" name="cubo"{object_attrs}>{_mesh_xml(lado)}</object>'
        f'</resources><build><item objectid="1"{transform}/></build></model>'
    )


def _modelo_raiz_componente_xml(unit: str = "millimeter", t_build: str | None = None,
                                t_comp: str | None = None,
                                alvo: str = "/3D/Objects/peca.model") -> str:
    mb = f' transform="{t_build}"' if t_build else ""
    mc = f' transform="{t_comp}"' if t_comp else ""
    return (
        f'{XML_DECL}<model unit="{unit}" {NS_3MF} {NS_PROD}><resources>'
        '<object id="1" type="model" name="composto"><components>'
        f'<component objectid="1" p:path="{alvo}"{mc}/>'
        '</components></object></resources>'
        f'<build><item objectid="1"{mb}/></build></model>'
    )


def _escrever_zip(path: Path, modelos: dict[str, bytes | str], extras: dict[str, bytes | str] | None = None) -> None:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", CONTENT_TYPES)
        z.writestr("_rels/.rels", RELS)
        for nome, dados in modelos.items():
            z.writestr(nome, dados)
        for nome, dados in (extras or {}).items():
            z.writestr(nome, dados)


def _escrever_3mf(path: Path, modelo: str | bytes, unit: str | None = None) -> None:
    if unit is not None:
        modelo = _modelo_malha_xml(unit=unit)
    _escrever_zip(path, {"3D/3dmodel.model": modelo})


def _bBox(tris):
    pts = [p for tri in tris for p in tri]
    return (min(p[0] for p in pts), min(p[1] for p in pts), min(p[2] for p in pts),
            max(p[0] for p in pts), max(p[1] for p in pts), max(p[2] for p in pts))


# ---- SEC-02 ----------------------------------------------------------------

class SEC02EntidadesXML(unittest.TestCase):
    """DTD/ENTITY recusado em todas as codificações e em todos os leitores 3MF."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="p3mf-sec02-")
        cls.base = Path(cls.tmp.name)
        # Corpo sem declaração XML, com referência à entidade interna.
        cls.corpo = (
            f'<model unit="millimeter" {NS_3MF}><resources>'
            f'<object id="1" type="model" name="&bomba;">{_mesh_xml()}</object>'
            '</resources><build><item objectid="1"/></build></model>'
        )
        cls.doctype = '<!DOCTYPE model [<!ENTITY bomba "x">]>'

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def _dados(self, codec: str, decl_encoding: str, prefixo: bytes = b"") -> bytes:
        texto = f'<?xml version="1.0" encoding="{decl_encoding}"?>' + self.doctype + self.corpo
        return prefixo + texto.encode(codec)

    def _variantes(self):
        return [
            ("utf8", self._dados("utf-8", "UTF-8")),
            ("utf8-bom", self._dados("utf-8", "UTF-8", codecs.BOM_UTF8)),
            ("utf16-bom", self._dados("utf-16", "UTF-16")),
            ("utf16-le-bom", codecs.BOM_UTF16_LE + self._dados("utf-16-le", "UTF-16")),
            ("utf16-be-bom", codecs.BOM_UTF16_BE + self._dados("utf-16-be", "UTF-16")),
            ("utf16-le-sem-bom", self._dados("utf-16-le", "UTF-16LE")),
            ("utf16-be-sem-bom", self._dados("utf-16-be", "UTF-16BE")),
            ("utf32-bom", self._dados("utf-32", "UTF-32")),
            ("utf32-le-bom", codecs.BOM_UTF32_LE + self._dados("utf-32-le", "UTF-32")),
            ("utf32-be-bom", codecs.BOM_UTF32_BE + self._dados("utf-32-be", "UTF-32")),
            ("utf32-le-sem-bom", self._dados("utf-32-le", "UTF-32LE")),
            ("utf32-be-sem-bom", self._dados("utf-32-be", "UTF-32BE")),
        ]

    def test_validar_xml_recusa_dtd_em_todas_as_codificacoes(self):
        from motor import leitura

        for nome, dados in self._variantes():
            with self.subTest(nome=nome):
                with self.assertRaises(ErroPreparacao) as ctx:
                    leitura.validar_xml(dados, nome)
                self.assertEqual(ctx.exception.codigo, "xml-entidades")

    def test_todos_os_parsers_3mf_recusam_dtd_em_todas_as_codificacoes(self):
        from motor import analisar, malha, pintura3mf, suportes

        for nome, dados in self._variantes():
            caminho = self.base / f"dtd-{nome}.3mf"
            _escrever_zip(caminho, {"3D/3dmodel.model": dados})
            with self.subTest(nome=nome):
                with self.assertRaises(ErroPreparacao) as ctx:
                    analisar.analisar(str(caminho), [], "0.4")
                self.assertEqual(ctx.exception.codigo, "xml-entidades")
                with self.assertRaises(ErroPreparacao) as ctx:
                    pintura3mf.ler_3mf_divisivel(caminho)
                self.assertEqual(ctx.exception.codigo, "xml-entidades")
                with self.assertRaises(ErroPreparacao) as ctx:
                    malha.ler_malha(caminho)
                self.assertEqual(ctx.exception.codigo, "xml-entidades")
                with self.assertRaises(ErroPreparacao) as ctx:
                    suportes.triangulos_3mf(caminho)
                self.assertEqual(ctx.exception.codigo, "xml-entidades")

    def test_dtd_depois_de_2_mb_recusado_mesmo_em_utf16(self):
        from motor import analisar, leitura, malha, pintura3mf, suportes

        # Conteúdo incompressível o suficiente para não ser confundido com ZIP bomba.
        comentario = "<!--" + os.urandom(1_100_000).hex() + "-->"
        texto = (
            '<?xml version="1.0" encoding="UTF-16"?>' + comentario + self.doctype + self.corpo
        )
        dados = codecs.BOM_UTF16_LE + texto.encode("utf-16-le")
        self.assertGreater(len(dados), 4_000_000)
        with self.assertRaises(ErroPreparacao) as ctx:
            leitura.validar_xml(dados, "grande")
        self.assertEqual(ctx.exception.codigo, "xml-entidades")
        caminho = self.base / "dtd-depois-2mb-utf16.3mf"
        _escrever_zip(caminho, {"3D/3dmodel.model": dados})
        for chamada in (
            lambda: analisar.analisar(str(caminho), [], "0.4"),
            lambda: pintura3mf.ler_3mf_divisivel(caminho),
            lambda: malha.ler_malha(caminho),
            lambda: suportes.triangulos_3mf(caminho),
        ):
            with self.assertRaises(ErroPreparacao) as ctx:
                chamada()
            self.assertEqual(ctx.exception.codigo, "xml-entidades")

    def test_limite_de_nos_e_contado_durante_o_parse(self):
        from motor import leitura, limites

        dados = _modelo_malha_xml(lado=2.0, unit="millimeter").encode("utf-8")
        with patch.object(limites, "MAX_NOs_XML", 5):
            with self.assertRaises(ErroPreparacao) as ctx:
                leitura.validar_xml(dados, "modelo")
        self.assertEqual(ctx.exception.codigo, "xml-demasiados-nos")


# ---- SEC-03 ----------------------------------------------------------------

class SEC03ValidacaoLinear(unittest.TestCase):
    """A validação de leques deixa de ser O(k²) e limita triângulos antes."""

    def test_estrela_com_aresta_nao_manifold_aborta_cedo_em_escala_linear(self):
        from motor.malha import Malha, validar_malha

        tempos = {}
        for k in (10_000, 100_000):
            vertices = [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0)] + [
                (float(i), 0.0, 1.0) for i in range(2, k + 2)
            ]
            tris = [(0, 1, i) for i in range(2, k + 2)]
            inicio = time.perf_counter()
            v = validar_malha(Malha(vertices, tris))
            tempos[k] = time.perf_counter() - inicio
            self.assertFalse(v["valida"])
            self.assertEqual(v["arestas_nao_manifold"], 1)
            self.assertLess(tempos[k], 10.0, f"{k} triângulos demorou {tempos[k]:.2f}s")
        # Crescimento linear (100k não pode ser ~100x mais lento que 10k).
        self.assertLess(tempos[100_000], max(1.0, tempos[10_000]) * 30.0)

    def test_limite_de_triangulos_e_aplicado_antes_da_validacao(self):
        from motor import malha as mod_malha
        from motor.malha import normalizar, validar_malha

        v, f = _cubo(20)
        m = normalizar(v, f)
        with patch.object(mod_malha, "MAX_TRIANGULOS", 5):
            res = validar_malha(m)
            self.assertFalse(res["valida"])
            self.assertTrue(any("limite" in e.lower() for e in res["erros"]), res["erros"])
            self.assertEqual(res["triangulos"], len(m.triangulos))
        with patch.object(mod_malha, "MAX_TRIANGULOS", 12):
            self.assertTrue(validar_malha(m)["valida"])

    def test_vertices_com_dois_leques_continuam_a_ser_detetados(self):
        from motor.malha import Malha, validar_malha

        # Dois tetraedros que partilham apenas o vértice 0 (nenhuma aresta).
        verts = [(0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1),
                 (11, 0, 0), (10, 1, 0), (10, 0, 1)]
        faces = [(0, 2, 1), (0, 1, 3), (0, 3, 2), (1, 2, 3),
                 (0, 5, 4), (0, 4, 6), (0, 6, 5), (4, 5, 6)]
        res = validar_malha(Malha(verts, faces))
        self.assertFalse(res["valida"])
        self.assertTrue(res["estanque"])
        self.assertFalse(res["manifold_vertices"])
        self.assertGreaterEqual(res["vertices_nao_manifold"], 1)
        self.assertTrue(any("leque" in e for e in res["erros"]), res["erros"])


# ---- MOT-02 ----------------------------------------------------------------

class MOT02Unidades3MF(unittest.TestCase):
    """Unidades 3MF aplicadas a vértices e translações; mistas recusadas."""

    FATORES = {"millimeter": 1.0, "centimeter": 10.0, "inch": 25.4, "meter": 1000.0}

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="p3mf-mot02-")
        cls.base = Path(cls.tmp.name)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_analisar_aplica_unidade_sem_transformacao(self):
        from motor.analisar import analisar

        for unit, fator in self.FATORES.items():
            with self.subTest(unit=unit):
                p = self.base / f"unidade-{unit}.3mf"
                _escrever_3mf(p, _modelo_malha_xml(lado=2.0, unit=unit))
                r = analisar(str(p), [], "0.4")
                esperado = [round(2.0 * fator, 3)] * 3
                self.assertEqual(r["geometria"]["dimensoes_mm"], esperado)
                self.assertEqual(r["medicoes"]["dimensoes_mm"]["lista"], esperado)

    def test_analisar_aplica_unidade_a_build_e_componente(self):
        from motor.analisar import analisar

        for unit, fator in self.FATORES.items():
            with self.subTest(unit=unit):
                # Malha direta, translação do build em unidades do modelo.
                p = self.base / f"build-{unit}.3mf"
                _escrever_zip(p, {"3D/3dmodel.model": _modelo_malha_xml(
                    lado=2.0, unit=unit, build_transform="1 0 0 0 1 0 0 0 1 10 0 0")})
                r = analisar(str(p), [], "0.4")
                self.assertEqual(r["geometria"]["dimensoes_mm"], [round(2.0 * fator, 3)] * 3)

                # Componente + build: 5 + 10 unidades de translação.
                q = self.base / f"comp-{unit}.3mf"
                _escrever_zip(q, {
                    "3D/3dmodel.model": _modelo_raiz_componente_xml(
                        unit=unit, t_build="1 0 0 0 1 0 0 0 1 10 0 0",
                        t_comp="1 0 0 0 1 0 0 0 1 5 0 0"),
                    "3D/Objects/peca.model": _modelo_malha_xml(lado=2.0, unit=unit),
                })
                rq = analisar(str(q), [], "0.4")
                self.assertEqual(rq["geometria"]["dimensoes_mm"], [round(2.0 * fator, 3)] * 3)

    def test_suportes_triangulos_3mf_aplica_unidade_a_translacoes(self):
        from motor.suportes import triangulos_3mf

        for unit, fator in self.FATORES.items():
            with self.subTest(unit=unit):
                p = self.base / f"sup-{unit}.3mf"
                _escrever_zip(p, {"3D/3dmodel.model": _modelo_malha_xml(
                    lado=2.0, unit=unit, build_transform="1 0 0 0 1 0 0 0 1 10 0 0")})
                bbox = _bBox(triangulos_3mf(p))
                self.assertAlmostEqual(bbox[0], 10.0 * fator, places=3)
                self.assertAlmostEqual(bbox[3], 12.0 * fator, places=3)
                self.assertAlmostEqual(bbox[1], 0.0, places=3)
                self.assertAlmostEqual(bbox[4], 2.0 * fator, places=3)

                q = self.base / f"sup-comp-{unit}.3mf"
                _escrever_zip(q, {
                    "3D/3dmodel.model": _modelo_raiz_componente_xml(
                        unit=unit, t_build="1 0 0 0 1 0 0 0 1 10 0 0",
                        t_comp="1 0 0 0 1 0 0 0 1 5 0 0"),
                    "3D/Objects/peca.model": _modelo_malha_xml(lado=2.0, unit=unit),
                })
                bboxq = _bBox(triangulos_3mf(q))
                self.assertAlmostEqual(bboxq[0], 15.0 * fator, places=3)
                self.assertAlmostEqual(bboxq[3], 17.0 * fator, places=3)

    def test_pintura3mf_e_malha_simples_aplicam_unidade(self):
        from motor.malha import caixa, ler_3mf_simples, ler_malha
        from motor.pintura3mf import ler_3mf_divisivel

        for unit, fator in self.FATORES.items():
            with self.subTest(unit=unit):
                p = self.base / f"div-{unit}.3mf"
                _escrever_zip(p, {"3D/3dmodel.model": _modelo_malha_xml(
                    lado=2.0, unit=unit, build_transform="1 0 0 0 1 0 0 0 1 10 0 0")})
                for leitor in (ler_3mf_divisivel, ler_malha):
                    m, meta = leitor(p)
                    self.assertEqual(meta["unidade"], unit)
                    (x0, _, _), (x1, _, _) = caixa(m)
                    self.assertAlmostEqual(x0, 254.0 if unit == "inch" else 10.0 * fator, places=3)
                    self.assertAlmostEqual(x1, 304.8 if unit == "inch" else 12.0 * fator, places=3)
                ms, metas = ler_3mf_simples(p)
                (x0, _, _), (x1, _, _) = caixa(ms)
                self.assertAlmostEqual(x0, 10.0 * fator, places=3)
                self.assertAlmostEqual(x1, 12.0 * fator, places=3)
                self.assertEqual(metas["unidade"], unit)

    def test_pintura3mf_aplica_unidade_em_componente(self):
        from motor.malha import caixa
        from motor.pintura3mf import ler_3mf_divisivel

        for unit, fator in self.FATORES.items():
            with self.subTest(unit=unit):
                q = self.base / f"div-comp-{unit}.3mf"
                _escrever_zip(q, {
                    "3D/3dmodel.model": _modelo_raiz_componente_xml(
                        unit=unit, t_build="1 0 0 0 1 0 0 0 1 10 0 0",
                        t_comp="1 0 0 0 1 0 0 0 1 5 0 0"),
                    "3D/Objects/peca.model": _modelo_malha_xml(lado=2.0, unit=unit),
                })
                m, _ = ler_3mf_divisivel(q)
                (x0, _, _), (x1, _, _) = caixa(m)
                self.assertAlmostEqual(x0, 15.0 * fator, places=3)
                self.assertAlmostEqual(x1, 17.0 * fator, places=3)

    def test_submodelo_com_unidade_diferente_e_recusado_explicitamente(self):
        from motor import analisar, malha, pintura3mf, suportes

        for raiz, sub in (("centimeter", "inch"), ("millimeter", "meter"), ("inch", "centimeter")):
            with self.subTest(raiz=raiz, sub=sub):
                q = self.base / f"misto-{raiz}-{sub}.3mf"
                _escrever_zip(q, {
                    "3D/3dmodel.model": _modelo_raiz_componente_xml(
                        unit=raiz, t_build="1 0 0 0 1 0 0 0 1 10 0 0",
                        t_comp="1 0 0 0 1 0 0 0 1 5 0 0"),
                    "3D/Objects/peca.model": _modelo_malha_xml(lado=2.0, unit=sub),
                })
                for chamada in (
                    lambda: analisar.analisar(str(q), [], "0.4"),
                    lambda: pintura3mf.ler_3mf_divisivel(q),
                    lambda: malha.ler_malha(q),
                    lambda: suportes.triangulos_3mf(q),
                ):
                    with self.assertRaises(ErroPreparacao) as ctx:
                        chamada()
                    self.assertEqual(ctx.exception.codigo, "3mf-unidades-incompativeis")

    def test_fragmento_escrito_de_3mf_em_polegadas_fica_em_mm(self):
        from motor.malha import caixa
        from motor.pintura3mf import escrever_fragmento_3mf, ler_3mf_divisivel

        origem = self.base / "fragmento-origem-inch.3mf"
        _escrever_zip(origem, {"3D/3dmodel.model": _modelo_malha_xml(
            lado=2.0, unit="inch", build_transform="1 0 0 0 1 0 0 0 1 10 0 0")})
        m, _ = ler_3mf_divisivel(origem)
        self.assertEqual((round(caixa(m)[0][0], 3), round(caixa(m)[1][0], 3)), (254.0, 304.8))
        destino = self.base / "fragmento-destino.3mf"
        escrever_fragmento_3mf(origem, m, destino)
        m2, meta2 = ler_3mf_divisivel(destino)
        self.assertEqual(meta2["unidade"], "millimeter")
        self.assertAlmostEqual(caixa(m2)[0][0], 254.0, places=3)
        self.assertAlmostEqual(caixa(m2)[1][0], 304.8, places=3)
        self.assertAlmostEqual(caixa(m2)[1][1] - caixa(m2)[0][1], 50.8, places=3)


# ---- MOT-03 ----------------------------------------------------------------

class MOT03Tempos(unittest.TestCase):
    def test_texto_tempo_negativo(self):
        from motor.comparacao import _texto_tempo

        casos = {
            -30: "-30s", -65: "-1m 5s", -3600: "-1h 0m 0s", -3665: "-1h 1m 5s",
            0: "0s", 30: "30s", 65: "1m 5s", 3665: "1h 1m 5s", None: "—",
        }
        for valor, esperado in casos.items():
            with self.subTest(valor=valor):
                self.assertEqual(_texto_tempo(valor), esperado)

    def test_segundos_com_dias_e_sinal(self):
        from motor.comparacao import _segundos

        self.assertEqual(_segundos("1d 2h 3m 4s"), 93_784.0)
        self.assertEqual(_segundos("2d"), 172_800.0)
        self.assertEqual(_segundos("9m 4s"), 544.0)
        self.assertEqual(_segundos("-30s"), -30.0)
        self.assertEqual(_segundos("-1h 1m 5s"), -3665.0)
        self.assertEqual(_segundos("1d"), 86_400.0)
        self.assertIsNone(_segundos("sem tempo"))


# ---- MOT-04 / MOT-05 -------------------------------------------------------

class MOT04Saliencia(unittest.TestCase):
    def _cubo_rodado(self, nz: float):
        """Cubo 10×10×10 rodado em X com uma face lateral de normal nz=-nz."""
        ang = math.asin(nz)
        c, s = math.cos(ang), math.sin(ang)
        tris = []
        for a, b, d in _triplos_cubo(10.0):
            tris.append(tuple((x, c * y - s * z, s * y + c * z) for x, y, z in (a, b, d)))
        return tris, c, s

    def test_faces_com_nz_entre_0_5_e_0_contam_em_angulos_altos(self):
        from motor.suportes import _medir_orientacao, rotacoes_orientacao

        ident = rotacoes_orientacao()[0]
        self.assertTrue(ident["identidade"])
        for nz in (0.3, 0.4, 0.5, 0.7, 0.9):
            tris, c, _s = self._cubo_rodado(nz)
            for angulo in (10, 45, 60, 65, 70, 85):
                with self.subTest(nz=nz, angulo=angulo):
                    med = _medir_orientacao(tris, ident, float(angulo))
                    cos_lim = math.cos(math.radians(angulo))
                    esperado = 0.0
                    # Tolerância só para o limiar exato (ex.: nz=0.5 a 60°),
                    # onde o arredondamento de sin/cos decide o <=.
                    if c >= cos_lim - 1e-7:     # face inferior (normal -c)
                        esperado += 100.0
                    if nz >= cos_lim - 1e-7:    # face lateral (normal -nz)
                        esperado += 100.0
                    self.assertAlmostEqual(med["area_saliencia_mm2"], esperado, places=1)

    def test_contacto_da_mesa_nao_e_contado_como_saliencia(self):
        from motor.suportes import _medir_orientacao, rotacoes_orientacao

        ident = rotacoes_orientacao()[0]
        tris = _triplos_cubo(20.0)
        for angulo in (10, 45, 60, 65, 70, 85):
            with self.subTest(angulo=angulo):
                med = _medir_orientacao(tris, ident, float(angulo))
                self.assertEqual(med["area_contacto_mesa_mm2"], 400.0)
                self.assertEqual(med["area_saliencia_mm2"], 0.0)


class MOT05MalhasInvertidas(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="p3mf-mot05-")
        cls.base = Path(cls.tmp.name)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_cubo_normal_e_invertido_tem_o_mesmo_diagnostico(self):
        from motor.malha import Malha, normalizar, validar_malha
        from motor.suportes import _medir_orientacao, rotacoes_orientacao

        v, f = _cubo(20.0)
        normal = normalizar(v, f)
        invertida = Malha(normal.vertices, [(a, c, b) for a, b, c in normal.triangulos])
        self.assertTrue(validar_malha(normal)["valida"])
        self.assertTrue(validar_malha(invertida)["orientacao_invertida"])
        ident = rotacoes_orientacao()[0]
        tris_n = [(normal.vertices[a], normal.vertices[b], normal.vertices[c]) for a, b, c in normal.triangulos]
        tris_i = [(invertida.vertices[a], invertida.vertices[b], invertida.vertices[c]) for a, b, c in invertida.triangulos]
        for angulo in (10, 45, 70, 85):
            with self.subTest(angulo=angulo):
                mn = _medir_orientacao(tris_n, ident, float(angulo))
                mi = _medir_orientacao(tris_i, ident, float(angulo))
                self.assertEqual(mn["area_contacto_mesa_mm2"], 400.0)
                self.assertEqual(mi["area_contacto_mesa_mm2"], 400.0)
                self.assertEqual(mn["area_saliencia_mm2"], 0.0)
                self.assertEqual(mi["area_saliencia_mm2"], 0.0)
                self.assertAlmostEqual(mn["volume_mm3"], 8000.0, places=1)
                self.assertAlmostEqual(mi["volume_mm3"], 8000.0, places=1)

    def test_diagnosticar_suportes_em_stl_normal_e_invertido(self):
        from motor.malha import Malha, escrever_stl, normalizar
        from motor.suportes import diagnosticar_suportes

        v, f = _cubo(20.0)
        m = normalizar(v, f)
        normal = self.base / "normal.stl"
        invertido = self.base / "invertido.stl"
        escrever_stl(m, normal)
        escrever_stl(Malha(m.vertices, [(a, c, b) for a, b, c in m.triangulos]), invertido)
        dn = diagnosticar_suportes(str(normal), "0.4", "funcional", impressora="Anycubic Kobra S1 Max")
        di = diagnosticar_suportes(str(invertido), "0.4", "funcional", impressora="Anycubic Kobra S1 Max")
        for campo in ("area_contacto_mesa_mm2", "area_saliencia_mm2", "percentagem_saliencia", "volume_mm3"):
            self.assertEqual(dn["medicoes_atuais"][campo], di["medicoes_atuais"][campo], campo)
        self.assertEqual(dn["medicoes_atuais"]["area_contacto_mesa_mm2"], 400.0)
        self.assertEqual(dn["medicoes_atuais"]["area_saliencia_mm2"], 0.0)
        self.assertFalse(di["suporte_excessivo"])
        self.assertTrue(di.get("normais_invertidas_corrigidas"))
        self.assertFalse(dn.get("normais_invertidas_corrigidas"))

    def test_comparar_suportes_usa_a_mesma_orientacao_corrigida(self):
        from motor.malha import Malha, escrever_stl, normalizar
        from motor.suportes import comparar_suportes

        v, f = _cubo(20.0)
        m = normalizar(v, f)
        normal = self.base / "cmp-normal.stl"
        invertido = self.base / "cmp-invertido.stl"
        escrever_stl(m, normal)
        escrever_stl(Malha(m.vertices, [(a, c, b) for a, b, c in m.triangulos]), invertido)
        plano = {"pode_aplicar": True, "_interno": {"maquina": "m", "processo": "p", "filamentos": ["f"]}}
        with patch("motor.preparar.propor", return_value=plano), \
             patch("ponte_slicer.cli._novo_store", return_value=SimpleNamespace(exe=None)):
            rn = comparar_suportes(str(normal), [], "0.4", "funcional", impressora="Anycubic Kobra S1 Max")
            ri = comparar_suportes(str(invertido), [], "0.4", "funcional", impressora="Anycubic Kobra S1 Max")
        for campo in ("area_contacto_mesa_mm2", "area_saliencia_mm2", "percentagem_saliencia"):
            self.assertEqual(rn["diagnostico"]["medicoes_atuais"][campo],
                             ri["diagnostico"]["medicoes_atuais"][campo], campo)
            self.assertEqual(ri["diagnostico"]["medicoes_atuais"][campo],
                             400.0 if campo == "area_contacto_mesa_mm2" else 0.0)
        self.assertFalse(rn["disponivel"])
        self.assertFalse(ri["disponivel"])
        self.assertTrue(ri["diagnostico"].get("normais_invertidas_corrigidas"))


# ---- MOT-06 ----------------------------------------------------------------

class MOT06PerfilSemTemperaturaInicial(unittest.TestCase):
    def _recomendar(self, filamento):
        from motor.recomendacoes import recommend_stl

        slots = [{"indice": 1, "nome": "preto", "marca": "Anycubic", "cor": "#000000", "material": "PLA"},
                 {"indice": 2, "nome": "", "marca": "", "cor": "", "material": ""},
                 {"indice": 3, "nome": "", "marca": "", "cor": "", "material": ""},
                 {"indice": 4, "nome": "", "marca": "", "cor": "", "material": ""}]
        proc = {
            "layer_height": ["0.2"], "initial_layer_print_height": ["0.2"],
            "wall_loops": ["2"], "top_shell_layers": ["4"], "bottom_shell_layers": ["3"],
            "sparse_infill_density": ["15%"], "sparse_infill_pattern": ["grid"],
            "outer_wall_speed": ["200"], "inner_wall_speed": ["300"], "initial_layer_speed": ["50"],
            "brim_type": ["auto_brim"], "brim_width": ["5"],
            "enable_support": ["0"], "support_type": ["tree(auto)"],
            "curr_bed_type": ["Textured PEI Plate"],
        }
        maq = {"nozzle_diameter": ["0.4"], "printable_height": ["350"],
               "min_layer_height": ["0.08"], "max_layer_height": ["0.28"],
               "curr_bed_type": ["Textured PEI Plate"]}
        with patch("motor.recomendacoes._suporta", return_value=True), \
             patch("motor.recomendacoes._perfis_para", return_value={
                 "maquina": "Maquina 0.4 nozzle", "processo": "Processo 0.20",
                 "filamento": "Filamento PLA", "material_base": "PLA"}), \
             patch("ponte_slicer.cli.consultar_lote", return_value={
                 "resultados": [maq, proc, filamento],
                 "fonte_perfis": "teste", "slicer_instalado": False,
                 "slicer_versao": "", "origem": "",
             }):
            return recommend_stl("0.4", "funcional", slots)

    def test_perfil_sem_nozzle_temperature_initial_layer_nao_falha(self):
        fil = {
            "nozzle_temperature": ["300"],
            "nozzle_temperature_range_low": ["190"], "nozzle_temperature_range_high": ["230"],
            "filament_type": ["PLA"], "filament_flow_ratio": ["0.98"],
            "filament_max_volumetric_speed": ["15"], "pressure_advance": ["0.034"],
            "textured_plate_temp": ["60"], "textured_plate_temp_initial_layer": ["60"],
            "fan_min_speed": ["20"], "fan_max_speed": ["100"],
        }
        rec = self._recomendar(fil)
        self.assertTrue(rec["disponivel"], rec.get("motivo"))
        self.assertIn("perfil-oficial-inconsistente", {a["codigo"] for a in rec["avisos"]})
        mensagem = " ".join(a["mensagem"] for a in rec["avisos"] if a["codigo"] == "perfil-oficial-inconsistente")
        self.assertIn("300", mensagem)
        self.assertNotIn("None", mensagem)

    def test_perfil_sem_temperatura_inicial_e_dentro_da_faixa_nao_avisa(self):
        fil = {
            "nozzle_temperature": ["220"], "nozzle_temperature_range_low": ["190"],
            "nozzle_temperature_range_high": ["230"],
            "filament_type": ["PLA"], "filament_flow_ratio": ["0.98"],
            "filament_max_volumetric_speed": ["15"], "pressure_advance": ["0.034"],
            "textured_plate_temp": ["60"], "textured_plate_temp_initial_layer": ["60"],
            "fan_min_speed": ["20"], "fan_max_speed": ["100"],
        }
        rec = self._recomendar(fil)
        self.assertTrue(rec["disponivel"], rec.get("motivo"))
        self.assertNotIn("perfil-oficial-inconsistente", {a["codigo"] for a in rec["avisos"]})

    def test_perfil_com_temperatura_inicial_fora_da_faixa_continua_a_avisar(self):
        fil = {
            "nozzle_temperature": ["300"], "nozzle_temperature_initial_layer": ["305"],
            "nozzle_temperature_range_low": ["190"], "nozzle_temperature_range_high": ["230"],
            "filament_type": ["PLA"], "filament_flow_ratio": ["0.98"],
            "filament_max_volumetric_speed": ["15"], "pressure_advance": ["0.034"],
            "textured_plate_temp": ["60"], "textured_plate_temp_initial_layer": ["60"],
            "fan_min_speed": ["20"], "fan_max_speed": ["100"],
        }
        rec = self._recomendar(fil)
        self.assertTrue(rec["disponivel"], rec.get("motivo"))
        self.assertIn("perfil-oficial-inconsistente", {a["codigo"] for a in rec["avisos"]})
        mensagem = " ".join(a["mensagem"] for a in rec["avisos"] if a["codigo"] == "perfil-oficial-inconsistente")
        self.assertIn("300/305", mensagem)


# ---- MOT-07 ----------------------------------------------------------------

class MOT07PreenchimentoMinimo(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.texto_base = (RAIZ / "dados-base" / "regras.yaml").read_text(encoding="utf-8")

    def _texto(self, valor):
        self.assertIn("preenchimento_min_pct: 25", self.texto_base)
        return self.texto_base.replace("preenchimento_min_pct: 25", f"preenchimento_min_pct: {valor}", 1)

    def test_validar_limita_preenchimento_minimo_a_100(self):
        from motor.regras import _validar, ler_yaml

        r = _validar(ler_yaml(self._texto(100)))
        self.assertEqual(r["stl"]["objetivos"]["resistencia"]["preenchimento_min_pct"], 100)
        for valor in ("100.1", "150"):
            with self.subTest(valor=valor):
                with self.assertRaises(ErroPreparacao) as ctx:
                    _validar(ler_yaml(self._texto(valor)))
                self.assertEqual(ctx.exception.codigo, "regras-invalidas")

    def test_guardar_regras_texto_rejeita_acima_de_100_sem_gravar(self):
        from motor.regras import _validar, carregar_regras, ler_yaml
        from servidor import servico

        dados = preparar_ambiente("p3mf-p2-regras-")
        original = (dados / "regras.yaml").read_text(encoding="utf-8")
        for valor in ("100.1", "150"):
            with self.subTest(valor=valor):
                with self.assertRaises(ErroPreparacao) as ctx:
                    servico.guardar_regras_texto(self._texto(valor))
                self.assertEqual(ctx.exception.codigo, "regras-invalidas")
                self.assertEqual((dados / "regras.yaml").read_text(encoding="utf-8"), original)
        res = servico.guardar_regras_texto(self._texto(100))
        self.assertEqual(res["resumo"]["versao"], 1)
        self.assertEqual(carregar_regras()["stl"]["objetivos"]["resistencia"]["preenchimento_min_pct"], 100)
        self.assertEqual(_validar(ler_yaml(self._texto(100)))["stl"]["objetivos"]["resistencia"]["preenchimento_min_pct"], 100)


# ---- MOT-08 ----------------------------------------------------------------

class MOT08STLAscii(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="p3mf-mot08-")
        cls.base = Path(cls.tmp.name)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    STL = (
        "solid peça_azul\n"
        "facet normal 0 0 1\n outer loop\n"
        "  vertex 0 0 0\n  vertex 10 0 0\n  vertex 0 10 0\n"
        " endloop\nendfacet\n"
        "endsolid peça_azul\n"
    )

    def test_analisar_e_malha_aceitam_utf8_latin1_e_bom(self):
        from motor import analisar, malha

        for nome, encoding in (("utf8", "utf-8"), ("latin1", "latin-1"), ("bom", "utf-8-sig")):
            with self.subTest(codificacao=nome):
                p = self.base / f"peca-{nome}.stl"
                p.write_text(self.STL, encoding=encoding)
                m = malha.ler_stl(p)
                self.assertEqual(len(m.triangulos), 1)
                r = analisar._analisar_stl(p, "0.4")
                self.assertTrue(r["valido"])
                self.assertEqual(r["geometria"]["triangulos"], 1)
                r2 = analisar.analisar(str(p), [], "0.4")
                self.assertTrue(r2["valido"])
                self.assertEqual(r2["geometria"]["triangulos"], 1)


# ---- MOT-09 ----------------------------------------------------------------

class MOT09YAMLMalformado(unittest.TestCase):
    CASOS_INVALIDOS = [
        "a:\n  - b: 1\n    - c\n",           # reprodutor do relatório (IndexError antes)
        "a:\n  - b: 1\n    - c: 2\n",        # sequência dentro de um item de mapa
        "a: 'texto sem fecho\n",
        'a: "texto sem fecho\n',
        "a: [1, 2\n",
        "a: {b: 1\n",
        "a: {b: 1, c}\n",
        "a:\n  b: 1\n   c: 2\n",
        "a:\n\tb: 1\n",
        "a:\n  - b: 1\n  c: 2\n",
        "a: [1, 2]]\n",
        "a: 'x' 'y'\n",
        "a:\n  - b: 1\n    - c: 2\n      d: 3\n",
        "a: {b: 1, b: 2}\n",
    ]

    def test_yaml_malformado_devolve_erro_preparacao_nunca_indexerror(self):
        from motor.regras import ler_yaml

        for texto in self.CASOS_INVALIDOS:
            with self.subTest(texto=texto):
                with self.assertRaises(ErroPreparacao) as ctx:
                    ler_yaml(texto)
                self.assertEqual(ctx.exception.codigo, "regras-invalidas")

    def test_yaml_valido_com_listas_mapas_aninhados_e_aspas(self):
        from motor.regras import ler_yaml

        texto = (
            "a:\n"
            "  - b: 1\n"
            "    c: 2\n"
            "  - d:\n"
            "      e: [1, 2, 'três']\n"
            "f: {g: 'x: y', h: \"com \\\"aspas\\\"\"}\n"
            "i:\n"
            "  - 'item: com dois pontos'\n"
        )
        r = ler_yaml(texto)
        self.assertEqual(r["a"][0], {"b": 1, "c": 2})
        self.assertEqual(r["a"][1], {"d": {"e": [1, 2, "três"]}})
        self.assertEqual(r["f"], {"g": "x: y", "h": 'com "aspas"'})
        self.assertEqual(r["i"], ["item: com dois pontos"])


# ---- MOT-10 ----------------------------------------------------------------

class MOT10RelatorioPDF(unittest.TestCase):
    def test_checklist_de_900_itens_sem_truncar_nem_repetir(self):
        from motor.relatorio_prep import pdf_relatorio

        itens = [f"Item {i:04d}" for i in range(1, 901)]
        pdf = pdf_relatorio({
            "titulo": "Teste de checklist longa", "subtitulo": "900 itens",
            "gerado_em": "2026-12-28T00:00:00+00:00", "versao_app": "0.7.1",
            "checklist": itens,
        })
        self.assertTrue(pdf.startswith(b"%PDF-1.4"))
        self.assertTrue(pdf.rstrip().endswith(b"%%EOF"))
        for item in itens:
            with self.subTest(item=item):
                self.assertEqual(pdf.count(item.encode("cp1252")), 1, item)
        m = re.search(rb"/Count (\d+)", pdf)
        self.assertIsNotNone(m)
        self.assertGreaterEqual(int(m.group(1)), 20)
        self.assertEqual(pdf.count(b"/Type /Page "), int(m.group(1)))

    def test_seccao_longa_de_avisos_pagina_todos_os_itens(self):
        from motor.relatorio_prep import pdf_relatorio

        avisos = [f"Aviso {i:04d}: verificacao longa do relatorio" for i in range(1, 1501)]
        pdf = pdf_relatorio({
            "titulo": "Avisos longos", "gerado_em": "2026-12-28T00:00:00+00:00",
            "versao_app": "0.7.1", "avisos": avisos,
        })
        for aviso in avisos:
            with self.subTest(aviso=aviso[:12]):
                self.assertEqual(pdf.count(aviso.encode("cp1252")), 1, aviso)
        m = re.search(rb"/Count (\d+)", pdf)
        self.assertIsNotNone(m)
        self.assertGreaterEqual(int(m.group(1)), 15)


# ---- MOT-11 ----------------------------------------------------------------

class MOT11XMLAtributos(unittest.TestCase):
    def test_nome_com_aspas_e_caracteres_especiais_gera_3mf_valido(self):
        from motor import leitura
        from motor.malha import modelo_3mf_xml, normalizar

        v, f = _cubo(10.0)
        m = normalizar(v, f)
        nome = "peça \"A\" 'B' & <C> não ASCII"
        xml = modelo_3mf_xml(m, nome)
        raiz = leitura.validar_xml(xml.encode("utf-8"))
        obj = next(e for e in raiz.iter() if e.tag.rsplit("}", 1)[-1] == "object")
        self.assertEqual(obj.attrib.get("name"), nome)
        raiz2 = ET.fromstring(xml)
        obj2 = next(e for e in raiz2.iter() if e.tag.rsplit("}", 1)[-1] == "object")
        self.assertEqual(obj2.attrib.get("name"), nome)

    def test_escrever_e_reler_3mf_com_nome_especial(self):
        from motor.malha import escrever_3mf, ler_3mf_simples, normalizar

        v, f = _cubo(10.0)
        m = normalizar(v, f)
        nome = "peça \"A\" 'B' & <C> não ASCII"
        with tempfile.TemporaryDirectory(prefix="p3mf-mot11-") as d:
            p = Path(d) / "especial.3mf"
            escrever_3mf(m, p, nome)
            lida, meta = ler_3mf_simples(p)
            self.assertEqual(meta["objeto"], nome)
            self.assertEqual(len(lida.triangulos), len(m.triangulos))


if __name__ == "__main__":
    unittest.main()
