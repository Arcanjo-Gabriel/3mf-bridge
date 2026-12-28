"""Testes estáticos dos recursos de português, inglês e francês da interface web."""

from __future__ import annotations

import json
import re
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


if __name__ == "__main__":
    unittest.main()
