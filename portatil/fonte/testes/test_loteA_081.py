"""Testes do Lote A da v0.8.1 (arranque/UI, avisos, receita escultura, diff longo).

Cobre:
- arranque: perfil do browser e dados em pasta gravável do utilizador normal
  (LocalAppData em Windows), erro de temporários visível (nunca janela cinzenta);
- botão «Ler cores do slicer» no assistente inicial (preenche só o rascunho,
  nunca guarda sozinho);
- deduplicação de avisos ΔE00 por filamento e de slot físico partilhado;
- receita «escultura» com regras antigas sem bloco receitas (fallback incluído);
- resumo de valores longos/tabelas internas no diff, UI, relatório HTML/PDF;
- traduções PT/EN/FR alinhadas e sintaxe JS válida.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))
sys.path.insert(0, str(Path(__file__).resolve().parent))

WEB = RAIZ / "recursos" / "web"

_AMBIENTE = tempfile.TemporaryDirectory(prefix="p3mf-lotea-amb-")
for _n in ("slots.json", "regras.yaml", "calibracoes.json"):
    _o = RAIZ / "dados-base" / _n
    if _o.is_file():
        shutil.copy2(_o, Path(_AMBIENTE.name) / _n)
os.environ["PREPARAR3MF_DADOS"] = _AMBIENTE.name
os.environ["PREPARAR3MF_IGNORAR_SLICER"] = "1"

from ambiente import slots_pla_anycubic, slots_vermelho_azul_anycubic  # noqa: E402
from motor import caminhos, valores  # noqa: E402
from motor.receitas import calcular_receita  # noqa: E402
from motor.relatorio_prep import html_relatorio, pdf_relatorio  # noqa: E402
from servidor import servico  # noqa: E402


class ArranqueEGravacao(unittest.TestCase):
    @staticmethod
    def _os_falso(nome: str):
        # Invólucro só para `caminhos.os` (nunca o módulo `os` global: no Linux
        # isso faria o pathlib do stdlib instanciar WindowsPath).
        falso = types.SimpleNamespace(**{k: getattr(os, k) for k in dir(os) if not k.startswith("__")})
        falso.name = nome
        return falso

    def test_navegador_em_localappdata_e_nao_na_pasta_do_pacote(self):
        # Pasta LOCALAPPDATA temporária real (sem caminhos literais de utilizador).
        with tempfile.TemporaryDirectory(prefix="p3mf-local-") as la:
            with patch.object(caminhos, "os", self._os_falso("nt")), \
                    patch.dict(os.environ, {"LOCALAPPDATA": la,
                                            "PREPARAR3MF_DADOS": "", "DSH_3MF_DADOS": ""}):
                p = caminhos.navegador_dir()
                esperado = Path(la) / "PrintPilot" / "navegador"
                self.assertEqual(Path(os.path.normcase(str(p))), Path(os.path.normcase(str(esperado))))
                self.assertIn("PrintPilot", str(p))
                self.assertTrue(str(p).lower().endswith(os.path.join("PrintPilot", "navegador").lower()))

    def test_dados_com_env_explicito_mantem_se_a_dados_do_programa(self):
        with tempfile.TemporaryDirectory(prefix="p3mf-local2-") as la, \
                tempfile.TemporaryDirectory(prefix="p3mf-dados-exp-") as dados:
            with patch.object(caminhos, "os", self._os_falso("nt")), \
                    patch.dict(os.environ, {"LOCALAPPDATA": la,
                                            "PREPARAR3MF_DADOS": dados, "DSH_3MF_DADOS": ""}):
                self.assertEqual(caminhos.navegador_dir(),
                                 (Path(dados) / "navegador").resolve())

    def test_dados_por_omissao_vai_para_localappdata_mesmo_com_pasta_gravavel(self):
        # 0.9.0 Fase 2: por omissão os dados ficam sempre na pasta do utilizador
        # (substituir a pasta do programa numa atualização nunca perde dados).
        caminhos._RESOLVIDO.clear()
        with tempfile.TemporaryDirectory(prefix="p3mf-dados-") as d:
            pack = Path(d) / "pacote"
            pack.mkdir()
            with patch.dict(os.environ, {"PREPARAR3MF_DADOS": "", "DSH_3MF_DADOS": "",
                                         "LOCALAPPDATA": str(Path(d) / "local")}):
                with patch.object(caminhos, "app_dir", return_value=pack), \
                        patch.object(caminhos, "Path", Path), \
                        patch.object(caminhos, "modo_portatil_explicito", return_value=False), \
                        patch.object(caminhos, "_base_local", return_value=Path(d) / "local"):
                    alvo = caminhos.dados_dir()
        self.assertEqual(alvo.resolve(), (Path(d) / "local" / "PrintPilot" / "dados").resolve())
        self.assertNotIn("pacote", str(alvo))

    def test_modo_portatil_explicito_usa_pasta_ao_lado(self):
        caminhos._RESOLVIDO.clear()
        with tempfile.TemporaryDirectory(prefix="p3mf-dados2-") as d:
            alvo = Path(d) / "pacote"
            alvo.mkdir()
            env_local = {"PREPARAR3MF_DADOS": "", "DSH_3MF_DADOS": ""}
            if os.name == "nt":
                env_local["LOCALAPPDATA"] = str(Path(d) / "local")
            else:
                env_local["XDG_DATA_HOME"] = str(Path(d) / "local")
            with patch.dict(os.environ, env_local):
                with patch.object(caminhos, "app_dir", return_value=alvo), \
                        patch.object(caminhos, "_pasta_gravavel", side_effect=lambda p: True):
                    (alvo / "portatil.txt").write_text("modo portátil\n", encoding="utf-8")
                    self.assertEqual(caminhos.dados_dir(), alvo / "dados")
                    # sem o ficheiro volta à pasta do utilizador
                    (alvo / "portatil.txt").unlink()
                    caminhos._RESOLVIDO.clear()
                    self.assertEqual(caminhos.dados_dir(), Path(d) / "local" / "PrintPilot" / "dados")

    def test_dados_explicitos_mantem_pasta_indicada(self):
        caminhos._RESOLVIDO.clear()
        with tempfile.TemporaryDirectory(prefix="p3mf-dados3-") as d:
            with patch.dict(os.environ, {"PREPARAR3MF_DADOS": str(Path(d) / "meus"), "DSH_3MF_DADOS": ""}):
                self.assertEqual(caminhos.dados_dir(), (Path(d) / "meus").resolve())

    def test_erro_de_arranque_mostra_mensagem_e_regista_log(self):
        import principal
        with tempfile.TemporaryDirectory(prefix="p3mf-erro-") as d:
            with patch.dict(os.environ, {"PREPARAR3MF_DADOS": d}):
                with patch.object(principal, "_erro_arranque", wraps=principal._erro_arranque):
                    pass
                # Chamar diretamente: grava log e não rebenta.
                principal._erro_arranque("Falha de teste no arranque")
                log = Path(d) / "logs" / "arranque.log"
                self.assertTrue(log.is_file())
                self.assertIn("Falha de teste no arranque", log.read_text(encoding="utf-8"))

    def test_falha_em_configurar_temporarios_devolve_1_e_mostra_erro(self):
        import principal
        with patch("motor.caminhos.configurar_temporarios", side_effect=PermissionError("negado")), \
                patch.object(principal, "_erro_arranque") as aviso:
            rc = principal.main(["--dados", _AMBIENTE.name, "--sem-browser"])
        self.assertEqual(rc, 1)
        aviso.assert_called_once()
        self.assertIn("temporária", aviso.call_args.args[0])


class BotaoLerCoresNoAssistente(unittest.TestCase):
    def test_botao_e_funcao_no_passo_de_bobinas_do_assistente(self):
        app = (WEB / "app.js").read_text(encoding="utf-8")
        self.assertIn("id: 'btn-ler-cores-slicer-wizard'", app)
        self.assertIn("function lerCoresDoSlicerWizard(", app)
        self.assertIn("btnLerSlicerWizard.addEventListener('click', lerCoresDoSlicerWizard)", app)
        self.assertIn("/api/slots/do-slicer", app)
        # O botão está no passo 2 (renderWizardPasso2), antes de slotsParaGuardarWizard.
        inicio = app.index("function renderWizardPasso2(")
        fim = app.index("function slotsParaGuardarWizard(", inicio)
        bloco = app[inicio:fim]
        self.assertIn("btn-ler-cores-slicer-wizard", bloco)
        # A função só preenche estado.wizard.slots; nunca chama POST /api/slots.
        ini_fn = app.index("async function lerCoresDoSlicerWizard(")
        fim_fn = app.index("function slotsParaGuardarWizard(", ini_fn)
        fn = app[ini_fn:fim_fn]
        self.assertIn("estado.wizard.slots[i] = atual", fn)
        self.assertNotIn("api('POST'", fn)
        self.assertNotIn("/api/slots'", fn)
        self.assertIn("clica em «Continuar»", fn)

    def test_traducoes_do_botao_e_mensagens_existem_em_en_fr(self):
        cat = (WEB / "idiomas.js").read_text(encoding="utf-8")
        a = cat.index("const TEXTOS = ") + len("const TEXTOS = ")
        b = cat.index(";\n  const REGRAS", a)
        t = json.loads(cat[a:b])
        self.assertEqual(set(t["en"]), set(t["fr"]))
        for chave in ("Ler cores do slicer", "Cores lidas do slicer (rascunho)",
                      "O rascunho já tem as cores do slicer"):
            self.assertIn(chave, t["en"])
            self.assertIn(chave, t["fr"])
            self.assertNotEqual(t["en"][chave], chave)


class AvisosDeduplicados(unittest.TestCase):
    def test_deduplica_cor_por_filamento(self):
        from motor.preparar import _dedupe_avisos

        avisos = [
            {"codigo": "cor-pouco-proxima", "mensagem": "A cor #111 do filamento 2 está longe do slot 1 (ΔE00 12.0, acima do limite configurado 10).", "nivel": "aviso"},
            {"codigo": "cor-pouco-proxima", "mensagem": "A cor #111 do filamento 2 não tem uma cor suficientemente próxima nos slots (ΔE00 12.00; limite configurado 10).", "nivel": "aviso"},
            {"codigo": "cor-pouco-proxima", "mensagem": "A cor #222 do filamento 3 está longe do slot 1 (ΔE00 20.0).", "nivel": "aviso"},
        ]
        saida = _dedupe_avisos(avisos)
        self.assertEqual(len(saida), 2)
        self.assertEqual([a["mensagem"].split("filamento ")[1][0] for a in saida], ["2", "3"])

    def test_deduplica_slot_partilhado_por_slot(self):
        from motor.preparar import _dedupe_avisos

        avisos = [
            {"codigo": "slot-com-varias-cores", "mensagem": "As cores #1, #2 do ficheiro foram associadas ao mesmo slot físico configurado 2. O slicer vai usar a cor do slot nesse slot.", "nivel": "aviso"},
            {"codigo": "slot-reutilizado", "mensagem": "Os filamentos 2, 6 do 3MF foram associados ao mesmo slot físico 2; vão sair com a mesma cor do slot.", "nivel": "aviso"},
            {"codigo": "slot-com-varias-cores", "mensagem": "As cores #3, #4 do ficheiro foram associadas ao mesmo slot físico configurado 3.", "nivel": "aviso"},
            {"codigo": "slot-reutilizado", "mensagem": "Os filamentos 1, 5 do 3MF foram associados ao mesmo slot físico 3.", "nivel": "aviso"},
        ]
        saida = _dedupe_avisos(avisos)
        self.assertEqual(len(saida), 2)
        self.assertEqual({a["codigo"] for a in saida}, {"slot-com-varias-cores"})

    def test_plano_seis_cores_um_aviso_por_slot_e_por_filamento(self):
        with tempfile.TemporaryDirectory(prefix="p3mf-avisos-") as d:
            env = {"PREPARAR3MF_DADOS": d, "PREPARAR3MF_IGNORAR_SLICER": "1",
                   "PREPARAR3MF_DADOS_ANTIGOS": "", "PREPARAR3MF_REGRAS": "", "DSH_3MF_REGRAS": ""}
            with patch.dict(os.environ, env):
                for n in ("slots.json", "regras.yaml", "calibracoes.json"):
                    shutil.copy2(RAIZ / "dados-base" / n, Path(d) / n)
                servico.guardar_slots([
                    {"nome": "vermelho", "marca": "X", "cor": "#c83232", "material": "PLA"},
                    {"nome": "azul", "marca": "X", "cor": "#2855d8", "material": "PLA"},
                    {"nome": "dourado", "marca": "X", "cor": "#ffd700", "material": "PLA"},
                    {"nome": "preto", "marca": "X", "cor": "#000000", "material": "PLA"},
                ])
                tid, pasta = servico.novo_trabalho_dir()
                shutil.copy2(RAIZ / "testes" / "fixtures" / "seis-cores.3mf", pasta / "seis.3mf")
                plano = servico.propor_trabalho(tid, "0.4", "funcional", False, impressora="Anycubic Kobra S1 Max")
        avisos = plano.get("avisos", [])
        fora = [a for a in avisos if a.get("codigo") == "cor-pouco-proxima"]
        part = [a for a in avisos if a.get("codigo") in ("slot-reutilizado", "slot-com-varias-cores")]
        self.assertEqual(len(fora), 2, "dois filamentos fora do limite → dois avisos")
        self.assertEqual(len(part), 2, "dois slots partilhados → dois avisos")
        self.assertEqual({a["codigo"] for a in part}, {"slot-com-varias-cores"})
        # filamentos fora do limite no mapeamento coincidem com os avisos
        fil_fora = sorted(m["indice_origem"] for m in plano["mapeamento_filamentos"] if m.get("suficiente") is False)
        self.assertEqual(len(fil_fora), 2)


class ReceitaEscultura(unittest.TestCase):
    def _perfil(self):
        return {
            "oficial": {
                "layer_height": "0.2", "wall_loops": "2", "top_shell_layers": "2",
                "bottom_shell_layers": "2", "sparse_infill_density": "15",
                "sparse_infill_pattern": "grid", "outer_wall_speed": "200",
                "inner_wall_speed": "250", "initial_layer_speed": "100",
                "brim_type": "auto_brim", "brim_width": "5", "enable_support": "0",
                "support_type": "tree(auto)", "seam_position": "aligned",
                "ironing_type": "no ironing", "spiral_mode": "0",
                "elefant_foot_compensation": "0",
            },
            "maquina": {"min_layer_height": "0.05", "max_layer_height": "0.3"},
            "marca_id": "anycubic",
        }

    def test_regras_antigas_sem_receitas_usam_as_incluidas(self):
        from motor import regras as regras_mod

        with tempfile.TemporaryDirectory(prefix="p3mf-rec-") as d:
            with patch.dict(os.environ, {"PREPARAR3MF_DADOS": d, "PREPARAR3MF_REGRAS": ""}):
                for n in ("slots.json", "calibracoes.json"):
                    shutil.copy2(RAIZ / "dados-base" / n, Path(d) / n)
                texto = (RAIZ / "dados-base" / "regras.yaml").read_text(encoding="utf-8")
                (Path(d) / "regras.yaml").write_text(texto[:texto.index("\nreceitas:")] + "\n", encoding="utf-8")
                regras_mod.limpar_cache()
                r = calcular_receita("escultura", "funcional", "PLA", "0.4", self._perfil())
        self.assertTrue(r["alteracoes"], "a escultura tem de aplicar a receita incluída")
        self.assertNotIn("receita-ausente", {a["codigo"] for a in r["avisos"]})
        self.assertIn("incluídas", str(r.get("origem_receita", "")))

    def test_regras_com_receitas_usam_as_do_utilizador(self):
        from motor import regras as regras_mod

        regras_mod.limpar_cache()
        r = calcular_receita("escultura", "funcional", "PLA", "0.4", self._perfil())
        self.assertTrue(r["alteracoes"])
        self.assertEqual(r.get("origem_receita"), "regras do utilizador")


class ValoresLongosNoDiffERelatorios(unittest.TestCase):
    def test_resumo_de_tabela_interna_e_de_texto_longo(self):
        v = ["0.042,0.72,5000\n0.044,1.44,5000"] * 4
        r = valores.resumir_valor("adaptive_pressure_advance_model", v)
        self.assertEqual(r["resumo"], "Tabela interna de calibração do perfil oficial")
        self.assertTrue(r["longo"] and r["tabela_interna"])
        self.assertIn("0.042,0.72", r["completo"])
        r2 = valores.resumir_valor("layer_height", "0.2")
        self.assertFalse(r2["longo"])
        self.assertEqual(r2["resumo"], "0.2")
        r3 = valores.resumir_valor("filament_start_gcode", ["G28"] * 200)
        self.assertTrue(r3["longo"])
        self.assertIn("G28", r3["completo"])
        self.assertNotIn("G28", r3["resumo"])

    def test_diff_real_resume_tabela_e_nao_repete_numeros_no_motivo(self):
        with tempfile.TemporaryDirectory(prefix="p3mf-diff4-") as d:
            env = {"PREPARAR3MF_DADOS": d, "PREPARAR3MF_IGNORAR_SLICER": "1",
                   "PREPARAR3MF_DADOS_ANTIGOS": "", "PREPARAR3MF_REGRAS": "", "DSH_3MF_REGRAS": ""}
            with patch.dict(os.environ, env):
                for n in ("slots.json", "regras.yaml", "calibracoes.json"):
                    shutil.copy2(RAIZ / "dados-base" / n, Path(d) / n)
                servico.guardar_slots(slots_vermelho_azul_anycubic(vazios_com_chaves=True))
                tid, pasta = servico.novo_trabalho_dir()
                shutil.copy2(RAIZ / "amostras" / "bambu-multicor-pintado.3mf", pasta / "x.3mf")
                plano = servico.propor_trabalho(tid, "0.4", "funcional", False, impressora="Anycubic Kobra S1 Max")
        alts = (plano.get("diff") or {}).get("alteracoes") or []
        modelo = next((a for a in alts if a.get("chave") == "adaptive_pressure_advance_model"), None)
        self.assertIsNotNone(modelo)
        self.assertTrue(modelo.get("valor_longo"))
        self.assertTrue(modelo.get("tabela_interna"))
        self.assertEqual(modelo.get("resumo_para"), "Tabela interna de calibração do perfil oficial")
        self.assertEqual(modelo.get("rotulo"), "Tabela interna de calibração do perfil oficial")
        self.assertNotIn("\n", str(modelo.get("motivo")))
        self.assertNotIn("0.042", str(modelo.get("motivo")))
        self.assertNotIn("0.042", str((modelo.get("explicacao") or {}).get("o_que")))
        self.assertIn("acelerações e curvas", str(modelo.get("motivo")))
        self.assertIn("0.042,0.72", str(modelo.get("completo_para")))

    def test_relatorio_html_mostra_resumo_e_detalhes_recolhidos(self):
        ctx = {
            "titulo": "Relatório de teste", "subtitulo": "x · p1",
            "gerado_em": "2026-12-31T18:00:00+00:00", "versao_app": "0.8.0",
            "identificacao": [], "parametros": [], "perfis": [],
            "hashes": [], "avisos": [], "checklist": [], "partes": [], "cortes": [],
            "alteracoes": [{
                "chave": "Tabela interna de calibração do perfil oficial",
                "de": "0.042,0.72,5000\n0.044,1.44,5000",
                "para": "0.042,0.72,5000\n0.044,1.44,5000",
                "resumo_de": "Tabela interna de calibração do perfil oficial",
                "resumo_para": "Tabela interna de calibração do perfil oficial",
                "completo_de": "0.042,0.72,5000\n0.044,1.44,5000",
                "completo_para": "0.042,0.72,5000\n0.044,1.44,5000",
                "valor_longo": True, "tabela_interna": True,
                "origem": "Perfil oficial", "o_que": "Tabela interna de calibração do perfil oficial",
                "porque": "Regula o fluxo.", "compromisso": "", "motivo": "Valor do perfil oficial.",
            }],
        }
        html = html_relatorio(ctx)
        self.assertIn("Tabela interna de calibração do perfil oficial", html)
        self.assertIn("Ver valor completo", html)
        fora = re.sub(r"<details class='valor-completo'>.*?</details>", "", html, flags=re.S)
        self.assertNotIn("0.042,0.72", fora)
        self.assertIn("0.042,0.72", html)
        # Não pode ficar um <td> aberto sem fecho
        self.assertEqual(html.count("<td>") + html.count("<td class"), html.count("</td>"))

    def test_relatorio_pdf_nao_despeja_a_tabela_completa(self):
        ctx = {
            "titulo": "Relatório de teste", "subtitulo": "x",
            "gerado_em": "2026-12-31T18:00:00+00:00", "versao_app": "0.8.0",
            "identificacao": [], "parametros": [], "perfis": [],
            "hashes": [], "avisos": [], "checklist": [], "partes": [], "cortes": [],
            "alteracoes": [{
                "chave": "Tabela interna de calibração do perfil oficial",
                "de": "0.042,0.72,5000\n0.044,1.44,5000",
                "para": "0.042,0.72,5000\n0.044,1.44,5000",
                "resumo_de": "Tabela interna de calibração do perfil oficial",
                "resumo_para": "Tabela interna de calibração do perfil oficial",
                "completo_de": "0.042,0.72,5000\n0.044,1.44,5000",
                "completo_para": "0.042,0.72,5000\n0.044,1.44,5000",
                "valor_longo": True, "tabela_interna": True,
                "origem": "Perfil oficial", "o_que": "Tabela interna de calibração do perfil oficial",
                "porque": "Regula o fluxo.", "compromisso": "", "motivo": "Valor do perfil oficial.",
            }],
        }
        pdf = pdf_relatorio(ctx)
        self.assertTrue(pdf.startswith(b"%PDF-1.4"))
        self.assertNotIn(b"0.042", pdf)
        self.assertIn(b"Tabela interna", pdf)


class InterfaceETraducoes(unittest.TestCase):
    def test_ui_tem_resumo_e_ver_valor_completo_sem_html_inseguro(self):
        app = (WEB / "app.js").read_text(encoding="utf-8")
        for trecho in ("function valorDiffChave(", "Ver valor completo", "valorDiffChave(x, 'de')",
                       "valorDiffChave(x, 'para')", "function motivoDiff(", "motivoDiff(x)"):
            self.assertIn(trecho, app)
        inicio = app.index("function valorDiffChave(")
        fim = app.index("function motivoDiff(", inicio)
        bloco = app[inicio:fim]
        for proibido in ("innerHTML", "outerHTML", "document.write", "eval(", "new Function"):
            self.assertNotIn(proibido, bloco)

    def test_css_trata_valores_longos_e_nomes(self):
        css = (WEB / "estilo.css").read_text(encoding="utf-8")
        for trecho in (".valor-resumo", ".valor-completo", ".valor-completo summary",
                       ".valor-completo .valor-bruto", ".tabela th:first-child"):
            self.assertIn(trecho, css)

    def test_paridade_e_chaves_novas_nos_tres_idiomas(self):
        cat = (WEB / "idiomas.js").read_text(encoding="utf-8")
        a = cat.index("const TEXTOS = ") + len("const TEXTOS = ")
        b = cat.index(";\n  const REGRAS", a)
        t = json.loads(cat[a:b])
        self.assertEqual(set(t["en"]), set(t["fr"]))
        self.assertEqual(len(t["en"]), len(t["fr"]))
        for chave in ("Ver valor completo", "Tabela interna de calibração do perfil oficial",
                      "Tabela interna de limpeza do perfil oficial",
                      "Lista interna de definições alteradas face ao perfil oficial",
                      "Valor do perfil oficial que regula o fluxo de plástico nas acelerações e curvas; é guardado como está.",
                      "Valor muito longo do perfil oficial; o integral fica no controlo recolhido para quem quiser inspecionar."):
            self.assertIn(chave, t["en"])
            self.assertIn(chave, t["fr"])
            self.assertTrue(t["en"][chave].strip())
            self.assertTrue(t["fr"][chave].strip())
            self.assertNotEqual(t["en"][chave], chave)

    def test_carregamento_inicial_tem_tempo_limite_legivel(self):
        app = (WEB / "app.js").read_text(encoding="utf-8")
        ini = app.index("async function carregarInicial(")
        fim = app.index("function renderCarregando(", ini)
        bloco = app[ini:fim]
        # 0.9.1 final: o tempo limite e o retry vêm de opcoesLigacaoInicial();
        # os pedidos do carregamento inicial têm de o usar.
        helper = app[app.index("function opcoesLigacaoInicial("):app.index("async function carregarInicial(")]
        self.assertIn("timeoutMs: 15000", helper)
        self.assertGreaterEqual(bloco.count("ligacao"), 7)
        self.assertIn("renderFalhaCarregamento(e)", bloco)

    def test_sintaxe_js_valida(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node não está disponível")
        for nome in ("idiomas.js", "divisao_numeros.js", "app.js"):
            r = subprocess.run([node, "--check", str(WEB / nome)], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, f"{nome}: {r.stderr}")


if __name__ == "__main__":
    unittest.main()
