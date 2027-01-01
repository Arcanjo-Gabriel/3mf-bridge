"""Testes da v0.9.0 Fase 3 — simplificação, reparação de malhas e tabuleiros por cor.

Cobre:
- simplificação por QEM (Python puro): redução por nível, volume preservado,
  malha inválida/pequena recusada, original intacto;
- reparação segura: malha limpa (nada a fazer), faces degeneradas, furo simples,
  orientação invertida, malha que continua inválida (falha fechada);
- reorganização de tabuleiros por cor: agrupamento por extrusor, cabimento na
  mesa, original intacto, uma cor -> sem alteração;
- plano (`propor`) expõe a pré-visualização das operações;
- aplicar/validar pelo serviço (cópia nova, diff e validação estrutural);
- confirmação explícita: operação não pedida no plano falha fechado;
- interface e paridade PT/EN/FR das novas chaves.
"""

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
import xml.etree.ElementTree as ET
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from ambiente import slots_pla_quatro_cores_anycubic, slots_vermelho_azul_anycubic  # noqa: E402
from motor.erros import ErroPreparacao  # noqa: E402

_AMBIENTE = tempfile.TemporaryDirectory(prefix="p3mf-090f3-amb-")
for _n in ("slots.json", "regras.yaml", "calibracoes.json"):
    _o = RAIZ / "dados-base" / _n
    if _o.is_file():
        shutil.copy2(_o, Path(_AMBIENTE.name) / _n)
os.environ["PREPARAR3MF_DADOS"] = _AMBIENTE.name
os.environ["PREPARAR3MF_IGNORAR_SLICER"] = "1"

from motor.malha import Malha, validar_malha, volume_assinado, escrever_stl, ler_stl  # noqa: E402
from motor import malhas_avancado as ma  # noqa: E402
from motor.preparar import propor  # noqa: E402
from servidor import servico  # noqa: E402

WEB = RAIZ / "recursos" / "web"
IMPRESSORA = "Anycubic Kobra S1 Max"
NS = "http://schemas.microsoft.com/3dmanufacturing/core/2015/02"


def _cubo(dx: float = 10.0, dy: float = 10.0, dz: float = 10.0) -> Malha:
    v = [(0, 0, 0), (dx, 0, 0), (dx, dy, 0), (0, dy, 0),
         (0, 0, dz), (dx, 0, dz), (dx, dy, dz), (0, dy, dz)]
    f = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4),
         (1, 2, 6), (1, 6, 5), (2, 3, 7), (2, 7, 6), (3, 0, 4), (3, 4, 7)]
    return Malha(vertices=v, triangulos=f)


def _esfera(nu: int = 32, nv: int = 16, r: float = 15.0) -> Malha:
    """Esfera UV fechada e manifold (orientação validada)."""
    verts = [(0.0, 0.0, r)]
    for j in range(1, nv):
        th = math.pi * j / nv
        for i in range(nu):
            ph = 2 * math.pi * i / nu
            verts.append((r * math.sin(th) * math.cos(ph), r * math.sin(th) * math.sin(ph),
                          r * math.cos(th)))
    verts.append((0.0, 0.0, -r))
    tris: list[tuple[int, int, int]] = []
    idx = lambda j, i: 1 + (j - 1) * nu + (i % nu)  # noqa: E731
    for i in range(nu):
        tris.append((0, idx(1, i), idx(1, i + 1)))
    for j in range(1, nv - 1):
        for i in range(nu):
            a, b, c, d = idx(j, i), idx(j, i + 1), idx(j + 1, i + 1), idx(j + 1, i)
            tris.append((a, c, b))
            tris.append((a, d, c))
    for i in range(nu):
        tris.append((len(verts) - 1, idx(nv - 1, i + 1), idx(nv - 1, i)))
    return Malha(vertices=verts, triangulos=tris)


def _3mf_simples(path: Path, malha: Malha) -> None:
    v = "".join(f'<vertex x="{x:.6f}" y="{y:.6f}" z="{z:.6f}"/>' for x, y, z in malha.vertices)
    t = "".join(f'<triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in malha.triangulos)
    doc = (f'<?xml version="1.0" encoding="UTF-8"?><model unit="millimeter" xmlns="{NS}">'
           f'<resources><object id="1" type="model"><mesh><vertices>{v}</vertices>'
           f'<triangles>{t}</triangles></mesh></object></resources>'
           f'<build><item objectid="1" transform="1 0 0 0 1 0 0 0 1 0 0 0" printable="1"/></build></model>')
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("3D/3dmodel.model", doc)
        z.writestr("Metadata/model_settings.config",
                   '<?xml version="1.0" encoding="UTF-8"?><config><object id="1"/>'
                   '<plate><metadata key="plater_id" value="1"/></plate></config>')
        z.writestr("[Content_Types].xml",
                   '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>')


def _3mf_multicor(path: Path, cores: tuple[str, ...] = ("#FF0000", "#00FF00")) -> None:
    def cubo(oid: int) -> str:
        m = _cubo(10, 20, 10)
        v = "".join(f'<vertex x="{x}" y="{y}" z="{z}"/>' for x, y, z in m.vertices)
        t = "".join(f'<triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in m.triangulos)
        return f'<object id="{oid}" type="model"><mesh><vertices>{v}</vertices><triangles>{t}</triangles></mesh></object>'

    n = len(cores)
    objs = "".join(cubo(i + 1) for i in range(n))
    itens = "".join(
        f'<item objectid="{i + 1}" transform="1 0 0 0 1 0 0 0 1 {50 + i * 100} 50 0" printable="1"/>'
        for i in range(n))
    doc = (f'<?xml version="1.0" encoding="UTF-8"?><model unit="millimeter" xmlns="{NS}">'
           f'<resources>{objs}</resources><build>{itens}</build></model>')
    ms_objs = "".join(f'<object id="{i + 1}"><metadata key="extruder" value="{i + 1}"/></object>'
                      for i in range(n))
    asm = "".join(
        f'<assemble_item object_id="{i + 1}" instance_id="0" '
        f'transform="1 0 0 0 1 0 0 0 1 {50 + i * 100} 50 0" offset="0 0 0"/>'
        for i in range(n))
    ms = ('<?xml version="1.0" encoding="UTF-8"?><config>' + ms_objs +
          '<plate><metadata key="plater_id" value="1"/></plate>'
          '<assemble>' + asm + '</assemble></config>')
    proj = json.dumps({"filament_colour": list(cores),
                       "printable_area": ["0x0", "250x0", "250x250", "0x250"],
                       "printable_height": "250"})
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("3D/3dmodel.model", doc)
        z.writestr("Metadata/model_settings.config", ms)
        z.writestr("Metadata/project_settings.config", proj)
        z.writestr("[Content_Types].xml",
                   '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>')


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


class Simplificacao(unittest.TestCase):
    def test_esfera_valida_e_niveis_reduzem_preservando_volume(self):
        m = _esfera(32, 16)
        self.assertTrue(validar_malha(m)["valida"])
        v0 = abs(volume_assinado(m))
        antes = len(m.triangulos)
        resultados = {}
        for nivel in ("alta", "equilibrada", "leve"):
            nova, rel = ma.simplificar_malha(m, nivel)
            self.assertTrue(rel["ok"], rel.get("motivo"))
            self.assertIsNotNone(nova)
            self.assertTrue(validar_malha(nova)["valida"])
            self.assertLess(len(nova.triangulos), antes)
            self.assertGreaterEqual(rel["volume_ratio"], 0.95)
            self.assertLessEqual(rel["volume_ratio"], 1.05)
            self.assertAlmostEqual(abs(volume_assinado(nova)), v0, delta=v0 * 0.05)
            resultados[nivel] = len(nova.triangulos)
        self.assertGreater(resultados["alta"], resultados["equilibrada"])
        self.assertGreater(resultados["equilibrada"], resultados["leve"])
        # original intacto
        self.assertEqual(len(m.triangulos), antes)

    def test_cubo_pequeno_e_simplificado_em_leve(self):
        m = ler_stl(RAIZ / "amostras" / "cubo.stl")
        nova, rel = ma.simplificar_malha(m, "leve")
        self.assertIsNotNone(nova)
        self.assertTrue(rel["ok"])
        self.assertLess(len(nova.triangulos), len(m.triangulos))
        self.assertTrue(validar_malha(nova)["valida"])

    def test_malha_invalida_recusada_sem_alterar(self):
        m = _cubo()
        aberta = Malha(m.vertices, m.triangulos[:-1])
        nova, rel = ma.simplificar_malha(aberta, "equilibrada")
        self.assertIsNone(nova)
        self.assertNotIn("ok", rel)
        self.assertIn("não é fechada e manifold", rel["motivo"])

    def test_malha_pequena_recusada(self):
        m = _cubo()
        m2 = Malha(m.vertices, m.triangulos[:10])
        nova2, rel2 = ma.simplificar_malha(m2, "leve")
        self.assertIsNone(nova2)
        self.assertTrue(rel2.get("motivo"))

    def test_nivel_desconhecido_falha_fechado(self):
        with self.assertRaises(ErroPreparacao) as ctx:
            ma.simplificar_malha(_cubo(), "turbo")
        self.assertEqual(ctx.exception.codigo, "simplificacao-invalida")

    def test_operacoes_invalidas_falham_fechado(self):
        with self.assertRaises(ErroPreparacao) as ctx:
            ma.normalizar_operacoes({"reparar": "sim"}, {})
        self.assertEqual(ctx.exception.codigo, "operacoes-malha-invalidas")
        with self.assertRaises(ErroPreparacao):
            ma.normalizar_operacoes({"simplificar": "turbo"}, {})
        with self.assertRaises(ErroPreparacao):
            ma.normalizar_operacoes({"reparar": True}, {"reparacao": {"disponivel": False, "motivo": "x"}})


class Reparacao(unittest.TestCase):
    def test_malha_limpa_nao_altera_nada(self):
        m = _cubo()
        nova, rel = ma.reparar_malha(m)
        self.assertIsNone(nova)
        self.assertTrue(rel["limpa"])
        self.assertIn("já está limpa", rel["motivo"])

    def test_remove_face_degenerada(self):
        m = _cubo()
        suja = Malha(m.vertices, m.triangulos + [(0, 1, 2)])
        nova, rel = ma.reparar_malha(suja)
        self.assertIsNotNone(nova)
        self.assertTrue(rel.get("ok"), rel.get("motivo"))
        self.assertGreaterEqual(rel["degeneradas_removidas"], 1)
        self.assertTrue(validar_malha(nova)["valida"])

    def test_fecha_furo_simples(self):
        m = _cubo()
        furada = Malha(m.vertices, m.triangulos[:-1])
        self.assertFalse(validar_malha(furada)["valida"])
        nova, rel = ma.reparar_malha(furada)
        self.assertIsNotNone(nova)
        self.assertTrue(rel.get("ok"), rel.get("motivo"))
        self.assertEqual(rel["furos_preenchidos"], 1)
        self.assertTrue(validar_malha(nova)["valida"])
        self.assertAlmostEqual(abs(volume_assinado(nova)), 1000.0, delta=1e-3)

    def test_corrige_orientacao_invertida(self):
        m = _cubo()
        invertida = Malha(m.vertices, [(a, c, b) for a, b, c in m.triangulos])
        self.assertLess(volume_assinado(invertida), 0)
        nova, rel = ma.reparar_malha(invertida)
        self.assertIsNotNone(nova)
        self.assertTrue(rel.get("ok"), rel.get("motivo"))
        self.assertTrue(rel["normal_invertida_corrigida"])
        self.assertGreater(volume_assinado(nova), 0)

    def test_malha_irreparavel_falha_fechado(self):
        m = _cubo()
        # sem duas faces opostas -> furos de 4 arestas que ficam abertos pode ser reparável;
        # uma malha sem faces utilizáveis é irrecuperável
        vazia = Malha(m.vertices, [])
        nova, rel = ma.reparar_malha(vazia)
        self.assertIsNone(nova)
        self.assertIn("motivo", rel)


class ReorganizacaoPorCor(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="p3mf-090f3-reorg-")
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_duas_cores_em_tabuleiros_separados(self):
        f = self.dir / "multi.3mf"; _3mf_multicor(f)
        antes = _sha(f)
        prev = ma.prever_reorganizacao(f)
        self.assertTrue(prev.get("ok"), prev.get("motivo"))
        self.assertEqual(prev["total_tabuleiros"], 2)
        self.assertEqual(prev["cores_distintas"], 2)
        self.assertEqual([t["cor"] for t in prev["tabuleiros"]], ["#FF0000", "#00FF00"])
        self.assertEqual(prev["mesa"]["largura_mm"], 250.0)
        dest = self.dir / "multi_reorg.3mf"
        res = ma.reorganizar_tabuleiros_por_cor(f, dest)
        self.assertTrue(res.get("ok"), res.get("motivo"))
        self.assertTrue(dest.is_file())
        self.assertEqual(_sha(f), antes)  # original intacto
        with zipfile.ZipFile(dest) as z:
            self.assertIsNone(z.testzip())
            ms = z.read("Metadata/model_settings.config").decode("utf-8")
            self.assertEqual(ms.count("<plate>"), 2)
            # O nome do tabuleiro fica vazio (um plater_name não vazio faz o
            # Anycubic Slicer Next fechar com falha); a cor é a do extrusor.
            self.assertIn('key="plater_name" value=""', ms)
            self.assertNotIn("Cor #FF0000", ms)
            cores = sorted(str(t.get("cor")) for t in res.get("tabuleiros") or [])
            self.assertEqual(cores, ["#00FF00", "#FF0000"])
        aud = ma.auditar_reorganizacao(dest, res)
        self.assertTrue(aud.get("ok"), aud.get("erros"))

    def test_uma_cor_nao_altera(self):
        f = self.dir / "uma.3mf"; _3mf_multicor(f, cores=("#FF0000",))
        prev = ma.prever_reorganizacao(f)
        self.assertFalse(prev.get("ok"))
        self.assertTrue(prev.get("sem_alteracao"))
        dest = self.dir / "x.3mf"
        res = ma.reorganizar_tabuleiros_por_cor(f, dest)
        self.assertFalse(res.get("ok"))
        self.assertFalse(dest.exists())

    def test_preserva_mapeamento_de_filamento_das_placas_originais(self):
        f = self.dir / "multi_map.3mf"; _3mf_multicor(f)
        ms = ('<?xml version="1.0" encoding="UTF-8"?><config>'
              '<object id="1"><metadata key="extruder" value="1"/></object>'
              '<object id="2"><metadata key="extruder" value="2"/></object>'
              '<plate><metadata key="plater_id" value="1"/>'
              '<metadata key="filament_map_mode" value="Auto For Flush"/>'
              '<metadata key="filament_maps" value="1 1"/>'
              '<model_instance><metadata key="object_id" value="1"/>'
              '<metadata key="instance_id" value="0"/><metadata key="identify_id" value="15"/></model_instance>'
              '</plate>'
              '<plate><metadata key="plater_id" value="2"/>'
              '<metadata key="filament_map_mode" value="Auto For Flush"/>'
              '<metadata key="filament_maps" value="1 1"/>'
              '<model_instance><metadata key="object_id" value="2"/>'
              '<metadata key="instance_id" value="0"/><metadata key="identify_id" value="16"/></model_instance>'
              '</plate><assemble/></config>')
        with zipfile.ZipFile(f) as z:
            membros = {n: z.read(n) for n in z.namelist()}
        membros["Metadata/model_settings.config"] = ms.encode("utf-8")
        with zipfile.ZipFile(f, "w", zipfile.ZIP_DEFLATED) as z:
            for n, d in membros.items():
                z.writestr(n, d)
        dest = self.dir / "multi_map_reorg.3mf"
        res = ma.reorganizar_tabuleiros_por_cor(f, dest)
        self.assertTrue(res.get("ok"), res.get("motivo"))
        with zipfile.ZipFile(dest) as z:
            nova = z.read("Metadata/model_settings.config").decode("utf-8")
            raiz = __import__("xml.etree.ElementTree", fromlist=["ElementTree"]).fromstring(nova)
        self.assertEqual(nova.count('key="filament_maps" value="1 1"'), 2)
        self.assertNotIn('key="filament_maps" value="1"/', nova)
        ids = [m.get("value") for m in raiz.iter() if m.get("key") == "identify_id"]
        self.assertEqual(sorted(ids), ["15", "16"])

    def test_nunca_escreve_por_cima_do_original(self):
        f = self.dir / "multi.3mf"; _3mf_multicor(f)
        with self.assertRaises(ErroPreparacao):
            ma.reorganizar_tabuleiros_por_cor(f, f)

    def test_3mf_sem_metadados_nao_reorganiza(self):
        f = self.dir / "sem_ms.3mf"
        with zipfile.ZipFile(f, "w") as z:
            z.writestr("3D/3dmodel.model", "<model xmlns='%s'><resources/><build/></model>" % NS)
        prev = ma.prever_reorganizacao(f)
        self.assertFalse(prev.get("ok"))
        self.assertIn("model_settings", prev.get("motivo") or "")

    def test_tabuleiros_seguem_a_grelha_global_do_slicer(self):
        """Tabuleiros 2+ usam a origem global col*mesa*1.2, -row*mesa*1.2.

        O OrcaSlicer/BambuStudio (PartPlate.cpp, LOGICAL_PART_PLATE_GAP = 1/5)
        posiciona cada tabuleiro com passo mesa x 1.2. TODOS os itens
        (tabuleiro 1 incluido) têm de caber dentro do retângulo
        [origem, origem+mesa] do seu tabuleiro e o <assemble_item> tem de
        espelhar a translação X/Y do <item> de build.
        """
        f = self.dir / "grelha.3mf"; _3mf_multicor(f, cores=("#FF0000", "#00FF00", "#0000FF", "#FFFF00"))
        prev = ma.prever_reorganizacao(f)
        self.assertTrue(prev.get("ok"), prev.get("motivo"))
        self.assertEqual(prev["total_tabuleiros"], 4)
        self.assertEqual(prev["grelha"]["colunas"], 2)  # ceil(sqrt(4))
        self.assertAlmostEqual(prev["grelha"]["passo_x_mm"], 300.0)  # 250 x 1.2
        self.assertAlmostEqual(prev["grelha"]["passo_y_mm"], 300.0)
        offsets = [t["offset_mm"] for t in prev["tabuleiros"]]
        self.assertEqual(offsets, [[0.0, 0.0], [300.0, 0.0], [0.0, -300.0], [300.0, -300.0]])
        dest = self.dir / "grelha_reorg.3mf"
        res = ma.reorganizar_tabuleiros_por_cor(f, dest)
        self.assertTrue(res.get("ok"), res.get("motivo"))
        aud = ma.auditar_reorganizacao(dest, res)
        self.assertTrue(aud.get("ok"), aud.get("erros"))
        # Dentro de cada tabuleiro, todas as peças ficam na área útil [origem, origem+250].
        with zipfile.ZipFile(dest) as z:
            ms = ET.fromstring(z.read("Metadata/model_settings.config"))
            main = ET.fromstring(z.read("3D/3dmodel.model"))
        ns = {"m": NS}
        build = list(main.find("m:build", ns))
        by_oid = {}
        for it in build:
            t = [float(x) for x in it.get("transform").split()]
            by_oid[int(it.get("objectid"))] = (t[9], t[10])
        asm = {}
        for ai in ms.find("assemble"):
            t = [float(x) for x in ai.get("transform").split()]
            asm[int(ai.get("object_id"))] = (t[9], t[10])
        for uid, (bx, by) in by_oid.items():
            self.assertIn(uid, asm)
            self.assertAlmostEqual(asm[uid][0], bx, places=4, msg=f"assemble X do objeto {uid}")
            self.assertAlmostEqual(asm[uid][1], by, places=4, msg=f"assemble Y do objeto {uid}")
            # peça 10x20 mm, canto em (50,50) no tabuleiro 1 de referência
            tab = None
            o = None
            for k, (ox, oy) in enumerate(offsets):
                if 0 <= bx - ox < 250 and 0 <= by - oy < 250:
                    tab = k + 1
                    o = (ox, oy)
            self.assertIsNotNone(tab, f"peça {uid} em ({bx},{by}) fora de qualquer tabuleiro da grelha")
            ox, oy = o
            self.assertLessEqual(bx + 10, ox + 250)
            self.assertLessEqual(by + 20, oy + 250)

    def test_rotacao_dos_itens_e_preservada_na_escrita(self):
        """A matriz 3MF escrita mantém a ordem de linhas (não transpõe a rotação).

        Regressão: a versão anterior serializava a 3x3 transposta e as peças
        rodadas saíam deslocadas para fora da mesa nos tabuleiros 2+.
        """
        f = self.dir / "rodado.3mf"; _3mf_multicor(f, cores=("#FF0000", "#00FF00"))
        with zipfile.ZipFile(f) as z:
            membros = {n: z.read(n) for n in z.namelist()}
        # item 1 rodado 90 graus em Z: (x,y) -> (-y,x); item 2 identidade.
        membros["3D/3dmodel.model"] = membros["3D/3dmodel.model"].replace(
            b'transform="1 0 0 0 1 0 0 0 1 50 50 0"',
            b'transform="0 1 0 -1 0 0 0 0 1 50 50 0"', 1)
        with zipfile.ZipFile(f, "w", zipfile.ZIP_DEFLATED) as z:
            for n, d in membros.items():
                z.writestr(n, d)
        dest = self.dir / "rodado_reorg.3mf"
        res = ma.reorganizar_tabuleiros_por_cor(f, dest)
        self.assertTrue(res.get("ok"), res.get("motivo"))
        aud = ma.auditar_reorganizacao(dest, res)
        self.assertTrue(aud.get("ok"), aud.get("erros"))
        with zipfile.ZipFile(dest) as z:
            main = ET.fromstring(z.read("3D/3dmodel.model"))
        ns = {"m": NS}
        it = next(i for i in main.find("m:build", ns) if i.get("objectid") == "1")
        v = [float(x) for x in it.get("transform").split()]
        self.assertEqual([round(x, 6) for x in v[:9]], [0, 1, 0, -1, 0, 0, 0, 0, 1])


class PlanoEAplicar(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="p3mf-090f3-")
        self.dir = Path(self.tmp.name)
        self._env = os.environ.get("PREPARAR3MF_DADOS")
        for n in ("slots.json", "regras.yaml", "calibracoes.json"):
            shutil.copy2(RAIZ / "dados-base" / n, self.dir / n)
        os.environ["PREPARAR3MF_DADOS"] = str(self.dir)
        os.environ["PREPARAR3MF_IGNORAR_SLICER"] = "1"
        (self.dir / "planos").mkdir(exist_ok=True)
        servico.guardar_slots(slots_pla_quatro_cores_anycubic())

    def tearDown(self):
        if self._env is None:
            os.environ.pop("PREPARAR3MF_DADOS", None)
        else:
            os.environ["PREPARAR3MF_DADOS"] = self._env
        self.tmp.cleanup()

    def _plano_servico(self, f: Path, impressora: str = IMPRESSORA, usar_ia: bool = False) -> dict:
        tid, pasta = servico.novo_trabalho_dir()
        shutil.copy2(f, Path(pasta) / f.name)
        return servico.propor_trabalho(tid, "0.4", "funcional", usar_ia, impressora=impressora)

    def test_plano_stl_expoe_previa_dos_niveis(self):
        f = self.dir / "cubo.stl"
        shutil.copy2(RAIZ / "amostras" / "cubo.stl", f)
        antes = _sha(f)
        plano = self._plano_servico(f)
        self.assertEqual(_sha(f), antes)
        ma_ = plano["malhas_avancado"]
        self.assertTrue(ma_["disponivel"])
        self.assertTrue(ma_["malha"]["valida"])
        self.assertFalse(ma_["reparacao"]["disponivel"])
        self.assertIsNone(ma_.get("reorganizacao"))
        for nivel in ("alta", "equilibrada", "leve"):
            it = ma_["simplificacao"]["niveis"][nivel]
            self.assertTrue(it["disponivel"])
            self.assertLess(it["triangulos_previstos"], it["triangulos_antes"])

    def test_plano_3mf_simples_expoe_simplificacao(self):
        f = self.dir / "esfera.3mf"; _3mf_simples(f, _esfera(32, 16))
        antes = _sha(f)
        plano = self._plano_servico(f)
        self.assertEqual(_sha(f), antes)
        ma_ = plano["malhas_avancado"]
        self.assertTrue(ma_["malha"]["valida"], ma_["malha"].get("erros"))
        self.assertTrue(ma_["simplificacao"]["disponivel"])
        self.assertGreater(ma_["simplificacao"]["niveis"]["equilibrada"]["triangulos_previstos"], 0)

    def test_plano_3mf_multicor_expoe_reorganizacao(self):
        f = self.dir / "multi.3mf"; _3mf_multicor(f)
        servico.guardar_slots(slots_vermelho_azul_anycubic(vazios_com_chaves=True))
        plano = self._plano_servico(f)
        reorg = plano["malhas_avancado"]["reorganizacao"]
        self.assertTrue(reorg["ok"], reorg.get("motivo"))
        self.assertEqual(reorg["total_tabuleiros"], 2)
        self.assertEqual(reorg["cores_distintas"], 2)

    def test_plano_3mf_complexo_nao_simplifica_nem_repara(self):
        f = self.dir / "complexo.3mf"
        _3mf_multicor(f)
        servico.guardar_slots(slots_vermelho_azul_anycubic(vazios_com_chaves=True))
        plano = self._plano_servico(f)
        ma_ = plano["malhas_avancado"]
        self.assertFalse(ma_["reparacao"]["disponivel"])
        self.assertFalse(ma_["simplificacao"]["disponivel"])
        self.assertIn("vários objetos", ma_["simplificacao"]["motivo"])

    def test_operacao_nao_pedida_no_plano_falha_fechado(self):
        f = self.dir / "cubo.stl"
        shutil.copy2(RAIZ / "amostras" / "cubo.stl", f)
        plano = self._plano_servico(f)
        self.assertTrue(plano["pode_aplicar"], plano.get("bloqueios"))
        with self.assertRaises(ErroPreparacao) as ctx:
            servico.aplicar_plano(plano["plano_id"], True, plano["sha256_plano"],
                                  operacoes={"simplificar": "equilibrada"}, reorganizar=True)
        self.assertEqual(ctx.exception.codigo, "reorganizacao-nao-disponivel")
        # nada foi criado
        self.assertFalse((self.dir / "saidas").exists())

    def test_aplicar_stl_simplificado_regista_diff_e_valida(self):
        f = self.dir / "cubo.stl"
        shutil.copy2(RAIZ / "amostras" / "cubo.stl", f)
        antes = _sha(f)
        plano = self._plano_servico(f)
        res = servico.aplicar_plano(plano["plano_id"], True, plano["sha256_plano"],
                                    operacoes={"simplificar": "equilibrada"})
        self.assertEqual(_sha(f), antes)
        novo = res["plano"]
        chaves = {a.get("chave") for a in novo["diff"]["alteracoes"]}
        self.assertIn("malha_simplificacao", chaves)
        reg = novo["malhas_avancado_aplicadas"]
        self.assertEqual(reg["operacoes"], {"reparar": False, "simplificar": "equilibrada"})
        self.assertTrue(reg["resultado"]["alterada"])
        self.assertLess(reg["resultado"]["simplificacao"]["triangulos_depois"],
                        reg["resultado"]["simplificacao"]["triangulos_antes"])
        v = servico.validar_plano(plano["plano_id"])["validacao"]
        self.assertTrue(v["estrutural"]["ok"], v["estrutural"].get("erros"))
        ver = v["estrutural"]["malhas_avancado"]
        self.assertTrue(ver["ok"])
        self.assertEqual(ver["triangulos"]["esperado"], ver["triangulos"]["encontrado"])

    def test_aplicar_3mf_multicor_reorganiza_e_valida(self):
        f = self.dir / "multi.3mf"; _3mf_multicor(f)
        servico.guardar_slots(slots_vermelho_azul_anycubic(vazios_com_chaves=True))
        antes = _sha(f)
        plano = self._plano_servico(f)
        res = servico.aplicar_plano(plano["plano_id"], True, plano["sha256_plano"], reorganizar=True)
        self.assertEqual(_sha(f), antes)
        novo = res["plano"]
        self.assertIn("tabuleiros_reorganizados", {a.get("chave") for a in novo["diff"]["alteracoes"]})
        reg = novo["malhas_avancado_aplicadas"]
        self.assertTrue(reg["reorganizar"])
        self.assertEqual(reg["resultado"]["reorganizacao"]["total_tabuleiros"], 2)
        v = servico.validar_plano(plano["plano_id"])["validacao"]
        self.assertTrue(v["estrutural"]["ok"], v["estrutural"].get("erros"))
        self.assertTrue(v["estrutural"]["malhas_avancado"]["reorganizacao"]["ok"])
        # o original continua com 1 tabuleiro
        with zipfile.ZipFile(f) as z:
            self.assertEqual(z.read("Metadata/model_settings.config").decode("utf-8").count("<plate>"), 1)
        # ficheiro preparado tem 2 tabuleiros
        with zipfile.ZipFile(novo["saida_3mf"]) as z:
            self.assertEqual(z.read("Metadata/model_settings.config").decode("utf-8").count("<plate>"), 2)

    def test_aplicar_3mf_simples_repara_e_simplifica(self):
        f = self.dir / "esfera.3mf"
        _3mf_simples(f, _esfera(32, 16))
        antes = _sha(f)
        plano = self._plano_servico(f)
        res = servico.aplicar_plano(plano["plano_id"], True, plano["sha256_plano"],
                                    operacoes={"simplificar": "leve"})
        self.assertEqual(_sha(f), antes)
        reg = res["plano"]["malhas_avancado_aplicadas"]
        self.assertEqual(reg["operacoes"], {"reparar": False, "simplificar": "leve"})
        self.assertLess(reg["resultado"]["malha"]["depois"]["triangulos"],
                        reg["resultado"]["malha"]["antes"]["triangulos"])
        v = servico.validar_plano(plano["plano_id"])["validacao"]
        self.assertTrue(v["estrutural"]["ok"], v["estrutural"].get("erros"))
        self.assertTrue(v["estrutural"]["malhas_avancado"]["ok"])


class VistaMCP(unittest.TestCase):
    def test_vista_plano_expoe_resumo_das_operacoes_sem_conteudo_bruto(self):
        from servidor import mcp_vista

        plano = {"plano_id": "p1", "sha256_plano": "0" * 64, "tipo": "stl", "pode_aplicar": True,
                 "malhas_avancado": {
                     "disponivel": True,
                     "malha": {"disponivel": True, "triangulos": 136, "valida": True, "degeneradas": 0,
                               "arestas_abertas": 0, "orientacao_invertida": False, "erros": ["texto bruto"]},
                     "reparacao": {"disponivel": False, "motivo": "A malha já está limpa."},
                     "simplificacao": {"disponivel": True, "motivo": None,
                                       "niveis": {"alta": {"disponivel": True, "triangulos_previstos": 82},
                                                  "equilibrada": {"disponivel": True, "triangulos_previstos": 48},
                                                  "leve": {"disponivel": True, "triangulos_previstos": 20}}},
                     "reorganizacao": {"ok": True, "total_tabuleiros": 2, "cores_distintas": 2,
                                       "tabuleiros": [{"plater_id": 1, "cor": "#FF0000", "objetos": 1}]},
                 }}
        vista = mcp_vista.vista_plano(plano)
        ma = vista["malhas_avancado"]
        self.assertEqual(ma["malha"]["triangulos"], 136)
        self.assertTrue(ma["malha"]["valida"])
        self.assertEqual(ma["simplificacao"]["niveis"]["leve"]["triangulos_previstos"], 20)
        self.assertEqual(ma["reorganizacao"]["total_tabuleiros"], 2)
        self.assertEqual(ma["reorganizacao"]["cores_distintas"], 2)
        self.assertNotIn("tabuleiros", ma["reorganizacao"])
        self.assertNotIn("erros", ma["malha"])


class InterfaceETraducoes(unittest.TestCase):
    def _app(self) -> str:
        return (WEB / "app.js").read_text(encoding="utf-8")

    def _textos(self) -> dict:
        cat = (WEB / "idiomas.js").read_text(encoding="utf-8")
        a = cat.index("const TEXTOS = ") + len("const TEXTOS = ")
        b = cat.index(";\n  const REGRAS", a)
        return json.loads(cat[a:b])

    def test_interface_tem_bloco_e_envia_operacoes(self):
        app = self._app()
        for trecho in ("function blocoMalhasAvancado", "revisao-malhas", "malha-reparar",
                       "malha-nivel", "malha-reorg", "malhas_ui_reparar", "malhas_ui_nivel",
                       "malhas_ui_reorganizar", "payloadAplicar.operacoes",
                       "payloadAplicar.reorganizar = true", "blocoMalhasAvancado(plano)"):
            self.assertIn(trecho, app)

    def test_traducoes_tem_as_chaves_novas_em_en_fr_com_paridade(self):
        t = self._textos()
        self.assertEqual(set(t["en"]), set(t["fr"]))
        for chave in ("Geometria e tabuleiros", "A malha está fechada e válida.",
                      "Reparar a malha na cópia nova", "Simplificar a malha na cópia nova:",
                      "Não simplificar (manter a malha original)", "Ver tabuleiros previstos",
                      "Agrupa as peças por cor em tabuleiros separados dentro da mesa da impressora. A disposição original fica intacta; a reorganização só é aplicada à cópia nova."):
            self.assertIn(chave, t["en"], chave)
            self.assertIn(chave, t["fr"], chave)
            self.assertTrue(str(t["en"][chave]).strip())
            self.assertTrue(str(t["fr"][chave]).strip())


if __name__ == "__main__":
    unittest.main()
