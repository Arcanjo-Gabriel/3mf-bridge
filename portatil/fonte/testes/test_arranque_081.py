"""Testes do arranque 0.8.1: PermissionError ao abrir a janela do browser.

Cobrem:
- causa (perfil em LocalAppData sem escrita): _perfil cai para pasta temporária;
- fallback para o browser predefinido do sistema (os.startfile/webbrowser.open);
- mensagem final com o URL local completo em PT/EN/FR (sem «Avançado > Dados»);
- servidor mantido ativo quando a janela não abre (o URL tem de funcionar);
- log de arranque sem o token de sessão;
- caminhos de dados/perfil em Linux (XDG/home), sem exigir root.
"""

from __future__ import annotations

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

from ambiente import copiar_dados_base  # noqa: E402

_AMBIENTE = tempfile.TemporaryDirectory(prefix="p3mf-arr081-")
for _n in ("slots.json", "regras.yaml", "calibracoes.json"):
    _o = RAIZ / "dados-base" / _n
    if _o.is_file():
        shutil.copy2(_o, Path(_AMBIENTE.name) / _n)
os.environ["PREPARAR3MF_DADOS"] = _AMBIENTE.name
os.environ["PREPARAR3MF_IGNORAR_SLICER"] = "1"

from servidor import navegador  # noqa: E402


class _Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="p3mf-arr-")
        self.dir = Path(self.tmp.name)
        self.dados = self.dir / "dados"
        self.dados.mkdir()
        self.env = patch.dict(os.environ, {"PREPARAR3MF_DADOS": str(self.dados)})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()


class PerfilComFallback(_Base):
    def test_perfil_normal_quando_gravavel(self):
        p = navegador._perfil("edge")
        self.assertEqual(p.resolve(), (self.dados / "navegador" / "edge").resolve())
        self.assertTrue(p.is_dir())

    def test_perfil_sem_escrita_cai_para_pasta_temporaria(self):
        # Um ficheiro com o nome do perfil faz o mkdir falhar (OSError) sem
        # depender de ACL: é o mesmo caminho do PermissionError real.
        alvo = self.dados / "navegador" / "edge"
        alvo.parent.mkdir(parents=True, exist_ok=True)
        alvo.write_text("bloqueado", encoding="utf-8")
        p = navegador._perfil("edge")
        self.assertTrue(p.is_dir())
        self.assertNotEqual(p.resolve(), alvo.resolve())
        self.assertIn("PrintPilot-navegador-", str(p))

    def test_perfil_falha_total_levanta_permissionerror(self):
        with patch.object(navegador, "navegador_dir", side_effect=PermissionError("negado")), \
                patch.object(navegador.tempfile, "mkdtemp", side_effect=PermissionError("sem temp")):
            with self.assertRaises(PermissionError):
                navegador._perfil("edge")


class FallbackBrowserDoSistema(_Base):
    def test_permissao_ao_lancar_usa_temp_e_depois_sistema(self):
        chamadas = []

        def _chromium(url, nome, exe, perfil, **kw):
            chamadas.append(str(perfil))
            return {"ok": False, "mensagem": "Não consegui lançar o browser (PermissionError).",
                    "permissao": True}

        with patch.object(navegador, "_candidatos", return_value=[("edge", Path("C:/fake/msedge.exe"), "chromium")]), \
                patch.object(navegador, "_WIN", True), \
                patch.object(navegador, "_abrir_chromium_windows", side_effect=_chromium), \
                patch.object(navegador, "_abrir_no_browser_do_sistema",
                             return_value={"ok": True, "browser": "sistema", "motor": "startfile",
                                           "perfil": "", "isolado": False}) as sistema:
            res = navegador.abrir_janela("http://127.0.0.1:1/?token=t")
        self.assertTrue(res["ok"])
        self.assertEqual(res["browser"], "sistema")
        self.assertTrue(sistema.called)
        # segunda tentativa com perfil temporário novo
        self.assertGreaterEqual(len(chamadas), 1)
        self.assertIn("PrintPilot-navegador-", chamadas[-1])

    def test_sistema_por_omissao_windows_usa_startfile(self):
        with patch.object(navegador, "_WIN", True), \
                patch.object(navegador.os, "startfile", create=True) as startfile:
            res = navegador._abrir_no_browser_do_sistema("http://127.0.0.1:1/?token=t")
        self.assertTrue(res["ok"])
        self.assertEqual(res["motor"], "startfile")
        startfile.assert_called_once()
        self.assertEqual(startfile.call_args.args[0], "http://127.0.0.1:1/?token=t")

    def test_sistema_por_omissao_nao_windows_usa_webbrowser(self):
        with patch.object(navegador, "_WIN", False), \
                patch.object(navegador.webbrowser, "open", return_value=True) as abrir:
            res = navegador._abrir_no_browser_do_sistema("http://127.0.0.1:1/?token=t")
        self.assertTrue(res["ok"])
        self.assertEqual(res["motor"], "webbrowser")
        abrir.assert_called_once()

    def test_falha_total_devolve_url_para_copiar(self):
        with patch.object(navegador, "_candidatos", return_value=[("edge", Path("C:/fake/msedge.exe"), "chromium")]), \
                patch.object(navegador, "_WIN", True), \
                patch.object(navegador, "_perfil", side_effect=PermissionError("sem perfil")), \
                patch.object(navegador, "_abrir_no_browser_do_sistema",
                             return_value={"ok": False, "mensagem": "sistema falhou"}):
            res = navegador.abrir_janela("http://127.0.0.1:1/?token=t")
        self.assertFalse(res["ok"])
        self.assertEqual(res["url"], "http://127.0.0.1:1/?token=t")

    def test_popen_usa_cwd_do_utilizador(self):
        with patch.object(navegador.subprocess, "Popen") as popen:
            popen.return_value = object()
            navegador._popen(["msedge.exe"])
        kwargs = popen.call_args.kwargs
        self.assertIn("cwd", kwargs)
        self.assertEqual(str(kwargs["cwd"]), str(Path.home()))


class MensagemDeArranque(unittest.TestCase):
    URL = "http://127.0.0.1:41234/?token=segredo-de-teste"

    def test_mensagem_mostra_url_completo_em_pt(self):
        import principal
        msg = principal._mensagem_janela_nao_aberta(self.URL, "Não consegui lançar o browser (PermissionError).", "pt")
        self.assertIn(self.URL, msg)
        self.assertIn("Abre este endereço", msg)
        self.assertNotIn("Avançado > Dados", msg)

    def test_mensagem_em_en_e_fr(self):
        import principal
        en = principal._mensagem_janela_nao_aberta(self.URL, "erro", "en")
        fr = principal._mensagem_janela_nao_aberta(self.URL, "erro", "fr")
        self.assertIn(self.URL, en)
        self.assertIn("Open this address", en)
        self.assertIn(self.URL, fr)
        self.assertIn("Ouvre cette adresse", fr)
        self.assertNotIn("Avançado > Dados", en + fr)

    def test_nota_de_integridade_low_sugere_extrair_zip_em_pt_en_fr(self):
        import principal
        for idi, trecho in (("pt", "extrai o ZIP"), ("en", "extract the ZIP"), ("fr", "extrais le ZIP")):
            msg = principal._mensagem_janela_nao_aberta(self.URL, "PermissionError", idi, True)
            self.assertIn(self.URL, msg)
            self.assertIn(trecho, msg)
            self.assertIn("PrintPilot.exe", msg)
        # Em integridade normal (ou Medium) a nota não aparece.
        normal = principal._mensagem_janela_nao_aberta(self.URL, "erro", "pt", False)
        self.assertNotIn("extrai o ZIP", normal)
        self.assertIn(self.URL, normal)

    def test_nota_low_nao_e_explorer_nem_icacls(self):
        import principal
        txt = Path(principal.__file__).read_text(encoding="utf-8")
        self.assertNotIn("explorer.exe", txt)
        self.assertNotIn("_relancar_a_integridade_media", txt)
        self.assertNotIn("icacls", txt)

    def test_idioma_por_ambiente(self):
        import principal
        with patch.dict(os.environ, {"PREPARAR3MF_IDIOMA": "en"}):
            self.assertEqual(principal._idioma_arranque(), "en")
        with patch.dict(os.environ, {"PREPARAR3MF_IDIOMA": "fr"}):
            self.assertEqual(principal._idioma_arranque(), "fr")
        with patch.dict(os.environ, {"PREPARAR3MF_IDIOMA": "pt"}):
            self.assertEqual(principal._idioma_arranque(), "pt")

    def test_log_nao_tem_token(self):
        import principal
        with tempfile.TemporaryDirectory(prefix="p3mf-log-") as d:
            with patch.dict(os.environ, {"PREPARAR3MF_DADOS": d}):
                principal._erro_arranque(
                    principal._mensagem_janela_nao_aberta(self.URL, "erro", "pt"),
                    log_msg=principal._mensagem_janela_nao_aberta("http://127.0.0.1:41234/", "erro", "pt"))
                log = (Path(d) / "logs" / "arranque.log").read_text(encoding="utf-8")
        self.assertNotIn("token=segredo", log)
        self.assertIn("http://127.0.0.1:41234/", log)


class ServidorAtivoNaFalha(unittest.TestCase):
    def test_servidor_fica_ativo_e_log_sem_token(self):
        import principal
        from servidor import http as http_mod
        estado = {"esperou": False}

        class ServidorFalso:
            porta = 41234
            token = "segredo-de-teste"
            url = "http://127.0.0.1:41234/"
            url_arranque = url + "?token=segredo-de-teste"

            def __init__(self, port=0, abrir_browser=False):
                self.abrir_browser = abrir_browser

            def iniciar(self, abrir=None):
                pass

            def esperar(self):
                estado["esperou"] = True

            def parar(self):
                pass

        avisos = []
        with tempfile.TemporaryDirectory(prefix="p3mf-falha-") as d, \
                patch.dict(os.environ, {"PREPARAR3MF_DADOS": d, "PREPARAR3MF_IDIOMA": "pt"}), \
                patch("motor.caminhos.configurar_temporarios", return_value=None), \
                patch.object(http_mod, "ServidorLocal", ServidorFalso), \
                patch("servidor.navegador.abrir_janela",
                      return_value={"ok": False, "mensagem": "Não consegui lançar o browser (PermissionError).",
                                    "url": "http://127.0.0.1:41234/?token=segredo-de-teste"}), \
                patch.object(principal, "_erro_arranque", side_effect=lambda *a, **k: avisos.append((a, k))), \
                patch("servidor.sessao.viva", return_value=None), \
                patch("servidor.sessao.escrever_descoberta", return_value=None), \
                patch("servidor.migracao.migrar_dados", return_value={"modo": "dados-existentes"}), \
                patch("servidor.pendentes.limpar_expirados", return_value=None), \
                patch("servidor.assistente.aplicar_ambiente", return_value={}):
            rc = principal.main(["--dados", d])
        self.assertEqual(rc, 0)
        self.assertTrue(estado["esperou"], "o servidor tem de ficar ativo para o URL funcionar")
        self.assertEqual(len(avisos), 1)
        msg = avisos[0][0][0]
        self.assertIn("http://127.0.0.1:41234/?token=segredo-de-teste", msg)
        self.assertNotIn("Avançado > Dados", msg)
        log_msg = avisos[0][1].get("log_msg") or ""
        self.assertNotIn("segredo-de-teste", log_msg)
        self.assertIn("http://127.0.0.1:41234/", log_msg)


class CaminhosLinux(unittest.TestCase):
    """Fallback Linux: XDG_DATA_HOME e home do utilizador, sem root.

    Em Windows os testes não conseguem instanciar PosixPath; usa-se um
    envelope de Path que devolve o Path nativo, deixando a lógica de escolha
    (os.name='posix' -> XDG/home) real.
    """

    class _PathNativo:
        def __new__(cls, *a, **k):
            return Path(*a, **k)

        @staticmethod
        def home():
            return Path.home()

    def _com_posix(self, base: Path, xdg: str | None = None):
        from motor import caminhos
        import types
        env = {"PREPARAR3MF_DADOS": "", "DSH_3MF_DADOS": ""}
        if xdg is not None:
            env["XDG_DATA_HOME"] = xdg
        caminhos._RESOLVIDO.clear()
        # Não fazer patch ao módulo os global (o pathlib passaria a instanciar
        # PosixPath no Windows). Usa-se um invólucro só para caminhos.os.
        falso = types.SimpleNamespace(**{k: getattr(os, k) for k in dir(os) if not k.startswith("__")})
        falso.name = "posix"
        return patch.dict(os.environ, env), patch.object(caminhos, "os", falso), \
            patch.object(caminhos, "Path", self._PathNativo)

    def test_linux_usa_xdg_quando_pasta_do_programa_nao_e_gravavel(self):
        from motor import caminhos
        with tempfile.TemporaryDirectory(prefix="p3mf-linux-") as d:
            base = Path(d)
            e, n, pp = self._com_posix(base, xdg=str(base / "xdg"))
            with e, n, pp, patch.object(caminhos, "app_dir", return_value=base / "app"), \
                    patch.object(caminhos, "_pasta_gravavel",
                                 side_effect=lambda p: "PrintPilot" in str(p)):
                alvo = caminhos.dados_dir()
                self.assertEqual(alvo.resolve(), (base / "xdg" / "PrintPilot" / "dados").resolve())
                self.assertEqual(caminhos.navegador_dir().resolve(), (alvo / "navegador").resolve())

    def test_linux_home_quando_nao_ha_xdg(self):
        from motor import caminhos
        with tempfile.TemporaryDirectory(prefix="p3mf-linux2-") as d:
            base = Path(d)
            e, n, pp = self._com_posix(base, xdg="")
            with e, n, pp, patch.object(caminhos, "app_dir", return_value=base / "app"), \
                    patch.object(self._PathNativo, "home", staticmethod(lambda: base / "home")), \
                    patch.object(caminhos, "_pasta_gravavel",
                                 side_effect=lambda p: "PrintPilot" in str(p)):
                alvo = caminhos.dados_dir()
                self.assertEqual(alvo.resolve(), (base / "home" / ".local" / "share" / "PrintPilot" / "dados").resolve())

    def test_linux_por_omissao_usa_xdg_mesmo_com_pasta_gravavel(self):
        # 0.9.0 Fase 2: por omissão os dados ficam na pasta do utilizador.
        from motor import caminhos
        import types
        caminhos._RESOLVIDO.clear()
        with tempfile.TemporaryDirectory(prefix="p3mf-linux3-") as d:
            base = Path(d)
            app = base / "app"
            app.mkdir()
            with patch.dict(os.environ, {"PREPARAR3MF_DADOS": "", "DSH_3MF_DADOS": "",
                                         "XDG_DATA_HOME": str(base / "xdg")}), \
                    patch.object(caminhos, "os", types.SimpleNamespace(name="posix", environ=os.environ, getpid=os.getpid)), \
                    patch.object(caminhos, "Path", self._PathNativo), \
                    patch.object(caminhos, "app_dir", return_value=app), \
                    patch.object(caminhos, "_pasta_gravavel", side_effect=lambda p: True):
                self.assertEqual(caminhos.dados_dir().resolve(), (base / "xdg" / "PrintPilot" / "dados").resolve())

    def test_linux_portatil_explicito_usa_pasta_ao_lado(self):
        from motor import caminhos
        import types
        caminhos._RESOLVIDO.clear()
        with tempfile.TemporaryDirectory(prefix="p3mf-linux4-") as d:
            base = Path(d)
            app = base / "app"
            app.mkdir()
            (app / "portatil.txt").write_text("modo portátil\n", encoding="utf-8")
            with patch.dict(os.environ, {"PREPARAR3MF_DADOS": "", "DSH_3MF_DADOS": "",
                                         "XDG_DATA_HOME": str(base / "xdg")}), \
                    patch.object(caminhos, "os", types.SimpleNamespace(name="posix", environ=os.environ, getpid=os.getpid)), \
                    patch.object(caminhos, "Path", self._PathNativo), \
                    patch.object(caminhos, "app_dir", return_value=app), \
                    patch.object(caminhos, "_pasta_gravavel", side_effect=lambda p: True):
                self.assertEqual(caminhos.dados_dir().resolve(), (app / "dados").resolve())


if __name__ == "__main__":
    unittest.main()