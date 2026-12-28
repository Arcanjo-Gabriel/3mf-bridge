"""Testes estáticos dos recursos de português, inglês e francês da interface web."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import unittest
from pathlib import Path


RAIZ = Path(__file__).resolve().parent.parent
WEB = RAIZ / "recursos" / "web"


class IdiomasWeb(unittest.TestCase):
    def test_selector_tem_os_tres_idiomas_e_carrega_antes_da_aplicacao(self):
        html = (WEB / "index.html").read_text(encoding="utf-8")
        self.assertIn('id="seletor-idioma"', html)
        for idioma in ("pt", "en", "fr"):
            self.assertIn(f'<option value="{idioma}"', html)
        self.assertLess(html.index('src="/idiomas.js"'), html.index('src="/app.js"'))

    def test_catalogo_contem_textos_essenciais_nos_tres_idiomas(self):
        catalogo = (WEB / "idiomas.js").read_text(encoding="utf-8")
        self.assertIn("Preparar3MFIdioma", catalogo)
        for marca in (
            "{ id: 'pt'",
            "{ id: 'en'",
            "{ id: 'fr'",
            '"Never prints"',
            '"N’imprime jamais"',
            '"Open folder"',
            '"Ouvrir le dossier"',
            '"Machine and slicers"',
            '"Machine et slicers"',
            '"No printers available for this brand"',
            '"Aucune imprimante disponible pour cette marque"',
            '"Supports and model splitting"',
            '"Supports et division du modèle"',
            '"Cut plan and connectors"',
            '"Plan de coupe et connecteurs"',
        ):
            self.assertIn(marca, catalogo)

    def test_interface_agrupa_impressoras_por_marca(self):
        app = (WEB / "app.js").read_text(encoding="utf-8")
        self.assertIn("function gruposImpressoras", app)
        self.assertIn("function opcoesImpressoras", app)
        self.assertIn("optgroup", app)
        self.assertIn("Bambu Lab", app)
        self.assertIn("idiomas.js", (WEB / "index.html").read_text(encoding="utf-8"))

    def test_formatacao_numérica_usa_o_idioma_ativo(self):
        app = (WEB / "app.js").read_text(encoding="utf-8")
        self.assertIn("Preparar3MFIdioma", app)
        self.assertIn("function localeAtual()", app)
        self.assertNotIn("toLocaleString('pt-PT'", app)

    def test_interface_tem_painel_de_suportes_e_divisao(self):
        app = (WEB / "app.js").read_text(encoding="utf-8")
        self.assertIn("function blocoSuportesDivisao", app)
        self.assertIn("function blocoFormularioCorteDivisao", app)
        self.assertIn("function confirmarAplicarDivisao", app)
        self.assertIn("Confirmar e aplicar corte", app)

    def _app(self) -> str:
        return (WEB / "app.js").read_text(encoding="utf-8")

    def _textos_idiomas(self) -> dict:
        catalogo = (WEB / "idiomas.js").read_text(encoding="utf-8")
        a = catalogo.index("const TEXTOS = ") + len("const TEXTOS = ")
        b = catalogo.index(";\n  const REGRAS", a)
        return json.loads(catalogo[a:b])

    def _ajuda_calibracao(self) -> tuple[str, dict[str, str]]:
        app = self._app()
        inicio = app.index("const AJUDA_CALIBRACAO = {")
        fim = app.index("\n};", inicio)
        itens = dict(re.findall(r"^\s{2}(\w+): '([^']*)',$", app[inicio:fim], flags=re.MULTILINE))
        return app, itens

    def test_ajuda_calibracoes_cobre_campos_com_botoes_acessiveis(self):
        app, ajuda = self._ajuda_calibracao()
        self.assertEqual(set(ajuda), {
            "temp", "temp1", "flow", "flowmax", "pa", "fonte", "nome", "guia", "aviso",
        })
        for campo in ("cal-temp", "cal-temp1", "cal-flow", "cal-flowmax", "cal-pa"):
            self.assertIn(f"campoNumericoCalibracao('{campo}'", app)
        self.assertIn("anexarAjudaCalibracao(campoFonte, 'cal-fonte'", app)
        self.assertIn("anexarAjudaCalibracao(campoNome, 'cal-nome'", app)

        inicio = app.index("function anexarAjudaCalibracao(")
        fim = app.index("function campoNumericoCalibracao(", inicio)
        helper = app[inicio:fim]
        for trecho in (
            "const ajudaId = `${id}-ajuda`;",
            "type: 'button'",
            "'aria-label': `Explicar ${rotuloAria}`",
            "'aria-expanded': 'false'",
            "'aria-controls': ajudaId",
            "'aria-describedby': ajudaId",
            "role: 'tooltip'",
            "tabindex: '0'",
            "hidden: true",
            "'pointerenter'",
            "botao.addEventListener('focus'",
            "caixa.addEventListener('focus'",
            "botao.addEventListener('click'",
            "ev.preventDefault();",
            "ev.stopPropagation();",
            "ev.key === 'Escape'",
            "'focusout'",
        ):
            self.assertIn(trecho, helper)
        self.assertIn("document.addEventListener('click'", app)
        self.assertIn("!ajuda.campo.contains(ev.target)", app)
        self.assertNotIn(".value", helper)
        self.assertIn("campo.append(rotulo, caixa);", helper)

        num_inicio = app.index("function campoNumericoCalibracao(")
        num_fim = app.index("function renderPainelCalibracoes(", num_inicio)
        num = app[num_inicio:num_fim]
        self.assertIn("required: true", num)
        self.assertNotIn(".value", num)
        fonte_inicio = app.index("const campoFonte = h(")
        fonte_fim = app.index("g5.append(campoFonte);", fonte_inicio)
        self.assertIn("required: true", app[fonte_inicio:fonte_fim])

        self.assertIn("AJUDA_CALIBRACAO.guia", app)
        self.assertIn("AJUDA_CALIBRACAO.aviso", app)
        self.assertLess(
            app.index("class: 'calib-ajuda-guia'"),
            app.index("const form = h('form', { id: 'calib-form'"),
        )
        self.assertIn("não mede valores nem altera o slicer", app)
        self.assertIn("Passa o rato ou toca no ? ao lado de cada campo.", app)

    def test_ajuda_calibracoes_traduzida_em_pt_en_fr(self):
        app, ajuda = self._ajuda_calibracao()
        textos = self._textos_idiomas()
        self.assertEqual(set(textos["en"]), set(textos["fr"]))
        for campo in ("temp", "temp1", "flow", "flowmax", "pa", "fonte", "nome", "guia", "aviso"):
            pt = ajuda[campo]
            self.assertTrue(pt.strip())
            for lang in ("en", "fr"):
                self.assertIn(pt, textos[lang], f"falta a ajuda {campo} em {lang}")
                self.assertTrue(textos[lang][pt].strip())
                self.assertNotEqual(textos[lang][pt], pt, f"ajuda {campo} sem tradução em {lang}")
        for rotulo in (
            "Temperatura do bico",
            "Temperatura da 1.ª camada",
            "Flow ratio",
            "Fluxo máximo",
            "Pressure advance",
            "Fonte / como foi medido",
            "Nome da calibração",
        ):
            chave = f"Explicar {rotulo}"
            self.assertIn(f"'{rotulo}'", app)
            self.assertIn(chave, textos["en"])
            self.assertIn(chave, textos["fr"])
            self.assertNotEqual(textos["en"][chave], chave)
            self.assertNotEqual(textos["fr"][chave], chave)

    def test_ajuda_calibracoes_nao_altera_payload_nem_validacao(self):
        app = self._app()
        inicio = app.index("async function salvarCalibracaoPainel(")
        fim = app.index("async function removerCalibracao(", inicio)
        salvar = app[inicio:fim]
        self.assertIn("ev.preventDefault()", salvar)
        self.assertIn("if (!checkAceite || !checkAceite.checked)", salvar)
        self.assertIn("if (!form.reportValidity()) return;", salvar)
        self.assertIn("if (!Number.isFinite(valor))", salvar)
        self.assertIn("await api('POST', '/api/calibracoes', payload)", salvar)
        self.assertIn("payload.id = id", salvar)
        self.assertIn("payload.impressora = impressoraBaseAtual()", salvar)
        self.assertIn("payload.origem = origem", salvar)
        self.assertIn("if (origem === 'referencia_oficial') payload.perfil_oficial = perfilOficial", salvar)
        self.assertNotIn("AJUDA_CALIBRACAO", salvar)
        self.assertNotIn("calib-ajuda", salvar)
        self.assertNotIn("ajuda", salvar.lower())

        ini_valores = salvar.index("const valores = {")
        fim_valores = salvar.index("};", ini_valores)
        chaves_valores = set(re.findall(r"^\s{4}(\w+):", salvar[ini_valores:fim_valores], re.M))
        self.assertEqual(chaves_valores, {
            "temperatura_c", "temperatura_primeira_camada_c", "flow_ratio",
            "fluxo_maximo_mm3_s", "pressure_advance",
        })
        ini_payload = salvar.index("const payload = {")
        fim_payload = salvar.index("};", ini_payload)
        bloco_payload = salvar[ini_payload:fim_payload]
        self.assertIn("...valores", bloco_payload)
        chaves_payload = set(re.findall(r"^\s{4}(\w+):", bloco_payload, re.M))
        self.assertEqual(chaves_payload, {
            "slot", "material", "bico_mm", "nome", "bobina_marca", "bobina_cor",
            "fonte", "data", "aceite", "confirmar_mudanca_bobina",
        })
        self.assertNotIn("ajuda", bloco_payload.lower())

    def test_ajuda_calibracoes_css_foco_mobile_e_movimento_reduzido(self):
        css = (WEB / "estilo.css").read_text(encoding="utf-8")
        for trecho in (
            ".calib-ajuda-guia {",
            ".calib-campo-rotulo {",
            ".calib-ajuda-btn {",
            "width: 28px; height: 28px",
            "inset: -6px",
            ".calib-ajuda-btn:focus-visible",
            ".calib-ajuda[hidden] { display: none !important; }",
            ".calib-ajuda:focus-visible",
            "overflow-wrap: anywhere",
            "flex-wrap: wrap",
            ".calib-ajuda { animation: none; }",
            "@media (prefers-reduced-motion: reduce)",
        ):
            self.assertIn(trecho, css)
        inicio = css.index(".calib-ajuda {")
        fim = css.index("}", inicio)
        bloco = css[inicio:fim]
        self.assertNotIn("position:", bloco)

    def test_referencia_oficial_no_formulario_api_e_traducoes(self):
        app = self._app()
        for trecho in (
            "id: 'btn-usar-perfil-oficial'",
            "Usar perfil oficial como referência",
            "id: 'cal-origem'", "id: 'cal-perfil-oficial'", "id: 'cal-aceite-texto'",
            "id: 'cal-origem-rotulo'", "id: 'cal-referencia-aviso'", "id: 'cal-referencia-estado'",
            "/api/calibracoes/perfil-oficial?material=",
            "definirOrigemCalibracao('referencia_oficial'",
            "Origem: medição da bobina",
            "Origem: referência do perfil oficial (não é uma medição)",
            "Confirmo que estes valores são uma referência do perfil oficial (não uma medição desta bobina) e aceito usá-los nas propostas.",
            "Marca a confirmação de referência oficial: estes valores não são uma medição desta bobina. Sem isso, a referência não é guardada.",
            "Referência oficial aceite guardada e ligada à bobina.",
            "Referência oficial guardada. Prevalece sobre as regras e a IA.",
            "badge(referencia ? 'Referência oficial' : 'Medição'",
        ):
            self.assertIn(trecho, app)
        servico = (RAIZ / "servidor" / "servico.py").read_text(encoding="utf-8")
        http = (RAIZ / "servidor" / "http.py").read_text(encoding="utf-8")
        self.assertIn("valores_perfil_oficial", servico)
        self.assertIn("perfil_oficial_calibracao", servico)
        self.assertIn('"/api/calibracoes/perfil-oficial"', http)
        css = (WEB / "estilo.css").read_text(encoding="utf-8")
        for trecho in (".calib-referencia {", ".calib-referencia-acoes {", ".calib-origem {", ".calib-referencia-estado {", ".calib-referencia-aviso {"):
            self.assertIn(trecho, css)
        textos = self._textos_idiomas()
        self.assertEqual(set(textos["en"]), set(textos["fr"]))
        for chave in (
            "Usar perfil oficial como referência", "Referência oficial", "Medição",
            "Origem: medição da bobina", "Origem: referência do perfil oficial (não é uma medição)",
            "Confirmo que estes valores são uma referência do perfil oficial (não uma medição desta bobina) e aceito usá-los nas propostas.",
            "Marca a confirmação de referência oficial: estes valores não são uma medição desta bobina. Sem isso, a referência não é guardada.",
            "Referência oficial aceite guardada e ligada à bobina.",
            "Referência oficial guardada. Prevalece sobre as regras e a IA.",
            "Perfil oficial", "referência, não medição", "referência oficial aceite",
            "A origem da calibração tem de ser 'medicao' ou 'referencia_oficial'.",
            "A referência só pode ser guardada depois de confirmares que aceitas usá-la nas propostas (não é uma medição desta bobina). Marca a confirmação explícita.",
            "Referência oficial aceite do utilizador; o perfil não declara pressure advance.",
        ):
            self.assertIn(chave, textos["en"], chave)
            self.assertIn(chave, textos["fr"], chave)
            self.assertNotEqual(textos["en"][chave], chave)
            self.assertNotEqual(textos["fr"][chave], chave)
        regras = (WEB / "idiomas.js").read_text(encoding="utf-8")
        self.assertIn("Accepted official reference for slot $1", regras)
        self.assertIn("Référence officielle acceptée pour le slot $1", regras)

    def test_paridade_de_regras_e_traducoes_de_margens_maquina(self):
        catalogo = (WEB / "idiomas.js").read_text(encoding="utf-8")
        a = catalogo.index("const TEXTOS = ") + len("const TEXTOS = ")
        b = catalogo.index(";\n  const REGRAS", a)
        textos = json.loads(catalogo[a:b])
        ra = catalogo.index("const REGRAS = ") + len("const REGRAS = ")
        rb = catalogo.index(";\n  const ATRIBUTOS", ra)
        regras = json.loads(catalogo[ra:rb])
        self.assertEqual(set(textos["en"]), set(textos["fr"]))
        self.assertEqual(len(textos["en"]), len(textos["fr"]))
        self.assertEqual({r[0] for r in regras["en"]}, {r[0] for r in regras["fr"]})
        self.assertEqual(len(regras["en"]), len(regras["fr"]))
        for chave in ("ou clica para escolher no computador", "A aplicar o preset…",
                      "A profundidade do conector tem de estar entre 0.8 e 100 mm.",
                      "Pré-visualização 3D das partes cortadas"):
            for lang in ("en", "fr"):
                self.assertIn(chave, textos[lang], f"{lang}: {chave}")
                self.assertNotEqual(textos[lang][chave], chave)
        self.assertIn("for (const plantilla of plantillasDe(atual))", catalogo)
        self.assertIn("dic[' ' + texto]", catalogo)
        self.assertIn("data-i18n-ignore", self._app())

    def test_opcao_llm_local_presente_e_traduzida(self):
        app = self._app()
        for trecho in (
            "'local'", "function provedorLocal(", "function provedorExigeChave(",
            "function baseLocalPadrao(", "id: 'ia-base-url'", "id: 'ia-wizard-model'",
            "id: 'ia-wizard-base-url'", "URL do servidor local", "base_url = baseUrl",
            "provedorLocal(prov)",
        ):
            self.assertIn(trecho, app)
        # A IA local não exige chave: iaAtiva não pode depender só de chave_guardada.
        inicio = app.index("function iaAtiva()")
        fim = app.index("function provedoresIA()", inicio)
        bloco = app[inicio:fim]
        self.assertIn("provedorLocal(prov)", bloco)
        self.assertIn("estado.ia.model", bloco)
        for termo in ("provedorLocal", "provedorExigeChave", "baseLocalPadrao"):
            self.assertGreaterEqual(app.count(termo + "("), 2, termo)
        textos = self._textos_idiomas()
        for chave in (
            "LLM local (Ollama, LM Studio, llama.cpp)",
            "IA por API ou LLM local (opcional)",
            "URL do servidor local",
            "URL do servidor local inválida",
            "Indica a URL do servidor local.",
            "Usar IA nas propostas quando o LLM local estiver disponível",
            "O LLM local não precisa de chave de API. Só o teu computador ou a tua rede privada recebem o resumo da análise; nada é enviado para a internet pelo Preparar 3MF.",
            "Endereço compatível com OpenAI. Exemplos: Ollama http://127.0.0.1:11434/v1 · LM Studio http://127.0.0.1:1234/v1 · llama.cpp http://127.0.0.1:8080/v1. Só são aceites endereços locais ou da rede privada.",
        ):
            for lang in ("en", "fr"):
                self.assertIn(chave, textos[lang], f"{lang}: {chave}")
                if chave != "LLM local (Ollama, LM Studio, llama.cpp)":
                    self.assertNotEqual(textos[lang][chave], chave)

    @unittest.skipUnless(shutil.which("node"), "node não está instalado")
    def test_traducao_real_de_margens_formatacao_maquina_e_idiomas(self):
        script = """
const assert = require('node:assert/strict');
global.window = { localStorage: { setItem() {}, getItem() { return null; } }, addEventListener() {} };
global.document = { readyState: 'loading', addEventListener() {}, documentElement: { nodeType: 0, lang: '' },
  getElementById() { return null; }, dispatchEvent() {} };
global.Node = { TEXT_NODE: 3, ELEMENT_NODE: 1, DOCUMENT_NODE: 9, DOCUMENT_FRAGMENT_NODE: 11 };
global.CustomEvent = function CustomEvent() {};
require(process.argv[1]);
const api = global.window.Preparar3MFIdioma;
assert.equal(api.obter(), 'pt');
api.definir('en');
assert.equal(api.traduzir(' — focar a pesquisa do histórico'), ' — focus history search');
assert.equal(api.traduzir('No Slicer Next, escolhe a impressora Anycubic Kobra S1 Max.'),
  'In Slicer Next, choose the printer Anycubic Kobra S1 Max.');
assert.equal(api.traduzir('No slicer, escolhe a impressora Bambu Lab A1.'),
  'In slicer, choose the printer Bambu Lab A1.');
assert.equal(api.traduzir('ou clica para escolher no computador'), 'or click to choose on your computer');
api.definir('fr');
assert.equal(api.traduzir(' — focar a pesquisa do histórico'), ' — focus la recherche de l’historique');
assert.equal(api.traduzir('No Slicer Next, escolhe a impressora Anycubic Kobra S1 Max.'),
  'Dans Slicer Next, choisissez l’imprimante Anycubic Kobra S1 Max.');
assert.equal(api.traduzir('ou clica para escolher no computador'), 'ou clique pour choisir sur l’ordinateur');
console.log('idiomas: OK');
"""
        r = subprocess.run(
            ["node", "-e", script, str(WEB / "idiomas.js")],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        self.assertEqual(r.returncode, 0, r.stdout + "\n" + r.stderr)
        self.assertIn("idiomas: OK", r.stdout)


if __name__ == "__main__":
    unittest.main()
