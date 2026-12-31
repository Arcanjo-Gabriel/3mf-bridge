"""Testes da v0.8.1 — cabimento na mesa, escala em polegadas, assento e correções opcionais.

Cobre:
- leitura real da mesa a partir do perfil oficial e falha fechada quando falta;
- deteção de excesso da mesa e aviso com atalho para «Suportes e divisão do modelo»;
- deteção e aplicação de conversão polegadas -> milímetros (×25,4) numa cópia nova;
- deteção e aplicação de assento na mesa (Z=0) numa cópia nova;
- 3MF complexo/pintado: correções nunca aplicadas, só aviso;
- validação pós-aplicação: igualdade rígida sem correção; transformação exata com correção;
- confirmação explícita (confirmado + SHA-256) e original intacto;
- traduções PT/EN/FR das novas chaves.
"""

from __future__ import annotations

import hashlib
import json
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

from ambiente import slots_pla_anycubic, slots_vermelho_azul_anycubic  # noqa: E402
from motor.erros import ErroPreparacao  # noqa: E402

_AMBIENTE = tempfile.TemporaryDirectory(prefix="p3mf-081-amb-")
for _n in ("slots.json", "regras.yaml", "calibracoes.json"):
    _o = RAIZ / "dados-base" / _n
    if _o.is_file():
        shutil.copy2(_o, Path(_AMBIENTE.name) / _n)
os.environ["PREPARAR3MF_DADOS"] = _AMBIENTE.name

from motor.malha import Malha, escrever_3mf, escrever_stl  # noqa: E402
from motor.analisar import analisar  # noqa: E402
from motor import ajustes_geometria as ag  # noqa: E402
from motor.preparar import aplicar, propor, validar  # noqa: E402
from servidor import servico  # noqa: E402

WEB = RAIZ / "recursos" / "web"
IMPRESSORA = "Anycubic Kobra S1 Max"


def _cubo(dx: float, dy: float, dz: float, ox: float = 0.0, oy: float = 0.0, oz: float = 0.0) -> Malha:
    v = [(ox, oy, oz), (ox + dx, oy, oz), (ox + dx, oy + dy, oz), (ox, oy + dy, oz),
         (ox, oy, oz + dz), (ox + dx, oy, oz + dz), (ox + dx, oy + dy, oz + dz), (ox, oy + dy, oz + dz)]
    f = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4),
         (1, 2, 6), (1, 6, 5), (2, 3, 7), (2, 7, 6), (3, 0, 4), (3, 4, 7)]
    return Malha(vertices=v, triangulos=f)


class _Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="p3mf-081-")
        self.dir = Path(self.tmp.name)
        self.env = patch.dict(os.environ, {"PREPARAR3MF_DADOS": str(self.dir)})
        self.env.start()
        for n in ("slots.json", "regras.yaml", "calibracoes.json"):
            shutil.copy2(RAIZ / "dados-base" / n, self.dir / n)
        servico.guardar_slots(slots_pla_anycubic())

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def _stl(self, nome: str, malha: Malha) -> Path:
        p = self.dir / nome
        escrever_stl(malha, p)
        return p

    def _3mf(self, nome: str, malha: Malha) -> Path:
        p = self.dir / nome
        escrever_3mf(malha, p)
        return p

    def _propor(self, caminho: Path, impressora: str = IMPRESSORA) -> dict:
        return propor(str(caminho), slots_pla_anycubic(), "0.4", "funcional", impressora=impressora)

    def _aplicar(self, plano: dict, corr: dict | None = None, nome: str = "saida") -> dict:
        pp = self.dir / f"plano_{nome}.json"
        pp.write_text(json.dumps(plano, ensure_ascii=False), encoding="utf-8")
        sha = hashlib.sha256(pp.read_bytes()).hexdigest()
        conf = {"aplicar": True, "plano_id": plano["plano_id"], "sha256_plano": sha}
        if corr:
            conf["correcoes"] = corr
        return aplicar(str(pp), str(self.dir / nome), confirmacao=conf)


class LeituraDaMesaEgabarito(unittest.TestCase):
    def test_mesa_real_anycubic_lida_do_perfil(self):
        from motor.suportes import volume_impressao
        v = volume_impressao("Anycubic Kobra S1 Max", "0.4")
        self.assertTrue(v["disponivel"], v.get("motivo"))
        self.assertEqual((v["x_mm"], v["y_mm"], v["z_mm"]), (350.0, 350.0, 350.0))
        self.assertIn("perfil oficial", v.get("fonte", ""))

    def test_mesa_indisponivel_falha_fechado_sem_inventar(self):
        with patch("motor.suportes.volume_impressao", return_value={"disponivel": False, "motivo": "perfil sem printable_area"}):
            diag = ag.diagnosticar("x.stl", {"geometria": {"dimensoes_mm": [20.0, 20.0, 20.0], "triangulos": 12,
                                                         "caixa_mm": [0.0, 0.0, 0.0, 20.0, 20.0, 20.0]}})
        self.assertFalse(diag["mesa"]["disponivel"])
        self.assertIsNone(diag["cabe"])
        codigos = {a["codigo"] for a in ag.avisos_do_diagnostico(diag)}
        self.assertIn("cabimento-nao-confirmado", codigos)

    def test_excesso_da_mesa_detectado(self):
        diag = ag.diagnosticar("x.stl", {"geometria": {"dimensoes_mm": [400.0, 50.0, 20.0], "triangulos": 12,
                                                       "caixa_mm": [0.0, 0.0, 0.0, 400.0, 50.0, 20.0]}},
                               impressora=IMPRESSORA, bico="0.4")
        self.assertFalse(diag["cabe"])
        self.assertEqual(diag["excede"], ["X"])
        codigos = {a["codigo"] for a in ag.avisos_do_diagnostico(diag)}
        self.assertIn("peca-nao-cabe", codigos)

    def test_excesso_em_tres_eixos(self):
        diag = ag.diagnosticar("x.stl", {"geometria": {"dimensoes_mm": [400.0, 400.0, 400.0], "triangulos": 12,
                                                       "caixa_mm": [0.0, 0.0, 0.0, 400.0, 400.0, 400.0]}},
                               impressora=IMPRESSORA, bico="0.4")
        self.assertEqual(diag["excede"], ["X", "Y", "Z"])


class DetecaoPolegadasEAssento(unittest.TestCase):
    def test_peca_pequena_detetada_como_provavel_polegadas(self):
        diag = ag.diagnosticar("x.stl", {"geometria": {"dimensoes_mm": [5.0, 5.0, 5.0], "triangulos": 12,
                                                       "caixa_mm": [0.0, 0.0, 0.0, 5.0, 5.0, 5.0]}},
                               impressora=IMPRESSORA)
        esc = diag["escala_polegadas"]
        self.assertTrue(esc["detectada"])
        self.assertEqual(esc["dimensoes_convertidas_mm"], [127.0, 127.0, 127.0])
        self.assertTrue(esc["cabe_apos_conversao"])
        self.assertTrue(diag["correcoes_disponiveis"]["escala_polegadas"])

    def test_peca_maior_que_10mm_nao_detecta_polegadas(self):
        diag = ag.diagnosticar("x.stl", {"geometria": {"dimensoes_mm": [20.0, 20.0, 20.0], "triangulos": 12,
                                                       "caixa_mm": [0.0, 0.0, 0.0, 20.0, 20.0, 20.0]}},
                               impressora=IMPRESSORA)
        self.assertFalse(diag["escala_polegadas"]["detectada"])
        self.assertFalse(diag["correcoes_disponiveis"]["escala_polegadas"])

    def test_base_fora_da_mesa_detectada(self):
        diag = ag.diagnosticar("x.stl", {"geometria": {"dimensoes_mm": [20.0, 20.0, 20.0], "triangulos": 12,
                                                       "caixa_mm": [0.0, 0.0, -10.0, 20.0, 20.0, 10.0]}},
                               impressora=IMPRESSORA)
        self.assertTrue(diag["assento"]["fora_da_mesa"])
        self.assertEqual(diag["assento"]["min_z_mm"], -10.0)
        self.assertEqual(diag["assento"]["ajuste_z_mm"], 10.0)
        codigos = {a["codigo"] for a in ag.avisos_do_diagnostico(diag)}
        self.assertIn("base-fora-da-mesa", codigos)

    def test_base_assente_nao_dispara_aviso(self):
        diag = ag.diagnosticar("x.stl", {"geometria": {"dimensoes_mm": [20.0, 20.0, 20.0], "triangulos": 12,
                                                       "caixa_mm": [0.0, 0.0, 0.0, 20.0, 20.0, 20.0]}},
                               impressora=IMPRESSORA)
        self.assertFalse(diag["assento"]["fora_da_mesa"])
        self.assertFalse(diag["correcoes_disponiveis"]["assentar_mesa"])


class AplicacaoSTL(_Base):
    def test_polegadas_para_mm_em_stl_valida_e_original_intacto(self):
        f = self._stl("pequeno.stl", _cubo(5, 5, 5))
        sha_antes = hashlib.sha256(f.read_bytes()).hexdigest()
        plano = self._propor(f)
        self.assertTrue(plano["pode_aplicar"])
        self.assertTrue(plano["cabimento"]["escala_polegadas"]["detectada"])
        res = self._aplicar(plano, {"escala_polegadas": True}, nome="out_escala")
        self.assertTrue(Path(res["arquivo_saida"]).is_file())
        self.assertNotEqual(Path(res["arquivo_saida"]), f)
        self.assertEqual(hashlib.sha256(f.read_bytes()).hexdigest(), sha_antes)
        rep = analisar(res["arquivo_saida"], slots_pla_anycubic(), "0.4", "funcional", impressora=IMPRESSORA)
        self.assertEqual(rep["geometria"]["dimensoes_mm"], [127.0, 127.0, 127.0])
        self.assertEqual(rep["geometria"]["triangulos"], 12)
        self.assertEqual(res["correcoes_geom"]["fator"], 25.4)
        self.assertEqual(res["arquivo_saida_sha256"], hashlib.sha256(Path(res["arquivo_saida"]).read_bytes()).hexdigest())

    def test_assento_em_stl_z_minimo_em_zero(self):
        f = self._stl("flutua.stl", _cubo(20, 20, 20, oz=-10))
        plano = self._propor(f)
        self.assertTrue(plano["cabimento"]["assento"]["fora_da_mesa"])
        res = self._aplicar(plano, {"assentar_mesa": True}, nome="out_assento")
        rep = analisar(res["arquivo_saida"], slots_pla_anycubic(), "0.4", "funcional", impressora=IMPRESSORA)
        self.assertEqual(rep["geometria"]["dimensoes_mm"], [20.0, 20.0, 20.0])
        self.assertEqual(rep["medicoes"]["caixa_mm"]["min"][2], 0.0)

    def test_sem_correcao_mantem_geometria_original(self):
        f = self._stl("normal.stl", _cubo(20, 20, 20))
        plano = self._propor(f)
        res = self._aplicar(plano, None, nome="out_normal")
        rep = analisar(res["arquivo_saida"], slots_pla_anycubic(), "0.4", "funcional", impressora=IMPRESSORA)
        self.assertEqual(rep["geometria"]["dimensoes_mm"], [20.0, 20.0, 20.0])
        self.assertNotIn("correcoes_geom", res)

    def test_correcao_nao_disponivel_e_recusada(self):
        f = self._stl("normal2.stl", _cubo(20, 20, 20))
        plano = self._propor(f)
        with self.assertRaises(ErroPreparacao) as ctx:
            self._aplicar(plano, {"escala_polegadas": True}, nome="out_recusado")
        self.assertEqual(ctx.exception.codigo, "correcao-nao-disponivel")

    def test_confirmado_falso_e_recusado(self):
        f = self._stl("conf.stl", _cubo(5, 5, 5))
        plano = self._propor(f)
        pp = self.dir / "pconf.json"
        pp.write_text(json.dumps(plano, ensure_ascii=False), encoding="utf-8")
        sha = hashlib.sha256(pp.read_bytes()).hexdigest()
        with self.assertRaises(ErroPreparacao) as ctx:
            aplicar(str(pp), str(self.dir / "out_conf"), confirmacao={"plano_id": plano["plano_id"],
                                                                     "sha256_plano": sha,
                                                                     "correcoes": {"escala_polegadas": True}})
        self.assertEqual(ctx.exception.codigo, "confirmacao-em-falta")

    def test_sha_desatualizado_e_recusado(self):
        f = self._stl("sha.stl", _cubo(20, 20, 20))
        plano = self._propor(f)
        pp = self.dir / "psha.json"
        pp.write_text(json.dumps(plano, ensure_ascii=False), encoding="utf-8")
        with self.assertRaises(ErroPreparacao) as ctx:
            aplicar(str(pp), str(self.dir / "out_sha"), confirmacao={"aplicar": True, "plano_id": plano["plano_id"],
                                                                    "sha256_plano": "0" * 64})
        self.assertEqual(ctx.exception.codigo, "confirmacao-desatualizada")


class Aplicacao3MF(_Base):
    def test_3mf_simples_assento_sem_quebrar_membros(self):
        f = self._3mf("simples.3mf", _cubo(20, 20, 20, oz=-10))
        plano = self._propor(f)
        self.assertTrue(plano["pode_aplicar"], plano.get("bloqueios"))
        self.assertTrue(plano["cabimento"]["correcoes_disponiveis"]["assentar_mesa"])
        res = self._aplicar(plano, {"assentar_mesa": True}, nome="out_3mf")
        rep = analisar(res["arquivo_saida"], slots_pla_anycubic(), "0.4", "funcional", impressora=IMPRESSORA)
        self.assertEqual(rep["geometria"]["dimensoes_mm"], [20.0, 20.0, 20.0])
        self.assertEqual(rep["medicoes"]["caixa_mm"]["min"][2], 0.0)
        self.assertEqual(rep["geometria"]["triangulos"], 12)

    def test_3mf_complexo_com_pintura_nao_permite_correcao(self):
        amostra = RAIZ / "amostras" / "bambu-multicor-pintado.3mf"
        servico.guardar_slots(slots_vermelho_azul_anycubic(vazios_com_chaves=True))
        tid, pasta = servico.novo_trabalho_dir()
        shutil.copy2(amostra, pasta / amostra.name)
        plano = servico.propor_trabalho(tid, "0.4", "funcional", False, impressora=IMPRESSORA)
        disp = plano["cabimento"]["correcoes_disponiveis"]
        self.assertFalse(disp["escala_polegadas"])
        self.assertFalse(disp["assentar_mesa"])
        with self.assertRaises(ErroPreparacao) as ctx:
            servico.aplicar_plano(plano["plano_id"], True, plano["sha256_plano"],
                                  correcoes={"escala_polegadas": True})
        self.assertEqual(ctx.exception.codigo, "correcao-nao-disponivel")


class ValidacaoPosAplicacao(_Base):
    def test_sem_correcao_valida_igualdade_de_geometria(self):
        f = self._stl("v1.stl", _cubo(20, 20, 20))
        plano = self._propor(f)
        pp = self.dir / "pv1.json"
        pp.write_text(json.dumps(plano, ensure_ascii=False), encoding="utf-8")
        sha = hashlib.sha256(pp.read_bytes()).hexdigest()
        res = aplicar(str(pp), str(self.dir / "out_v1"), confirmacao={"aplicar": True, "plano_id": plano["plano_id"],
                                                                      "sha256_plano": sha})
        v = validar(str(pp), res["arquivo_saida"], str(self.dir / "val_v1"))
        est = v["estrutural"]
        self.assertTrue(est["ok"], est.get("erros"))
        self.assertNotIn("transformacao_geometrica", est)

    def test_correcao_aplicada_pelo_motor_valida_transformacao_exata(self):
        f = self._stl("v2.stl", _cubo(5, 5, 5))
        plano = self._propor(f)
        res = self._aplicar(plano, {"escala_polegadas": True}, nome="out_v2")
        self.assertEqual(res["correcoes_geom"]["fator"], 25.4)
        pp = self.dir / "plano_out_v2.json"
        # O serviço é quem persiste o estado no plano; aqui (motor isolado)
        # simula-se esse registo confirmado para o validador.
        plano_confirmado = json.loads(pp.read_text(encoding="utf-8"))
        plano_confirmado["correcoes_geom_aplicadas"] = {"escala_polegadas": True, "assentar_mesa": False}
        pp.write_text(json.dumps(plano_confirmado, ensure_ascii=False), encoding="utf-8")
        v = validar(str(pp), res["arquivo_saida"], str(self.dir / "val_v2"))
        est = v["estrutural"]
        self.assertTrue(est["ok"], est.get("erros"))
        t = est["transformacao_geometrica"]
        self.assertTrue(t["ok"])
        self.assertEqual(t["encontrado"]["dimensoes_mm"], [127.0, 127.0, 127.0])
        self.assertEqual(t["encontrado"]["triangulos"], 12)

    def test_validar_atraves_do_servico_com_correcao_persistida(self):
        f = self._stl("v3.stl", _cubo(5, 5, 5))
        tid, pasta = servico.novo_trabalho_dir()
        shutil.copy2(f, pasta / f.name)
        plano = servico.propor_trabalho(tid, "0.4", "funcional", False, impressora=IMPRESSORA)
        res = servico.aplicar_plano(plano["plano_id"], True, plano["sha256_plano"],
                                    correcoes={"escala_polegadas": True})
        self.assertEqual(res["plano"]["correcoes_geom_aplicadas"], {"escala_polegadas": True, "assentar_mesa": False})
        chaves = {a.get("chave") for a in res["plano"]["diff"]["alteracoes"]}
        self.assertIn("geometria_escala_polegadas", chaves)
        v = servico.validar_plano(plano["plano_id"])
        val = v["validacao"]
        self.assertTrue(val["estrutural"]["ok"], val["estrutural"].get("erros"))
        self.assertTrue(val["estrutural"]["transformacao_geometrica"]["ok"])

    def test_validar_atraves_do_servico_3mf_com_correcao_persistida(self):
        f = self._3mf("v4.3mf", _cubo(20, 20, 20, oz=-10))
        tid, pasta = servico.novo_trabalho_dir()
        shutil.copy2(f, pasta / f.name)
        plano = servico.propor_trabalho(tid, "0.4", "funcional", False, impressora=IMPRESSORA)
        res = servico.aplicar_plano(plano["plano_id"], True, plano["sha256_plano"],
                                    correcoes={"assentar_mesa": True})
        self.assertIn("geometria_assentar_mesa", {a.get("chave") for a in res["plano"]["diff"]["alteracoes"]})
        v = servico.validar_plano(plano["plano_id"])
        val = v["validacao"]
        self.assertTrue(val["estrutural"]["ok"], val["estrutural"].get("erros"))
        self.assertTrue(val["estrutural"]["transformacao_geometrica"]["ok"])


class VistaMCP(unittest.TestCase):
    def test_vista_plano_expoe_cabimento_sem_valores_de_calibracao(self):
        from servidor import mcp_vista

        plano = {"plano_id": "p1", "sha256_plano": "0" * 64, "tipo": "stl", "pode_aplicar": True,
                 "cabimento": {"dimensoes_mm": [5.0, 5.0, 5.0], "dimensoes_cm": [0.5, 0.5, 0.5], "cabe": True,
                               "excede": [], "mesa": {"disponivel": True, "x_mm": 350.0, "y_mm": 350.0, "z_mm": 350.0},
                               "escala_polegadas": {"detectada": True}, "assento": {"fora_da_mesa": False},
                               "correcoes_disponiveis": {"escala_polegadas": True, "assentar_mesa": False}}}
        vista = mcp_vista.vista_plano(plano)
        cab = vista["cabimento"]
        self.assertEqual(cab["dimensoes_mm"], [5.0, 5.0, 5.0])
        self.assertEqual(cab["mesa"]["x_mm"], 350.0)
        self.assertTrue(cab["escala_polegadas_provavel"])
        self.assertTrue(cab["correcoes_disponiveis"]["escala_polegadas"])
        self.assertFalse(cab["correcoes_disponiveis"]["assentar_mesa"])


class InterfaceETraducoes(unittest.TestCase):
    def _app(self) -> str:
        return (WEB / "app.js").read_text(encoding="utf-8")

    def _textos(self) -> dict:
        cat = (WEB / "idiomas.js").read_text(encoding="utf-8")
        a = cat.index("const TEXTOS = ") + len("const TEXTOS = ")
        b = cat.index(";\n  const REGRAS", a)
        return json.loads(cat[a:b])

    def test_interface_mostra_cabimento_cm_e_atalho_divisao(self):
        app = self._app()
        for trecho in ("function blocoCabimentoMesa", "revisao-cabimento", "btn-ir-divisao",
                       "bloco-divisao", "Abrir Suportes e divisão do modelo", "dimensoes_cm",
                       "corr-escala-polegadas", "corr-assentar-mesa", "correcoes_ui_escala",
                       "correcoes_ui_assentar", "payloadAplicar.correcoes"):
            self.assertIn(trecho, app)

    def test_interface_envia_correcoes_so_quando_disponiveis(self):
        app = self._app()
        self.assertIn("if (corrDisp.escala_polegadas && plano.correcoes_ui_escala) correcoes.escala_polegadas = true;", app)
        self.assertIn("if (corrDisp.assentar_mesa && plano.correcoes_ui_assentar) correcoes.assentar_mesa = true;", app)
        self.assertIn("if (Object.keys(correcoes).length) payloadAplicar.correcoes = correcoes;", app)

    def test_traducoes_tem_as_novas_chaves_em_en_fr(self):
        textos = self._textos()
        self.assertEqual(set(textos["en"]), set(textos["fr"]))
        for chave in ("Tamanho da peça e mesa da impressora", "Abrir Suportes e divisão do modelo",
                      " Converter escala de polegadas para milímetros (×25,4) na cópia nova",
                      " Assentar a peça na mesa (base em Z=0) na cópia nova",
                      "Correção opcional pedida"):
            for lang in ("en", "fr"):
                self.assertIn(chave, textos[lang], f"falta {chave!r} em {lang}")
                self.assertTrue(textos[lang][chave].strip())

    def test_regras_dinamicas_existem_nos_tres_idiomas(self):
        cat = (WEB / "idiomas.js").read_text(encoding="utf-8")
        self.assertIn('const REGRAS = {', cat)
        self.assertIn('"Part: $1 mm ($2 cm)."', cat)
        self.assertIn('"Pièce : $1 mm ($2 cm)."', cat)
        self.assertIn('"Plateau réel de $1 : $2 × $3 × $4 mm."', cat)
        self.assertIn('"Actual bed of $1: $2 × $3 × $4 mm."', cat)

    def test_css_tem_estilos_das_correcoes(self):
        css = (WEB / "estilo.css").read_text(encoding="utf-8")
        for trecho in (".bloco-cabimento", ".cabimento-correcoes", ".campo-check"):
            self.assertIn(trecho, css)


if __name__ == "__main__":
    unittest.main()
