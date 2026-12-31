"""Regressões do Lote 3B — sessão sem token de confirmação e validações fail-closed.

Cobre:
- R1-F-02: ``sessao.json`` só tem o token de descoberta; quem o lê não lista
  nem decide pedidos pendentes; health/despertar continuam funcionais.
- R2-F-10/R2-F-11: expiração fail-closed, normalização UTC e ``slots_sha256``
  obrigatório para ``alterar_slots`` em ``novo()`` e ``_executar()``.
- R3-F-11: ``regras.yaml`` inválido no staging da migração não é publicado.
"""

from __future__ import annotations

import http.client
import json
import os
import sys
import tempfile
import unittest
import urllib.parse
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from ambiente import copiar_dados_base  # noqa: E402
from motor.erros import ErroPreparacao  # noqa: E402


class _ComDadosTemporarios(unittest.TestCase):
    """Dados, HOME e DSH_HOME isolados em diretórios temporários."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="p3mf-lote3b-")
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name).resolve()
        self.dados = self.base / "dados"
        copiar_dados_base(self.dados)
        self.home = self.base / "home"
        self.home.mkdir()
        self.dsh = self.base / "dsh"
        self.dsh.mkdir()
        self._env = patch.dict(os.environ, {
            "PREPARAR3MF_DADOS": str(self.dados),
            "PREPARAR3MF_DADOS_ANTIGOS": "",
            "PREPARAR3MF_HOME": str(self.home),
            "DSH_HOME": str(self.dsh),
            "PREPARAR3MF_IGNORAR_SLICER": "1",
            "PYTHONUTF8": "1",
        })
        self._env.start()
        self.addCleanup(self._env.stop)


def _pedido(porta, metodo, rota, *, headers=None, corpo=None, timeout=30.0):
    c = http.client.HTTPConnection("127.0.0.1", int(porta), timeout=timeout)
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


def _json(porta, metodo, rota, **kwargs):
    st, cabecalhos, dados = _pedido(porta, metodo, rota, **kwargs)
    try:
        obj = json.loads(dados.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        obj = {"_bruto": dados[:200]}
    return st, obj


class _ComServidor(_ComDadosTemporarios):
    def _servidor(self):
        from servidor.http import ServidorLocal
        srv = ServidorLocal(port=0, abrir_browser=False)
        srv.iniciar(abrir=False)
        self.addCleanup(self._parar_servidor, srv)
        return srv

    def _parar_servidor(self, srv):
        try:
            srv.parar()
        except Exception:
            pass


class SessaoSemTokenDeConfirmacao(_ComServidor):
    def test_sessao_json_so_tem_token_de_descoberta_e_viva_usa_saude_leve(self):
        from servidor import sessao

        srv = self._servidor()
        self.assertTrue(srv.token)
        self.assertTrue(srv.token_descoberta)
        self.assertNotEqual(srv.token, srv.token_descoberta)
        p = sessao.escrever_descoberta(srv.porta, srv.token_descoberta)
        bruto = p.read_text(encoding="utf-8")
        obj = json.loads(bruto)
        self.assertEqual(obj["schema"], 2)
        self.assertEqual(obj["token_descoberta"], srv.token_descoberta)
        self.assertNotIn("token", obj)
        self.assertNotIn(srv.token, bruto)
        if os.name != "nt":
            self.assertEqual(p.stat().st_mode & 0o777, 0o600)

        lida = sessao.ler()
        self.assertIsNotNone(lida)
        self.assertEqual(lida["token_descoberta"], srv.token_descoberta)
        self.assertNotIn("token", lida)

        viva = sessao.viva(timeout=2.0)
        self.assertIsNotNone(viva)
        self.assertEqual(viva["token_descoberta"], srv.token_descoberta)

        st, obj = _json(srv.porta, "GET", "/api/saude?leve=1",
                        headers={"Cookie": "p3mf_token=" + srv.token_descoberta})
        self.assertEqual(st, 200, obj)
        self.assertTrue(obj["ok"])

    def test_token_lido_de_sessao_json_nao_lista_nem_decide_pendentes(self):
        from servidor import pendentes, servico, sessao

        srv = self._servidor()
        sessao.escrever_descoberta(srv.porta, srv.token_descoberta)
        descoberta = sessao.ler()["token_descoberta"]
        atuais = servico.ler_slots()
        pedido = pendentes.novo("alterar_slots", {
            "slots": atuais,
            "slots_sha256": servico.hash_slots(atuais),
        })

        headers = {"Cookie": "p3mf_token=" + descoberta}
        st, obj = _json(srv.porta, "GET", "/api/pendentes", headers=headers)
        self.assertEqual(st, 401, obj)
        st, obj = _json(srv.porta, "GET", "/api/pendentes", headers={"X-Token": descoberta})
        self.assertEqual(st, 401, obj)

        post = {
            **headers,
            "X-Preparar3mf": "1",
            "Origin": f"http://127.0.0.1:{srv.porta}",
        }
        st, obj = _json(srv.porta, "POST", "/api/pendentes/" + pedido["id"],
                        headers=post, corpo={"decisao": "confirmar"})
        self.assertEqual(st, 401, obj)
        self.assertEqual(pendentes.obter(pedido["id"])["estado"], "pendente")
        self.assertEqual(servico.ler_slots(), atuais)

        # O cookie de confirmação da janela continua a funcionar.
        st, obj = _json(srv.porta, "GET", "/api/pendentes",
                        headers={"Cookie": "p3mf_token=" + srv.token})
        self.assertEqual(st, 200, obj)
        self.assertIn(pedido["id"], [x["id"] for x in obj["pendentes"]])
        st, obj = _json(srv.porta, "POST", "/api/pendentes/" + pedido["id"],
                        headers={**post, "Cookie": "p3mf_token=" + srv.token},
                        corpo={"decisao": "rejeitar"})
        self.assertEqual(st, 200, obj)
        self.assertEqual(obj["pedido"]["estado"], "rejeitado")

    def test_health_e_despertar_funcionam_com_token_de_descoberta(self):
        import mcp_janela
        from servidor import sessao

        srv = self._servidor()
        sessao.escrever_descoberta(srv.porta, srv.token_descoberta)
        self.assertTrue(mcp_janela._sessao_pronta())

        with patch("servidor.navegador.abrir_janela",
                   return_value={"ok": True, "reutilizada": True, "pid": 4242}) as abrir:
            st, obj = _json(
                srv.porta, "POST", "/api/despertar",
                headers={
                    "Cookie": "p3mf_token=" + srv.token_descoberta,
                    "X-Preparar3mf": "1",
                    "Origin": f"http://127.0.0.1:{srv.porta}",
                },
                corpo={},
            )
        self.assertEqual(st, 200, obj)
        self.assertTrue(obj["ok"], obj)
        abrir.assert_called_once()
        self.assertEqual(abrir.call_args.args[0], srv.url_arranque)
        self.assertIn("token=" + srv.token, abrir.call_args.args[0])
        self.assertNotIn(srv.token, sessao.caminho().read_text(encoding="utf-8"))

        # O token de descoberta não autentica a página principal.
        st, _, dados = _pedido(srv.porta, "GET", "/?token=" + urllib.parse.quote(srv.token_descoberta))
        self.assertEqual(st, 401, dados)

    def test_reutilizacao_desperta_janela_e_url_file_nao_tem_token_de_confirmacao(self):
        import principal
        from servidor import sessao

        srv = self._servidor()
        sessao.escrever_descoberta(srv.porta, srv.token_descoberta)
        uf = self.base / "url-reuso.txt"
        with patch("motor.caminhos.configurar_temporarios", return_value=None), \
                patch("servidor.navegador.abrir_janela",
                      return_value={"ok": True, "reutilizada": True, "pid": 99}) as abrir:
            rc = principal.main(["--dados", str(self.dados), "--url-file", str(uf)])
        self.assertEqual(rc, 0)
        abrir.assert_called_once()
        self.assertEqual(abrir.call_args.args[0], srv.url_arranque)
        conteudo = uf.read_text(encoding="utf-8")
        self.assertEqual(conteudo, f"http://127.0.0.1:{srv.porta}/\n")
        self.assertNotIn(srv.token, conteudo)
        self.assertNotIn(srv.token_descoberta, conteudo)


class PendentesFailClosed(_ComDadosTemporarios):
    def test_expirado_falha_fechado_e_normaliza_timestamps_para_utc(self):
        from servidor import pendentes

        agora = datetime.now(timezone.utc)
        futuro = agora + timedelta(hours=1)
        passado = agora - timedelta(hours=1)
        invalidos = [
            {},
            {"expira_em": None},
            {"expira_em": ""},
            {"expira_em": "   "},
            {"expira_em": "não é uma data"},
            {"expira_em": 12345},
            {"expira_em": []},
            {"expira_em": passado.isoformat()},
            {"expira_em": passado.replace(tzinfo=None).isoformat()},
            {"expira_em": passado.astimezone(timezone(timedelta(hours=2))).isoformat()},
        ]
        for obj in invalidos:
            with self.subTest(obj=obj):
                self.assertTrue(pendentes._expirado(obj))

        validos = [
            {"expira_em": futuro.isoformat()},
            {"expira_em": futuro.replace(tzinfo=None).isoformat()},
            {"expira_em": futuro.astimezone(timezone(timedelta(hours=-5))).isoformat()},
            {"expira_em": futuro.strftime("%Y-%m-%dT%H:%M:%SZ")},
        ]
        for obj in validos:
            with self.subTest(obj=obj):
                self.assertFalse(pendentes._expirado(obj))

    def test_pedido_sem_expira_em_ou_invalido_nao_executa(self):
        from servidor import pendentes

        casos = ["__AUSENTE__", "", "data-invalida", "2000-01-01T00:00:00+00:00",
                 (datetime.now(timezone.utc) - timedelta(seconds=5)).replace(tzinfo=None).isoformat()]
        for valor in casos:
            with self.subTest(valor=valor):
                pedido = pendentes.novo("aplicar", {
                    "plano_id": "22222222-2222-2222-2222-222222222222",
                    "sha256_plano": "a" * 64,
                })
                p = self.dados / "pendentes" / (pedido["id"] + ".json")
                obj = json.loads(p.read_text(encoding="utf-8"))
                if valor == "__AUSENTE__":
                    obj.pop("expira_em", None)
                else:
                    obj["expira_em"] = valor
                p.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
                with self.assertRaises(ErroPreparacao) as ctx:
                    pendentes.decidir(pedido["id"], "confirmar")
                self.assertEqual(ctx.exception.codigo, "pedido-expirado")
                self.assertNotIn(pedido["id"], {x["id"] for x in pendentes.listar()})

    def test_alterar_slots_sem_slots_sha256_falha_em_novo(self):
        from servidor import pendentes, servico

        atuais = servico.ler_slots()
        invalidos = [
            {"slots": atuais},
            {"slots": atuais, "slots_sha256": ""},
            {"slots": atuais, "slots_sha256": "abc"},
            {"slots": atuais, "slots_sha256": 123},
            {"slots": atuais, "slots_sha256": "A" * 64},
        ]
        for dados in invalidos:
            with self.subTest(dados=dados):
                with self.assertRaises(ErroPreparacao) as ctx:
                    pendentes.novo("alterar_slots", dados)
                self.assertEqual(ctx.exception.codigo, "pedido-invalido")
        self.assertEqual(pendentes.listar(), [])

        valido = pendentes.novo("alterar_slots", {
            "slots": atuais,
            "slots_sha256": servico.hash_slots(atuais),
        })
        self.assertEqual(pendentes.obter(valido["id"])["estado"], "pendente")
        pendentes.decidir(valido["id"], "rejeitar")

    def test_executar_alterar_slots_sem_hash_ou_com_hash_desatualizado_falha_fechado(self):
        from servidor import pendentes, servico

        atuais = servico.ler_slots()
        sha = servico.hash_slots(atuais)

        pedido = pendentes.novo("alterar_slots", {"slots": atuais, "slots_sha256": sha})
        p = self.dados / "pendentes" / (pedido["id"] + ".json")
        obj = json.loads(p.read_text(encoding="utf-8"))
        obj["dados"].pop("slots_sha256", None)
        p.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
        with patch.object(servico, "guardar_slots", return_value=atuais) as guardar:
            res = pendentes.decidir(pedido["id"], "confirmar")
        self.assertEqual(res["estado"], "erro")
        self.assertEqual(res["resposta"]["codigo"], "pedido-invalido")
        guardar.assert_not_called()

        pedido2 = pendentes.novo("alterar_slots", {"slots": atuais, "slots_sha256": sha})
        p2 = self.dados / "pendentes" / (pedido2["id"] + ".json")
        obj2 = json.loads(p2.read_text(encoding="utf-8"))
        obj2["dados"]["slots_sha256"] = "0" * 64
        p2.write_text(json.dumps(obj2, ensure_ascii=False), encoding="utf-8")
        with patch.object(servico, "guardar_slots", return_value=atuais) as guardar:
            res2 = pendentes.decidir(pedido2["id"], "confirmar")
        self.assertEqual(res2["estado"], "erro")
        self.assertEqual(res2["resposta"]["codigo"], "confirmacao-desatualizada")
        guardar.assert_not_called()
        self.assertEqual(servico.ler_slots(), atuais)


class MigracaoRegrasValidadas(_ComDadosTemporarios):
    def test_regras_invalidas_no_staging_falham_antes_de_publicar(self):
        from servidor import migracao

        origens = [
            "schema: 1\ncor: [isto não é um mapa]\n",
            "schema: 999\nversao: 1\n",
        ]
        for indice, texto in enumerate(origens):
            with self.subTest(texto=texto):
                origem = self.base / f"origem{indice}"
                destino = self.base / f"destino{indice}"
                copiar_dados_base(origem)
                (origem / "regras.yaml").write_text(texto, encoding="utf-8")
                with patch.dict(os.environ, {
                        "PREPARAR3MF_DADOS": str(destino),
                        "PREPARAR3MF_IGNORAR_SLICER": "1"}):
                    with self.assertRaises(ErroPreparacao) as ctx:
                        migracao.migrar_dados(origem)
                self.assertEqual(ctx.exception.codigo, "migracao-incompleta")
                self.assertIn("regras.yaml", ctx.exception.detalhes.get("invalidos", []))
                self.assertFalse((destino / "regras.yaml").exists())
                self.assertFalse((destino / "migracao.json").exists())
                self.assertEqual(list(self.base.glob(destino.name + ".migracao-*")), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
