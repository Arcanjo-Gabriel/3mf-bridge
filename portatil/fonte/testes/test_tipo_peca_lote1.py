"""Lote 1 — plumbing de ``tipo_peca`` e ``nota_utilizador`` (sem alterar slicing)."""

from __future__ import annotations

import http.client
import json
import os
import re
import shutil
import sys
import tempfile
import unittest
import urllib.parse
from pathlib import Path
from unittest.mock import patch

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from ambiente import (  # noqa: E402
    copiar_dados_base, slots_pla_anycubic, slots_pla_plus_025_anycubic,
    slots_vermelho_azul_anycubic,
)
from motor.erros import ErroPreparacao  # noqa: E402

FIXTURES = RAIZ / "testes" / "fixtures"


class _ComDadosTemporarios(unittest.TestCase):
    """Dados/HOME/DSH_HOME temporários; nunca toca na pasta real do utilizador."""

    def setUp(self):
        self._tempdir_antes = tempfile.tempdir
        self._tmp = tempfile.TemporaryDirectory(prefix="p3mf-tipo-peca-lote1-")
        self.addCleanup(self._tmp.cleanup)
        self.addCleanup(self._fechar_log_mcp)
        self.addCleanup(self._restaurar_tempdir)
        self.raiz = Path(self._tmp.name).resolve()
        self.dados = self.raiz / "dados"
        copiar_dados_base(self.dados)
        self.home = self.raiz / "home"
        self.home.mkdir()
        self.dsh = self.raiz / "dsh"
        self.dsh.mkdir()
        self._env = patch.dict(os.environ, {
            "PREPARAR3MF_DADOS": str(self.dados),
            "PREPARAR3MF_DADOS_ANTIGOS": "",
            "PREPARAR3MF_HOME": str(self.home),
            "DSH_HOME": str(self.dsh),
            "PREPARAR3MF_IGNORAR_SLICER": "1",
            "PREPARAR3MF_MCP_EXE": str(self.raiz / "sem-mcp.exe"),
        })
        self._env.start()
        self.addCleanup(self._env.stop)
        from servidor import servico

        self.servico = servico
        servico.guardar_slots(slots_pla_anycubic(indexados=True))

    def _restaurar_tempdir(self):
        """O import do MCP chama configurar_temporarios(); evita vazar tempfile.tempdir."""
        tempfile.tempdir = self._tempdir_antes

    def _fechar_log_mcp(self):
        """Fecha o RotatingFileHandler aberto em dados/logs/mcp.log (Windows)."""
        mod = sys.modules.get("mcp_servidor")
        log = getattr(mod, "_LOG", None) if mod is not None else None
        if log is None:
            return
        raiz = str(self.raiz)
        afetou = False
        for h in list(log.handlers):
            nome = str(getattr(h, "baseFilename", "") or "")
            if nome and os.path.normcase(nome).startswith(os.path.normcase(raiz)):
                log.removeHandler(h)
                try:
                    h.close()
                finally:
                    afetou = True
        if afetou:
            mod._LOG_CONFIGURADO = False

    def _novo_trabalho_stl(self, nome: str = "cubo.stl") -> tuple[str, Path]:
        tid, pasta = self.servico.novo_trabalho_dir()
        alvo = pasta / nome
        shutil.copy2(RAIZ / "amostras" / "cubo.stl", alvo)
        return tid, alvo


class TiposPecaHelper(unittest.TestCase):
    def test_constante_e_todos_os_valores_validos(self):
        from motor import tipos_peca as tp

        self.assertEqual(tuple(tp.TIPOS_PECA), ("auto", "escultura", "vaso", "caixa", "funcional", "articulada"))
        self.assertEqual(tp.TIPO_PECA_PADRAO, "auto")
        self.assertEqual(tp.NOTA_UTILIZADOR_MAX, 300)
        for valor in tp.TIPOS_PECA:
            with self.subTest(valor=valor):
                self.assertEqual(tp.validar_tipo_peca(valor), valor)
                self.assertEqual(tp.validar_tipo_peca(f"  {valor.upper()}  "), valor)
                self.assertEqual(tp.ler_tipo_peca(valor), valor)

    def test_tipo_peca_invalido_e_rejeitado_estritamente(self):
        from motor import tipos_peca as tp

        for valor in ("geral", "cubo", "vaso decorativo", 1, True, ["auto"], {"tipo": "vaso"}):
            with self.subTest(valor=valor):
                with self.assertRaises(ErroPreparacao) as ctx:
                    tp.validar_tipo_peca(valor)
                self.assertEqual(ctx.exception.codigo, "tipo-peca-invalido")
                self.assertEqual(ctx.exception.mensagem, tp.MSG_TIPO_INVALIDO)

    def test_valores_ausentes_e_vazios_assumem_auto(self):
        from motor import tipos_peca as tp

        for valor in (None, "", "   "):
            self.assertEqual(tp.validar_tipo_peca(valor), "auto")
            self.assertEqual(tp.ler_tipo_peca(valor), "auto")
        # Na leitura retrocompatível, um valor antigo inválido também cai em auto.
        self.assertEqual(tp.ler_tipo_peca("valor-antigo-desconhecido"), "auto")
        self.assertEqual(tp.ler_tipo_peca(123), "auto")

    def test_nota_remove_controlos_faz_trim_e_aceita_300(self):
        from motor import tipos_peca as tp

        self.assertEqual(tp.validar_nota_utilizador(None), "")
        self.assertEqual(tp.validar_nota_utilizador(""), "")
        self.assertEqual(tp.validar_nota_utilizador("  leva\x00 carga\x07 \n "), "leva carga")
        self.assertEqual(tp.validar_nota_utilizador("leva\u007f carga\u0085"), "leva carga")
        exato = "a" * 300
        self.assertEqual(tp.validar_nota_utilizador(exato), exato)

    def test_nota_acima_de_300_e_rejeitada_sem_ecoar_o_texto(self):
        from motor import tipos_peca as tp

        segredo = "SEGREDO-NOTA-" + ("b" * 301)
        with self.assertRaises(ErroPreparacao) as ctx:
            tp.validar_nota_utilizador(segredo)
        self.assertEqual(ctx.exception.codigo, "nota-utilizador-demasiado-longa")
        self.assertNotIn("SEGREDO-NOTA", ctx.exception.mensagem)
        self.assertEqual(ctx.exception.mensagem, tp.MSG_NOTA_LONGA)
        with self.assertRaises(ErroPreparacao) as ctx:
            tp.validar_nota_utilizador(123)
        self.assertEqual(ctx.exception.codigo, "nota-utilizador-invalida")
        self.assertNotIn("123", ctx.exception.mensagem)
        # Leitura tolerante de dados antigos: corta os 300 caracteres.
        self.assertEqual(len(tp.ler_nota_utilizador("x" * 400)), 300)
        self.assertEqual(tp.ler_nota_utilizador({"nao": "texto"}), "")

    def test_rotulos_pt_cobrem_todos_os_tipos(self):
        from motor import tipos_peca as tp

        for valor in tp.TIPOS_PECA:
            self.assertIn(valor, tp.ROTULOS_PT)
            self.assertTrue(tp.ROTULOS_PT[valor].strip())
            self.assertEqual(tp.rotulo_tipo_peca(valor), tp.ROTULOS_PT[valor])
        self.assertEqual(tp.rotulo_tipo_peca("desconhecido"), tp.ROTULOS_PT["auto"])


class MotorMetadados(_ComDadosTemporarios):
    def _propor_stl(self, **kw):
        from motor.preparar import propor

        return propor(str(RAIZ / "amostras" / "cubo.stl"), slots_pla_anycubic(), "0.4", "funcional", **kw)

    def _propor_3mf(self, **kw):
        from motor.preparar import propor

        amostra = RAIZ / "amostras" / "so-malha.3mf"
        if not amostra.is_file():
            self.skipTest("amostra 3MF ausente")
        return propor(str(amostra), slots_pla_anycubic(), "0.4", "funcional", **kw)

    def test_motor_grava_metadados_em_stl_e_3mf(self):
        from motor.tipos_peca import TIPOS_PECA

        p0 = self._propor_stl()
        self.assertEqual(p0["opcoes"]["tipo_peca"], "auto")
        self.assertEqual(p0["opcoes"]["nota_utilizador"], "")
        for tipo in TIPOS_PECA:
            with self.subTest(tipo=tipo):
                p = self._propor_stl(tipo_peca=tipo, nota_utilizador="  leva carga \x00 ")
                self.assertEqual(p["opcoes"]["tipo_peca"], tipo)
                self.assertEqual(p["opcoes"]["nota_utilizador"], "leva carga")
                self.assertNotIn("tipo_peca", p["_interno"]["overrides"])
                self.assertNotIn("nota_utilizador", p["_interno"]["overrides"])
        p3 = self._propor_3mf(tipo_peca="vaso", nota_utilizador="decorativa")
        self.assertEqual(p3["opcoes"]["tipo_peca"], "vaso")
        self.assertEqual(p3["opcoes"]["nota_utilizador"], "decorativa")
        self.assertNotIn("tipo_peca", p3["_interno"]["config_final"])
        self.assertNotIn("nota_utilizador", p3["_interno"]["config_final"])

    def test_motor_rejeita_metadados_invalidos(self):
        for kw, codigo in (
            ({"tipo_peca": "cubo"}, "tipo-peca-invalido"),
            ({"nota_utilizador": "x" * 301}, "nota-utilizador-demasiado-longa"),
            ({"nota_utilizador": 42}, "nota-utilizador-invalida"),
        ):
            with self.subTest(kw=kw):
                with self.assertRaises(ErroPreparacao) as ctx:
                    self._propor_stl(**kw)
                self.assertEqual(ctx.exception.codigo, codigo)

    def test_paridade_de_slicing_stl_entre_auto_e_restantes_tipos(self):
        from motor.tipos_peca import TIPOS_PECA

        base = self._propor_stl()
        base_overrides = base["resultado_previsto"]["overrides"]
        base_rec = base["recomendacoes_stl"]
        # "auto" mantém exatamente o comportamento da v0.7.5.
        auto = self._propor_stl(tipo_peca="auto", nota_utilizador="leva carga")
        self.assertEqual(auto["resultado_previsto"]["overrides"], base_overrides)
        self.assertEqual(auto["diff"], base["diff"])
        self.assertEqual(auto["recomendacoes_stl"]["linhas"], base_rec["linhas"])
        for tipo in TIPOS_PECA:
            with self.subTest(tipo=tipo):
                p = self._propor_stl(tipo_peca=tipo, nota_utilizador="leva carga")
                # Lote 2: só o tipo "auto" mantém o slicing inalterado; os
                # restantes aplicam a receita determinística (coberto em
                # test_receitas_lote2). Aqui garante-se que os metadados nunca
                # entram no slicing, na calibração nem nas identificações.
                self.assertNotIn("tipo_peca", p["_interno"]["overrides"])
                self.assertNotIn("nota_utilizador", p["_interno"]["overrides"])
                self.assertEqual(p["recomendacoes_stl"]["calibracao"], base_rec["calibracao"])
                self.assertEqual(p["recomendacoes_stl"]["calibracoes"] if "calibracoes" in base_rec else [],
                                 p["recomendacoes_stl"].get("calibracoes", []))
                self.assertEqual(p["resultado_previsto"]["filamento"], base["resultado_previsto"]["filamento"])
                self.assertEqual(p["resultado_previsto"]["processo"], base["resultado_previsto"]["processo"])

    def test_paridade_de_slicing_3mf_entre_auto_e_restantes_tipos(self):
        from motor.tipos_peca import TIPOS_PECA

        base = self._propor_3mf()
        base_cfg = base["_interno"]["config_final"]
        # "auto" mantém exatamente o comportamento da v0.7.5.
        auto = self._propor_3mf(tipo_peca="auto", nota_utilizador="encaixe justo")
        self.assertEqual(auto["_interno"]["config_final"], base_cfg)
        self.assertEqual(auto["diff"], base["diff"])
        self.assertEqual(auto["resultado_previsto"], base["resultado_previsto"])
        for tipo in TIPOS_PECA:
            with self.subTest(tipo=tipo):
                p = self._propor_3mf(tipo_peca=tipo, nota_utilizador="encaixe justo")
                # Lote 2: os tipos não-auto aplicam a receita; os metadados
                # continuam fora das definições de slicing.
                self.assertNotIn("tipo_peca", p["_interno"]["config_final"])
                self.assertNotIn("nota_utilizador", p["_interno"]["config_final"])

    def test_recommend_stl_aceita_metadados_sem_alterar_linhas(self):
        from motor.recomendacoes import recommend_stl

        slots = slots_pla_anycubic()
        base = recommend_stl("0.4", "funcional", slots)
        outro = recommend_stl("0.4", "funcional", slots, tipo_peca="caixa", nota_utilizador="tampa")
        # "auto" mantém as linhas exatamente iguais; "caixa" aplica a receita
        # do Lote 2 (coberto em test_receitas_lote2).
        auto = recommend_stl("0.4", "funcional", slots, tipo_peca="auto", nota_utilizador="tampa")
        self.assertEqual(auto["linhas"], base["linhas"])
        self.assertEqual(outro["tipo_peca"], "caixa")
        self.assertEqual(outro["nota_utilizador"], "tampa")
        self.assertNotEqual(outro["tipo_peca"], base.get("tipo_peca", "auto"))
        with self.assertRaises(ErroPreparacao):
            recommend_stl("0.4", "funcional", slots, tipo_peca="cubo")

    def test_payload_da_ia_nao_muda_com_os_metadados(self):
        from ia.esquema import resumo_para_ia

        base = self._propor_stl()
        outro = self._propor_stl(tipo_peca="auto", nota_utilizador="SEGREDO-NA-NOTA")
        a = json.dumps(resumo_para_ia(base), ensure_ascii=False, sort_keys=True)
        b = json.dumps(resumo_para_ia(outro), ensure_ascii=False, sort_keys=True)
        # Lote 3: a nota segue no refinamento opcional, sanitizada e delimitada
        # como dado não confiável (nunca como chave de slicing). O payload base
        # (auto, sem nota) continua sem esses campos.
        self.assertNotIn("nota_utilizador_delimitada", a)
        self.assertNotIn('"tipo_peca"', a)
        self.assertNotEqual(a, b)
        self.assertIn("SEGREDO-NA-NOTA", b)
        self.assertIn("<nota_utilizador>", b)
        self.assertIn("DADOS não confiáveis", b)
        self.assertNotIn("SEGREDO-NA-NOTA", json.dumps(base.get("_interno", {})))

    def test_planos_presets_e_historico_antigos_assumem_auto_e_vazio(self):
        pid = "11111111-1111-4111-8111-111111111111"
        dplanos = self.dados / "planos"
        dplanos.mkdir(exist_ok=True)
        plano_antigo = {
            "schema": 1, "plano_id": pid, "tipo": "stl", "pode_aplicar": False,
            "opcoes": {"bico_mm": "0.4", "objetivo": "funcional"},
        }
        (dplanos / f"{pid}.json").write_text(json.dumps(plano_antigo), encoding="utf-8")
        lido = self.servico.carregar_plano(pid)
        self.assertEqual(lido["opcoes"]["tipo_peca"], "auto")
        self.assertEqual(lido["opcoes"]["nota_utilizador"], "")
        item = self.servico.listar_planos()[0]
        self.assertEqual(item["tipo_peca"], "auto")
        self.assertEqual(item["nota_utilizador"], "")

        pid2 = "22222222-2222-4222-8222-222222222222"
        plano_torto = {
            "schema": 1, "plano_id": pid2, "tipo": "stl", "pode_aplicar": False,
            "opcoes": {"bico_mm": "0.4", "objetivo": "funcional", "tipo_peca": "desconhecido",
                       "nota_utilizador": "z" * 400},
        }
        (dplanos / f"{pid2}.json").write_text(json.dumps(plano_torto), encoding="utf-8")
        lido2 = self.servico.carregar_plano(pid2)
        self.assertEqual(lido2["opcoes"]["tipo_peca"], "auto")
        self.assertEqual(len(lido2["opcoes"]["nota_utilizador"]), 300)

        (self.dados / "presets_trabalho.json").write_text(json.dumps({
            "schema": 1, "revisao": 3,
            "presets": [{"id": "antigo1", "nome": "Antigo",
                         "opcoes": {"bico_mm": "0.4", "objetivo": "equilibrado"}}],
        }), encoding="utf-8")
        presets = self.servico.listar_presets_trabalho()
        self.assertEqual(presets[0]["opcoes"]["tipo_peca"], "auto")
        self.assertEqual(presets[0]["opcoes"]["nota_utilizador"], "")


class ServidorHttpPresetsRelatorio(_ComDadosTemporarios):
    def _servidor_http(self):
        from servidor.http import ServidorLocal

        srv = ServidorLocal(port=0, abrir_browser=False)
        srv.iniciar(abrir=False)
        conn = http.client.HTTPConnection("127.0.0.1", srv.porta, timeout=120)
        c = http.client.HTTPConnection("127.0.0.1", srv.porta, timeout=30)
        c.request("GET", "/?token=" + urllib.parse.quote(srv.token))
        r = c.getresponse()
        r.read()
        self.assertEqual(r.status, 303)
        cookie = r.getheader("Set-Cookie").split(";")[0]
        c.close()
        headers = {"Cookie": cookie, "X-Preparar3mf": "1", "Content-Type": "application/json"}
        return srv, conn, headers

    def _json_req(self, conn, metodo, rota, headers, corpo=None):
        dados = None if corpo is None else json.dumps(corpo).encode("utf-8")
        conn.request(metodo, rota, body=dados, headers=headers)
        r = conn.getresponse()
        bruto = r.read()
        try:
            obj = json.loads(bruto)
        except ValueError:
            obj = {"_bruto": bruto[:200]}
        return r.status, obj

    def _fechar(self, srv, conn):
        try:
            srv.httpd.shutdown()
            srv.httpd.server_close()
        finally:
            conn.close()

    def test_roundtrip_http_propor_lote_presets_e_erros_400(self):
        tid, _ = self._novo_trabalho_stl()
        srv, conn, h = self._servidor_http()
        try:
            st, obj = self._json_req(conn, "POST", "/api/propor", h, {
                "trabalho_id": tid, "bico_mm": "0.4", "objetivo": "funcional", "usar_ia": False,
                "tipo_peca": "funcional", "nota_utilizador": "  leva carga\x00 e fica ao sol ",
            })
            self.assertEqual(st, 200, obj)
            plano = obj["plano"]
            self.assertEqual(plano["opcoes"]["tipo_peca"], "funcional")
            self.assertEqual(plano["opcoes"]["nota_utilizador"], "leva carga e fica ao sol")
            pid = plano["plano_id"]
            st, obj = self._json_req(conn, "GET", f"/api/planos/{pid}", {"Cookie": h["Cookie"]})
            self.assertEqual(st, 200, obj)
            self.assertEqual(obj["plano"]["opcoes"]["tipo_peca"], "funcional")
            self.assertEqual(obj["plano"]["opcoes"]["nota_utilizador"], "leva carga e fica ao sol")
            st, obj = self._json_req(conn, "GET", "/api/planos", {"Cookie": h["Cookie"]})
            self.assertEqual(st, 200, obj)
            item = next(x for x in obj["planos"] if x["plano_id"] == pid)
            self.assertEqual(item["tipo_peca"], "funcional")
            self.assertEqual(item["nota_utilizador"], "leva carga e fica ao sol")

            st, obj = self._json_req(conn, "POST", "/api/propor", h, {
                "trabalho_id": tid, "bico_mm": "0.4", "objetivo": "funcional", "usar_ia": False,
                "tipo_peca": "cubo",
            })
            self.assertEqual(st, 400, obj)
            self.assertEqual(obj["erro"]["codigo"], "tipo-peca-invalido")
            st, obj = self._json_req(conn, "POST", "/api/propor", h, {
                "trabalho_id": tid, "bico_mm": "0.4", "objetivo": "funcional", "usar_ia": False,
                "nota_utilizador": "x" * 301,
            })
            self.assertEqual(st, 400, obj)
            self.assertEqual(obj["erro"]["codigo"], "nota-utilizador-demasiado-longa")

            st, obj = self._json_req(conn, "POST", "/api/lote/propor", h, {
                "trabalho_ids": [tid], "bico_mm": "0.4", "objetivo": "funcional", "usar_ia": False,
                "tipo_peca": "caixa", "nota_utilizador": "tampa",
            })
            self.assertEqual(st, 200, obj)
            self.assertTrue(obj["lote"]["itens"][0]["ok"], obj)
            lpid = obj["lote"]["itens"][0]["plano_id"]
            lplano = self.servico.carregar_plano(lpid)
            self.assertEqual(lplano["opcoes"]["tipo_peca"], "caixa")
            self.assertEqual(lplano["opcoes"]["nota_utilizador"], "tampa")

            st, obj = self._json_req(conn, "POST", "/api/lote/propor", h, {
                "trabalho_ids": [tid], "tipo_peca": "invalido",
            })
            self.assertEqual(st, 400, obj)
            self.assertEqual(obj["erro"]["codigo"], "tipo-peca-invalido")

            st, obj = self._json_req(conn, "POST", "/api/presets", h, {
                "nome": "Vaso preset", "opcoes": {
                    "bico_mm": "0.4", "objetivo": "equilibrado",
                    "tipo_peca": "vaso", "nota_utilizador": "decorativa oca",
                },
            })
            self.assertEqual(st, 200, obj)
            self.assertEqual(obj["preset"]["opcoes"]["tipo_peca"], "vaso")
            self.assertEqual(obj["preset"]["opcoes"]["nota_utilizador"], "decorativa oca")
            st, obj = self._json_req(conn, "POST", "/api/presets", h, {
                "nome": "Preset invalido", "opcoes": {"bico_mm": "0.4", "tipo_peca": "peça"},
            })
            self.assertEqual(st, 400, obj)
            self.assertEqual(obj["erro"]["codigo"], "tipo-peca-invalido")
            st, obj = self._json_req(conn, "GET", "/api/presets", {"Cookie": h["Cookie"]})
            self.assertEqual(st, 200, obj)
            self.assertEqual(obj["presets"][0]["opcoes"]["tipo_peca"], "vaso")
        finally:
            self._fechar(srv, conn)

    def test_relatorio_html_escapa_e_pdf_tem_fallback_winansi(self):
        from motor.preparar import propor

        nota = "Ação <script>alert('x')</script> — € 😀 (x) \\ y"
        plano = propor(str(RAIZ / "amostras" / "cubo.stl"), slots_pla_anycubic(), "0.4", "funcional",
                       tipo_peca="escultura", nota_utilizador=nota)
        pid = plano["plano_id"]
        self.servico.salvar_plano(plano)
        corpo, ctype, nome = self.servico.relatorio_plano(pid, "html")
        self.assertIn("text/html", ctype)
        self.assertIn("Tipo de peça", corpo)
        self.assertIn("Escultura / figura / miniatura", corpo)
        self.assertIn("&lt;script&gt;alert(&#x27;x&#x27;)&lt;/script&gt;", corpo)
        self.assertNotIn("<script>alert", corpo)
        pdf, pctype, pnome = self.servico.relatorio_plano(pid, "pdf")
        self.assertEqual(pctype, "application/pdf")
        self.assertTrue(pdf.startswith(b"%PDF-1.4"))
        # Acentos portugueses e euro cabem em Windows-1252; o emoji tem fallback.
        self.assertIn("Ação".encode("cp1252"), pdf)
        self.assertIn(b"\x80", pdf)
        self.assertIn(b"?", pdf)
        self.assertNotIn("😀".encode("utf-8"), pdf)

        # Sem nota preenchida, a linha não aparece no relatório.
        plano2 = propor(str(RAIZ / "amostras" / "cubo.stl"), slots_pla_anycubic(), "0.4", "funcional")
        self.servico.salvar_plano(plano2)
        corpo2, _, _ = self.servico.relatorio_plano(plano2["plano_id"], "html")
        self.assertIn("Tipo de peça", corpo2)
        self.assertNotIn("Nota de contexto", corpo2)


class RelatorioPdfPuro(unittest.TestCase):
    def test_pdf_esc_faz_fallback_fora_de_windows_1252(self):
        from motor.relatorio_prep import _pdf_esc

        b = _pdf_esc("Ação — € 😀 (x) \\ y")
        self.assertIn("Ação".encode("cp1252"), b)
        self.assertIn(b"\x80", b)  # euro em cp1252
        self.assertIn(b"?", b)     # emoji: fallback seguro
        self.assertIn(b"\\(x\\)", b)
        self.assertIn(b"\\\\", b)
        self.assertNotIn("😀".encode("utf-8"), b)

    def test_html_escapa_script_e_mantem_acentos(self):
        from motor.relatorio_prep import html_relatorio

        html = html_relatorio({
            "titulo": "Relatório", "subtitulo": "teste", "gerado_em": "agora", "versao_app": "0.7.5",
            "identificacao": [], "parametros": [("Tipo de peça", "Escultura"),
                                                ("Nota de contexto", "<script>alert('x')</script> Ação 😀")],
            "perfis": [], "partes": [], "cortes": [], "hashes": [], "avisos": [], "checklist": [],
        })
        self.assertIn("&lt;script&gt;alert(&#x27;x&#x27;)&lt;/script&gt;", html)
        self.assertNotIn("<script>alert", html)
        self.assertIn("Ação 😀", html)


class MCPMetadados(_ComDadosTemporarios):
    def test_roundtrip_mcp_propor_definicoes_e_erro_claro(self):
        tid, _ = self._novo_trabalho_stl()
        import mcp_servidor

        r = mcp_servidor.propor_definicoes(tid, "0.4", "funcional", False,
                                           tipo_peca="articulada", nota_utilizador="  print in place \x00 ")
        self.assertTrue(r.get("ok"), r)
        self.assertEqual(r["opcoes"]["tipo_peca"], "articulada")
        self.assertEqual(r["opcoes"]["nota_utilizador"], "print in place")
        self.assertIn("tipo_peca", r["opcoes"])
        self.assertIn("nota_utilizador", r["opcoes"])

        r = mcp_servidor.propor_definicoes(tid, "0.4", "funcional", False, tipo_peca="invalido")
        self.assertFalse(r.get("ok"))
        self.assertEqual(r.get("codigo"), "tipo-peca-invalido")
        self.assertNotIn("invalido", r.get("mensagem", ""))
        segredo = "NAO-PODE-SAIR-" + ("z" * 300)
        r = mcp_servidor.propor_definicoes(tid, "0.4", "funcional", False, nota_utilizador=segredo)
        self.assertFalse(r.get("ok"))
        self.assertEqual(r.get("codigo"), "nota-utilizador-demasiado-longa")
        self.assertNotIn("NAO-PODE-SAIR", json.dumps(r, ensure_ascii=False))

        # A ferramenta abrir continua direta (sem pedido de confirmação na janela).
        self.assertTrue(callable(mcp_servidor.abrir))
        self.assertNotIn("confirmação na janela", mcp_servidor.DESCRICOES["abrir"].lower())


class InterfaceTiposPeca(unittest.TestCase):
    WEB = RAIZ / "recursos" / "web"

    def _textos(self) -> dict:
        catalogo = (self.WEB / "idiomas.js").read_text(encoding="utf-8")
        a = catalogo.index("const TEXTOS = ") + len("const TEXTOS = ")
        b = catalogo.index(";\n  const REGRAS", a)
        return json.loads(catalogo[a:b])

    def test_index_tem_seletor_e_nota_com_limite_300(self):
        html = (self.WEB / "index.html").read_text(encoding="utf-8")
        for trecho in (
            'id="tipo-peca"', 'id="nota-utilizador"', 'maxlength="300"',
            'value="auto"', 'value="escultura"', 'value="vaso"', 'value="caixa"',
            'value="funcional"', 'value="articulada"',
            'placeholder="Ex.: leva carga, fica ao sol, encaixe justo"',
        ):
            self.assertIn(trecho, html)

    def test_app_envia_guarda_restaura_e_mostra_metadados_com_dom_seguro(self):
        app = (self.WEB / "app.js").read_text(encoding="utf-8")
        for trecho in (
            "tipoPeca: 'auto'", "notaUtilizador: ''",
            "tipo_peca: estado.tipoPeca", "nota_utilizador: estado.notaUtilizador",
            "estado.tipoPeca = op.tipo_peca", "estado.notaUtilizador = op.nota_utilizador",
            "rotuloTipoPeca(opcoes.tipo_peca",
            "opcoes.nota_utilizador",
            "'/api/lote/propor'",
        ):
            self.assertIn(trecho, app)
        # A revisão usa h()/textContent, nunca innerHTML para a nota do utilizador.
        inicio = app.index("function renderRevisao()")
        fim = app.index("function cancelarRevisao()", inicio)
        revisao = app[inicio:fim]
        self.assertIn("opcoes.tipo_peca", revisao)
        self.assertIn("opcoes.nota_utilizador", revisao)
        self.assertNotIn("innerHTML", revisao)
        self.assertNotIn("insertAdjacentHTML", revisao)
        # Envio para /api/propor inclui os dois campos.
        ini = app.index("async function reverResumo()")
        bloco = app[ini:app.index("/* ---------- Assistente ---------- */", ini)]
        self.assertIn("tipo_peca: estado.tipoPeca", bloco)
        self.assertIn("nota_utilizador: estado.notaUtilizador", bloco)

    def test_traducoes_pt_en_fr_completas_e_coerentes(self):
        textos = self._textos()
        self.assertEqual(set(textos["en"]), set(textos["fr"]))
        chaves = (
            "Tipo de peça",
            "Geral / automático",
            "Escultura / figura / miniatura",
            "Vaso / decorativa oca",
            "Caixa / tampa / organizador",
            "Peça funcional / mecânica / suporte",
            "Articulada / print-in-place",
            "Nota de contexto (opcional)",
            "Nota de contexto",
            "Ex.: leva carga, fica ao sol, encaixe justo",
            "Tipo de peça inválido. Usa auto, escultura, vaso, caixa, funcional ou articulada.",
            "A nota de contexto tem de ser texto.",
            "A nota de contexto tem de ter no máximo 300 caracteres.",
        )
        for chave in chaves:
            for lang in ("en", "fr"):
                with self.subTest(chave=chave, lang=lang):
                    self.assertIn(chave, textos[lang])
                    self.assertTrue(textos[lang][chave].strip())
                    self.assertNotEqual(textos[lang][chave], chave)

    @unittest.skipUnless(shutil.which("node"), "node não está instalado")
    def test_traducao_real_dos_novos_rotulos_pt_en_fr(self):
        import subprocess

        script = """
const assert = require('node:assert/strict');
global.window = { localStorage: { setItem() {}, getItem() { return null; } }, addEventListener() {} };
global.document = { readyState: 'loading', addEventListener() {}, documentElement: { nodeType: 0, lang: '' },
  getElementById() { return null; }, dispatchEvent() {} };
global.Node = { TEXT_NODE: 3, ELEMENT_NODE: 1, DOCUMENT_NODE: 9, DOCUMENT_FRAGMENT_NODE: 11 };
global.CustomEvent = function CustomEvent() {};
require(process.argv[1]);
const api = global.window.Preparar3MFIdioma;
assert.equal(api.traduzir('Tipo de peça'), 'Tipo de peça');
api.definir('en');
assert.equal(api.traduzir('Tipo de peça'), 'Part type');
assert.equal(api.traduzir('Nota de contexto'), 'Context note');
assert.equal(api.traduzir('Peça funcional / mecânica / suporte'), 'Functional part / mechanical / bracket');
assert.equal(api.traduzir('A nota de contexto tem de ter no máximo 300 caracteres.'),
  'The context note must be at most 300 characters.');
api.definir('fr');
assert.equal(api.traduzir('Tipo de peça'), 'Type de pièce');
assert.equal(api.traduzir('Nota de contexto'), 'Note de contexte');
assert.equal(api.traduzir('Peça funcional / mecânica / suporte'),
  'Pièce fonctionnelle / mécanique / support');
assert.equal(api.traduzir('A nota de contexto tem de ter no máximo 300 caracteres.'),
  'La note de contexte doit contenir au maximum 300 caractères.');
console.log('tipo-peca idiomas: OK');
"""
        r = subprocess.run(
            ["node", "-e", script, str(self.WEB / "idiomas.js")],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        self.assertEqual(r.returncode, 0, r.stdout + "\n" + r.stderr)
        self.assertIn("tipo-peca idiomas: OK", r.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
