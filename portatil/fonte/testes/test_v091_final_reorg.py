"""Testes de regressão v0.9.1 final — torre de preparo, alturas de camada e posições.

Cobrem as causas confirmadas por fatiamento real no Anycubic Slicer Next:
- um ``plater_name`` não vazio faz o slicer fechar com falha; o tabuleiro
  novo tem de ficar com o nome vazio (a cor vive no ``filament_maps``);
- a torre de preparo tem de ser reservada só nos tabuleiros multicor (pintura
  por triângulo ou partes com extrusores diferentes) e a pegada vem das chaves
  reais do perfil/config final, não de um valor inventado;
- num tabuleiro com torre o slicer exige a mesma altura de camada em todas as
  peças; peças multicor com alturas diferentes vão para tabuleiros distintos;
- as caixas da pré-visualização 2D coincidem com a transformação dos itens no
  3MF gerado e com o passo da grelha do slicer (mesa × 1,2);
- a transformação do ``<component>`` é aplicada e a matriz da ``<part>`` em
  ``model_settings.config`` é ignorada (comportamento real do slicer);
- o original nunca é alterado e o resultado é determinístico.
"""

from __future__ import annotations

import hashlib
import json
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

_AMBIENTE = tempfile.TemporaryDirectory(prefix="p3mf-091fin-")
copiar_dados_base(Path(_AMBIENTE.name))
os.environ["PREPARAR3MF_DADOS"] = _AMBIENTE.name
os.environ["PREPARAR3MF_IGNORAR_SLICER"] = "1"

from motor import malhas_avancado as ma  # noqa: E402

NS = "http://schemas.microsoft.com/3dmanufacturing/core/2015/02"


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _3mf_caixas(path: Path, objetos: list[dict], *, cores: tuple[str, ...] = ("#FF0000", "#00FF00"),
                mesa: float = 250.0, cfg_extra: dict | None = None, pintura: dict | None = None) -> None:
    """3MF mínimo com uma caixa inline por objeto.

    Cada objeto: ``id``, ``w``, ``h`` (mm), ``cor`` (extrusor 1-based, opcional),
    ``camada`` (override de ``layer_height``, opcional), ``partes`` (lista de
    extrusores adicionais para simular peças com vários extrusores) e
    ``transform`` (translação inicial, opcional).
    """
    pintura = pintura or {}
    objs_xml = []
    itens_xml = []
    ms_objs = []
    for i, o in enumerate(objetos):
        oid = str(o.get("id", i + 1))
        w = float(o.get("w", 20.0))
        h = float(o.get("h", 20.0))
        dz = 10.0
        v = "".join(f'<vertex x="{x}" y="{y}" z="{z}"/>'
                    for x, y, z in ((0, 0, 0), (w, 0, 0), (w, h, 0), (0, h, 0),
                                    (0, 0, dz), (w, 0, dz), (w, h, dz), (0, h, dz)))
        faces = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4),
                 (1, 2, 6), (1, 6, 5), (2, 3, 7), (2, 7, 6), (3, 0, 4), (3, 4, 7)]
        tris = []
        for k, (a, b, c) in enumerate(faces):
            extra = ' paint_color="4"' if (pintura.get(oid) and k == 0) else ""
            if o.get("suportes"):
                # pintura de suportes: não é cor, não pode marcar o objeto
                # como multicor nem reservar torre de preparo.
                extra += ' paint_supports="8"'
            tris.append(f'<triangle v1="{a}" v2="{b}" v3="{c}"{extra}/>')
        objs_xml.append(f'<object id="{oid}" type="model"><mesh><vertices>{v}</vertices>'
                        f'<triangles>{"".join(tris)}</triangles></mesh></object>')
        tx, ty = o.get("transform", (20.0 + i * 30.0, 20.0))
        itens_xml.append(f'<item objectid="{oid}" transform="1 0 0 0 1 0 0 0 1 {tx} {ty} 0" printable="1"/>')
        corpo = f'<metadata key="extruder" value="{int(o.get("cor", 1))}"/>'
        if o.get("camada"):
            corpo += f'<metadata key="layer_height" value="{o["camada"]}"/>'
        for p in o.get("partes") or []:
            corpo += f'<part id="1"><metadata key="extruder" value="{int(p)}"/></part>'
        ms_objs.append(f'<object id="{oid}">{corpo}</object>')
    doc = (f'<?xml version="1.0" encoding="UTF-8"?><model unit="millimeter" xmlns="{NS}">'
           f'<resources>{"".join(objs_xml)}</resources><build>{"".join(itens_xml)}</build></model>')
    ms = ('<?xml version="1.0" encoding="UTF-8"?><config>' + "".join(ms_objs) +
          '<plate><metadata key="plater_id" value="1"/><metadata key="plater_name" value=""/>'
          '<metadata key="filament_map_mode" value="Auto For Flush"/>'
          '<metadata key="filament_maps" value="1 2"/></plate></config>')
    cfg = {"filament_colour": list(cores),
           "printable_area": [f"0x0", f"{mesa}x0", f"{mesa}x{mesa}", f"0x{mesa}"],
           "printable_height": "250", "layer_height": "0.2"}
    if cfg_extra:
        cfg.update(cfg_extra)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("3D/3dmodel.model", doc)
        z.writestr("Metadata/model_settings.config", ms)
        z.writestr("Metadata/project_settings.config", json.dumps(cfg))
        z.writestr("[Content_Types].xml",
                   '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>')


def _torre(*, largura: str = "35", brim: str = "3", x: str = "60", y: str = "180") -> dict:
    return {"enable_prime_tower": "1", "prime_tower_width": largura,
            "prime_tower_brim_width": brim, "wipe_tower_x": [x], "wipe_tower_y": [y]}


def _caixas_depois(rel: dict) -> list[tuple]:
    saida = []
    for pl in (rel.get("previa") or {}).get("depois") or []:
        for c in pl.get("caixas") or []:
            saida.append((pl["plater_id"], c["objeto"], float(c["x_mm"]), float(c["y_mm"]),
                          float(c["w_mm"]), float(c["h_mm"]), pl.get("torre")))
    return saida


class TorreEPreparo(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="p3mf-091fin-torre-")
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_torre_so_em_tabuleiro_multicor_e_pecas_fora_da_pegada(self):
        f = self.dir / "multi.3mf"
        # Pintado na cor 1, peças grandes para forçar empacotamento à volta da
        # torre; cor 2 monocor (sem torre).
        objetos = [{"id": 1, "w": 60, "h": 60, "cor": 1}, {"id": 2, "w": 60, "h": 60, "cor": 1},
                   {"id": 3, "w": 60, "h": 60, "cor": 1}, {"id": 4, "w": 60, "h": 60, "cor": 1},
                   {"id": 5, "w": 60, "h": 60, "cor": 1}, {"id": 6, "w": 60, "h": 60, "cor": 1},
                   {"id": 7, "w": 30, "h": 30, "cor": 2}]
        _3mf_caixas(f, objetos, pintura={"1": True, "2": True, "3": True}, cfg_extra=_torre(),
                    mesa=250.0)
        rel = ma.prever_reorganizacao(f)
        self.assertTrue(rel.get("ok"), rel.get("motivo"))
        pv = rel["previa"]
        self.assertEqual(pv["margem_mm"], 10.0)
        self.assertTrue(pv["torre"]["ativa"])
        self.assertEqual(pv["torre"]["largura_mm"], 35.0)
        self.assertEqual(pv["torre"]["brim_mm"], 3.0)
        caixas = _caixas_depois(rel)
        self.assertTrue(caixas)
        com_torre = [c for c in caixas if c[6]]
        sem_torre = [c for c in caixas if not c[6]]
        self.assertTrue(com_torre, "a placa pintada devia reservar a torre")
        self.assertTrue(sem_torre, "a placa monocor não devia reservar a torre")
        for c in caixas:
            _pid, _oid, x, y, w, h, torre = c
            self.assertGreaterEqual(x, 10.0 - 1e-6)
            self.assertGreaterEqual(y, 10.0 - 1e-6)
            self.assertLessEqual(x + w, 250.0 - 10.0 + 1e-6)
            self.assertLessEqual(y + h, 250.0 - 10.0 + 1e-6)
            if torre:
                caixa = {"x_mm": x, "y_mm": y, "w_mm": w, "h_mm": h}
                self.assertFalse(ma._retangulos_colidem(caixa, torre, folga=ma.SEPARACAO_SEGURA_MM),
                                 f"peça {c[1]} invade a torre: {c}")
        # a torre usada nas caixas é a do perfil (35/3 em x60,y180)
        torre_esperada = ma._torre_rect(ma._torre_do_projeto(_torre()), 0)
        for c in com_torre:
            self.assertEqual(c[6], torre_esperada)
        # objetos pintados e não pintados ficam em tabuleiros distintos
        pids_pintados = {c[0] for c in com_torre}
        pids_normais = {c[0] for c in sem_torre}
        self.assertFalse(pids_pintados & pids_normais)

    def test_sem_torre_no_perfil_nao_reserva(self):
        f = self.dir / "semtorre.3mf"
        _3mf_caixas(f, [{"id": 1, "w": 30, "h": 30, "cor": 1},
                        {"id": 2, "w": 30, "h": 30, "cor": 2}], pintura={"1": True})
        rel = ma.prever_reorganizacao(f)
        self.assertTrue(rel.get("ok"), rel.get("motivo"))
        self.assertFalse(rel["previa"]["torre"]["ativa"])
        self.assertTrue(all(not c[6] for c in _caixas_depois(rel)))

    def test_peca_maior_que_a_mesa_falha_fechado(self):
        f = self.dir / "grande.3mf"
        _3mf_caixas(f, [{"id": 1, "w": 240, "h": 240, "cor": 1},
                        {"id": 2, "w": 20, "h": 20, "cor": 2}])
        rel = ma.prever_reorganizacao(f)
        self.assertFalse(rel.get("ok"))
        self.assertIn("não cabe na mesa útil", rel.get("motivo", ""))
        dest = self.dir / "grande-reorg.3mf"
        res = ma.reorganizar_tabuleiros_por_cor(f, dest)
        self.assertFalse(res.get("ok"))
        self.assertFalse(dest.exists())

    def test_alturas_de_camada_diferentes_em_multicor_sao_separadas(self):
        f = self.dir / "alturas.3mf"
        _3mf_caixas(f, [{"id": 1, "w": 40, "h": 40, "cor": 1, "camada": "0.08"},
                        {"id": 2, "w": 40, "h": 40, "cor": 1, "camada": "0.2"},
                        {"id": 3, "w": 30, "h": 30, "cor": 2}],
                    pintura={"1": True, "2": True}, cfg_extra=_torre())
        rel = ma.prever_reorganizacao(f)
        self.assertTrue(rel.get("ok"), rel.get("motivo"))
        avisos = rel["previa"]["avisos"]
        self.assertTrue(any(a["codigo"] == "alturas-camada-separadas" for a in avisos), avisos)
        alturas = {pl["altura_camada"]: pl for pl in rel["previa"]["depois"] if pl.get("altura_camada")}
        self.assertEqual(sorted(alturas), ["0.0800|", "0.2000|"])
        self.assertEqual(sorted(len(pl["caixas"]) for pl in alturas.values()), [1, 1])
        for pl in alturas.values():
            self.assertTrue(pl.get("multicor"))
            self.assertIn("torre", pl)
        # tabuleiro monocor (cor 2) não tem altura fixa nem torre
        monocor = [pl for pl in rel["previa"]["depois"] if not pl.get("multicor")]
        self.assertTrue(monocor)
        self.assertTrue(all("torre" not in pl for pl in monocor))

    def test_monocor_com_alturas_mistas_nao_separa_nem_reserva_torre(self):
        f = self.dir / "mono.3mf"
        _3mf_caixas(f, [{"id": 1, "w": 40, "h": 40, "cor": 1, "camada": "0.08"},
                        {"id": 2, "w": 40, "h": 40, "cor": 1, "camada": "0.2"},
                        {"id": 3, "w": 30, "h": 30, "cor": 2}], cfg_extra=_torre())
        rel = ma.prever_reorganizacao(f)
        self.assertTrue(rel.get("ok"), rel.get("motivo"))
        mesma_cor = [pl for pl in rel["previa"]["depois"]
                     if any(c["cor"] == "#FF0000" for c in pl["caixas"])]
        self.assertEqual(len(mesma_cor), 1, "peças monocor da mesma cor não precisam de separar por altura")
        self.assertNotIn("torre", mesma_cor[0])
        self.assertFalse(any(a["codigo"] == "alturas-camada-separadas" for a in rel["previa"]["avisos"]))

    def test_objeto_com_partes_de_varios_extrusores_e_multicor(self):
        f = self.dir / "partes.3mf"
        _3mf_caixas(f, [{"id": 1, "w": 50, "h": 50, "cor": 1, "partes": [2]},
                        {"id": 2, "w": 30, "h": 30, "cor": 1},
                        {"id": 3, "w": 30, "h": 30, "cor": 2}], cfg_extra=_torre())
        rel = ma.prever_reorganizacao(f)
        self.assertTrue(rel.get("ok"), rel.get("motivo"))
        placas_1 = [pl for pl in rel["previa"]["depois"]
                    if any(c["objeto"] == "1" for c in pl["caixas"])]
        self.assertEqual(len(placas_1), 1)
        self.assertTrue(placas_1[0].get("multicor"))
        self.assertIn("torre", placas_1[0])
        # o objeto 2 (mesma cor, monocor) não fica no mesmo tabuleiro que a torre
        placas_2 = [pl for pl in rel["previa"]["depois"]
                    if any(c["objeto"] == "2" for c in pl["caixas"])]
        self.assertNotIn("torre", placas_2[0])
        # a auditoria aceita o tabuleiro da cor base do objeto multicor
        dest = self.dir / "partes-reorg.3mf"
        res = ma.reorganizar_tabuleiros_por_cor(f, dest)
        self.assertTrue(res.get("ok"), res.get("motivo"))
        aud = ma.auditar_reorganizacao(dest, res)
        self.assertTrue(aud.get("ok"), aud.get("erros"))

    def test_pintura_de_suportes_nao_e_confundida_com_multicor(self):
        f = self.dir / "suportes.3mf"
        _3mf_caixas(f, [{"id": 1, "w": 40, "h": 40, "cor": 1, "suportes": True},
                        {"id": 2, "w": 40, "h": 40, "cor": 1},
                        {"id": 3, "w": 30, "h": 30, "cor": 2}], cfg_extra=_torre())
        rel = ma.prever_reorganizacao(f)
        self.assertTrue(rel.get("ok"), rel.get("motivo"))
        # a cor 1 é toda monocor: um só tabuleiro, sem torre, e sem aviso de
        # alturas (paint_supports não é pintura de cor)
        placas_1 = [pl for pl in rel["previa"]["depois"]
                    if any(c["cor"] == "#FF0000" for c in pl["caixas"])]
        self.assertEqual(len(placas_1), 1)
        self.assertNotIn("torre", placas_1[0])
        self.assertFalse(placas_1[0].get("multicor"))
        self.assertEqual(rel["previa"]["avisos"], [])


class EscritaEConfigFinal(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="p3mf-091fin-esc-")
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_plater_name_vazio_e_filament_maps_preservado(self):
        f = self.dir / "esc.3mf"
        _3mf_caixas(f, [{"id": 1, "w": 30, "h": 30, "cor": 1},
                        {"id": 2, "w": 30, "h": 30, "cor": 2}])
        dest = self.dir / "esc-reorg.3mf"
        res = ma.reorganizar_tabuleiros_por_cor(f, dest)
        self.assertTrue(res.get("ok"), res.get("motivo"))
        with zipfile.ZipFile(dest) as z:
            self.assertIsNone(z.testzip())
            ms = z.read("Metadata/model_settings.config").decode("utf-8")
            cfg = json.loads(z.read("Metadata/project_settings.config").decode("utf-8-sig"))
        self.assertNotIn("Cor #", ms)
        self.assertEqual(ms.count('key="plater_name" value=""'), 2)
        self.assertEqual(ms.count("<plate>"), 2)
        self.assertEqual(cfg["filament_colour"], ["#FF0000", "#00FF00"])
        self.assertIn('key="filament_maps"', ms)
        # o original fica intacto
        self.assertTrue(f.is_file())
        self.assertEqual(len(ma._ler_membros_zip(f)), 4)

    def test_config_final_manda_na_mesa_e_na_torre(self):
        f = self.dir / "cfg.3mf"
        _3mf_caixas(f, [{"id": 1, "w": 40, "h": 40, "cor": 1},
                        {"id": 2, "w": 40, "h": 40, "cor": 2}], pintura={"1": True},
                    cfg_extra=_torre(largura="20", brim="0", x="10", y="10"), mesa=250.0)
        cfg_final = {"filament_colour": ["#FF0000", "#00FF00"],
                     "printable_area": ["0x0", "350x0", "350x350", "0x350"],
                     "printable_height": "350", "layer_height": "0.2", **_torre(largura="40", brim="5",
                                                                                  x="200", y="220")}
        rel = ma.prever_reorganizacao(f, config_final=cfg_final)
        self.assertTrue(rel.get("ok"), rel.get("motivo"))
        pv = rel["previa"]
        self.assertEqual(pv["mesa"]["largura_mm"], 350.0)
        self.assertEqual(pv["mesa"]["altura_mm"], 350.0)
        self.assertEqual(pv["torre"]["largura_mm"], 40.0)
        self.assertEqual(pv["torre"]["brim_mm"], 5.0)
        for c in _caixas_depois(rel):
            if c[6]:
                # torre de x200,y220 com brim 5: pegada x=193.3..245.2, y=211.9..237.4
                self.assertEqual(c[6]["x_mm"], round(200 - 5 - 1.7, 3))
                self.assertEqual(c[6]["y_mm"], round(220 - 5 - 3.1, 3))
                caixa = {"x_mm": c[2], "y_mm": c[3], "w_mm": c[4], "h_mm": c[5]}
                self.assertFalse(ma._retangulos_colidem(caixa, c[6], folga=ma.SEPARACAO_SEGURA_MM))
        # sem config_final usa o perfil do próprio original (largura 20, sem brim)
        rel_orig = ma.prever_reorganizacao(f)
        self.assertTrue(rel_orig.get("ok"), rel_orig.get("motivo"))
        self.assertEqual(rel_orig["previa"]["mesa"]["largura_mm"], 250.0)
        self.assertEqual(rel_orig["previa"]["torre"]["largura_mm"], 20.0)
        self.assertEqual(rel_orig["previa"]["torre"]["brim_mm"], 0.0)

    def test_altura_do_projeto_do_config_final_separa_multicor(self):
        f = self.dir / "altcfg.3mf"
        # original diz 0.2; config_final diz 0.28 para peças sem override,
        # e uma pintada tem override 0.08.
        _3mf_caixas(f, [{"id": 1, "w": 40, "h": 40, "cor": 1},
                        {"id": 2, "w": 40, "h": 40, "cor": 1, "camada": "0.08"},
                        {"id": 3, "w": 30, "h": 30, "cor": 2}],
                    pintura={"1": True, "2": True}, cfg_extra=_torre())
        cfg_final = {"filament_colour": ["#FF0000", "#00FF00"],
                     "printable_area": ["0x0", "250x0", "250x250", "0x250"],
                     "layer_height": "0.28", **_torre()}
        rel = ma.prever_reorganizacao(f, config_final=cfg_final)
        self.assertTrue(rel.get("ok"), rel.get("motivo"))
        alturas = sorted(pl["altura_camada"] for pl in rel["previa"]["depois"] if pl.get("altura_camada"))
        self.assertEqual(alturas, ["0.0800|", "0.2800|"])


class GrelhaECoerencia(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="p3mf-091fin-grid-")
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_passos_da_grelha_1_2_e_caixas_dentro_da_mesa(self):
        f = self.dir / "grid.3mf"
        _3mf_caixas(f, [{"id": 1, "w": 40, "h": 40, "cor": 1},
                        {"id": 2, "w": 40, "h": 40, "cor": 2},
                        {"id": 3, "w": 40, "h": 40, "cor": 3}],
                    cores=("#FF0000", "#00FF00", "#0000FF"), mesa=100.0)
        rel = ma.prever_reorganizacao(f)
        self.assertTrue(rel.get("ok"), rel.get("motivo"))
        self.assertEqual(rel["total_tabuleiros"], 3)
        self.assertEqual(rel["grelha"]["colunas"], 2)
        offsets = {t["plater_id"]: tuple(t["offset_mm"]) for t in rel["tabuleiros"]}
        self.assertEqual(offsets[1], (0.0, 0.0))
        self.assertEqual(offsets[2], (120.0, 0.0))
        self.assertEqual(offsets[3], (0.0, -120.0))
        for c in _caixas_depois(rel):
            _pid, _oid, x, y, w, h, _t = c
            self.assertGreaterEqual(x, 10.0 - 1e-6)
            self.assertGreaterEqual(y, 10.0 - 1e-6)
            self.assertLessEqual(x + w, 90.0 + 1e-6)
            self.assertLessEqual(y + h, 90.0 + 1e-6)

    def test_previa_coincide_com_a_transformacao_gravada(self):
        f = self.dir / "coord.3mf"
        objetos = [{"id": i, "w": 25 + i, "h": 15 + i, "cor": 1} for i in range(1, 5)]
        objetos += [{"id": 10, "w": 30, "h": 20, "cor": 2}]
        _3mf_caixas(f, objetos, pintura={"1": True}, cfg_extra=_torre(x="60", y="180"), mesa=250.0)
        dest = self.dir / "coord-reorg.3mf"
        res = ma.reorganizar_tabuleiros_por_cor(f, dest)
        self.assertTrue(res.get("ok"), res.get("motivo"))
        pv = res["previa"]
        offsets = {t["plater_id"]: tuple(t["offset_mm"]) for t in res["tabuleiros"]}
        with zipfile.ZipFile(dest) as z:
            nomes = set(z.namelist())
            membros_info = {i.filename: i for i in z.infolist()}
            objetos_lidos, builds = ma._ler_modelos(z, membros_info)
            ms = ma.leitura.ler_xml_membro(z, membros_info["Metadata/model_settings.config"])
        # mapeia objeto -> placa gravada
        placa_do_obj = {}
        for p in ms.findall("plate"):
            pid = int(next(m.get("value") for m in p.findall("metadata") if m.get("key") == "plater_id"))
            for mi in p.findall("model_instance"):
                oid = str(mi.find("metadata[@key='object_id']").get("value"))
                placa_do_obj[oid] = pid
        self.assertEqual(len(placa_do_obj), len(objetos))
        prev = {}
        for pl in pv["depois"]:
            for c in pl["caixas"]:
                prev[(pl["plater_id"], c["objeto"])] = c
        vistos = set()
        for oid, mt in builds["3D/3dmodel.model"]:
            pid = placa_do_obj[oid]
            ox, oy = offsets[pid]
            b = ma._bbox_objeto(objetos_lidos, nomes, "3D/3dmodel.model", oid, mt)
            self.assertIsNotNone(b)
            c = prev[(pid, oid)]
            self.assertAlmostEqual(b[0][0] - ox, c["x_mm"], places=2)
            self.assertAlmostEqual(b[0][1] - oy, c["y_mm"], places=2)
            self.assertAlmostEqual(b[1][0] - b[0][0], c["w_mm"], places=2)
            self.assertAlmostEqual(b[1][1] - b[0][1], c["h_mm"], places=2)
            vistos.add((pid, oid))
        self.assertEqual(vistos, set(prev))

    def test_original_intacto_e_deterministico(self):
        f = self.dir / "det.3mf"
        _3mf_caixas(f, [{"id": 1, "w": 40, "h": 40, "cor": 1},
                        {"id": 2, "w": 40, "h": 40, "cor": 2}], pintura={"1": True},
                    cfg_extra=_torre())
        antes = _sha(f)
        p1 = ma.prever_reorganizacao(f)
        p2 = ma.prever_reorganizacao(f)
        self.assertEqual(p1, p2)
        self.assertEqual(_sha(f), antes)
        d1 = self.dir / "d1.3mf"
        d2 = self.dir / "d2.3mf"
        r1 = ma.reorganizar_tabuleiros_por_cor(f, d1)
        r2 = ma.reorganizar_tabuleiros_por_cor(f, d2)
        self.assertTrue(r1.get("ok") and r2.get("ok"))
        self.assertEqual(_sha(f), antes)
        self.assertEqual(_sha(d1), _sha(d2))


class TransformacoesEComponentes(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="p3mf-091fin-comp-")
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _3mf_componente(self) -> Path:
        f = self.dir / "comp.3mf"
        parte = (f'<?xml version="1.0" encoding="UTF-8"?><model unit="millimeter" xmlns="{NS}">'
                 '<resources><object id="1" type="model"><mesh><vertices>'
                 '<vertex x="0" y="0" z="0"/><vertex x="10" y="0" z="0"/><vertex x="10" y="10" z="0"/>'
                 '<vertex x="0" y="10" z="0"/><vertex x="0" y="0" z="10"/><vertex x="10" y="0" z="10"/>'
                 '<vertex x="10" y="10" z="10"/><vertex x="0" y="10" z="10"/>'
                 '</vertices><triangles><triangle v1="0" v2="2" v3="1"/><triangle v1="0" v2="3" v3="2"/>'
                 '<triangle v1="4" v2="5" v3="6"/><triangle v1="4" v2="6" v3="7"/>'
                 '<triangle v1="0" v2="1" v3="5"/><triangle v1="0" v2="5" v3="4"/>'
                 '<triangle v1="1" v2="2" v3="6"/><triangle v1="1" v2="6" v3="5"/>'
                 '<triangle v1="2" v2="3" v3="7"/><triangle v1="2" v2="7" v3="6"/>'
                 '<triangle v1="3" v2="0" v3="4"/><triangle v1="3" v2="4" v3="7"/>'
                 '</triangles></mesh></object></resources></model>')
        main = (f'<?xml version="1.0" encoding="UTF-8"?><model unit="millimeter" xmlns="{NS}" '
                'xmlns:p="http://schemas.microsoft.com/3dmanufacturing/production/2015/06">'
                '<resources><object id="100" type="model"><components>'
                '<component p:path="/3D/Objects/parte.model" objectid="1" '
                'transform="1 0 0 0 1 0 0 0 1 40 30 0"/>'
                '</components></object></resources>'
                '<build><item objectid="100" transform="1 0 0 0 1 0 0 0 1 0 0 0" printable="1"/></build></model>')
        ms = ('<?xml version="1.0" encoding="UTF-8"?><config>'
              '<object id="100"><metadata key="extruder" value="1"/>'
              '<part id="1"><metadata key="matrix" value="1 0 0 0 0 1 0 0 0 0 1 0 100 100 0 1"/>'
              '<metadata key="extruder" value="1"/></part></object>'
              '<plate><metadata key="plater_id" value="1"/></plate></config>')
        with zipfile.ZipFile(f, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("3D/3dmodel.model", main)
            z.writestr("3D/Objects/parte.model", parte)
            z.writestr("Metadata/model_settings.config", ms)
            z.writestr("Metadata/project_settings.config", json.dumps({
                "filament_colour": ["#FF0000"], "printable_area": ["0x0", "250x0", "250x250", "0x250"]}))
        return f

    def test_componente_e_aplicado_e_matriz_da_part_e_ignorada(self):
        f = self._3mf_componente()
        with zipfile.ZipFile(f) as z:
            membros_info = {i.filename: i for i in z.infolist()}
            objetos, builds = ma._ler_modelos(z, membros_info)
        obra = ma._mat_3mf(None)
        b = ma._bbox_objeto(objetos, set(membros_info), "3D/3dmodel.model", "100", obra)
        self.assertIsNotNone(b)
        # componente desloca +40/+30; a matriz da <part> (100/100) é ignorada
        self.assertAlmostEqual(b[0][0], 40.0, places=3)
        self.assertAlmostEqual(b[0][1], 30.0, places=3)
        self.assertAlmostEqual(b[1][0], 50.0, places=3)
        self.assertAlmostEqual(b[1][1], 40.0, places=3)
        # a API que lia as matrizes de parte foi removida (não desloca nada)
        self.assertFalse(hasattr(ma, "_ler_matrizes_partes"))
        self.assertFalse(hasattr(ma, "_mat_16"))

    def test_rotacao_do_item_e_respeitada_na_caixa(self):
        f = self._3mf_componente()
        with zipfile.ZipFile(f) as z:
            membros_info = {i.filename: i for i in z.infolist()}
            objetos, _b = ma._ler_modelos(z, membros_info)
        # rotação de 90° em torno de Z: (x,y) -> (-y,x)
        rot = ma._mat_3mf("0 1 0 -1 0 0 0 0 1 0 0 0")
        b = ma._bbox_objeto(objetos, set(membros_info), "3D/3dmodel.model", "100", rot)
        self.assertIsNotNone(b)
        # caixa local (40..50, 30..40) rodada 90° -> x -40..-30, y 40..50
        self.assertAlmostEqual(b[0][0], -40.0, places=3)
        self.assertAlmostEqual(b[1][0], -30.0, places=3)
        self.assertAlmostEqual(b[0][1], 40.0, places=3)
        self.assertAlmostEqual(b[1][1], 50.0, places=3)


class ValidacaoInterna(unittest.TestCase):
    def test_validar_tabuleiros_detecta_margem_e_torre(self):
        torre = {"x_mm": 50.0, "y_mm": 100.0, "w_mm": 40.0, "h_mm": 30.0}
        bom = [[(0, 10.0, 10.0, 30.0, 30.0)]]
        self.assertEqual(ma._validar_tabuleiros(bom, 250.0, 250.0, margem=10.0), [])
        fora = [[(0, 2.0, 10.0, 30.0, 30.0)]]
        erros = ma._validar_tabuleiros(fora, 250.0, 250.0, margem=10.0)
        self.assertTrue(any("margens" in e for e in erros), erros)
        colide = [[(0, 45.0, 110.0, 30.0, 30.0)]]
        erros = ma._validar_tabuleiros(colide, 250.0, 250.0, margem=10.0,
                                       torre_para_placa=lambda _i: torre)
        self.assertTrue(any("torre" in e for e in erros), erros)

    def test_empacotar_evita_torre_e_respeita_margens(self):
        itens = [{"idx": i, "objectid": str(i), "bbox": (30.0, 30.0)} for i in range(12)]
        torre = {"x_mm": 50.0, "y_mm": 100.0, "w_mm": 45.0, "h_mm": 32.0}
        tabuleiros, motivo = ma._empacotar(itens, 200.0, 200.0, sep=8.0, margem=10.0,
                                           torre_para_placa=lambda _p: torre)
        self.assertIsNotNone(tabuleiros, motivo)
        todas = [c for tab in tabuleiros for c in tab]
        self.assertEqual(len(todas), 12)
        for _idx, x, y, w, h in todas:
            self.assertGreaterEqual(x, 10.0 - 1e-6)
            self.assertGreaterEqual(y, 10.0 - 1e-6)
            self.assertLessEqual(x + w, 190.0 + 1e-6)
            self.assertLessEqual(y + h, 190.0 + 1e-6)
            self.assertFalse(ma._retangulos_colidem({"x_mm": x, "y_mm": y, "w_mm": w, "h_mm": h},
                                                    torre, folga=8.0))


if __name__ == "__main__":
    unittest.main()
