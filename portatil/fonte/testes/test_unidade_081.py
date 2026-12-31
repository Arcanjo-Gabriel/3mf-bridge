"""Testes da v0.8.1 — unidade do 3MF e falso aviso «1.0».

Regressão reportada no teste manual do tanque: um 3MF com ``unit="millimeter"``
mostrava o aviso «O 3MF declara a unidade '1.0'...». Causa: ``_geometria_3mf``
guardava só o fator numérico (1.0 para milímetro) e devolvia-o na chave
``unidade``, que o diagnóstico comparava com "millimeter".

Cobrem:
- unit="millimeter", "1.0", "1", vazio/ausente e grafias equivalentes: sem aviso;
- unidade real (inch, centimeter, meter, foot, micron): aviso e conversão para mm;
- unidade/fator desconhecido (por ex. "unit-xyz", "2.0"): aviso e SEM conversão
  nem invenção de escala (valores do ficheiro tal como estão);
- a mensagem nunca mostra o fator '1.0' como nome de unidade;
- leitura com recusa fechada por omissão e tolerância explícita na geometria;
- fixtures reais em milímetro não geram o aviso.
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from ambiente import copiar_dados_base  # noqa: E402

IMPRESSORA = "Anycubic Kobra S1 Max"
FIX = RAIZ / "testes" / "fixtures"

_AMBIENTE = tempfile.TemporaryDirectory(prefix="p3mf-unid081-")
copiar_dados_base(Path(_AMBIENTE.name))
os.environ["PREPARAR3MF_DADOS"] = _AMBIENTE.name
os.environ["PREPARAR3MF_IGNORAR_SLICER"] = "1"

from motor.ajustes_geometria import avisos_do_diagnostico, diagnosticar  # noqa: E402
from motor.analisar import analisar  # noqa: E402
from motor.malha import fator_unidade_3mf  # noqa: E402

_CONTENT_TYPES = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    '<Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>'
    '</Types>'
)
_RELS = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Target="/3D/3dmodel.model" Id="rel0" '
    'Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>'
    '</Relationships>'
)

# Cubo 20 × 20 × 10 (em unidades do modelo), malha fechada e normalizada.
_VERTICES = [(x, y, z) for z in (0.0, 10.0) for x in (0.0, 20.0) for y in (0.0, 20.0)]
_FACES = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4),
          (1, 2, 6), (1, 6, 5), (2, 3, 7), (2, 7, 6), (3, 0, 4), (3, 4, 7)]


def _modelo(unit: str | None) -> str:
    attr = "" if unit is None else f' unit="{unit}"'
    vs = "".join(f'<vertex x="{x}" y="{y}" z="{z}"/>' for x, y, z in _VERTICES)
    ts = "".join(f'<triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in _FACES)
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<model{attr} xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">'
        '<resources><object id="1" type="model" name="cubo">'
        f'<mesh><vertices>{vs}</vertices><triangles>{ts}</triangles></mesh>'
        '</object></resources><build><item objectid="1"/></build></model>'
    )


def _escrever_3mf(path: Path, unit: str | None) -> None:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", _CONTENT_TYPES)
        z.writestr("_rels/.rels", _RELS)
        z.writestr("3D/3dmodel.model", _modelo(unit))


class _Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="p3mf-unid-")
        cls.dir = Path(cls.tmp.name)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def _medir(self, unit: str | None, nome: str | None = None):
        p = self.dir / (nome or f"u-{unit if unit is not None else 'ausente'}.3mf")
        _escrever_3mf(p, unit)
        a = analisar(str(p), [], "0.4", "funcional")
        d = diagnosticar(str(p), a, IMPRESSORA, "0.4")
        avisos = avisos_do_diagnostico(d)
        unidade = [x for x in avisos if x.get("codigo") == "unidade-3mf-nao-milimetro"]
        return a, d, unidade


class UnidadeEquivalenteAMilimetro(_Base):
    def test_milimetro_nao_gera_aviso(self):
        a, d, av = self._medir("millimeter")
        self.assertEqual(a["geometria"]["unidade_3mf"], "millimeter")
        self.assertEqual(av, [])
        self.assertEqual(a["geometria"]["dimensoes_mm"], [20.0, 20.0, 10.0])

    def test_fator_1_0_nao_gera_falso_aviso(self):
        # O caso reportado: unit="1.0" (alguns exportadores escrevem o fator).
        a, d, av = self._medir("1.0")
        self.assertEqual(av, [], "unit='1.0' não pode gerar aviso de unidade")
        self.assertEqual(a["geometria"]["unidade_3mf"], "millimeter")
        self.assertEqual(a["geometria"]["dimensoes_mm"], [20.0, 20.0, 10.0])
        self.assertNotIn("1.0", [x.get("codigo") for x in a.get("avisos", [])])
        self.assertFalse(any("unidade" in str(x.get("codigo")) for x in a.get("avisos", [])))

    def test_1_sem_decimais_e_ausente_ou_vazio_nao_geram_aviso(self):
        for unit in ("1", "", None):
            with self.subTest(unit=unit):
                a, d, av = self._medir(unit)
                self.assertEqual(av, [])
                self.assertEqual(a["geometria"]["unidade_3mf"], "millimeter")
                self.assertEqual(a["geometria"]["dimensoes_mm"], [20.0, 20.0, 10.0])

    def test_a_mensagem_do_aviso_nunca_mostra_1_0_como_unidade(self):
        for unit in ("millimeter", "1.0"):
            a, d, av = self._medir(unit)
            self.assertEqual(av, [])
        # Nenhum aviso do plano fala em unidade '1.0'.
        for aviso in a.get("avisos", []):
            self.assertNotIn("unidade '1.0'", str(aviso.get("mensagem") or ""))

    def test_fixtures_reais_em_milimetro_nao_geram_aviso(self):
        for nome in ("varias-placas.3mf", "seis-cores.3mf", "pintura-costuras-suportes.3mf"):
            caminho = FIX / nome
            if not caminho.is_file():
                continue
            with self.subTest(fixture=nome):
                a = analisar(str(caminho), [], "0.4", "funcional")
                d = diagnosticar(str(caminho), a, IMPRESSORA, "0.4")
                codigos = {x.get("codigo") for x in avisos_do_diagnostico(d)}
                self.assertNotIn("unidade-3mf-nao-milimetro", codigos)
                self.assertEqual(a["geometria"]["unidade_3mf"], "millimeter")


class UnidadesReaisConvertidas(_Base):
    def test_inch_gera_aviso_e_converte_para_mm(self):
        a, d, av = self._medir("inch")
        self.assertEqual(len(av), 1)
        self.assertIn("inch", av[0]["mensagem"])
        self.assertIn("convertidas para milímetros", av[0]["mensagem"])
        self.assertEqual(a["geometria"]["unidade_3mf"], "inch")
        self.assertEqual(a["geometria"]["dimensoes_mm"], [508.0, 508.0, 254.0])
        self.assertEqual(d["dimensoes_mm"], [508.0, 508.0, 254.0])

    def test_outras_unidades_reais_convergem_e_avisam(self):
        for unit, fator in (("centimeter", 10.0), ("meter", 1000.0), ("foot", 304.8), ("micron", 0.001)):
            with self.subTest(unit=unit):
                a, d, av = self._medir(unit)
                self.assertEqual(len(av), 1, unit)
                self.assertIn(unit, av[0]["mensagem"])
                self.assertEqual(a["geometria"]["unidade_3mf"], unit)
                esperado = [round(20.0 * fator, 3), round(20.0 * fator, 3), round(10.0 * fator, 3)]
                self.assertEqual(a["geometria"]["dimensoes_mm"], esperado)

    def test_grafias_equivalentes_sao_reconhecidas(self):
        for unit, esperado, fator in (("millimetre", "millimeter", 1.0), ("centimetre", "centimeter", 10.0),
                                      ("metre", "meter", 1000.0), ("inches", "inch", 25.4), ("feet", "foot", 304.8)):
            with self.subTest(unit=unit):
                p = self.dir / f"g-{unit}.3mf"
                _escrever_3mf(p, unit)
                a = analisar(str(p), [], "0.4", "funcional")
                self.assertEqual(a["geometria"]["unidade_3mf"], esperado)
                dims = a["geometria"]["dimensoes_mm"]
                self.assertEqual(dims[0], round(20.0 * fator, 3))


class UnidadeDesconhecida(_Base):
    def test_valor_desconhecido_avisa_sem_converter_nem_inventar(self):
        a, d, av = self._medir("unit-xyz")
        self.assertEqual(len(av), 1)
        self.assertIn("unit-xyz", av[0]["mensagem"])
        self.assertIn("não é milímetro", av[0]["mensagem"])
        self.assertIn("Não converti nem inventei escala", av[0]["mensagem"])
        self.assertTrue(a["medicoes"]["disponivel"])
        self.assertEqual(a["geometria"]["unidade_3mf"], "unit-xyz")
        # Sem conversão: valores do ficheiro tal como estão.
        self.assertEqual(a["geometria"]["dimensoes_mm"], [20.0, 20.0, 10.0])

    def test_fator_numerico_diferente_de_1_avisa_sem_converter(self):
        a, d, av = self._medir("2.0")
        self.assertEqual(len(av), 1)
        self.assertIn("2.0", av[0]["mensagem"])
        self.assertEqual(a["geometria"]["dimensoes_mm"], [20.0, 20.0, 10.0])

    def test_malha_recusa_por_omissao_e_geometria_tolera(self):
        from xml.etree import ElementTree as ET
        raiz = ET.fromstring(_modelo("unit-xyz"))
        with self.assertRaises(Exception) as cm:
            fator_unidade_3mf(raiz)
        self.assertEqual(getattr(cm.exception, "codigo", ""), "3mf-unidade-nao-suportada")
        u, f = fator_unidade_3mf(raiz, tolerar_desconhecida=True)
        self.assertEqual((u, f), ("unit-xyz", 1.0))

    def test_1_0_equivale_a_milimetro_na_leitura(self):
        from xml.etree import ElementTree as ET
        self.assertEqual(fator_unidade_3mf(ET.fromstring(_modelo("1.0"))), ("millimeter", 1.0))
        self.assertEqual(fator_unidade_3mf(ET.fromstring(_modelo("millimeter"))), ("millimeter", 1.0))
        self.assertEqual(fator_unidade_3mf(ET.fromstring(_modelo("inch"))), ("inch", 25.4))


if __name__ == "__main__":
    unittest.main()