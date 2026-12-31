"""Testes do ciclo 0.7.3 — janela do browser, reabertura e servidor órfão.

Cobrem a regressão reportada na 0.7.2: janela fechada/instância antiga do
browser isolado e segundo duplo clique sem efeito. Usam dados temporários e
nunca abrem browsers reais.
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from servidor import navegador  # noqa: E402


class _ComDadosTemporarios(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="p3mf-janela-")
        self.addCleanup(self._tmp.cleanup)
        self.dados = Path(self._tmp.name).resolve() / "dados"
        self.dados.mkdir(parents=True)
        self._env = patch.dict(os.environ, {"PREPARAR3MF_DADOS": str(self.dados)})
        self._env.start()
        self.addCleanup(self._env.stop)


class _ProcFalso:
    def __init__(self, pid: int = 9001, rc=None):
        self.pid = pid
        self.rc = rc

    def poll(self):
        return self.rc


class UrlAppTests(unittest.TestCase):
    def test_extrai_app_entre_flags(self):
        cmd = ('msedge.exe --app=http://127.0.0.1:1234/?token=abc '
               '--user-data-dir=D:/x --disable-extensions')
        self.assertEqual(navegador._url_app_de_cmd(cmd), "http://127.0.0.1:1234/?token=abc")

    def test_extrai_app_com_aspas(self):
        cmd = 'msedge.exe --app="http://127.0.0.1:9/?token=t" --user-data-dir=x'
        self.assertEqual(navegador._url_app_de_cmd(cmd), "http://127.0.0.1:9/?token=t")

    def test_sem_app_devolve_vazio(self):
        self.assertEqual(navegador._url_app_de_cmd("msedge.exe --no-startup-window"), "")


class PreferenciasPerfilTests(_ComDadosTemporarios):
    def test_desliga_modo_de_fundo_preservando_resto(self):
        perfil = self.dados / "navegador" / "edge"
        default = perfil / "Default"
        default.mkdir(parents=True)
        pref = default / "Preferences"
        pref.write_text('{"background_mode":{"enabled":true},"outra":123}', encoding="utf-8")
        with patch.object(navegador, "_WIN", True):
            navegador._preparar_preferencias_win(perfil)
        import json
        obj = json.loads(pref.read_text(encoding="utf-8"))
        self.assertIs(obj["background_mode"]["enabled"], False)
        self.assertEqual(obj["outra"], 123)

    def test_json_invalido_nao_e_reescrito(self):
        perfil = self.dados / "navegador" / "edge"
        default = perfil / "Default"
        default.mkdir(parents=True)
        pref = default / "Preferences"
        pref.write_text("{invalido", encoding="utf-8")
        with patch.object(navegador, "_WIN", True):
            navegador._preparar_preferencias_win(perfil)
        self.assertEqual(pref.read_text(encoding="utf-8"), "{invalido")


class AbrirChromiumWindowsTests(_ComDadosTemporarios):
    def _rodar(self, *, existentes, visivel, encerrar=None, focar=None,
               lancar_popen=None, lancar_visivel=False, rc_side_effect=None):
        """Corre _abrir_chromium_windows com relógio real mas tempos curtos."""
        chamadas = {"encerrar": [], "focar": [], "popen": []}

        def _enc(pid, espera=2.0):
            chamadas["encerrar"].append(pid)
            if encerrar is not None:
                encerrar(pid)
            return True

        def _foc(pid):
            chamadas["focar"].append(pid)
            if focar is not None:
                focar(pid)
            return True

        def _pop(cmd):
            chamadas["popen"].append(list(cmd))
            return _ProcFalso(pid=9001, rc=rc_side_effect)

        def _browsers(perfil, exe):
            # Os processos antigos desaparecem depois de encerrados.
            return [b for b in existentes if b["pid"] not in chamadas["encerrar"]]

        def _visivel(pid):
            if pid == 9001:
                return lancar_visivel
            return visivel(pid) and pid not in chamadas["encerrar"]

        perfil = self.dados / "navegador" / "edge"
        perfil.mkdir(parents=True)
        exe = Path("C:/fake/msedge.exe")
        with patch.object(navegador, "_WIN", True), \
                patch.object(navegador, "_browsers_perfil", side_effect=_browsers), \
                patch.object(navegador, "janela_visivel", side_effect=_visivel), \
                patch.object(navegador, "encerrar_browser", side_effect=_enc), \
                patch.object(navegador, "focar_janela", side_effect=_foc), \
                patch.object(navegador, "_popen", side_effect=_pop), \
                patch.object(navegador, "_preparar_preferencias_win"):
            res = navegador._abrir_chromium_windows(
                "http://127.0.0.1:1/?token=t", "edge", exe, perfil,
                timeout=0.6, tentativas=1)
        return res, chamadas

    def test_reutiliza_janela_visivel_da_mesma_sessao(self):
        url = "http://127.0.0.1:1/?token=t"
        existentes = [{"pid": 500, "cmd": f"msedge.exe --app={url} --user-data-dir=x"}]
        res, ch = self._rodar(existentes=existentes, visivel=lambda p: p == 500)
        self.assertTrue(res["ok"])
        self.assertTrue(res.get("reutilizada"))
        self.assertEqual(res["pid"], 500)
        self.assertEqual(ch["focar"], [500])
        self.assertEqual(ch["encerrar"], [])
        self.assertEqual(ch["popen"], [])

    def test_termina_residuo_do_perfil_antes_de_relancar(self):
        existentes = [{"pid": 700, "cmd": "msedge.exe --app=http://127.0.0.1:DEAD/?token=x --user-data-dir=y"}]
        res, ch = self._rodar(existentes=existentes, visivel=lambda p: p == 700,
                              lancar_visivel=True)
        self.assertTrue(res["ok"])
        self.assertEqual(res["pid"], 9001)
        self.assertEqual(ch["encerrar"], [700])
        self.assertEqual(len(ch["popen"]), 1)
        self.assertEqual(navegador._url_app_de_cmd(ch["popen"][0][1]), "http://127.0.0.1:1/?token=t")
        self.assertIn("--disable-background-mode", ch["popen"][0])
        self.assertIn("--user-data-dir=" + str(self.dados / "navegador" / "edge"), ch["popen"][0])

    def test_popen_que_sai_com_0_sem_janela_nao_e_sucesso(self):
        res, ch = self._rodar(existentes=[], visivel=lambda p: False,
                              lancar_visivel=False, rc_side_effect=0)
        self.assertFalse(res["ok"])
        self.assertIn("Gestor de Tarefas", res["mensagem"])
        self.assertEqual(len(ch["popen"]), 1)

    def test_janela_nova_visivel_e_sucesso(self):
        res, ch = self._rodar(existentes=[], visivel=lambda p: False,
                              lancar_visivel=True)
        self.assertTrue(res["ok"])
        self.assertEqual(res["pid"], 9001)
        self.assertFalse(res.get("reutilizada"))


class AbrirJanelaFallbackTests(_ComDadosTemporarios):
    def test_falha_do_browser_dedicado_cai_no_browser_do_sistema(self):
        # A 0.8.1 mudou o contrato: se o browser dedicado não abrir a janela,
        # o arranque tenta o browser predefinido do sistema em vez de deixar o
        # utilizador sem janela (o URL leva o token de sessão).
        with patch.object(navegador, "_candidatos", return_value=[("edge", Path("C:/fake/msedge.exe"), "chromium")]), \
                patch.object(navegador, "_WIN", True), \
                patch.object(navegador, "_abrir_chromium_windows",
                             return_value={"ok": False, "mensagem": "sem janela"}), \
                patch.object(navegador, "_abrir_no_browser_do_sistema",
                             return_value={"ok": True, "browser": "sistema", "motor": "startfile",
                                           "isolado": False}) as abrir_padrao:
            res = navegador.abrir_janela("http://127.0.0.1:1/?token=t")
        self.assertTrue(res["ok"])
        abrir_padrao.assert_called_once()
        self.assertEqual(res.get("browser"), "sistema")

    def test_falha_total_devolve_url_e_mensagem(self):
        with patch.object(navegador, "_candidatos", return_value=[("edge", Path("C:/fake/msedge.exe"), "chromium")]), \
                patch.object(navegador, "_WIN", True), \
                patch.object(navegador, "_abrir_chromium_windows",
                             return_value={"ok": False, "mensagem": "sem janela"}), \
                patch.object(navegador, "_abrir_no_browser_do_sistema",
                             return_value={"ok": False, "mensagem": "sistema falhou"}):
            res = navegador.abrir_janela("http://127.0.0.1:1/?token=t")
        self.assertFalse(res["ok"])
        self.assertEqual(res.get("url"), "http://127.0.0.1:1/?token=t")
        self.assertIn("mensagem", res)


class JanelaDaAppVisivelTests(_ComDadosTemporarios):
    def test_url_errado_nao_conta_como_janela_da_sessao(self):
        url = "http://127.0.0.1:1/?token=t"
        procs = [{"pid": 42, "cmd": "msedge.exe --app=http://127.0.0.1:OLD/?token=x --user-data-dir=p"}]
        with patch.object(navegador, "_WIN", True), \
                patch.object(navegador, "_browsers_perfil", return_value=procs), \
                patch.object(navegador, "janela_visivel", return_value=True):
            self.assertFalse(navegador.janela_da_app_visivel("p", "C:/fake/msedge.exe", url))
            self.assertTrue(navegador.janela_da_app_visivel("p", "C:/fake/msedge.exe", url,
                                                             pid=42) is False)
        procs2 = [{"pid": 43, "cmd": f"msedge.exe --app={url} --user-data-dir=p"}]
        with patch.object(navegador, "_WIN", True), \
                patch.object(navegador, "_browsers_perfil", return_value=procs2), \
                patch.object(navegador, "janela_visivel", return_value=True):
            self.assertTrue(navegador.janela_da_app_visivel("p", "C:/fake/msedge.exe", url))


class EsperarComJanelaTests(unittest.TestCase):
    def test_encerra_servidor_quando_janela_fecha(self):
        import principal
        eventos = []

        class Srv:
            url_arranque = "http://127.0.0.1:1/?token=t"
            def __init__(self):
                import threading
                self.thread = threading.Thread(target=lambda: None)
                self.thread.start()
                self.thread.join()
                self.parado = False
            def parar(self):
                eventos.append("parar")
            def esperar(self):
                eventos.append("esperar")

        class NavFalso:
            def __init__(self):
                self.chamadas = 0
            def janela_da_app_visivel(self, perfil, exe, url="", pid=0):
                self.chamadas += 1
                return self.chamadas < 2

        srv = Srv()
        janela = {"ok": True, "pid": 0, "perfil": "p", "exe": "e"}
        principal._esperar_com_janela(srv, janela, NavFalso(), "http://u")
        self.assertIn("parar", eventos)

    def test_janela_ausente_desde_o_inicio_encerra(self):
        import principal
        eventos = []

        class Srv:
            url_arranque = "http://u"
            def __init__(self):
                import threading
                self.thread = threading.Thread(target=lambda: None)
                self.thread.start()
                self.thread.join()
            def parar(self):
                eventos.append("parar")
            def esperar(self):
                eventos.append("esperar")

        class NavFalso:
            def janela_da_app_visivel(self, perfil, exe, url="", pid=0):
                return False

        srv = Srv()
        principal._esperar_com_janela(srv, {"ok": True, "pid": 5, "perfil": "p", "exe": "e"},
                                      NavFalso(), "http://u")
        self.assertEqual(eventos, ["parar"])


class WinJanelaFiltroTests(unittest.TestCase):
    def test_so_processos_principais_do_perfil_exato(self):
        if os.name != "nt":
            self.skipTest("somente Windows")
        from servidor import win_janela
        processos = [
            {"pid": 1, "ppid": 0, "exe": "msedge.exe"},
            {"pid": 2, "ppid": 1, "exe": "msedge.exe"},
            {"pid": 3, "ppid": 0, "exe": "msedge.exe"},
            {"pid": 4, "ppid": 0, "exe": "msedge.exe"},
        ]
        cmds = {
            1: 'msedge.exe --app=http://127.0.0.1:1/ --user-data-dir="D:\\x\\navegador\\edge"',
            2: 'msedge.exe --type=renderer --user-data-dir=D:\\x\\navegador\\edge',
            3: 'msedge.exe --user-data-dir=D:\\x\\navegador\\edge-outro',
            4: 'msedge.exe --no-startup-window /prefetch:5',
        }
        with patch.object(win_janela, "_NT", True), \
                patch.object(win_janela, "listar_processos", return_value=processos), \
                patch.object(win_janela, "linha_comando", side_effect=lambda pid: cmds.get(pid, "")):
            res = win_janela.browsers_do_perfil(r"D:\x\navegador\edge", "msedge.exe")
        self.assertEqual([b["pid"] for b in res], [1])


if __name__ == "__main__":
    unittest.main(verbosity=2)
