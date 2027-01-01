"""Testes da ronda cirúrgica 0.9.0: arranque, tabuleiros, saídas, diagnóstico e LEIA-ME.

- primeiro arranque: perfil do browser sem sessões antigas e flags sem restauro;
  retry curto no arranque do frontend; servidor pronto antes da janela;
- saídas 3MF numa pasta ``saidas`` visível ao lado do executável, com fallback
  seguro quando a pasta do programa não é gravável;
- diagnóstico preenche slicer_versao e slicer_instalado sem perder privacidade;
- LEIA-ME Windows/Linux completos em PT/EN/FR.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))
sys.path.insert(0, str(Path(__file__).resolve().parent))

_AMBIENTE = tempfile.TemporaryDirectory(prefix="p3mf-r090-amb-")
for _n in ("slots.json", "regras.yaml", "calibracoes.json"):
    _o = RAIZ / "dados-base" / _n
    if _o.is_file():
        shutil.copy2(_o, Path(_AMBIENTE.name) / _n)
os.environ["PREPARAR3MF_DADOS"] = _AMBIENTE.name
os.environ["PREPARAR3MF_IGNORAR_SLICER"] = "1"

from motor import caminhos  # noqa: E402
from servidor import escritas, navegador  # noqa: E402


class SaidasAoLadoDoExe(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="p3mf-r090-sai-")
        self.base = Path(self.tmp.name).resolve()
        caminhos._RESOLVIDO.clear()

    def tearDown(self):
        caminhos._RESOLVIDO.clear()
        self.tmp.cleanup()

    def test_com_dados_explicitos_fica_dentro_dessa_pasta(self):
        d = self.base / "dados_escolhidos"
        d.mkdir()
        with patch.dict(os.environ, {"PREPARAR3MF_DADOS": str(d)}):
            self.assertEqual(caminhos.saidas_dir(), (d / "saidas").resolve())

    def test_empacotado_usa_saidas_ao_lado_do_executavel(self):
        app = self.base / "PrintPilot"
        app.mkdir()
        self.assertTrue(caminhos._pasta_gravavel(app))
        with patch.dict(os.environ, {"PREPARAR3MF_DADOS": "", "DSH_3MF_DADOS": ""}), \
                patch.object(caminhos, "_EMPACOTADO", True), \
                patch.object(caminhos, "app_dir", return_value=app):
            self.assertEqual(caminhos.saidas_dir().resolve(), (app / "saidas").resolve())
            # o caminho é resolvido, mas a pasta só nasce quando é usada
            self.assertFalse((app / "saidas").exists())

    def test_empacotado_com_pasta_do_programa_nao_gravavel_usa_fallback_visivel(self):
        app = self.base / "Program Files" / "PrintPilot"
        app.mkdir(parents=True)
        casa = self.base / "home_user"
        docs = casa / "Documents"
        docs.mkdir(parents=True)
        with patch.dict(os.environ, {"PREPARAR3MF_DADOS": "", "DSH_3MF_DADOS": "",
                                     "USERPROFILE": str(casa)}), \
                patch.object(caminhos, "_EMPACOTADO", True), \
                patch.object(caminhos, "app_dir", return_value=app), \
                patch.object(caminhos.Path, "home", staticmethod(lambda: casa)), \
                patch.object(caminhos, "_pode_escrever_dir",
                             side_effect=lambda p: str(p).startswith(str(self.base / "home_user"))):
            alvo = caminhos.saidas_dir()
        # Windows: %USERPROFILE%/Documents/PrintPilot-saidas; Linux: ~/Documents/PrintPilot-saidas
        # (ou ~/PrintPilot-saidas). Em ambos fica numa pasta visível do utilizador.
        self.assertEqual(alvo.resolve(), (docs / "PrintPilot-saidas").resolve())

    def test_empacotado_sem_fallback_visivel_gravel_fica_em_dados_saidas(self):
        app = self.base / "ro"
        app.mkdir()
        with patch.dict(os.environ, {"PREPARAR3MF_DADOS": "", "DSH_3MF_DADOS": ""}), \
                patch.object(caminhos, "_EMPACOTADO", True), \
                patch.object(caminhos, "app_dir", return_value=app), \
                patch.object(caminhos, "_pode_escrever_dir", return_value=False):
            alvo = caminhos.saidas_dir()
            esperado = caminhos.dados_dir() / "saidas"
        self.assertEqual(alvo.resolve(), esperado.resolve())

    def test_ficheiro_aplicado_fica_dentro_de_dentro_das_saidas(self):
        d = self.base / "dados"; d.mkdir()
        with patch.dict(os.environ, {"PREPARAR3MF_DADOS": str(d)}):
            caminhos._RESOLVIDO.clear()
            sub = caminhos.saidas_dir() / "plano" / "run" / "peca_preparado.3mf"
            self.assertTrue(caminhos.dentro_das_saidas(sub))
            self.assertFalse(caminhos.dentro_das_saidas(self.base / "fora.3mf"))

    def test_botao_abrir_pasta_de_saidas_abre_a_pasta_certa(self):
        d = self.base / "dados"; d.mkdir()
        with patch.dict(os.environ, {"PREPARAR3MF_DADOS": str(d)}):
            caminhos._RESOLVIDO.clear()
            alvo = caminhos.saidas_dir()
            alvo.mkdir(parents=True)
            with patch.object(escritas, "abrir_no_explorador",
                              return_value={"ok": True, "caminho": str(alvo), "aberta": True}) as abrir:
                escritas.abrir_pasta_saidas()
            abrir.assert_called_once()
            self.assertEqual(Path(abrir.call_args.args[0]).resolve(), alvo.resolve())


class PrimeiroArranque(unittest.TestCase):
    def test_perfil_limpo_remove_sessoes_antigas_sem_apagar_resto(self):
        with tempfile.TemporaryDirectory(prefix="p3mf-r090-perfil-") as d:
            perfil = Path(d) / "edge"
            default = perfil / "Default"
            (default / "Sessions").mkdir(parents=True)
            (default / "Sessions" / "Tabs_1").write_text("http://127.0.0.1:38954/?token=x", encoding="utf-8")
            (default / "Sessions_Encrypted").mkdir()
            (default / "Last Session").write_text("antiga", encoding="utf-8")
            (default / "Current Tabs").write_text("antiga", encoding="utf-8")
            (default / "History").write_bytes(b"historico")
            (default / "Preferences").write_text('{"x":1}', encoding="utf-8")
            navegador._limpar_sessao_win(perfil)
            self.assertFalse((default / "Sessions").exists())
            self.assertFalse((default / "Sessions_Encrypted").exists())
            self.assertFalse((default / "Last Session").exists())
            self.assertFalse((default / "Current Tabs").exists())
            self.assertTrue((default / "History").is_file())  # resto do perfil fica
            self.assertTrue((default / "Preferences").is_file())

    def test_flags_desativam_restauro_de_sessao(self):
        flags = navegador._FLAGS_SEM_RESTAURO
        self.assertIn("--disable-restore-session-state", flags)
        self.assertIn("--disable-session-crashed-bubble", flags)

    def test_app_js_tem_retry_curto_no_arranque(self):
        app = (RAIZ / "recursos" / "web" / "app.js").read_text(encoding="utf-8")
        self.assertIn("tentativasLigacao", app)
        self.assertIn("_apiUmaVez", app)
        self.assertIn("esperaTentativaMs", app)
        # 0.9.1 final: retry alargado no arranque a frio (até ~8 tentativas a
        # 450 ms), aplicado a todos os pedidos do carregamento inicial.
        self.assertIn("const ARRANQUE_TENTATIVAS = 8;", app)
        self.assertIn("const ARRANQUE_ESPERA_MS = 450;", app)
        self.assertIn("function opcoesLigacaoInicial(", app)
        self.assertIn("const ligacao = opcoesLigacaoInicial", app)
        self.assertIn("tentativasLigacao: ARRANQUE_TENTATIVAS", app)
        self.assertIn("esperaTentativaMs: ARRANQUE_ESPERA_MS", app)

    def test_esperar_servidor_pronto_leve_sem_token_de_confirmacao(self):
        import principal
        class Srv:
            porta = 9
            token_descoberta = "descoberta"
        chamadas = []
        def fake_conn(host, porta, timeout=0):
            chamadas.append((host, porta, timeout))
            raise OSError("sem servidor")
        with patch("http.client.HTTPConnection", side_effect=OSError("sem servidor")):
            self.assertFalse(principal._esperar_servidor_pronto(Srv(), timeout=0.15))
        # sem token de descoberta não há sondagem (servidores simulados antigos)
        with patch("http.client.HTTPConnection") as conn:
            class SrvSemTok:
                porta = 9
                url_arranque = "http://127.0.0.1:9/?token=x"
            self.assertTrue(principal._esperar_servidor_pronto(SrvSemTok(), timeout=0.1))
            conn.assert_not_called()


class DiagnosticoSlicer(unittest.TestCase):
    def test_versao_e_instalado_sao_preenchidos(self):
        from motor import diagnostico
        fake = {"slicer": {"slicer_nome": "Anycubic Slicer Next", "versao": "2.0.0.8",
                           "slicer_instalado": True, "exe_existe": True},
                "marca_id": "anycubic", "slicers": {}}
        with patch("servidor.assistente.detetar", return_value=fake), \
                patch("servidor.assistente.ler", return_value={"impressora": "Anycubic Kobra S1 Max"}):
            r = diagnostico._resumo_slicer_impressora()
        self.assertEqual(r["slicer_versao"], "2.0.0.8")
        self.assertIs(r["slicer_instalado"], True)

    def test_usa_nome_correto_detetar(self):
        src = (RAIZ / "motor" / "diagnostico.py").read_text(encoding="utf-8")
        self.assertIn('getattr(assistente, "detetar", None)', src)
        self.assertNotIn("det = assistente.detectar()", src)


class LeiaMeTresIdiomas(unittest.TestCase):
    def test_windows_e_linux_tem_secoes_pt_en_fr(self):
        for nome in ("LEIA-ME.txt", "LEIA-ME-Linux.txt"):
            s = (RAIZ / nome).read_text(encoding="utf-8")
            for marca in ("1. PORTUGUÊS (PT)", "2. ENGLISH (EN)", "3. FRANÇAIS (FR)"):
                self.assertIn(marca, s, f"{nome}: falta {marca}")
            # conteúdos essenciais em cada idioma (descrição, abrir, pastas, novidades)
            for trecho in ("ONDE FICAM OS 3MF GERADOS E AS DEFINIÇÕES",
                           "WHERE THE GENERATED 3MF FILES AND SETTINGS ARE",
                           "OÙ SONT LES 3MF GÉNÉRÉS ET LES RÉGLAGES",
                           "NOVIDADES DA 0.9.0", "WHAT'S NEW IN 0.9.0", "NOUVEAUTÉS DE LA 0.9.0",
                           "saidas", "portatil.txt", "migra", "saída", "output", "sortie"):
                if trecho.casefold() not in s.casefold():
                    self.fail(f"{nome}: falta {trecho!r}")
            if nome == "LEIA-ME.txt":
                if "%localappdata%\\printpilot\\dados" not in s.casefold():
                    self.fail(f"{nome}: falta %LOCALAPPDATA%\\PrintPilot\\dados")
            if nome == "LEIA-ME-Linux.txt":
                if "~/.local/share/PrintPilot/dados".casefold() not in s.casefold():
                    self.fail(f"{nome}: falta ~/.local/share/PrintPilot/dados")
            self.assertNotIn("Preparar 3MF", s)


if __name__ == "__main__":
    unittest.main()
