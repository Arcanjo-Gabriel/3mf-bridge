"""Testes automáticos do motor da Fase 1. Sem rede, sem alterar originais."""

from __future__ import annotations

import json
import struct
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from ambiente import preparar_ambiente  # noqa: E402

preparar_ambiente("p3mf-motor-")

from motor.analisar import analisar  # noqa: E402
from motor.ciede2000 import ciede2000, hex_para_lab  # noqa: E402
from motor.cores import normalizar_cor  # noqa: E402
from motor.erros import ErroPreparacao  # noqa: E402

NS = 'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" xmlns:p="http://schemas.microsoft.com/3dmanufacturing/production/2015/06"'
CONTENT_TYPES = '''<?xml version="1.0" encoding="UTF-8"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>
<Default Extension="config" ContentType="application/xml"/>
</Types>'''
RELS = '''<?xml version="1.0" encoding="UTF-8"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Target="/3D/3dmodel.model" Id="rel0" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>
</Relationships>'''


def mesh(obj_id: int, paint: bool = False, modifier: bool = False) -> str:
    tri0 = '<triangle v1="0" v2="1" v3="2" paint_color="4"/>' if paint else '<triangle v1="0" v2="1" v3="2"/>'
    tri1 = '<triangle v1="0" v2="2" v3="3" paint_color="1" paint_seam="2"/>' if paint else '<triangle v1="0" v2="2" v3="3"/>'
    typ = "modifier" if modifier else "model"
    return (f'<object id="{obj_id}" type="{typ}" name="obj-{obj_id}" pid="2" pindex="0"><mesh><vertices>'
            '<vertex x="0" y="0" z="0"/><vertex x="10" y="0" z="0"/><vertex x="0" y="10" z="0"/><vertex x="0" y="0" z="10"/>'
            f'</vertices><triangles>{tri0}{tri1}</triangles></mesh></object>')


def model_xml(bambu: bool = False) -> str:
    meta = '<metadata name="Application">BambuStudio-02.02.00</metadata>' if bambu else ''
    objs = mesh(1, paint=bambu)
    if bambu:
        objs += mesh(2, paint=True, modifier=True)
        objs += '<object id="3" type="model"><components><component objectid="1" p:path="/3D/Objects/corpo.model"/></components></object>'
    return f'<?xml version="1.0" encoding="UTF-8"?><model unit="millimeter" {NS}>{meta}<resources>{objs}</resources><build><item objectid="1"/></build></model>'


def escrever_3mf(path: Path, ficheiros: dict[str, bytes | str], base: bool = True) -> None:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        if base:
            z.writestr("[Content_Types].xml", CONTENT_TYPES)
            z.writestr("_rels/.rels", RELS)
        if "3D/3dmodel.model" not in ficheiros:
            z.writestr("3D/3dmodel.model", model_xml(False))
        for nome, dados in ficheiros.items():
            z.writestr(nome, dados)


class Ciede2000(unittest.TestCase):
    def test_pares_sharma(self):
        # Sharma et al., Tabela 1: (Lab1, Lab2, ΔE00 esperado)
        casos = [
            ((50.0, 2.6772, -79.7751), (50.0, 0.0, -82.7485), 2.0425),
            ((50.0, 3.1571, -77.2803), (50.0, 0.0, -82.7485), 2.8615),
            ((50.0, 2.8361, -74.0200), (50.0, 0.0, -82.7485), 3.4412),
            ((50.0, -1.3802, -84.2814), (50.0, 0.0, -82.7485), 1.0000),
        ]
        for a, b, esperado in casos:
            self.assertAlmostEqual(ciede2000(a, b), esperado, places=4)

    def test_cor_igual(self):
        self.assertAlmostEqual(ciede2000(hex_para_lab("#c83232"), hex_para_lab("#c83232")), 0, places=9)

    def test_nomes_de_cor_comuns(self):
        self.assertEqual(normalizar_cor("preto"), "#000000")
        self.assertEqual(normalizar_cor("AZUL"), "#0000ff")
        self.assertEqual(normalizar_cor("dourado"), "#ffd700")
        self.assertEqual(normalizar_cor("amarelo"), "#ffff00")
        self.assertEqual(normalizar_cor("azul claro"), "#add8e6")
        self.assertEqual(normalizar_cor("C83232"), "#c83232")
        self.assertEqual(normalizar_cor("#abc"), "#aabbcc")
        self.assertIsNone(normalizar_cor("cor que não existe"))


class Analise3MF(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="dsh3mf-teste-")
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_so_malha(self):
        p = self.dir / "so-malha.3mf"
        escrever_3mf(p, {})
        antes = p.read_bytes()
        r = analisar(str(p))
        self.assertTrue(r["valido"])
        self.assertEqual(r["geometria"]["triangulos"], 2)
        self.assertEqual(r["geometria"]["vertices"], 4)
        self.assertFalse(r["definicoes"]["presentes"])
        self.assertFalse(r["pintura"]["presente"])
        self.assertEqual(r["placas"]["quantidade"], 1)
        self.assertEqual(p.read_bytes(), antes, "A análise nunca pode alterar o original")
        self.assertEqual(analisar(str(p))["hashes"], r["hashes"], "Hashes devem ser determinísticos")

    def test_bambu_multicor_pintado_custom_gcode_e_cores(self):
        p = self.dir / "bambu-multicor.3mf"
        ficheiros = {
            "3D/3dmodel.model": model_xml(True),
            "3D/Objects/corpo.model": model_xml(False),
            "Metadata/project_settings.config": json.dumps({
                "printer_settings_id": "Bambu Lab P1S 0.4 nozzle", "filament_colour": ["#C83232", "#2855D8"],
                "filament_type": ["PLA", "PETG"], "filament_vendor": ["Exemplo", "Exemplo"], "nozzle_diameter": "0.4",
            }),
            "Metadata/model_settings.config": '<config><plate><metadata key="plater_id" value="1"/></plate><plate><metadata key="plater_id" value="2"/></plate></config>',
            # Códigos reais de CustomGCode::Type do BambuStudio/Orca:
            # 1 = PausePrint, 0 = ColorChange, 4 = Custom.
            "Metadata/custom_gcode_per_layer.xml": '<custom_gcodes_per_layer><layer top_z="0.2" type="1" color="" extra="M400 U1"/><layer top_z="1.2" type="0" color="#2855D8" extra=""/><layer top_z="2.2" type="4" color="" extra="G92 E0"/></custom_gcodes_per_layer>',
        }
        with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("[Content_Types].xml", CONTENT_TYPES)
            z.writestr("_rels/.rels", RELS)
            for nome, dados in ficheiros.items():
                z.writestr(nome, dados)
        slots = [
            {"nome": "Vermelho", "cor": "#CC3333", "material": "PLA"},
            {"nome": "Azul", "cor": "#2B59D9", "material": "PETG"},
            {"nome": "", "cor": "", "material": ""}, {"nome": "", "cor": "", "material": ""},
        ]
        r = analisar(str(p), slots)
        self.assertEqual(r["geometria"]["tipos_objeto"], {"model": 3, "modifier": 1})
        self.assertEqual(r["geometria"]["componentes"], 1)
        self.assertEqual(r["pintura"]["atributos"], 6)
        self.assertEqual(r["pintura"]["por_tipo"]["paint_color"], 4)
        self.assertEqual(r["placas"]["quantidade"], 2)
        self.assertEqual(r["gcode_personalizado"]["total"], 3)
        self.assertEqual(r["gcode_personalizado"]["pausas"], 1)
        self.assertEqual(r["gcode_personalizado"]["trocas_cor"], 1)
        self.assertEqual(r["gcode_personalizado"]["trocas_ferramenta"], 0)
        self.assertEqual(r["gcode_personalizado"]["outros"], 1)
        self.assertEqual(r["gcode_personalizado"]["itens"][0]["gcode"], "M400 U1")
        self.assertEqual(len(r["cores"]["correspondencias"]), 2)
        self.assertTrue(all(x["correspondencia_suficiente"] for x in r["cores"]["correspondencias"]))
        self.assertFalse(any(a["codigo"] == "material-diferente" for a in r["avisos"]))
        self.assertTrue(r["hashes"]["geometria_sha256"] and r["hashes"]["pintura_sha256"])

    def test_cores_longe_e_material_diferente(self):
        p = self.dir / "cores.3mf"
        escrever_3mf(p, {"Metadata/project_settings.config": json.dumps({"filament_colour": ["#C83232"], "filament_type": ["PETG"]})})
        r = analisar(str(p), [{"nome": "preto", "cor": "#000000", "material": "PLA"}])
        codigos = {a["codigo"] for a in r["avisos"]}
        self.assertIn("cor-pouco-proxima", codigos)
        self.assertIn("material-diferente", codigos)
        self.assertFalse(r["cores"]["correspondencias"][0]["correspondencia_suficiente"])

    def test_slot_com_nome_de_cor_nao_e_descartado(self):
        p = self.dir / "nomes.3mf"
        escrever_3mf(p, {"Metadata/project_settings.config": json.dumps({"filament_colour": ["#c83232", "#2855d8"], "filament_type": ["PLA", "PLA"]})})
        r = analisar(str(p), [{"nome": "vermelho", "cor": "vermelho", "material": "PLA"}, {"nome": "azul", "cor": "azul", "material": "PLA"}])
        self.assertEqual(r["slots_usados"][0]["cor"], "#ff0000")
        self.assertEqual(r["slots_usados"][1]["cor"], "#0000ff")
        self.assertNotIn("sem-cores-nos-slots", {a["codigo"] for a in r["avisos"]})
        self.assertEqual([x["slot"] for x in r["cores"]["correspondencias"]], [1, 2])

    def test_zip_slip_recusado_sem_extrair(self):
        p = self.dir / "malicioso.3mf"
        escrever_3mf(p, {"../fora.txt": "não devia sair"})
        with self.assertRaises(ErroPreparacao) as cm:
            analisar(str(p))
        self.assertEqual(cm.exception.codigo, "zip-slip")
        self.assertFalse((self.dir.parent / "fora.txt").exists())

    def test_xml_com_entidades_recusado(self):
        p = self.dir / "entidades.3mf"
        escrever_3mf(p, {"3D/3dmodel.model": '<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "boom">]><model/>'})
        with self.assertRaises(ErroPreparacao) as cm:
            analisar(str(p))
        self.assertEqual(cm.exception.codigo, "xml-entidades")

    def test_nao_zip(self):
        p = self.dir / "corrompido.3mf"
        p.write_bytes(b"isto nao e um zip")
        with self.assertRaises(ErroPreparacao) as cm:
            analisar(str(p))
        self.assertEqual(cm.exception.codigo, "zip-invalido")

    def test_xml_malformado(self):
        p = self.dir / "xml-quebrado.3mf"
        escrever_3mf(p, {"Metadata/model_settings.config": "<config><plate></config>"})
        r = analisar(str(p))
        self.assertTrue(r["valido"])  # análise tolera metadados opcionais ilegíveis e avisa
        self.assertTrue(any(a["codigo"] == "placas-ilegiveis" for a in r["avisos"]))


class AnaliseSTL(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="dsh3mf-stl-")
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_stl_binario(self):
        p = self.dir / "cubo.stl"
        h = b"cubo de teste".ljust(80, b"\0")
        tris = [(0, 0, 1, 0, 0, 0, 10, 0, 0, 0, 10, 0, 0), (0, 0, 1, 0, 0, 0, 0, 10, 0, 0, 0, 10, 0)]
        p.write_bytes(h + struct.pack("<I", len(tris)) + b"".join(struct.pack("<12fH", *t) for t in tris))
        r = analisar(str(p))
        self.assertEqual(r["tipo"], "stl")
        self.assertEqual(r["geometria"]["triangulos"], 2)
        self.assertEqual(r["geometria"]["dimensoes_mm"], [10.0, 10.0, 10.0])
        self.assertEqual(r["geometria"]["vertices_unicos_aproximados"], 4)

    def test_stl_ascii(self):
        p = self.dir / "triangulo.stl"
        p.write_text("solid t\nfacet normal 0 0 1\nouter loop\nvertex 0 0 0\nvertex 1 0 0\nvertex 0 1 0\nendloop\nendfacet\nendsolid t\n", encoding="ascii")
        r = analisar(str(p))
        self.assertEqual(r["geometria"]["triangulos"], 1)
        self.assertEqual(r["estrutura"]["codificacao"], "ascii")

    def test_stl_corrompido(self):
        p = self.dir / "ruim.stl"
        p.write_bytes(b"\0" * 80 + struct.pack("<I", 3) + b"poucos bytes")
        with self.assertRaises(ErroPreparacao) as cm:
            analisar(str(p))
        self.assertEqual(cm.exception.codigo, "stl-invalido")

    def _cubo(self):
        p = self.dir / "cubo.stl"
        h = b"cubo de teste".ljust(80, b"\0")
        tris = [(0, 0, 1, 0, 0, 0, 10, 0, 0, 0, 10, 0, 0)]
        p.write_bytes(h + struct.pack("<I", len(tris)) + b"".join(struct.pack("<12fH", *t) for t in tris))
        return p

    def test_recomendacoes_stl_pla_04_funcional(self):
        p = self._cubo()
        r = analisar(str(p), [{"nome": "preto", "cor": "preto", "material": "PLA"}], "0.4", "funcional")
        rec = r["recomendacoes_stl"]
        self.assertTrue(rec["disponivel"], rec.get("motivo"))
        self.assertEqual(rec["material"], "PLA")
        self.assertIn("0.20mm Standard", rec["fonte"]["processo"])
        self.assertIn("Slicer Next", rec["fonte"]["slicer"])
        linhas = {x["chave"]: x for x in rec["linhas"]}
        self.assertEqual(linhas["nozzle_temperature"]["oficial"], 220)
        self.assertEqual(linhas["nozzle_temperature_initial_layer"]["oficial"], 230)
        self.assertEqual(linhas["textured_plate_temp"]["oficial"], 60)
        self.assertEqual(linhas["textured_plate_temp"]["sugerido"], 65)
        self.assertEqual(linhas["filament_max_volumetric_speed"]["oficial"], 15)
        self.assertEqual(linhas["filament_max_volumetric_speed"]["sugerido"], 12)
        self.assertEqual(linhas["wall_loops"]["oficial"], 2)
        self.assertEqual(linhas["wall_loops"]["sugerido"], 4)
        self.assertEqual(linhas["sparse_infill_density"]["sugerido"], 25)
        self.assertTrue(any(l["alterado"] for l in rec["linhas"]))
        self.assertTrue(any("estimativa" in n.lower() for n in rec["notas"]))
        self.assertFalse(r["bloqueios"])

    def test_recomendacoes_stl_por_objetivo(self):
        p = self._cubo()
        slots = [{"nome": "petg", "cor": "preto", "material": "PETG"}]
        dec = analisar(str(p), slots, "0.4", "decorativo")["recomendacoes_stl"]
        rap = analisar(str(p), slots, "0.4", "rapido")["recomendacoes_stl"]
        self.assertTrue(dec["disponivel"] and rap["disponivel"])
        self.assertIn("0.12mm Standard", dec["fonte"]["processo"])
        self.assertIn("0.28mm Standard", rap["fonte"]["processo"])
        self.assertEqual({x["chave"]: x for x in rap["linhas"]}["layer_height"]["oficial"], 0.28)
        self.assertEqual({x["chave"]: x for x in rap["linhas"]}["filament_max_volumetric_speed"]["sugerido"], 10)

    def test_plaper_025_bloqueado_com_passos_e_3mf_continua_analisavel(self):
        p = self._cubo()
        slots = [{"nome": "pla plus", "cor": "preto", "material": "PLA+"}]
        r = analisar(str(p), slots, "0.25", "funcional")
        rec = r["recomendacoes_stl"]
        self.assertFalse(rec["disponivel"])
        self.assertEqual(rec["codigo"], "plaper-025-bloqueado")
        self.assertEqual(r["bloqueios"][0]["codigo"], "plaper-025-bloqueado")
        passos = " ".join(r["bloqueios"][0]["passos_desbloqueio"])
        self.assertIn("Calibração de Temperatura", passos)
        self.assertIn("Calibração de Fluxo", passos)
        # Mesmo bloqueado, o 3MF só-malha continua a ser analisado e o bloqueio aparece.
        p3 = self.dir / "malha.3mf"
        escrever_3mf(p3, {})
        r3 = analisar(str(p3), slots, "0.25", "funcional")
        self.assertTrue(r3["valido"])
        self.assertEqual(r3["geometria"]["triangulos"], 2)
        self.assertEqual(r3["bloqueios"][0]["codigo"], "plaper-025-bloqueado")
        self.assertNotIn("recomendacoes_stl", r3)

    def test_stl_sem_material_nao_inventa_perfil(self):
        p = self._cubo()
        rec = analisar(str(p), [], "0.4", "funcional")["recomendacoes_stl"]
        self.assertFalse(rec["disponivel"])
        self.assertEqual(rec["codigo"], "material-em-falta")

    def test_petg_025_bloqueia_sem_calibracao_e_avisa_incoerencia_com_calibracao(self):
        p = self._cubo()
        rec = analisar(str(p), [{"nome": "petg", "cor": "preto", "material": "PETG"}], "0.25", "funcional")["recomendacoes_stl"]
        self.assertFalse(rec["disponivel"])
        self.assertEqual(rec["codigo"], "petg-025-bloqueado")


class Cli(unittest.TestCase):
    def test_cli_devolve_json(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "m.3mf"
            escrever_3mf(p, {})
            proc = subprocess.run([sys.executable, "-m", "motor"], cwd=str(RAIZ), input=json.dumps({"acao": "analisar", "caminho": str(p)}), text=True, encoding="utf-8", capture_output=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            r = json.loads(proc.stdout)
            self.assertTrue(r["ok"])
            self.assertTrue(r["resultado"]["valido"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
