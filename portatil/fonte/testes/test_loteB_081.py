"""Testes do Lote B da v0.8.1: medição por tabuleiro/objeto, botão do plano
sugerido, tabela de comparação com Nota sempre preenchida, mitigação do crash
do slicer e traduções PT/EN/FR.

Não corre o slicer real: usa apenas medições e mocks. Os testes com fatiamento
real vivem em test_http.py, test_novos.py, test_preparar.py e
test_regras_calibracoes.py (com PREPARAR3MF_IGNORAR_SLICER levantado).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import struct
import subprocess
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

from ambiente import slots_pla_anycubic, slots_vermelho_azul_anycubic  # noqa: E402

_AMBIENTE = tempfile.TemporaryDirectory(prefix="p3mf-loteB-amb-")
for _n in ("slots.json", "regras.yaml", "calibracoes.json"):
    _o = RAIZ / "dados-base" / _n
    if _o.is_file():
        shutil.copy2(_o, Path(_AMBIENTE.name) / _n)
os.environ["PREPARAR3MF_DADOS"] = _AMBIENTE.name
os.environ["PREPARAR3MF_IGNORAR_SLICER"] = "1"

from motor.analisar import analisar, info_fatiamento_3mf  # noqa: E402
from motor.erros import ErroPreparacao  # noqa: E402
from motor.malha import Malha, escrever_3mf, escrever_stl  # noqa: E402
from motor.preparar import aplicar, propor, validar  # noqa: E402

WEB = RAIZ / "recursos" / "web"
FIX = RAIZ / "testes" / "fixtures"
IMPRESSORA = "Anycubic Kobra S1 Max"


def _cubo(dx: float, dy: float, dz: float, ox: float = 0.0, oy: float = 0.0, oz: float = 0.0) -> Malha:
    v = [(ox, oy, oz), (ox + dx, oy, oz), (ox + dx, oy + dy, oz), (ox, oy + dy, oz),
         (ox, oy, oz + dz), (ox + dx, oy, oz + dz), (ox + dx, oy + dy, oz + dz), (ox, oy + dy, oz + dz)]
    f = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4),
         (1, 2, 6), (1, 6, 5), (2, 3, 7), (2, 7, 6), (3, 0, 4), (3, 4, 7)]
    return Malha(vertices=v, triangulos=f)


def _reutilizavel(objects, plates, nome="kit.3mf"):
    """3MF com o mesmo object_id em 2 placas/item de build (kit repetido)."""
    tmp = Path(tempfile.mkdtemp(prefix="p3mf-kit-"))
    base = tmp / "base.3mf"
    escrever_3mf(_cubo(10, 10, 10), base)
    with zipfile.ZipFile(base) as z:
        membros = {i.filename: z.read(i.filename) for i in z.infolist()}
    d = membros["3D/3dmodel.model"].decode()
    itens = "".join(
        f'<item objectid="{objects[i]}" transform="1 0 0 0 1 0 0 0 1 {x} 0 0"/>'
        for i, x in enumerate(plates))
    d2 = re.sub(r"<item [^>]*/>", itens, d, count=1)
    membros["3D/3dmodel.model"] = d2.encode()
    ms = ['<?xml version="1.0" encoding="UTF-8"?><config>']
    for pid, (obj, x) in enumerate(zip(objects, plates), 1):
        ms.append(
            f'<plate><metadata key="plater_id" value="{pid}"/>'
            f'<metadata key="plater_name" value="P{pid}"/>'
            f'<model_instance><metadata key="object_id" value="{obj}"/>'
            f'<metadata key="instance_id" value="0"/></model_instance></plate>')
    ms.append("</config>")
    membros["Metadata/model_settings.config"] = "".join(ms).encode()
    out = tmp / nome
    with zipfile.ZipFile(out, "w") as z:
        for n, dd in membros.items():
            z.writestr(n, dd)
    return out


class MedicaoPorTabuleiroEObjecto(unittest.TestCase):
    def test_varias_placas_mede_cada_tabuleiro_e_maior_grupo(self):
        a = analisar(str(FIX / "varias-placas.3mf"), [], "0.4", "funcional")
        m = a["medicoes"]
        g = m["grupos"]
        self.assertEqual(g["quantidade"], 2)
        self.assertEqual(g["tipo"], "tabuleiros")
        self.assertEqual(m["dimensoes_mm"]["lista"], [20.0, 20.0, 20.0])
        self.assertEqual(g["maior"]["dimensoes_mm"], [20.0, 20.0, 20.0])
        self.assertEqual(g["global_dimensoes_mm"][0], 370.0)
        self.assertFalse(any(abs(d - 370.0) < 1.0 for d in m["dimensoes_mm"]["lista"]))

    def test_dois_itens_sem_placas_ficam_separados(self):
        tmp = Path(tempfile.mkdtemp(prefix="p3mf-kit1-"))
        base = tmp / "base.3mf"
        escrever_3mf(_cubo(10, 10, 10), base)
        with zipfile.ZipFile(base) as z:
            membros = {i.filename: z.read(i.filename) for i in z.infolist()}
        d = membros["3D/3dmodel.model"].decode()
        oid = re.search(r'objectid="(\d+)"', d).group(1)
        d2 = d.replace("</build>", f'<item objectid="{oid}" transform="1 0 0 0 1 0 0 0 1 0 0 0"/>'
                                     f'<item objectid="{oid}" transform="1 0 0 0 1 0 0 0 1 500 0 0"/></build>')
        d2 = re.sub(r'<item objectid="\d+"/>', '', d2)
        membros["3D/3dmodel.model"] = d2.encode()
        membros.pop("Metadata/model_settings.config", None)
        out = tmp / "kit.3mf"
        with zipfile.ZipFile(out, "w") as z:
            for n, dd in membros.items():
                z.writestr(n, dd)
        a = analisar(str(out), [], "0.4", "funcional")
        g = a["medicoes"]["grupos"]
        self.assertEqual(g["quantidade"], 2)
        self.assertEqual(g["tipo"], "objetos")
        self.assertEqual(a["medicoes"]["dimensoes_mm"]["lista"], [10.0, 10.0, 10.0])
        self.assertEqual(g["global_dimensoes_mm"][0], 510.0)

    def test_mesmo_objecto_em_duas_placas_atribui_por_ordem(self):
        kit = _reutilizavel([1, 1], [0, 200])
        g = analisar(str(kit), [], "0.4", "funcional")["medicoes"]["grupos"]
        self.assertEqual(g["quantidade"], 2)
        self.assertEqual(g["tipo"], "tabuleiros")
        por_id = {x["id"]: x for x in g["grupos"]}
        self.assertEqual(por_id["placa:1"]["dimensoes_mm"], [10.0, 10.0, 10.0])
        self.assertEqual(por_id["placa:2"]["dimensoes_mm"], [10.0, 10.0, 10.0])
        # A 2.ª placa está deslocada 200 mm: a caixa global soma a distância,
        # mas cada tabuleiro mede 10 mm.
        self.assertEqual(por_id["placa:1"]["caixa_mm"]["min"], [0.0, 0.0, 0.0])
        self.assertEqual(por_id["placa:2"]["caixa_mm"]["min"][0], 200.0)
        self.assertEqual(g["global_dimensoes_mm"], [210.0, 10.0, 10.0])

    def test_cabimento_usa_maior_grupo_nao_a_caixa_global(self):
        from motor.ajustes_geometria import avisos_do_diagnostico, diagnosticar
        rep = analisar(str(FIX / "varias-placas.3mf"), [], "0.4", "funcional")
        diag = diagnosticar(str(FIX / "varias-placas.3mf"), rep, IMPRESSORA, "0.4")
        self.assertTrue(diag["cabe"])
        self.assertEqual(diag["excede"], [])
        self.assertEqual(diag["dimensoes_mm"], [20.0, 20.0, 20.0])
        self.assertTrue(diag["multi_grupo"])
        self.assertEqual(diag["dimensoes_globais_mm"][0], 370.0)
        codigos = {a["codigo"] for a in avisos_do_diagnostico(diag)}
        self.assertIn("3mf-varios-grupos", codigos)
        self.assertNotIn("peca-nao-cabe", codigos)

    def test_diagnostico_suportes_nao_da_falso_alarme_nem_recomenda_divisao(self):
        from motor.suportes import diagnosticar_suportes
        d = diagnosticar_suportes(str(FIX / "varias-placas.3mf"), "0.4", "funcional", impressora=IMPRESSORA)
        self.assertTrue(d["cabe"])
        self.assertTrue(d["multi_grupo"])
        self.assertEqual(d["grupos"]["quantidade"], 2)
        self.assertNotIn("nao-cabe-nenhuma-orientacao", d["motivos"])
        self.assertIsNone(d["corte_sugerido"])
        self.assertNotIn("cortar", [a.get("tipo") for a in d.get("acoes") or []])
        self.assertFalse(d["divisao_disponivel"])

    def test_suportes_avalia_grupo_que_excede_sem_falso_alarme_global(self):
        from motor.suportes import diagnosticar_suportes
        # Placa 1: 10 mm (cabe). Placa 2: objeto de 400 mm (excede a mesa).
        kit = _reutilizavel([1, 2], [0, 0], nome="kit_grande.3mf")
        with zipfile.ZipFile(kit) as z:
            membros = {i.filename: z.read(i.filename) for i in z.infolist()}
        d0 = membros["3D/3dmodel.model"].decode()
        obj2 = ('<object id="2" type="model" name="grande"><mesh><vertices>'
                + "".join(f'<vertex x="{x}" y="{y}" z="{z}"/>' for z in (0.0, 20.0) for x in (0.0, 400.0) for y in (0.0, 20.0))
                + '</vertices><triangles>'
                + "".join(f'<triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in
                          [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4),
                           (1, 2, 6), (1, 6, 5), (2, 3, 7), (2, 7, 6), (3, 0, 4), (3, 4, 7)])
                + '</triangles></mesh></object>')
        membros["3D/3dmodel.model"] = d0.replace("</resources>", obj2 + "</resources>").encode()
        with zipfile.ZipFile(kit, "w") as z:
            for n, dd in membros.items():
                z.writestr(n, dd)
        d = diagnosticar_suportes(str(kit), "0.4", "funcional", impressora=IMPRESSORA)
        self.assertEqual(d["grupos"]["quantidade"], 2)
        self.assertFalse(d["cabe"])
        self.assertIn("nao-cabe-nenhuma-orientacao", d["motivos"])
        self.assertEqual(d["dimensoes_atuais_mm"]["x"], 400.0)
        self.assertFalse(d["divisao_disponivel"])
        self.assertIsNone(d["corte_sugerido"])
        self.assertNotIn("cortar", [a.get("tipo") for a in d.get("acoes") or []])
    def test_plano_com_varias_placas_avisa_e_nao_bloqueia_por_tamanho(self):
        p = propor(str(FIX / "varias-placas.3mf"), slots_pla_anycubic(), "0.4", "funcional", impressora=IMPRESSORA)
        codigos = {a.get("codigo") for a in p.get("avisos", [])}
        self.assertIn("3mf-varios-grupos", codigos)
        self.assertNotIn("peca-nao-cabe", codigos)
        self.assertEqual(p["cabimento"]["dimensoes_mm"], [20.0, 20.0, 20.0])
        self.assertNotIn("tamanho-nao-cabe", {b.get("codigo") for b in p.get("bloqueios", [])})


class MedicaoRapidaVsAnalisePesada(unittest.TestCase):
    def _stl_grande(self, n: int, dim_x: float = 20.0) -> Path:
        p = Path(tempfile.mkdtemp(prefix="p3mf-stlbig-")) / "grande.stl"
        with open(p, "wb") as f:
            f.write(b"p3mf teste".ljust(80, b" "))
            f.write(struct.pack("<I", n))
            tri = struct.pack("<12fH", 0, 0, 1, 0, 0, 0, dim_x, 0, 0, 0, 20, 0, 0)
            f.write(tri * n)
        return p

    def test_stl_acima_do_limite_mede_dimensoes_e_limita_so_a_pesada(self):
        p = self._stl_grande(450_001)
        a = analisar(str(p), [], "0.4", "funcional")
        m = a["medicoes"]
        self.assertTrue(m["disponivel"])
        self.assertEqual(m["dimensoes_mm"]["lista"], [20.0, 20.0, 0.0])
        self.assertFalse(m["analise_pesada"]["disponivel"])
        self.assertTrue(m["saliencias"]["disponivel"] is False)
        self.assertEqual(m["analise_pesada"]["limite_triangulos"], 450_000)
        self.assertIn("analise-pesada-limitada", {x["codigo"] for x in a["avisos"]})

    def test_3mf_acima_do_limite_mede_caixa_por_grupo(self):
        base = Path(tempfile.mkdtemp(prefix="p3mf-3mfbig-")) / "muitos.3mf"
        with zipfile.ZipFile(FIX / "seis-cores.3mf") as z:
            membros = {i.filename: z.read(i.filename) for i in z.infolist()}
        d = membros["3D/3dmodel.model"].decode()
        oid = re.search(r'objectid="(\d+)"', re.search(r"<item [^>]*/>", d).group(0)).group(1)
        itens = "".join(f'<item objectid="{oid}" transform="1 0 0 0 1 0 0 0 1 {i * 0.001} 0 0"/>' for i in range(4000))
        d2 = d.replace(re.search(r"<item [^>]*/>", d).group(0), itens)
        membros["3D/3dmodel.model"] = d2.encode()
        membros.pop("Metadata/model_settings.config", None)
        with zipfile.ZipFile(base, "w") as z:
            for n, dd in membros.items():
                z.writestr(n, dd)
        a = analisar(str(base), [], "0.4", "funcional")
        m = a["medicoes"]
        self.assertEqual(m["dimensoes_mm"]["lista"], [20.0, 20.0, 20.0])
        self.assertEqual(m["triangulos"], 544_000)
        self.assertFalse(m["analise_pesada"]["disponivel"])
        self.assertTrue(m["grupos"]["quantidade"] > 1)
        self.assertEqual(m["grupos"]["maior"]["dimensoes_mm"], [20.0, 20.0, 20.0])

    def test_limite_do_plano_nao_depende_do_slicer(self):
        p = self._stl_grande(450_001, dim_x=420.0)
        plano = propor(str(p), slots_pla_anycubic(), "0.4", "funcional", impressora=IMPRESSORA)
        self.assertFalse(plano["cabimento"]["cabe"])
        self.assertEqual(plano["cabimento"]["excede"], ["X"])
        self.assertIn("peca-nao-cabe", {x.get("codigo") for x in plano.get("avisos", [])})
        self.assertIn("analise-pesada-limitada", {x.get("codigo") for x in plano.get("avisos", [])})


class GuardaDeCrashDoSlicer(unittest.TestCase):
    def test_fixture_pequena_de_varias_placas_nao_e_bloqueada(self):
        i = info_fatiamento_3mf(FIX / "varias-placas.3mf")
        self.assertTrue(i["multi_placa"])
        self.assertEqual(i["total_placas"], 2)
        self.assertTrue(i["seguro_para_cli"])
        self.assertIsNone(i["motivo"])

    def test_3mf_real_com_muitas_instancias_e_bloqueado(self):
        # Reconstruir 264 itens em 7 placas a partir de um kit pequeno: o número
        # de instâncias/triângulos basta para a guarda falhar fechada.
        base = self._kit_com_muitas_instancias(264, 7)
        i = info_fatiamento_3mf(base)
        self.assertTrue(i["multi_placa"])
        self.assertGreaterEqual(i["total_instancias"], 49)
        self.assertFalse(i["seguro_para_cli"])
        self.assertTrue(i["motivo"])
        self.assertIn("layout", i["motivo"])

    def _kit_com_muitas_instancias(self, n: int, placas: int) -> Path:
        tmp = Path(tempfile.mkdtemp(prefix="p3mf-guarda-"))
        base = tmp / "kit.3mf"
        escrever_3mf(_cubo(10, 10, 10), base)
        with zipfile.ZipFile(base) as z:
            membros = {i.filename: z.read(i.filename) for i in z.infolist()}
        d = membros["3D/3dmodel.model"].decode()
        oid = re.search(r'objectid="(\d+)"', d).group(1)
        itens = "".join(f'<item objectid="{oid}" transform="1 0 0 0 1 0 0 0 1 {i * 0.1} 0 0"/>' for i in range(n))
        d2 = d.replace(re.search(r"<item [^>]*/>", d).group(0), itens)
        membros["3D/3dmodel.model"] = d2.encode()
        # model_settings com 'placas' placas (mesmo que só 1 objeto), suficiente
        # para o guarda reconhecer multi-placa.
        ms = ['<?xml version="1.0" encoding="UTF-8"?><config>']
        for pid in range(1, placas + 1):
            ms.append(f'<plate><metadata key="plater_id" value="{pid}"/>'
                      f'<metadata key="name" value="P{pid}"/>'
                      f'<model_instance><metadata key="object_id" value="{oid}"/>'
                      f'<metadata key="instance_id" value="0"/></model_instance></plate>')
        ms.append("</config>")
        membros["Metadata/model_settings.config"] = "".join(ms).encode()
        out = tmp / "muitos.3mf"
        with zipfile.ZipFile(out, "w") as z:
            for nome, dd in membros.items():
                z.writestr(nome, dd)
        return out

    def test_fatiar_teste_guarda_antes_de_chamar_o_slicer(self):
        from ponte_slicer import cli
        base = self._kit_com_muitas_instancias(264, 7)
        chamou = []
        with patch("ponte_slicer.cli._novo_store", return_value=SimpleNamespace(exe="C:/fake/slicer.exe")), \
                patch("ponte_slicer.cli._run_cli", side_effect=lambda *a, **k: chamou.append(1)), \
                patch("ponte_slicer.cli.obter_marca") as m:
            m.return_value = SimpleNamespace(id="anycubic", slicer_nome="Anycubic Slicer Next")
            with patch("ponte_slicer.cli.marca_de_impressora", return_value=m.return_value), \
                    patch("ponte_slicer.cli._exigir_marca_determinada", return_value="anycubic"):
                with self.assertRaises(ErroPreparacao) as cm:
                    cli.fatiar_teste(str(base), str(base.parent / "out"), marca="anycubic", impressora=IMPRESSORA)
        self.assertEqual(cm.exception.codigo, "slicer-crash-prevenido")
        self.assertEqual(chamou, [])
        det = cm.exception.detalhes
        self.assertGreaterEqual(det["total_instancias"], 49)
        self.assertTrue(det["triangulos_instanciados"] > 0)

    def test_comparar_plano_guarda_antes_de_criar_copias(self):
        from motor.comparacao import comparar_plano
        base = self._kit_com_muitas_instancias(264, 7)
        plano = {"tipo": "3mf", "pode_aplicar": True, "opcoes": {"impressora": IMPRESSORA, "marca_id": "anycubic"},
                 "caminho_entrada": str(base)}
        with patch("ponte_slicer.catalogo.localizar_exe", return_value="C:/fake/slicer.exe"):
            r = comparar_plano(plano)
        self.assertFalse(r["disponivel"])
        self.assertFalse(r["executado"])
        self.assertEqual(r["codigo"], "slicer-crash-prevenido")
        self.assertIn("evitar um fecho", r["motivo"])

    def test_erros_log_filtra_calc_exclude_e_mostra_crash(self):
        from ponte_slicer.cli import _eh_codigo_crash, _erros_log
        log = "\n".join([
            "[error] calc_exclude_triangles:Unable to create exclude triangles",
            "[error] is not there, create it",
            "[error] Crashreporter.exe started: start crash report",
            "[error] algo falhou a ler o perfil",
            "normal",
        ])
        erros = _erros_log(log)
        self.assertFalse(any("calc_exclude" in e for e in erros))
        self.assertTrue(any("Crashreporter" in e for e in erros))
        self.assertTrue(erros[0].lower().find("crash") != -1)
        self.assertTrue(_eh_codigo_crash(0xC0000005))
        self.assertTrue(_eh_codigo_crash(-1073741819))
        self.assertTrue(_eh_codigo_crash(3221225477))
        self.assertFalse(_eh_codigo_crash(0))
        self.assertFalse(_eh_codigo_crash(2))

    def test_erros_log_sem_erros_nao_mostra_ruido(self):
        from ponte_slicer.cli import _erros_log
        log = "[error] calc_exclude_triangles:Unable to create exclude triangles\nlinha normal\n"
        erros = _erros_log(log)
        self.assertFalse(any("calc_exclude" in e for e in erros))
        self.assertTrue(any("linha normal" in e for e in erros))

    def test_fatiar_teste_crash_do_cli_devolve_detalhes(self):
        from ponte_slicer import cli
        p = Path(tempfile.mkdtemp(prefix="p3mf-crash-")) / "x.3mf"
        with zipfile.ZipFile(FIX / "seis-cores.3mf") as zin, zipfile.ZipFile(p, "w") as zout:
            for info in zin.infolist():
                zout.writestr(info, zin.read(info))
        with patch("ponte_slicer.cli._novo_store", return_value=SimpleNamespace(exe=__file__)), \
                patch("ponte_slicer.cli.obter_marca", return_value=SimpleNamespace(id="anycubic", slicer_nome="Anycubic Slicer Next")), \
                patch("ponte_slicer.cli.marca_de_impressora", return_value=SimpleNamespace(id="anycubic", slicer_nome="Anycubic Slicer Next")), \
                patch("ponte_slicer.cli._exigir_marca_determinada", return_value="anycubic"), \
                patch("ponte_slicer.cli._run_cli", return_value=(0xC0000005, "[error] Crashreporter.exe started\n[error] calc_exclude_triangles:x")):
            with self.assertRaises(ErroPreparacao) as cm:
                cli.fatiar_teste(str(p), str(p.parent / "out"), marca="anycubic", impressora=IMPRESSORA)
        e = cm.exception
        self.assertEqual(e.codigo, "slicer-crash")
        self.assertTrue(e.detalhes["crash"])
        self.assertEqual(e.detalhes["exit_code"], 0xC0000005)
        self.assertNotIn("calc_exclude", e.detalhes["detalhe_tecnico"])
        self.assertIn("Crashreporter", e.detalhes["detalhe_tecnico"])
        self.assertIn("nada foi impresso", e.mensagem.lower())
        self.assertNotIn("invent", e.mensagem.lower())

    def test_validar_inclui_crash_prevenido_e_detalhes(self):
        tmp = Path(tempfile.mkdtemp(prefix="p3mf-valcrash-"))
        stl = tmp / "c.stl"
        escrever_stl(_cubo(20, 20, 20), stl)
        plano = propor(str(stl), slots_pla_anycubic(), "0.4", "funcional", impressora=IMPRESSORA)
        pp = tmp / "plano.json"
        pp.write_text(json.dumps(plano, ensure_ascii=False), encoding="utf-8")
        import hashlib
        conf = {"aplicar": True, "plano_id": plano["plano_id"], "sha256_plano": hashlib.sha256(pp.read_bytes()).hexdigest()}
        app = aplicar(str(pp), str(tmp / "saida"), confirmacao=conf)
        det = {"multi_placa": True, "total_placas": 7, "total_instancias": 264, "triangulos_instanciados": 1558548}
        with patch("ponte_slicer.cli.fatiar_teste",
                   side_effect=ErroPreparacao("slicer-crash-prevenido", "Fatiamento evitado por segurança de teste.", det)):
            val = validar(str(pp), app["arquivo_saida"], str(tmp / "validacao"))
        fat = val["fatiamento"]
        self.assertFalse(fat["ok"])
        self.assertFalse(fat["executado"])
        self.assertEqual(fat["codigo"], "slicer-crash-prevenido")
        self.assertTrue(fat["prevenido"])
        self.assertFalse(fat["crash"])
        self.assertEqual(fat["detalhes"], det)
        self.assertIn("evitado", fat["mensagem"])
        self.assertTrue(Path(app["arquivo_saida"]).is_file())

    def test_validar_inclui_crash_do_slicer(self):
        tmp = Path(tempfile.mkdtemp(prefix="p3mf-valcrash2-"))
        stl = tmp / "c.stl"
        escrever_stl(_cubo(20, 20, 20), stl)
        plano = propor(str(stl), slots_pla_anycubic(), "0.4", "funcional", impressora=IMPRESSORA)
        pp = tmp / "plano.json"
        pp.write_text(json.dumps(plano, ensure_ascii=False), encoding="utf-8")
        import hashlib
        conf = {"aplicar": True, "plano_id": plano["plano_id"], "sha256_plano": hashlib.sha256(pp.read_bytes()).hexdigest()}
        app = aplicar(str(pp), str(tmp / "saida"), confirmacao=conf)
        det = {"exit_code": 0xC0000005, "crash": True, "detalhe_tecnico": "Crashreporter.exe iniciado"}
        with patch("ponte_slicer.cli.fatiar_teste",
                   side_effect=ErroPreparacao("slicer-crash", "O Anycubic Slicer Next fechou inesperadamente.", det)):
            val = validar(str(pp), app["arquivo_saida"], str(tmp / "validacao"))
        fat = val["fatiamento"]
        self.assertFalse(fat["ok"])
        self.assertTrue(fat["crash"])
        self.assertFalse(fat["prevenido"])
        self.assertEqual(fat["detalhes"], det)
        self.assertEqual(fat["codigo"], "slicer-crash")

    def test_comparar_plano_propaga_codigo_de_guarda(self):
        from motor.comparacao import comparar_plano
        plano = {"tipo": "3mf", "pode_aplicar": True, "caminho_entrada": "x.3mf",
                 "opcoes": {"impressora": IMPRESSORA, "marca_id": "anycubic"}}
        with patch("ponte_slicer.catalogo.localizar_exe", return_value="C:/fake/slicer.exe"),                 patch("motor.analisar.info_fatiamento_3mf", return_value={"seguro_para_cli": False, "motivo": "muitos tabuleiros"}):
            r = comparar_plano(plano)
        self.assertFalse(r["disponivel"])
        self.assertEqual(r["codigo"], "slicer-crash-prevenido")
        self.assertIn("muitos tabuleiros", r["motivo"])


class ComparacaoNotaESuportes(unittest.TestCase):
    def test_comparar_suportes_multi_grupo_recusa_sem_fatiar(self):
        from motor.suportes import comparar_suportes
        with patch("motor.suportes.diagnosticar_suportes") as diag:
            diag.return_value = {"volume_impressao": {"disponivel": True}, "multi_grupo": True,
                                 "cabe_em_alguma_orientacao": True, "divisao_disponivel": False}
            r = comparar_suportes(str(FIX / "varias-placas.3mf"), [], "0.4", "funcional", impressora=IMPRESSORA)
        self.assertFalse(r["disponivel"])
        self.assertFalse(r["executado"])
        self.assertEqual(r["codigo"], "comparacao-multi-grupo")
        self.assertEqual(r["resultados"], [])

    def test_comparar_suportes_sem_encaixe_avisa_antes(self):
        from motor.suportes import comparar_suportes
        with patch("motor.suportes.diagnosticar_suportes") as diag:
            diag.return_value = {"volume_impressao": {"disponivel": True}, "multi_grupo": False,
                                 "cabe_em_alguma_orientacao": False}
            r = comparar_suportes(str(FIX / "varias-placas.3mf"), [], "0.4", "funcional", impressora=IMPRESSORA)
        self.assertFalse(r["disponivel"])
        self.assertEqual(r["codigo"], "comparacao-sem-encaixe")
        self.assertIn("divide", r["motivo"])
        self.assertEqual(r["resultados"], [])

    def test_fatiar_variante_em_falha_preenche_nota_e_crash(self):
        from motor.suportes import _fatiar_variante
        with patch("ponte_slicer.cli.gerar_projeto_oficial",
                   side_effect=ErroPreparacao("slicer-crash", "O slicer fechou.", {"crash": True, "detalhe_tecnico": "x"})):
            item = _fatiar_variante(Path("x.stl"), {"id": "o0", "descricao": "0°"},
                                    {"id": "v", "rotulo": "V", "overrides": {}}, {}, "M", "P", ["F"],
                                    "anycubic", None, 1, Path(tempfile.mkdtemp()), [], {}, lambda x: None, lambda x: None)
        self.assertFalse(item["ok"])
        self.assertTrue(item["crash"])
        self.assertTrue(item["nota"])
        self.assertEqual(item["erro_codigo"], "slicer-crash")

    def test_fatiar_variante_com_resposta_invalida_preenche_nota(self):
        from motor.suportes import _fatiar_variante
        with patch("ponte_slicer.cli.gerar_projeto_oficial", return_value={
                "ok": True, "plates": [], "warnings": ["sem gcode válido"]}):
            item = _fatiar_variante(Path("x.stl"), {"id": "o0", "descricao": "0°"},
                                    {"id": "v", "rotulo": "V", "overrides": {}}, {}, "M", "P", ["F"],
                                    "anycubic", None, 1, Path(tempfile.mkdtemp()), [], {}, lambda x: None, lambda x: None)
        self.assertFalse(item["ok"])
        self.assertTrue(item["nota"])
        self.assertIn("sem gcode válido", item["nota"])

    def test_volume_de_impressao_real_da_mesa(self):
        from motor.suportes import volume_impressao
        v = volume_impressao(IMPRESSORA, "0.4")
        self.assertTrue(v["disponivel"])
        self.assertEqual((v["x_mm"], v["y_mm"], v["z_mm"]), (350.0, 350.0, 350.0))


class InterfaceLoteB(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = (WEB / "app.js").read_text(encoding="utf-8")
        cls.idi = (WEB / "idiomas.js").read_text(encoding="utf-8")

    def _fn(self, nome: str) -> str:
        i = self.app.index(f"function {nome}(")
        return self.app[i:self.app.index("\n}", i) + 2]

    def test_botao_usar_plano_sugerido_aplica_campos_e_mostra_estado(self):
        bloco = self._fn("blocoDiagnosticoDivisao")
        self.assertIn("id: 'btn-usar-plano-sugerido'", bloco)
        self.assertIn("f.eixo = eixo", bloco)
        self.assertIn("f.posicao = String(p0.posicao_relativa_mm)", bloco)
        self.assertIn("selEixo.value = eixo", bloco)
        self.assertIn("marcarFormAlteradoDivisao(true)", bloco)
        self.assertIn("divisao-sugerido-aplicado", bloco)
        self.assertIn("Plano sugerido aplicado ao formulário", bloco)
        form = self._fn("blocoFormularioCorteDivisao")
        self.assertIn("id: 'divisao-sugerido-aplicado'", form)

    def test_divisao_indisponivel_esconde_formulario_e_botao(self):
        bloco = self._fn("blocoCorteDivisao")
        self.assertIn("diag.divisao_disponivel === false", bloco)
        self.assertNotIn("blocoFormularioCorteDivisao(diag, tid));", bloco.split("return bloco;")[0])
        diag = self._fn("blocoDiagnosticoDivisao")
        self.assertIn("diag.divisao_disponivel !== false", diag)
        self.assertIn("Divisão automática não disponível para este 3MF", diag)

    def test_comparar_desativado_para_multi_grupo_e_nao_elegivel(self):
        bloco = self._fn("blocoDiagnosticoDivisao")
        self.assertIn("const multiGrupo = diag.multi_grupo === true;", bloco)
        self.assertIn("const naoElegivel = diag.divisao_disponivel === false;", bloco)
        self.assertIn("d.comparando || semEncaixe || multiGrupo || naoElegivel", bloco)
        self.assertIn("divisao-sem-por-grupo", bloco)
        self.assertIn("divisao-comparacao-nao-elegivel", bloco)

    def test_tabela_de_comparacao_tem_nota_sempre_preenchida(self):
        bloco = self._fn("blocoDiagnosticoDivisao")
        self.assertIn("r.recomendada ? badge('Recomendada', 'ok') : h('span', { class: 'nota' }, String(r.nota || (r.ok ? 'Fatiamento válido; sem nota adicional.' : 'Falhou sem detalhe devolvido pelo slicer.'))))", bloco)

    def test_cabimento_mostra_grupos_e_maior_dimensao(self):
        bloco = self._fn("blocoCabimentoMesa")
        self.assertIn("cab.multi_grupo === true", bloco)
        self.assertIn("Este 3MF tem", bloco)
        self.assertIn("Caixa global ilustrativa", bloco)
        self.assertIn("não somo a distância", bloco)

    def test_erro_crash_tem_mensagem_calma_e_detalhe_tecnico_opcional(self):
        app = self.app
        self.assertIn("codigo === 'slicer-crash' || codigo === 'slicer-crash-prevenido'", app)
        self.assertIn("O slicer fechou inesperadamente", app)
        self.assertIn("Detalhe técnico (opcional)", app)
        self.assertIn("h('details', { class: 'valor-completo' }", app)
        self.assertIn("fat.crash === true", app)
        self.assertIn("fat.prevenido === true", app)

    def test_traducoes_pt_en_fr_alinhadas_e_com_as_novas_chaves(self):
        a = self.idi.index("const TEXTOS = ") + len("const TEXTOS = ")
        b = self.idi.index(";\n  const REGRAS", a)
        t = json.loads(self.idi[a:b])
        self.assertEqual(set(t["en"]), set(t["fr"]))
        for k in ("O slicer fechou inesperadamente", "Fatiamento evitado por segurança",
                  "Detalhe técnico (opcional)", "Divisão automática não disponível para este 3MF",
                  "Plano sugerido aplicado ao formulário. Revê e clica em «Planear corte».",
                  "Fatiamento válido; sem nota adicional.", "Falhou sem detalhe devolvido pelo slicer.",
                  "Este 3MF tem vários tabuleiros/objetos; a avaliação é feita por tabuleiro/objeto e não pela caixa de todos juntos.",
                  "Cada grupo cabe na mesa: não é necessária uma divisão por causa do tamanho; confirma a orientação e os suportes no slicer.",
                  "Um dos grupos excede a mesa: é necessária uma divisão ou outra impressora/bico."):
            self.assertIn(k, t["en"], k)
            self.assertIn(k, t["fr"], k)
            self.assertNotEqual(t["en"][k], k)
            self.assertNotEqual(t["fr"][k], k)

    def test_js_valido(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node não instalado")
        for f in ("app.js", "idiomas.js", "divisao_numeros.js"):
            r = subprocess.run([node, "--check", str(WEB / f)], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, f + ": " + r.stderr[:400])

    def test_servidor_diagnostico_multi_placa_nao_da_500(self):
        # Regressão do UnboundLocalError em 'excessos' no ramo multi-grupo.
        from servidor import servico, divisao as ds
        tmp = tempfile.TemporaryDirectory(prefix="p3mf-diag-")
        d = Path(tmp.name)
        try:
            with patch.dict(os.environ, {"PREPARAR3MF_DADOS": str(d), "PREPARAR3MF_HOME": str(d / "h"),
                                         "PREPARAR3MF_IGNORAR_SLICER": "1"}):
                for n in ("slots.json", "regras.yaml", "calibracoes.json"):
                    shutil.copy2(RAIZ / "dados-base" / n, d / n)
                servico.guardar_slots(slots_pla_anycubic())
                tid, pasta = servico.novo_trabalho_dir()
                shutil.copy2(FIX / "varias-placas.3mf", pasta / "varias.3mf")
                res = ds.diagnosticar_trabalho(tid, "0.4", "funcional", 45.0, IMPRESSORA)
            self.assertTrue(res["multi_grupo"])
            self.assertEqual(res["grupos"]["quantidade"], 2)
            self.assertTrue(res["cabe"])
            self.assertFalse(res["divisao_disponivel"])
        finally:
            tmp.cleanup()


if __name__ == "__main__":
    unittest.main()