"""Testes da correção final v0.9.1 — primeira abertura (arranque a frio).

Cobrem:
- espera pelo fecho de processos residuais do Edge do perfil exato antes de
  limpar sessões (incl. subprocessos ``--type=...``) e timeout seguro;
- normalização atómica de ``Default/Preferences``: exit_type/exited_cleanly
  no perfil e no nível raiz quando existe, modo de fundo desligado,
  preservação das restantes chaves; JSON inválido/corrompido, ficheiro não
  objeto ou inexistente nunca são sobrescritos/criados;
- retry automático do arranque inicial (~8 tentativas × 450 ms) em todos os
  pedidos do carregamento (incl. /api/aparencia e /api/planos), estado calmo
  de ligação durante as tentativas e erro só depois de esgotar;
- paridade PT/EN/FR e 0 chaves vazias das novas chaves.

Todos os testes usam dados/perfis temporários e nunca abrem browsers reais.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from servidor import win_janela as win_janela_real  # noqa: E402
from servidor import navegador  # noqa: E402

WEB = RAIZ / "recursos" / "web"


class _PerfilTemp(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="p3mf-arranque-final-")
        self.addCleanup(self._tmp.cleanup)
        self.perfil = Path(self._tmp.name) / "navegador" / "edge"
        self.default = self.perfil / "Default"
        self.default.mkdir(parents=True)

    def _pref(self, texto: str) -> Path:
        p = self.default / "Preferences"
        p.write_text(texto, encoding="utf-8")
        return p


class PreferenciasAtomicasTests(_PerfilTemp):
    def _normalizar(self, perfil=None):
        with patch.object(navegador, "_WIN", True):
            navegador._preparar_preferencias_win(perfil or self.perfil)

    def test_caso_valido_forca_exit_type_normal_e_exited_cleanly(self):
        self._pref(json.dumps({
            "browser": {"last_known_google_url": "https://example.invalid/"},
            "profile": {"name": "PrintPilot", "exit_type": "Crashed", "exited_cleanly": False},
            "background_mode": {"enabled": True, "extra": "mantem"},
            "homepage": "http://127.0.0.1:38954",
            "int": 7, "float": 1.5, "null": None, "lista": [1, 2, 3],
        }))
        self._normalizar()
        obj = json.loads((self.default / "Preferences").read_text(encoding="utf-8"))
        self.assertEqual(obj["profile"]["exit_type"], "Normal")
        self.assertIs(obj["profile"]["exited_cleanly"], True)
        self.assertEqual(obj["profile"]["name"], "PrintPilot")
        self.assertIs(obj["background_mode"]["enabled"], False)
        self.assertEqual(obj["background_mode"]["extra"], "mantem")
        # restantes chaves preservadas exatamente
        self.assertEqual(obj["browser"], {"last_known_google_url": "https://example.invalid/"})
        self.assertEqual(obj["homepage"], "http://127.0.0.1:38954")
        self.assertEqual(obj["int"], 7)
        self.assertEqual(obj["float"], 1.5)
        self.assertIsNone(obj["null"])
        self.assertEqual(obj["lista"], [1, 2, 3])

    def test_nivel_raiz_existente_tambem_e_normalizado(self):
        self._pref(json.dumps({
            "exit_type": "Crashed", "exited_cleanly": False,
            "profile": {"exit_type": "Crashed", "exited_cleanly": False},
            "outra": "fica",
        }))
        self._normalizar()
        obj = json.loads((self.default / "Preferences").read_text(encoding="utf-8"))
        self.assertEqual(obj["exit_type"], "Normal")
        self.assertIs(obj["exited_cleanly"], True)
        self.assertEqual(obj["profile"]["exit_type"], "Normal")
        self.assertIs(obj["profile"]["exited_cleanly"], True)
        self.assertEqual(obj["outra"], "fica")

    def test_stream_sem_profile_cria_apenas_profile_necessario(self):
        self._pref(json.dumps({"background_mode": {"enabled": False}}))
        self._normalizar()
        obj = json.loads((self.default / "Preferences").read_text(encoding="utf-8"))
        self.assertEqual(obj["profile"], {"exit_type": "Normal", "exited_cleanly": True})
        self.assertNotIn("exit_type", obj)

    def test_json_invalido_nao_e_sobrescrito(self):
        for texto in ("{invalido", '{"profile": ', "\x00\x01binario", "[]", '"texto"', "123"):
            with self.subTest(texto=texto):
                p = self._pref(texto)
                antes = p.read_bytes()
                self._normalizar()
                self.assertEqual(p.read_bytes(), antes, "Preferences inválido foi alterado")

    def test_ficheiro_inexistente_nao_e_criado(self):
        pref = self.default / "Preferences"
        self._normalizar()
        self.assertFalse(pref.exists())

    def test_escrita_e_atomica_com_tmp_no_mesmo_diretorio_e_substituicao(self):
        self._pref('{"background_mode":{"enabled":true}}')
        chamadas = []
        original = navegador.escrever_texto_atomico

        def _spy(path, texto, **kw):
            chamadas.append((Path(path), texto))
            return original(path, texto, **kw)

        with patch.object(navegador, "_WIN", True), \
                patch.object(navegador, "escrever_texto_atomico", side_effect=_spy) as atomico:
            navegador._preparar_preferencias_win(self.perfil)
        atomico.assert_called_once()
        destino = chamadas[0][0]
        self.assertEqual(destino.resolve(), (self.default / "Preferences").resolve())
        # temporário no mesmo diretório e substituição atómica (os.replace)
        src = (RAIZ / "motor" / "ficheiro.py").read_text(encoding="utf-8")
        self.assertIn("tempfile.mkstemp(prefix=p.name", src)
        self.assertIn("dir=str(p.parent)", src)
        self.assertIn("os.replace(tmp, p)", src)
        # não deixa temporários órfãos
        self.assertEqual([x.name for x in self.default.iterdir()], ["Preferences"])

    def test_os_replace_falhado_nao_corrompe_o_original(self):
        p = self._pref('{"background_mode":{"enabled":true},"x":1}')
        antes = p.read_bytes()
        with patch.object(navegador, "_WIN", True), \
                patch.object(navegador.os, "replace", side_effect=OSError("bloqueado")):
            navegador._preparar_preferencias_win(self.perfil)
        self.assertEqual(p.read_bytes(), antes)
        self.assertEqual([x.name for x in self.default.iterdir()], ["Preferences"])


class FechoResiduosTests(_PerfilTemp):
    def test_termina_subprocessos_do_perfil_e_espera_fecho_real(self):
        forros = [
            {"pid": 10, "cmd": "msedge.exe --user-data-dir=C:/p"},
            {"pid": 11, "cmd": "msedge.exe --type=renderer --user-data-dir=C:/p"},
            {"pid": 12, "cmd": "msedge.exe --type=utility --user-data-dir=C:/p"},
        ]
        vivos = {b["pid"] for b in forros}

        def _processos_do_perfil(perfil, exe=None, **kw):
            return [b for b in forros if b["pid"] in vivos]

        def _encerrar(pid, espera=3.0):
            vivos.discard(pid)
            return True

        fake_win = MagicMock()
        fake_win.processos_do_perfil.side_effect = _processos_do_perfil
        fake_win.encerrar_processo.side_effect = _encerrar
        with patch.object(navegador, "_WIN", True), \
                patch.object(win_janela_real, "processos_do_perfil", side_effect=_processos_do_perfil) as m_proc, \
                patch.object(win_janela_real, "encerrar_processo", side_effect=_encerrar) as m_enc:
            ok = navegador._terminar_residuos_win(self.perfil, Path("C:/fake/msedge.exe"), timeout=3.0)
        self.assertTrue(ok)
        self.assertEqual(vivos, set())
        self.assertEqual(sorted(c.args[0] for c in m_enc.call_args_list), [10, 11, 12])
        # chamou processos_do_perfil com o perfil exato e inclui subprocessos
        self.assertTrue(m_proc.call_args_list)
        for c in m_proc.call_args_list:
            self.assertEqual(str(c.args[0]), str(self.perfil))
            self.assertTrue(c.kwargs.get("incluir_subprocessos", True))

    def test_timeout_seguro_devolve_false_sem_ciclo_infinito(self):
        relogio = {"t": 0.0}

        def _monotonic():
            relogio["t"] += 0.1
            return relogio["t"]

        with patch.object(navegador, "_WIN", True), \
                patch.object(win_janela_real, "processos_do_perfil",
                             return_value=[{"pid": 99, "cmd": "msedge.exe --user-data-dir=C:/p"}]), \
                patch.object(win_janela_real, "encerrar_processo", return_value=False) as m_enc, \
                patch.object(navegador.time, "monotonic", side_effect=_monotonic), \
                patch.object(navegador.time, "sleep"):
            ok = navegador._terminar_residuos_win(self.perfil, None, timeout=0.5)
        self.assertFalse(ok)
        self.assertGreaterEqual(m_enc.call_count, 1)

    def test_nao_limpa_sessoes_se_processos_nao_fecharem(self):
        (self.default / "Sessions").mkdir()
        (self.default / "Sessions" / "Tabs_1").write_text("antiga", encoding="utf-8")
        (self.default / "Last Session").write_text("antiga", encoding="utf-8")
        self._pref('{"profile":{"exit_type":"Crashed","exited_cleanly":false}}')

        class _Proc:
            pid = 9001

            def poll(self):
                return None

        execucoes = {"n": 0}

        def _browsers(perfil, exe):
            execucoes["n"] += 1
            # 1.ª tentativa: resíduo 700 (encerrado); seguintes: vazio para
            # chegar à verificação final. O fecho "real" falha sempre.
            return [{"pid": 700, "cmd": "msedge.exe --app=http://127.0.0.1:1/ --user-data-dir=y"}] if execucoes["n"] == 1 else []

        with patch.object(navegador, "_WIN", True), \
                patch.object(navegador, "_browsers_perfil", side_effect=_browsers), \
                patch.object(navegador, "janela_visivel", return_value=False), \
                patch.object(navegador, "encerrar_browser", return_value=True), \
                patch.object(navegador, "_terminar_residuos_win", return_value=False), \
                patch.object(navegador, "_preparar_preferencias_win") as pref, \
                patch.object(navegador, "_limpar_sessao_win") as limpar, \
                patch.object(navegador, "_popen", return_value=_Proc()):
            res = navegador._abrir_chromium_windows(
                "http://127.0.0.1:1/?token=t", "edge", Path("C:/fake/msedge.exe"), self.perfil,
                timeout=0.2, tentativas=1)
        self.assertFalse(res["ok"])
        pref.assert_not_called()
        limpar.assert_not_called()
        # sessões continuam intactas
        self.assertTrue((self.default / "Sessions" / "Tabs_1").is_file())
        self.assertTrue((self.default / "Last Session").is_file())

    def test_limpa_sessoes_depois_do_fecho_real(self):
        (self.default / "Sessions").mkdir()
        (self.default / "Sessions" / "Tabs_1").write_text("antiga", encoding="utf-8")
        (self.default / "Tabs_2").write_text("antiga", encoding="utf-8")
        (self.default / "Session_3").write_text("antiga", encoding="utf-8")
        (self.default / "History").write_bytes(b"historico")
        self._pref('{"profile":{"exit_type":"Crashed","exited_cleanly":false},"x":1}')

        class _Proc:
            pid = 9001

            def poll(self):
                return 0

        ordem = []
        limpar_real = navegador._limpar_sessao_win

        def _limpar_spy(p):
            ordem.append("sessao")
            limpar_real(p)

        with patch.object(navegador, "_WIN", True), \
                patch.object(navegador, "_browsers_perfil", return_value=[]), \
                patch.object(navegador, "janela_visivel", return_value=False), \
                patch.object(navegador, "_terminar_residuos_win", side_effect=lambda *a, **k: ordem.append("fecho") or True), \
                patch.object(navegador, "_preparar_preferencias_win", side_effect=lambda *a, **k: ordem.append("pref")), \
                patch.object(navegador, "_limpar_sessao_win", side_effect=_limpar_spy), \
                patch.object(navegador, "_popen", return_value=_Proc()):
            res = navegador._abrir_chromium_windows(
                "http://127.0.0.1:1/?token=t", "edge", Path("C:/fake/msedge.exe"), self.perfil,
                timeout=0.2, tentativas=1)
        self.assertFalse(res["ok"])  # Popen saiu sem janela
        self.assertEqual(ordem[:3], ["fecho", "pref", "sessao"])
        self.assertFalse((self.default / "Sessions").exists())
        self.assertFalse((self.default / "Tabs_2").exists())
        self.assertFalse((self.default / "Session_3").exists())
        self.assertTrue((self.default / "History").is_file())

    def test_windows_processos_do_perfil_inclui_subprocessos_do_mesmo_perfil(self):
        from servidor import win_janela
        processos = [
            {"pid": 1, "ppid": 0, "exe": "msedge.exe"},
            {"pid": 2, "ppid": 1, "exe": "msedge.exe"},
            {"pid": 3, "ppid": 0, "exe": "msedge.exe"},
        ]
        cmds = {
            1: 'msedge.exe --app=http://127.0.0.1:1/ --user-data-dir="D:\\x\\navegador\\edge"',
            2: 'msedge.exe --type=renderer --user-data-dir=D:\\x\\navegador\\edge',
            3: 'msedge.exe --user-data-dir=D:\\x\\navegador\\edge-outro',
        }
        with patch.object(win_janela, "_NT", True), \
                patch.object(win_janela, "listar_processos", return_value=processos), \
                patch.object(win_janela, "linha_comando", side_effect=lambda pid: cmds.get(pid, "")):
            todos = win_janela.processos_do_perfil(r"D:\x\navegador\edge", "msedge.exe")
            principais = win_janela.browsers_do_perfil(r"D:\x\navegador\edge", "msedge.exe")
        self.assertEqual(sorted(b["pid"] for b in todos), [1, 2])
        self.assertEqual([b["pid"] for b in principais], [1])


class RetryArranqueAppJsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = (WEB / "app.js").read_text(encoding="utf-8")

    def _bloco(self, inicio: str, fim: str) -> str:
        a = self.app.index(inicio)
        b = self.app.index(fim, a)
        return self.app[a:b]

    def test_constantes_caem_no_intervalo_pedido(self):
        self.assertIn("const ARRANQUE_TENTATIVAS = 8;", self.app)
        self.assertIn("const ARRANQUE_ESPERA_MS = 450;", self.app)

    def test_todos_os_pedidos_do_carregamento_inicial_usam_o_retry_largo(self):
        bloco = self._bloco("async function carregarInicial(", "/* ---------- Atualizações")
        for rota in ("/api/saude", "/api/assistente", "/api/ia/config", "/api/slots",
                     "/api/regras", "/api/calibracoes", "/api/aparencia", "/api/migracao"):
            self.assertIn(f"'{rota}'", bloco, rota)
        # nenhum pedido do bloco fica com a configuração antiga de 3×400 ms
        self.assertNotIn("tentativasLigacao: 3", bloco)
        self.assertNotIn("esperaTentativaMs: 400", bloco)
        self.assertGreaterEqual(bloco.count(", ligacao)"), 8)
        self.assertIn("const ligacao = opcoesLigacaoInicial(", bloco)
        # o painel lateral (/api/planos) também usa o retry largo
        planos = self._bloco("async function carregarPlanosInicio(", "function abrirPlanoNoHistorico(")
        self.assertIn("tentativasLigacao: ARRANQUE_TENTATIVAS", planos)
        self.assertIn("esperaTentativaMs: ARRANQUE_ESPERA_MS", planos)
        self.assertIn("estado.planosInicioCarregando = true", planos)
        self.assertIn("renderLateralHistorico();", planos)

    def test_estado_calmo_durante_tentativas_e_erro_so_no_fim(self):
        api = self._bloco("async function api(metodo", "async function _apiUmaVez(")
        # o callback é chamado entre tentativas e o throw só depois do ciclo
        self.assertIn("opcoes.aoRetentar(tentativa, tentativasIniciais)", api)
        # o erro final é verificado antes de pedir outra tentativa
        self.assertLess(api.index("if (!semServidor || tentativa >= tentativasIniciais) throw e;"),
                        api.index("opcoes.aoRetentar(tentativa"))
        self.assertIn("if (!semServidor || tentativa >= tentativasIniciais) throw e;", api)
        # estado calmo, com guarda para nunca sobrepor o ecrã de erro final
        calmo = self._bloco("function renderLigacaoInicial(", "function renderFalhaCarregamento(")
        self.assertIn("A ligar ao PrintPilot…", calmo)
        self.assertIn("estado.carregandoInicial", calmo)
        self.assertIn("data-estado-ligacao", calmo)
        self.assertNotIn("renderFalhaCarregamento", calmo)
        # a falha final continua a ser mostrada pelo ecrã de erro existente
        inicial = self._bloco("async function carregarInicial(", "/* ---------- Atualizações")
        self.assertIn("renderFalhaCarregamento(e)", inicial)
        self.assertIn("estado.carregandoInicial = false;", inicial)
        # guarda de geração: retry antigo não substitui erro final/novo arranque
        self.assertIn("estado.inicialGeracao", self.app)
        self.assertIn("estado.inicialGeracao === geracao", inicial)

    def test_chaves_novas_pt_en_fr_sem_vazias(self):
        catalogo = (WEB / "idiomas.js").read_text(encoding="utf-8")
        a = catalogo.index("const TEXTOS = ") + len("const TEXTOS = ")
        b = catalogo.index(";\n  const REGRAS", a)
        textos = json.loads(catalogo[a:b])
        self.assertEqual(set(textos["en"]), set(textos["fr"]))
        for chave in ("A ligar ao PrintPilot…",
                      "A aguardar que o servidor local fique pronto. Isto pode levar alguns segundos."):
            self.assertIn(chave, textos["en"])
            self.assertIn(chave, textos["fr"])
            self.assertTrue(textos["en"][chave].strip())
            self.assertTrue(textos["fr"][chave].strip())
            self.assertNotEqual(textos["en"][chave], chave)
            self.assertNotEqual(textos["fr"][chave], chave)
        self.assertFalse([k for k, v in textos["en"].items() if not str(v).strip()])
        self.assertFalse([k for k, v in textos["fr"].items() if not str(v).strip()])

    def test_retry_real_em_node_com_fetch_simulado(self):
        """Executa a função api real: 8 tentativas, 7 esperas e sucesso à 8.ª."""
        node = shutil.which("node")
        if not node:
            self.skipTest("node não está disponível")
        script_tmp = Path(tempfile.mkdtemp(prefix="p3mf-node-retry-")) / "retry.js"
        self.addCleanup(shutil.rmtree, script_tmp.parent, ignore_errors=True)
        # Injeta o trecho real de api() com um _apiUmaVez baseado em fetch simulado.
        script_tmp.write_text(textwrap.dedent(
            """
            const fs = require('fs');
            const app = fs.readFileSync(process.argv[2], 'utf8');
            const ini = app.indexOf('async function api(metodo');
            const fim = app.indexOf('/* ---------- Toast e ocupado');
            const bloco = app.slice(ini, fim);
            let falhas = 0, esperas = 0, retentativas = 0;
            global.fetch = async () => {
              falhas += 1;
              if (falhas < 8) throw new Error('recusada');
              return { ok: true, json: async () => ({ ok: true, valor: 42 }) };
            };
            const setTimeoutOriginal = global.setTimeout;
            global.setTimeout = (fn, ms) => { if (ms === 450) esperas += 1; return setTimeoutOriginal(fn, 0); };
            async function _apiUmaVez(metodo, caminho) {
              let resp;
              try { resp = await fetch(caminho, { method: metodo }); }
              catch (e) { throw Object.assign(new Error('sem servidor'), { codigo: 'sem-servidor' }); }
              return resp.json();
            }
            const api = new Function('_apiUmaVez', bloco + '\\nreturn api;')(_apiUmaVez);
            (async () => {
              const r = await api('GET', '/api/saude', undefined, undefined, {
                timeoutMs: 15000, tentativasLigacao: 8, esperaTentativaMs: 450,
                aoRetentar: () => { retentativas += 1; },
              });
              console.log(JSON.stringify({ valor: r.valor, falhas, esperas, retentativas }));
            })().catch((e) => {
              console.log(JSON.stringify({ erro: e.message, codigo: e.codigo, falhas, esperas, retentativas }));
              process.exitCode = 1;
            });
            """
        ), encoding="utf-8")
        import subprocess
        r = subprocess.run([node, str(script_tmp), str(WEB / "app.js")],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        dados = json.loads(r.stdout.strip().splitlines()[-1])
        self.assertEqual(dados["valor"], 42)
        self.assertEqual(dados["falhas"], 8)
        self.assertEqual(dados["esperas"], 7)
        self.assertEqual(dados["retentativas"], 7)

    def test_retry_real_em_node_esgotado_reporta_so_no_fim(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node não está disponível")
        script = textwrap.dedent(
            """
            const fs = require('fs');
            const app = fs.readFileSync(process.argv[2], 'utf8');
            const ini = app.indexOf('async function api(metodo');
            const fim = app.indexOf('/* ---------- Toast e ocupado');
            const bloco = app.slice(ini, fim);
            let falhas = 0, esperas = 0, retentativas = 0;
            global.fetch = async () => { falhas += 1; throw new Error('recusada'); };
            const setTimeoutOriginal = global.setTimeout;
            global.setTimeout = (fn, ms) => { if (ms === 450) esperas += 1; return setTimeoutOriginal(fn, 0); };
            async function _apiUmaVez() {
              try { await fetch('x'); }
              catch (e) { throw Object.assign(new Error('sem servidor'), { codigo: 'sem-servidor' }); }
            }
            const api = new Function('_apiUmaVez', bloco + '\\nreturn api;')(_apiUmaVez);
            (async () => {
              await api('GET', '/api/saude', undefined, undefined, {
                timeoutMs: 15000, tentativasLigacao: 8, esperaTentativaMs: 450,
                aoRetentar: () => { retentativas += 1; },
              });
              console.log(JSON.stringify({ inesperado: true }));
            })().catch((e) => {
              console.log(JSON.stringify({ codigo: e.codigo, falhas, esperas, retentativas }));
            });
            """
        )
        tmp = Path(tempfile.mkdtemp(prefix="p3mf-node-retry2-")) / "retry.js"
        self.addCleanup(shutil.rmtree, tmp.parent, ignore_errors=True)
        tmp.write_text(script, encoding="utf-8")
        import subprocess
        r = subprocess.run([node, str(tmp), str(WEB / "app.js")],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        dados = json.loads(r.stdout.strip().splitlines()[-1])
        self.assertEqual(dados["codigo"], "sem-servidor")
        self.assertEqual(dados["falhas"], 8)
        self.assertEqual(dados["esperas"], 7)
        self.assertEqual(dados["retentativas"], 7)


class DesconexaoNormalHttpTests(unittest.TestCase):
    """Fechar/cancelar uma ligação do browser não pode poluir o app.log."""

    def test_connection_aborted_e_tratada_como_desconexao_normal(self):
        from servidor import http as http_mod
        src = Path(http_mod.__file__).read_text(encoding="utf-8")
        # Os handlers GET/POST e as escritas de resposta ignoram a desconexão.
        self.assertIn(
            "except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):",
            src)
        self.assertGreaterEqual(
            src.count("BrokenPipeError, ConnectionResetError, ConnectionAbortedError"), 6)
        # O método do GET/POST não regista _registar_erro para aborted
        for metodo in ("def do_GET(self):", "def do_POST(self):"):
            ini = src.index(metodo)
            fim = src.index("\n    def ", ini + 10)
            bloco = src[ini:fim]
            self.assertIn("ConnectionAbortedError", bloco, metodo)
            # o except genérico que regista erro continua a existir depois
            self.assertIn("_registar_erro(", bloco, metodo)
            self.assertLess(bloco.index("ConnectionAbortedError"), bloco.index("_registar_erro("))


if __name__ == "__main__":
    unittest.main(verbosity=2)
