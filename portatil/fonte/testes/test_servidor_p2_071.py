"""Testes de regressão dos achados P2/P3 do ciclo local pós-revisão 8 (0.7.1).

Cobrem NET-01, INT-01, BATCH-01, LNK-02, DIV-01, OPS-01/02/03 e CON-04/05.
Todos os testes usam dados temporários (PREPARAR3MF_DADOS, HOME/DSH_HOME).
Contra a fonte original, os testes falham nos pontos confirmados no relatório
REVISAO-CODIGO-0.7.1.md; depois das correções passam.
"""

from __future__ import annotations

import hashlib
import http.client
import json
import os
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from motor.erros import ErroPreparacao  # noqa: E402
from motor import VERSAO  # noqa: E402
from ambiente import copiar_dados_base, slots_pla_anycubic  # noqa: E402

class _ComDadosTemporarios(unittest.TestCase):
    """dados, HOME e DSH_HOME isolados em diretórios temporários."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="p3mf-p2-")
        self.addCleanup(self._tmp.cleanup)
        # Caminho canónico: no Windows CI o TEMP pode chegar como alias 8.3.
        self.raiz_tmp = Path(self._tmp.name).resolve()
        self.dados = self.raiz_tmp / "dados"
        copiar_dados_base(self.dados)
        self.home = self.raiz_tmp / "home"
        self.home.mkdir()
        self.dsh = self.raiz_tmp / "dsh"
        self.dsh.mkdir()
        self._env = patch.dict(os.environ, {
            "PREPARAR3MF_DADOS": str(self.dados),
            "PREPARAR3MF_DADOS_ANTIGOS": "",
            "PREPARAR3MF_HOME": str(self.home),
            "DSH_HOME": str(self.dsh),
            "PREPARAR3MF_IGNORAR_SLICER": "1",
            "PREPARAR3MF_MCP_EXE": str(self.raiz_tmp / "sem-mcp.exe"),
        })
        self._env.start()
        self.addCleanup(self._env.stop)


# ---------------------------------------------------------------------------
# NET-01 — corpo HTTP, conversões numéricas, 413 e Host
# ---------------------------------------------------------------------------
def _pedido_bruto(porta: int, pedido: bytes, timeout: float = 10.0):
    with socket.create_connection(("127.0.0.1", porta), timeout=timeout) as s:
        s.sendall(pedido)
        s.settimeout(timeout)
        partes = []
        while True:
            try:
                bloco = s.recv(65536)
            except socket.timeout:
                break
            if not bloco:
                break
            partes.append(bloco)
    bruto = b"".join(partes)
    cabecalho, _, corpo = bruto.partition(b"\r\n\r\n")
    linhas = cabecalho.decode("latin-1").split("\r\n")
    pedacos = linhas[0].split() if linhas else []
    status = int(pedacos[1]) if len(pedacos) > 1 and pedacos[1].isdigit() else 0
    return status, linhas, corpo


class NET01HTTP(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="p3mf-net01-")
        cls.dados = Path(cls.tmp.name) / "dados"
        copiar_dados_base(cls.dados)
        cls.env = patch.dict(os.environ, {
            "PREPARAR3MF_DADOS": str(cls.dados),
            "PREPARAR3MF_DADOS_ANTIGOS": "",
            "PREPARAR3MF_HOME": str(Path(cls.tmp.name) / "home"),
            "DSH_HOME": str(Path(cls.tmp.name) / "dsh"),
            "PREPARAR3MF_IGNORAR_SLICER": "1",
        })
        cls.env.start()
        from servidor.http import ServidorLocal
        cls.srv = ServidorLocal(port=0, abrir_browser=False)
        cls.srv.iniciar(abrir=False)
        cls.porta = cls.srv.porta
        c = http.client.HTTPConnection("127.0.0.1", cls.porta, timeout=30)
        try:
            c.request("GET", "/?token=" + urllib.parse.quote(cls.srv.token))
            r = c.getresponse(); r.read()
            assert r.status == 303, r.status
            cls.cookie = r.getheader("Set-Cookie").split(";")[0]
        finally:
            c.close()
        cls.post = {"Cookie": cls.cookie, "X-Preparar3mf": "1"}

    @classmethod
    def tearDownClass(cls):
        try:
            cls.srv.httpd.shutdown(); cls.srv.httpd.server_close()
        finally:
            cls.env.stop(); cls.tmp.cleanup()

    def _req(self, metodo, rota, headers=None, corpo=None, timeout=30):
        c = http.client.HTTPConnection("127.0.0.1", self.porta, timeout=timeout)
        try:
            h = dict(headers or {})
            if isinstance(corpo, (dict, list)):
                corpo = json.dumps(corpo).encode("utf-8")
                h.setdefault("Content-Type", "application/json")
            c.request(metodo, rota, body=corpo, headers=h)
            r = c.getresponse()
            dados = r.read()
            return r.status, dict(r.getheaders()), dados
        finally:
            c.close()

    def _json_req(self, metodo, rota, headers=None, corpo=None):
        st, _hd, dados = self._req(metodo, rota, headers, corpo)
        try:
            return st, json.loads(dados)
        except ValueError:
            return st, {"_bruto": dados[:300]}

    def test_01_chunked_e_rejeitado_sem_alterar_ia(self):
        from servidor import servico
        antes = servico.ler_config()["model"]
        corpo = json.dumps({"provider": "openai", "model": "modelo-chunked"}).encode("utf-8")
        pedido = (
            b"POST /api/ia/config HTTP/1.1\r\n"
            + f"Host: 127.0.0.1:{self.porta}\r\n".encode()
            + f"Cookie: {self.cookie}\r\nX-Preparar3mf: 1\r\nContent-Type: application/json\r\n".encode()
            + b"Transfer-Encoding: chunked\r\nConnection: close\r\n\r\n"
            + f"{len(corpo):x}".encode() + b"\r\n" + corpo + b"\r\n0\r\n\r\n"
        )
        status, _linhas, bruto = _pedido_bruto(self.porta, pedido)
        self.assertEqual(status, 400, bruto[:300])
        obj = json.loads(bruto)
        self.assertIn("transfer-encoding", obj["erro"]["codigo"])
        self.assertEqual(servico.ler_config()["model"], antes)

    def test_02_sem_content_length_e_rejeitado(self):
        from servidor import servico
        antes = servico.ler_config()["model"]
        pedido = (
            b"POST /api/ia/config HTTP/1.1\r\n"
            + f"Host: 127.0.0.1:{self.porta}\r\n".encode()
            + f"Cookie: {self.cookie}\r\nX-Preparar3mf: 1\r\nContent-Type: application/json\r\n".encode()
            + b"Connection: close\r\n\r\n"
        )
        status, _linhas, bruto = _pedido_bruto(self.porta, pedido)
        self.assertIn(status, (400, 411), bruto[:300])
        obj = json.loads(bruto)
        self.assertEqual(obj["erro"]["codigo"], "tamanho-em-falta")
        self.assertEqual(servico.ler_config()["model"], antes)

    def test_03_content_length_invalido_e_rejeitado(self):
        pedido = (
            b"POST /api/ia/config HTTP/1.1\r\n"
            + f"Host: 127.0.0.1:{self.porta}\r\n".encode()
            + f"Cookie: {self.cookie}\r\nX-Preparar3mf: 1\r\nContent-Type: application/json\r\n".encode()
            + b"Content-Length: -5\r\nConnection: close\r\n\r\n"
        )
        status, _linhas, bruto = _pedido_bruto(self.porta, pedido)
        self.assertEqual(status, 400, bruto[:300])
        obj = json.loads(bruto)
        self.assertNotEqual(obj["erro"]["codigo"], "erro-interno")

    def test_04_corpo_maior_que_2_mib_devolve_413(self):
        pedido = (
            b"POST /api/ia/config HTTP/1.1\r\n"
            + f"Host: 127.0.0.1:{self.porta}\r\n".encode()
            + f"Cookie: {self.cookie}\r\nX-Preparar3mf: 1\r\nContent-Type: application/json\r\n".encode()
            + f"Content-Length: {2 * 1024 * 1024 + 1}\r\nConnection: close\r\n\r\n".encode()
        )
        status, _linhas, bruto = _pedido_bruto(self.porta, pedido)
        self.assertEqual(status, 413, bruto[:300])
        obj = json.loads(bruto)
        self.assertEqual(obj["erro"]["codigo"], "pedido-grande")

    def test_05_rotas_numericas_invalidas_devolvem_400(self):
        for rota, corpo in (
            ("/api/suportes/diagnosticar", {"trabalho_id": "00000000-0000-0000-0000-000000000000",
                                            "angulo_suporte_graus": "abc"}),
            ("/api/suportes/comparar", {"trabalho_id": "00000000-0000-0000-0000-000000000000",
                                        "max_orientacoes": "abc"}),
            ("/api/suportes/comparar", {"trabalho_id": "00000000-0000-0000-0000-000000000000",
                                        "max_orientacoes": 2, "angulo_suporte_graus": "abc"}),
        ):
            with self.subTest(rota=rota, corpo=corpo):
                st, obj = self._json_req("POST", rota, self.post, corpo)
                self.assertEqual(st, 400, obj)
                self.assertEqual(obj["erro"]["codigo"], "pedido-invalido")
        # Um valor numérico válido continua a chegar ao serviço (erro é o trabalho inexistente).
        st, obj = self._json_req("POST", "/api/suportes/diagnosticar", self.post, {
            "trabalho_id": "00000000-0000-0000-0000-000000000000", "angulo_suporte_graus": 45.0})
        self.assertEqual(st, 400, obj)
        self.assertEqual(obj["erro"]["codigo"], "trabalho-inexistente")

    def test_06_host_com_porta_invalida_e_rejeitado(self):
        for host in ("127.0.0.1:porta-invalida", f"127.0.0.1:{self.porta + 1}", "localhost:99999"):
            with self.subTest(host=host):
                st, obj = self._json_req("GET", "/api/saude", {"Cookie": self.cookie, "Host": host})
                self.assertEqual(st, 403, obj)
                self.assertEqual(obj["erro"]["codigo"], "host-invalido")
        st, obj = self._json_req("GET", "/api/saude", {"Cookie": self.cookie, "Host": f"127.0.0.1:{self.porta}"})
        self.assertEqual(st, 200, obj)
        self.assertTrue(obj["ok"])

    def test_07_rotas_http_propagam_impressora(self):
        from servidor import servico
        visto = {}
        def lote_falso(*args, **kwargs):
            visto["lote"] = (args, kwargs)
            return {"itens": [], "total": 0, "ok": 0, "falhas": 0, "nunca_aplicou": True}
        with patch.object(servico, "propor_lote", side_effect=lote_falso):
            st, obj = self._json_req("POST", "/api/lote/propor", self.post, {
                "trabalho_ids": ["x"], "impressora": "Anycubic Kobra 3"})
        self.assertEqual(st, 200, obj)
        args, kwargs = visto["lote"]
        impressora = kwargs.get("impressora") if "impressora" in kwargs else (args[4] if len(args) > 4 else None)
        self.assertEqual(impressora, "Anycubic Kobra 3")

        visto.clear()
        def propor_falso(*args, **kwargs):
            visto["propor"] = (args, kwargs)
            return {"plano_id": "00000000-0000-0000-0000-000000000000", "pode_aplicar": False}
        with patch.object(servico, "propor_trabalho", side_effect=propor_falso):
            st, obj = self._json_req("POST", "/api/propor", self.post, {
                "trabalho_id": "x", "impressora": "Anycubic Kobra 3", "usar_ia": False})
        self.assertEqual(st, 200, obj)
        args, kwargs = visto["propor"]
        self.assertEqual(kwargs.get("impressora"), "Anycubic Kobra 3")

    def test_08_divisao_com_id_interno_diferente_devolve_400(self):
        did_a = "11111111-1111-4111-8111-111111111111"
        did_b = "22222222-2222-4222-8222-222222222222"
        d = self.dados / "divisoes"
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{did_a}.json").write_text(json.dumps({
            "schema": 2, "divisao_id": did_b, "tipo": "divisao", "estado": "planeado",
        }), encoding="utf-8")
        (d / f"{did_b}.json").write_text(json.dumps({
            "schema": 2, "divisao_id": did_b, "tipo": "divisao", "estado": "planeado", "sentinela": True,
        }), encoding="utf-8")
        for metodo, rota, corpo in (
            ("GET", f"/api/divisao/{did_a}", None),
            ("GET", f"/api/divisao/{did_a}/preview", None),
            ("POST", "/api/divisao/aplicar", {"divisao_id": did_a, "confirmado": True, "sha256_plano": "0" * 64}),
            ("POST", "/api/divisao/validar", {"divisao_id": did_a}),
        ):
            with self.subTest(rota=rota, metodo=metodo):
                if metodo == "POST":
                    st, obj = self._json_req(metodo, rota, self.post, corpo)
                else:
                    st, obj = self._json_req(metodo, rota, {"Cookie": self.cookie})
                self.assertEqual(st, 400, obj)
                self.assertEqual(obj["erro"]["codigo"], "divisao-invalida")
        # O plano B não foi tocado.
        self.assertTrue(json.loads((d / f"{did_b}.json").read_text(encoding="utf-8")).get("sentinela"))


# ---------------------------------------------------------------------------
# INT-01 — JSON corrompido não é silenciosamente substituído por omissão
# ---------------------------------------------------------------------------
class INT01LeitoresJSON(_ComDadosTemporarios):
    def _codigo(self, funcao):
        with self.assertRaises(ErroPreparacao) as ctx:
            funcao()
        return ctx.exception.codigo

    def test_ler_slots_ausente_legitimo_vs_corrompido(self):
        from servidor import servico
        p = self.dados / "slots.json"
        p.unlink()
        self.assertEqual(len(servico.ler_slots()), 4)
        self.assertEqual(servico.ler_slots()[0]["nome"], "")
        for conteudo in ('[{"nome": "truncado"', '{"nao": "lista"}'):
            p.write_text(conteudo, encoding="utf-8")
            with self.subTest(conteudo=conteudo):
                self.assertEqual(self._codigo(servico.ler_slots), "slots-corrompidos")
                self.assertEqual(p.read_text(encoding="utf-8"), conteudo)

    def test_ler_slots_permissao_negada_falha_fechado(self):
        from servidor import servico
        with patch("ia.cliente.Path.read_text", side_effect=PermissionError("negado")):
            self.assertEqual(self._codigo(servico.ler_slots), "slots-corrompidos")

    def test_assistente_corrompido_falha_fechado_e_nao_sobrescreve(self):
        from servidor import assistente, servico
        p = assistente.caminho()
        p.write_text('{"bico_mm": "0.6"', encoding="utf-8")
        antes = p.read_bytes()
        self.assertEqual(self._codigo(assistente.ler), "assistente-corrompido")
        self.assertEqual(self._codigo(assistente.publico), "assistente-corrompido")
        self.assertEqual(self._codigo(lambda: assistente.guardar({"bico_mm": "0.6"})), "assistente-corrompido")
        self.assertEqual(p.read_bytes(), antes)
        estado = servico.estado()
        self.assertTrue(any(e.get("codigo") == "assistente-corrompido" for e in estado.get("erros_config", [])))
        p.unlink()
        self.assertFalse(assistente.ler()["concluido"])

    def test_ia_config_corrompida_falha_fechado_e_nao_sobrescreve(self):
        from ia import cliente
        from servidor import servico
        p = cliente.caminho_config()
        p.write_text('{"provider": "openai", "model": "x"', encoding="utf-8")
        antes = p.read_bytes()
        self.assertEqual(self._codigo(cliente.ler_config), "ia-config-corrompida")
        self.assertEqual(self._codigo(cliente.config_publica), "ia-config-corrompida")
        self.assertEqual(self._codigo(lambda: cliente.guardar_config({"model": "novo"})), "ia-config-corrompida")
        self.assertEqual(p.read_bytes(), antes)
        estado = servico.estado()
        self.assertTrue(any(e.get("codigo") == "ia-config-corrompida" for e in estado.get("erros_config", [])))
        p.unlink()
        self.assertEqual(cliente.ler_config()["provider"], "openai")

    def test_migracao_origem_corrompida_falha_sem_publicar(self):
        from servidor import migracao
        antigo = self.raiz_tmp / "antigo"
        copiar_dados_base(antigo)
        (antigo / "slots.json").write_text('[{"nome": "cortado"', encoding="utf-8")
        novo = self.raiz_tmp / "novo"
        with patch.dict(os.environ, {"PREPARAR3MF_DADOS": str(novo)}):
            with self.assertRaises(ErroPreparacao) as ctx:
                migracao.migrar_dados(antigo)
        self.assertEqual(ctx.exception.codigo, "migracao-ficheiro-invalido")
        self.assertFalse((novo / "slots.json").exists())
        self.assertFalse((novo / "migracao.json").exists())
        # Distinção explícita do helper: ausente -> padrão; existente inválido -> erro.
        ausente = self.raiz_tmp / "nao-existe.json"
        self.assertEqual(migracao._ler_json(ausente, ["padrao"]), ["padrao"])
        mau = self.raiz_tmp / "mau.json"
        mau.write_text('{"schema": 1', encoding="utf-8")
        self.assertEqual(self._codigo(lambda: migracao._ler_json(mau, {})), "migracao-ficheiro-invalido")

    def test_migracao_info_corrompida_falha_fechado(self):
        from servidor import servico
        p = self.dados / "migracao.json"
        p.unlink(missing_ok=True)
        self.assertEqual(servico.migracao_info(), {})
        p.write_text('{"schema": 3, "modo": "migr', encoding="utf-8")
        antes = p.read_bytes()
        self.assertEqual(self._codigo(servico.migracao_info), "migracao-corrompida")
        self.assertEqual(p.read_bytes(), antes)

    def test_listar_planos_com_ficheiro_corrompido_nao_ignora_em_silencio(self):
        from servidor import servico
        d = self.dados / "planos"
        d.mkdir(parents=True, exist_ok=True)
        (d / "mau.json").write_text('{"plano_id": "x", "opcoes":', encoding="utf-8")
        self.assertEqual(self._codigo(servico.listar_planos), "plano-corrompido")

    def test_ligacoes_json_corrompido_falha_fechado(self):
        from servidor import ligacoes
        p = self.dados / "ligacoes.json"
        p.write_text('{"schema": 1, "backups": {', encoding="utf-8")
        antes = p.read_bytes()
        self.assertEqual(self._codigo(ligacoes.estado), "ligacoes-config-invalida")
        self.assertEqual(p.read_bytes(), antes)
        p.write_text('{"schema": 1}\n', encoding="utf-8")
        alvo = self.home / ".claude.json"
        alvo.write_text('{"mcpServers": {', encoding="utf-8")
        antes_claude = alvo.read_bytes()
        self.assertEqual(self._codigo(ligacoes.estado), "ligacoes-config-invalida")
        self.assertEqual(alvo.read_bytes(), antes_claude)
        self.assertEqual(ligacoes._ler_json(self.raiz_tmp / "inexistente.json", {"ok": True}), {"ok": True})

    def test_presets_corrompidos_falha_fechado(self):
        from servidor import servico
        p = self.dados / "presets_trabalho.json"
        p.write_text('{"schema": 1, "presets": [', encoding="utf-8")
        antes = p.read_bytes()
        self.assertEqual(self._codigo(servico.listar_presets_trabalho), "presets-corrompidos")
        self.assertEqual(self._codigo(lambda: servico.guardar_preset_trabalho(
            {"nome": "Novo", "opcoes": {"bico_mm": "0.4"}})), "presets-corrompidos")
        self.assertEqual(p.read_bytes(), antes)

    def test_helper_json_permissao_e_json_truncado(self):
        from ia import cliente
        p = self.raiz_tmp / "config.json"
        p.write_text('{"ok": true}', encoding="utf-8")
        self.assertEqual(cliente.ler_json_ficheiro(p, {}), {"ok": True})
        with patch("ia.cliente.Path.read_text", side_effect=PermissionError("negado")):
            with self.assertRaises(ErroPreparacao) as ctx:
                cliente.ler_json_ficheiro(p, {}, codigo="x-invalido", descricao="teste")
        self.assertEqual(ctx.exception.codigo, "x-invalido")
        self.assertIsInstance(ctx.exception.__cause__, PermissionError)
        p.write_text('{"ok": ', encoding="utf-8")
        with self.assertRaises(ErroPreparacao) as ctx:
            cliente.ler_json_ficheiro(p, {})
        self.assertEqual(ctx.exception.codigo, "config-corrompida")
        self.assertEqual(cliente.ler_json_ficheiro(self.raiz_tmp / "ausente.json", {"padrao": 1}), {"padrao": 1})
        # Permissões reais em POSIX (no Windows chmod não restringe a leitura).
        if os.name != "nt" and hasattr(os, "geteuid") and os.geteuid() != 0:
            q = self.raiz_tmp / "sem-leitura.json"
            q.write_text("{}", encoding="utf-8")
            os.chmod(q, 0)
            try:
                with self.assertRaises(ErroPreparacao) as ctx:
                    cliente.ler_json_ficheiro(q, {})
                self.assertEqual(ctx.exception.codigo, "config-corrompida")
            finally:
                os.chmod(q, 0o600)


# ---------------------------------------------------------------------------
# BATCH-01 — impressora explícita chega a motor.preparar.propor
# ---------------------------------------------------------------------------
class BATCH01Impressora(_ComDadosTemporarios):
    def setUp(self):
        super().setUp()
        from servidor import servico
        from motor import impressoras
        self.servico = servico
        self.impressoras = impressoras
        servico.guardar_slots(slots_pla_anycubic(indexados=True))
        self.alt = next((x for x in impressoras.listar_disponiveis()
                         if x["id"] != impressoras.IMPRESSORA_PADRAO and "0.4" in x.get("bicos", [])), None)
        self.assertIsNotNone(self.alt, "esperava uma segunda impressora Anycubic com 0.4 mm")
        self.tid, pasta = servico.novo_trabalho_dir()
        shutil.copy2(RAIZ / "amostras" / "cubo.stl", pasta / "cubo.stl")

    def test_propor_trabalho_usa_impressora_explicita(self):
        plano = self.servico.propor_trabalho(self.tid, "0.4", "equilibrado", False, impressora=self.alt["id"])
        self.assertEqual(plano["opcoes"]["impressora"], self.alt["id"])
        self.assertEqual(plano["resultado_previsto"]["maquina"], f"{self.alt['id']} 0.4 nozzle")
        self.assertTrue(plano.get("pode_aplicar"), plano.get("bloqueios"))

    def test_propor_lote_propaga_impressora(self):
        lote = self.servico.propor_lote([self.tid], "0.4", "equilibrado", False, self.alt["id"])
        self.assertEqual(lote["total"], 1)
        self.assertTrue(lote["itens"][0]["ok"], lote)
        plano = self.servico.carregar_plano(lote["itens"][0]["plano_id"])
        self.assertEqual(plano["opcoes"]["impressora"], self.alt["id"])

    def test_impressora_invalida_e_rejeitada(self):
        planos_antes = sorted((self.dados / "planos").glob("*.json")) if (self.dados / "planos").is_dir() else []
        with self.assertRaises(ErroPreparacao) as ctx:
            self.servico.propor_trabalho(self.tid, "0.4", "equilibrado", False, impressora="Anycubic Nao Existe")
        self.assertEqual(ctx.exception.codigo, "impressora-nao-suportada")
        with self.assertRaises(ErroPreparacao) as ctx:
            self.servico.propor_lote([self.tid], "0.4", "equilibrado", False, "Anycubic Nao Existe")
        self.assertEqual(ctx.exception.codigo, "impressora-nao-suportada")
        planos_depois = sorted((self.dados / "planos").glob("*.json")) if (self.dados / "planos").is_dir() else []
        self.assertEqual(planos_depois, planos_antes)


# ---------------------------------------------------------------------------
# LNK-02 — acordar_app com falha de reabertura
# ---------------------------------------------------------------------------
class _ProcFalso:
    def __init__(self, wait_code=0, poll_code=None):
        self.wait_code = wait_code
        self.poll_code = poll_code
        self.returncode = poll_code
        self.wait_chamado = False

    def wait(self, timeout=None):
        self.wait_chamado = True
        if isinstance(self.wait_code, Exception):
            raise self.wait_code
        return self.wait_code

    def poll(self):
        return self.poll_code


class LNK02AcordarApp(unittest.TestCase):
    def _chamar(self, fake, viva):
        import mcp_janela
        with patch.object(mcp_janela, "localizar_comando_app", return_value=["C:\\fake\\Preparar3MF.exe"]), \
                patch.object(mcp_janela, "_popen", return_value=fake), \
                patch.object(mcp_janela.sessao, "viva", side_effect=viva):
            return mcp_janela.acordar_app(timeout_s=5)

    def test_wait_code_1_com_sessao_antiga_devolve_falha_distinta(self):
        import mcp_janela
        fake = _ProcFalso(wait_code=1)
        sessao_antiga = {"porta": 1, "token": "x"}
        r = self._chamar(fake, lambda *a, **k: sessao_antiga)
        self.assertFalse(r["ok"], r)
        self.assertFalse(r.get("reaberta"))
        self.assertEqual(r.get("estado"), "reabertura-falhou")
        self.assertEqual(r.get("codigo"), 1)
        self.assertEqual(r["mensagem"], mcp_janela.MSG_APP_INDISPONIVEL)
        self.assertTrue(fake.wait_chamado)

    def test_wait_code_0_com_sessao_viva_e_sucesso(self):
        fake = _ProcFalso(wait_code=0, poll_code=0)
        r = self._chamar(fake, lambda *a, **k: {"porta": 1, "token": "x"})
        self.assertTrue(r["ok"], r)
        self.assertTrue(r.get("reaberta"))
        self.assertEqual(r.get("estado"), "reaberta")

    def test_timeout_com_sessao_ainda_viva_e_sucesso(self):
        fake = _ProcFalso(wait_code=subprocess.TimeoutExpired(["cmd"], 1), poll_code=None)
        r = self._chamar(fake, lambda *a, **k: {"porta": 1, "token": "x"})
        self.assertTrue(r["ok"], r)
        self.assertTrue(r.get("reaberta"))
        self.assertTrue(fake.wait_chamado)


# ---------------------------------------------------------------------------
# DIV-01 — divisao_id interno tem de coincidir com o pedido
# ---------------------------------------------------------------------------
class DIV01ValidacaoId(_ComDadosTemporarios):
    DID_A = "11111111-1111-4111-8111-111111111111"
    DID_B = "22222222-2222-4222-8222-222222222222"

    def setUp(self):
        super().setUp()
        from servidor import divisao, servico
        self.divisao = divisao
        self.servico = servico
        d = self.dados / "divisoes"
        d.mkdir(parents=True, exist_ok=True)
        self.pa = d / f"{self.DID_A}.json"
        self.pb = d / f"{self.DID_B}.json"
        self.pa.write_text(json.dumps({
            "schema": 2, "divisao_id": self.DID_B, "tipo": "divisao", "estado": "planeado",
        }), encoding="utf-8")
        self.pb.write_text(json.dumps({
            "schema": 2, "divisao_id": self.DID_B, "tipo": "divisao", "estado": "planeado", "sentinela": True,
        }), encoding="utf-8")

    def _codigo(self, funcao):
        with self.assertRaises(ErroPreparacao) as ctx:
            funcao()
        return ctx.exception.codigo

    def test_obter_e_preview_rejeitam(self):
        pb_antes, pa_antes = self.pb.read_bytes(), self.pa.read_bytes()
        self.assertEqual(self._codigo(lambda: self.divisao.obter(self.DID_A)), "divisao-invalida")
        self.assertEqual(self._codigo(lambda: self.divisao.preview(self.DID_A)), "divisao-invalida")
        self.assertEqual(self.pb.read_bytes(), pb_antes)
        self.assertEqual(self.pa.read_bytes(), pa_antes)

    def test_aplicar_e_validar_rejeitam_sem_escrever_noutro_plano(self):
        pb_antes = self.pb.read_bytes()
        sha_pa = hashlib.sha256(self.pa.read_bytes()).hexdigest()
        self.assertEqual(self._codigo(lambda: self.divisao.aplicar_divisao({
            "divisao_id": self.DID_A, "confirmado": True, "sha256_plano": sha_pa})), "divisao-invalida")
        self.assertEqual(self._codigo(lambda: self.divisao.validar_divisao({"divisao_id": self.DID_A})),
                         "divisao-invalida")
        self.assertEqual(self.pb.read_bytes(), pb_antes)
        self.assertFalse((self.dados / "saidas").exists())

    def test_id_correto_continua_a_ler(self):
        plano = self.divisao.obter(self.DID_B)
        self.assertEqual(plano["divisao_id"], self.DID_B)
        self.assertIn("sha256_plano", plano)


# ---------------------------------------------------------------------------
# OPS-01 / OPS-02 — --url-file atómico/0600 e --versao sem escritas
# ---------------------------------------------------------------------------
class OPS01OPS02Principal(unittest.TestCase):
    def test_versao_nao_cria_dados_nem_tmp(self):
        with tempfile.TemporaryDirectory(prefix="p3mf-versao-") as td:
            base = Path(td)
            dados = base / "dados"
            env = os.environ.copy()
            env.update({
                "PREPARAR3MF_DADOS": "", "DSH_3MF_DADOS": "",
                "PREPARAR3MF_HOME": str(base / "home"), "DSH_HOME": str(base / "dsh"),
                "PREPARAR3MF_IGNORAR_SLICER": "1", "PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1",
            })
            proc = subprocess.run(
                [sys.executable, str(RAIZ / "principal.py"), "--dados", str(dados), "--versao"],
                cwd=str(RAIZ), env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=90)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("Preparar 3MF", proc.stdout)
            self.assertIn(VERSAO, proc.stdout)
            self.assertEqual(proc.stderr, "")
            self.assertFalse(dados.exists(), "principal --versao criou a pasta de dados/tmp")

    def test_gravar_url_file_atomico_e_0600(self):
        import principal
        with tempfile.TemporaryDirectory(prefix="p3mf-url-") as td:
            base = Path(td)
            alvo = base / "sub" / "url.txt"
            alvo.parent.mkdir()
            alvo.write_text("antigo\n", encoding="utf-8")
            antes = alvo.read_bytes()
            with patch.object(principal.os, "replace", side_effect=OSError("falha simulada")):
                with self.assertRaises(OSError):
                    principal._gravar_url_file(str(alvo), "http://127.0.0.1:1/?token=segredo")
            self.assertEqual(alvo.read_bytes(), antes, "o destino foi alterado antes do replace")
            restos = [p.name for p in alvo.parent.iterdir() if p.name != "url.txt"]
            self.assertEqual(restos, [])
            principal._gravar_url_file(str(alvo), "http://127.0.0.1:2/?token=outro")
            self.assertEqual(alvo.read_text(encoding="utf-8"), "http://127.0.0.1:2/?token=outro\n")
            if os.name != "nt":
                self.assertEqual(stat.S_IMODE(alvo.stat().st_mode), 0o600)
            doc = principal._gravar_url_file.__doc__ or ""
            self.assertIn("0600", doc)
            self.assertIn("ACL", doc)
            self.assertIn("Windows", doc)

    def test_reutilizacao_grava_url_file_com_0600(self):
        import principal
        with tempfile.TemporaryDirectory(prefix="p3mf-principal-") as td:
            base = Path(td)
            dados = base / "dados"
            copiar_dados_base(dados)
            uf = base / "url.txt"
            sess = {"schema": 1, "pid": os.getpid(), "porta": 45678, "token": "tok-reuso",
                    "iniciado_em": "2026-12-28T00:00:00+00:00", "versao": "0.7.1"}
            with patch.dict(os.environ, {
                    "PREPARAR3MF_DADOS": str(dados), "PREPARAR3MF_HOME": str(base / "home"),
                    "DSH_HOME": str(base / "dsh"), "PREPARAR3MF_IGNORAR_SLICER": "1", "PYTHONUTF8": "1"}), \
                    patch("motor.caminhos.configurar_temporarios", return_value=None), \
                    patch("servidor.sessao.viva", return_value=sess) as viva, \
                    patch("servidor.navegador.abrir_janela", return_value={"ok": True}) as abrir:
                rc = principal.main(["--dados", str(dados), "--url-file", str(uf)])
            self.assertEqual(rc, 0)
            self.assertEqual(uf.read_text(encoding="utf-8"), "http://127.0.0.1:45678/?token=tok-reuso\n")
            if os.name != "nt":
                self.assertEqual(stat.S_IMODE(uf.stat().st_mode), 0o600)
            abrir.assert_called_once()
            viva.assert_called_once()
            self.assertEqual([p.name for p in base.iterdir() if p.name.endswith(".tmp")], [])


# ---------------------------------------------------------------------------
# OPS-03 — decisão documentada para o MCP autónomo
# ---------------------------------------------------------------------------
class OPS03DocumentacaoMCP(unittest.TestCase):
    def test_dependencia_do_arranque_da_app_esta_documentada(self):
        from servidor import migracao
        doc = migracao.__doc__ or ""
        self.assertIn("MCP", doc)
        self.assertIn("migrar_dados", doc)
        self.assertIn("arranque da aplicação", doc)
        self.assertRegex(doc, r"não (chama|migra|executa)")


# ---------------------------------------------------------------------------
# CON-04 — presets com lock/CAS e conflito explícito
# ---------------------------------------------------------------------------
class CON04Presets(_ComDadosTemporarios):
    def setUp(self):
        super().setUp()
        from servidor import servico
        self.servico = servico

    def test_duas_criacoes_concorrentes_preservam_ambos(self):
        original = self.servico._gravar_presets_trabalho
        def gravar_lento(*args, **kwargs):
            time.sleep(0.25)
            return original(*args)
        barreira = threading.Barrier(2)
        saida: list = []
        erros: list = []
        def criar(nome):
            barreira.wait()
            try:
                saida.append(self.servico.guardar_preset_trabalho(
                    {"nome": nome, "opcoes": {"bico_mm": "0.4", "objetivo": "equilibrado"}}))
            except BaseException as e:  # noqa: BLE001
                erros.append(e)
        with patch.object(self.servico, "_gravar_presets_trabalho", side_effect=gravar_lento):
            fios = [threading.Thread(target=criar, args=(nome,)) for nome in ("Preset A", "Preset B")]
            for f in fios:
                f.start()
            for f in fios:
                f.join(20)
        self.assertEqual(erros, [])
        self.assertEqual(len(saida), 2)
        nomes = sorted(p["nome"] for p in self.servico.listar_presets_trabalho())
        self.assertEqual(nomes, ["Preset A", "Preset B"])
        doc = json.loads((self.dados / "presets_trabalho.json").read_text(encoding="utf-8"))
        self.assertEqual(doc.get("revisao"), 2)

    def test_cas_com_conflito_explicito(self):
        r = self.servico.guardar_preset_trabalho({"nome": "Base", "opcoes": {"bico_mm": "0.4"}})
        est1 = self.servico.estado_presets_trabalho()
        self.assertEqual(est1["revisao"], 1)
        self.assertEqual(len(est1["sha256"]), 64)
        self.servico.guardar_preset_trabalho({
            "id": r["preset"]["id"], "nome": "Base 2", "opcoes": {"bico_mm": "0.6"},
            "revisao": est1["revisao"]})
        with self.assertRaises(ErroPreparacao) as ctx:
            self.servico.guardar_preset_trabalho({
                "nome": "Terceiro", "opcoes": {"bico_mm": "0.4"}, "revisao": est1["revisao"]})
        self.assertEqual(ctx.exception.codigo, "preset-conflito")
        with self.assertRaises(ErroPreparacao) as ctx:
            self.servico.guardar_preset_trabalho({
                "nome": "Quarto", "opcoes": {"bico_mm": "0.4"}, "sha256": "0" * 64})
        self.assertEqual(ctx.exception.codigo, "preset-conflito")
        self.assertEqual([p["nome"] for p in self.servico.listar_presets_trabalho()], ["Base 2"])
        est2 = self.servico.estado_presets_trabalho()
        self.assertNotEqual(est1["sha256"], est2["sha256"])
        # Remoção com revisão desatualizada também é conflito e não apaga.
        with self.assertRaises(ErroPreparacao) as ctx:
            self.servico.remover_preset_trabalho(r["preset"]["id"], revisao=est1["revisao"])
        self.assertEqual(ctx.exception.codigo, "preset-conflito")
        self.assertEqual(len(self.servico.listar_presets_trabalho()), 1)
        removido = self.servico.remover_preset_trabalho(r["preset"]["id"], revisao=est2["revisao"])
        self.assertEqual(removido["removidos"], 1)
        self.assertEqual(self.servico.listar_presets_trabalho(), [])


# ---------------------------------------------------------------------------
# CON-05 — ciclo de vida da sessão, lock de instância e health leve/retry
# ---------------------------------------------------------------------------
class CON05Sessao(_ComDadosTemporarios):
    def _fim(self, porta, token):
        try:
            from servidor import sessao
            sessao.remover(porta=porta, token=token, pid=os.getpid())
        except Exception:
            pass

    def test_remover_so_com_identidade_propria(self):
        from servidor import sessao
        p = sessao.escrever(43210, "tok-a")
        self.assertTrue(p.is_file())
        self.assertFalse(sessao.remover(porta=43210, token="errado", pid=os.getpid()))
        self.assertTrue(p.is_file())
        self.assertFalse(sessao.remover(porta=43211, token="tok-a", pid=os.getpid()))
        self.assertFalse(sessao.remover(porta=43210, token="tok-a", pid=123))
        self.assertTrue(p.is_file())
        self.assertTrue(sessao.remover(porta=43210, token="tok-a", pid=os.getpid()))
        self.assertFalse(p.exists())
        self.assertFalse(sessao.remover(porta=43210, token="tok-a", pid=os.getpid()))

    def test_viva_sessao_obsoleta_nao_apaga(self):
        from servidor import sessao
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        porta = s.getsockname()[1]
        s.close()
        sessao.escrever(porta, "tok-obsoleto")
        self.assertIsNone(sessao.viva(timeout=0.3))
        self.assertTrue(sessao.caminho().is_file(), "viva() não pode apagar o ficheiro de sessão")
        self._fim(porta, "tok-obsoleto")

    def test_viva_com_health_lento_usa_endpoint_leve(self):
        from servidor import http as http_mod, servico, sessao

        def estado_lento():
            time.sleep(3.0)
            return {"lento": True}
        with patch.object(servico, "estado", side_effect=estado_lento):
            srv = http_mod.ServidorLocal(port=0, abrir_browser=False)
            srv.iniciar(abrir=False)
            server = srv.httpd
            try:
                sessao.escrever(srv.porta, srv.token)
                t0 = time.monotonic()
                viva = sessao.viva(timeout=1.0)
                decorrido = time.monotonic() - t0
                self.assertIsNotNone(viva, "a sessão viva foi dada como morta com /api/saude lento")
                self.assertEqual(viva["token"], srv.token)
                self.assertLess(decorrido, 1.0, "viva() esperou pelo health pesado")
            finally:
                sessao.remover(porta=srv.porta, token=srv.token, pid=os.getpid())
                server.shutdown()
                server.server_close()

    def test_viva_faz_retry_em_falha_transitoria(self):
        from servidor import sessao
        vistos = {"n": 0}
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                return
            def do_GET(self):
                vistos["n"] += 1
                if vistos["n"] == 1:
                    corpo = b'{"ok":false}'
                    self.send_response(503)
                else:
                    corpo = b'{"ok":true,"leve":true}'
                    self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(corpo)))
                self.end_headers()
                self.wfile.write(corpo)
        srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        fio = threading.Thread(target=srv.serve_forever, daemon=True)
        fio.start()
        porta = srv.server_address[1]
        try:
            sessao.escrever(porta, "tok-retry")
            r = sessao.viva(timeout=1.0, tentativas=3, intervalo=0.05)
            self.assertIsNotNone(r, "viva() não repetiu a tentativa depois de um 503 transitório")
            self.assertEqual(r["token"], "tok-retry")
            self.assertGreaterEqual(vistos["n"], 2)
        finally:
            sessao.remover(porta=porta, token="tok-retry", pid=os.getpid())
            srv.shutdown()
            srv.server_close()

    def _patches_principal(self, classe_servidor, viva, escrever=None):
        from servidor import assistente, http as http_mod, migracao, navegador, pendentes, sessao
        from contextlib import ExitStack
        pilha = ExitStack()
        pilha.enter_context(patch.object(sessao, "viva", side_effect=viva))
        if escrever is not None:
            pilha.enter_context(patch.object(sessao, "escrever", side_effect=escrever))
        pilha.enter_context(patch.object(http_mod, "ServidorLocal", classe_servidor))
        pilha.enter_context(patch.object(navegador, "abrir_janela", return_value={"ok": True}))
        pilha.enter_context(patch.object(migracao, "migrar_dados", return_value={"modo": "dados-existentes"}))
        pilha.enter_context(patch.object(pendentes, "limpar_expirados", return_value=None))
        pilha.enter_context(patch.object(assistente, "aplicar_ambiente", return_value={}))
        pilha.enter_context(patch("motor.caminhos.configurar_temporarios", return_value=None))
        return pilha

    def test_dois_arranques_concorrentes_criam_um_so_servidor(self):
        import principal
        from servidor import sessao
        ativos = {}
        instancias = []
        guarda = threading.Lock()
        class ServidorFalso:
            def __init__(self, port=0, abrir_browser=True):
                with guarda:
                    self.porta = 41000 + len(instancias)
                    self.token = f"tok-{len(instancias)}"
                    instancias.append(self)
                self.url = f"http://127.0.0.1:{self.porta}/"
                self.url_arranque = self.url + "?token=" + self.token
                self.liberar = threading.Event()
                self.abrir_browser = abrir_browser
            def iniciar(self, abrir=None):
                ativos[self.token] = True
            def esperar(self):
                self.liberar.wait(20)
        def viva_falsa(*args, **kwargs):
            obj = sessao.ler()
            if obj is not None and ativos.get(obj.get("token")) is True:
                return obj
            return None
        escrever_real = sessao.escrever
        def escrever_lento(porta, token):
            time.sleep(0.15)
            return escrever_real(porta, token)
        saida: list = []
        barreira = threading.Barrier(2)
        def tarefa(indice):
            barreira.wait()
            try:
                saida.append(principal.main(["--dados", str(self.dados),
                                             "--url-file", str(self.raiz_tmp / f"url{indice}.txt")]))
            except BaseException as e:  # noqa: BLE001
                saida.append(e)
        with self._patches_principal(ServidorFalso, viva_falsa, escrever_lento):
            fios = [threading.Thread(target=tarefa, args=(i,), daemon=True) for i in range(2)]
            for f in fios:
                f.start()
            try:
                time.sleep(0.9)
                with guarda:
                    copias = list(instancias)
                for s in copias:
                    s.liberar.set()
                for f in fios:
                    f.join(20)
                with guarda:
                    for s in instancias:
                        s.liberar.set()
                for f in fios:
                    f.join(5)
            finally:
                for f in fios:
                    f.join(5)
        self.assertFalse(any(f.is_alive() for f in fios), "threads de arranque presas")
        self.assertFalse(any(isinstance(x, BaseException) for x in saida), saida)
        self.assertEqual(sorted(saida), [0, 0], saida)
        self.assertEqual(len(instancias), 1, "dois arranques concorrentes criaram dois servidores")

    def test_saida_nao_apaga_sessao_de_outra_instancia(self):
        import principal
        from servidor import sessao
        iniciado = threading.Event()
        liberar = threading.Event()
        class ServidorFalso:
            def __init__(self, port=0, abrir_browser=True):
                self.porta = 42000
                self.token = "tok-primeira"
                self.url = f"http://127.0.0.1:{self.porta}/"
                self.url_arranque = self.url + "?token=" + self.token
                self.abrir_browser = abrir_browser
            def iniciar(self, abrir=None):
                iniciado.set()
            def esperar(self):
                liberar.wait(20)
        saida: list = []
        def tarefa():
            try:
                saida.append(principal.main(["--dados", str(self.dados)]))
            except BaseException as e:  # noqa: BLE001
                saida.append(e)
        with self._patches_principal(ServidorFalso, lambda *a, **k: None):
            fio = threading.Thread(target=tarefa, daemon=True)
            fio.start()
            try:
                self.assertTrue(iniciado.wait(10))
                limite = time.monotonic() + 10
                while time.monotonic() < limite:
                    obj = sessao.ler()
                    if obj is not None and obj.get("token") == "tok-primeira":
                        break
                    time.sleep(0.02)
                self.assertIsNotNone(sessao.ler())
                # Simula outra instância que passou a ser a dona do sessao.json.
                sessao.escrever(42001, "tok-segunda")
                liberar.set()
                fio.join(20)
            finally:
                liberar.set()
                fio.join(5)
        self.assertEqual(saida, [0], saida)
        final = sessao.ler()
        self.assertIsNotNone(final, "o fecho da primeira instância apagou a sessão da segunda")
        self.assertEqual(final["token"], "tok-segunda")
        sessao.remover(porta=42001, token="tok-segunda", pid=os.getpid())


if __name__ == "__main__":
    unittest.main(verbosity=2)
