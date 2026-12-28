"""Regressões UI 0.7.1 — UI-08..UI-12 (contraste WCAG + guardas estáticas fortes).

Os testes estáticos leem o estado atual de `recursos/web` (ou `P3MF_WEB_DIR`, para
comparar antes/depois sem tocar no repositório). O comportamento no browser real
é coberto por `.agent/verificar_ui_ui08_071.py` (Edge headless, dados temporários).
"""
from __future__ import annotations

import os
import re
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
WEB = Path(os.environ.get("P3MF_WEB_DIR") or (RAIZ / "recursos" / "web"))


def ler(nome: str) -> str:
    return (WEB / nome).read_text(encoding="utf-8")


def bloco_funcao(fonte: str, nome: str) -> str:
    """Devolve o texto de `function nome(...) { ... }` (chaves de topo)."""
    marcas = [f"function {nome}(", f"async function {nome}("]
    inicio = next((fonte.index(m) for m in marcas if m in fonte), None)
    if inicio is None:
        raise AssertionError(f"função {nome} não encontrada")
    fim = fonte.index("\n}", inicio) + 2
    return fonte[inicio:fim]


def chamadas_com_parenteses(fonte: str, prefixo: str) -> list[str]:
    """Extrai o texto de cada chamada `prefixo(...)` respeitando parênteses."""
    resultado = []
    for m in re.finditer(rf"(?<!function ){re.escape(prefixo)}\(", fonte):
        i = m.end() - 1
        nivel = 0
        for j in range(i, len(fonte)):
            if fonte[j] == "(":
                nivel += 1
            elif fonte[j] == ")":
                nivel -= 1
                if nivel == 0:
                    resultado.append(fonte[i:j + 1])
                    break
    return resultado


def _canal(valor: float) -> float:
    return valor / 12.92 if valor <= 0.03928 else ((valor + 0.055) / 1.055) ** 2.4


def luminancia(cor: str) -> float:
    h = cor.strip().lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    if len(h) != 6 or not re.fullmatch(r"[0-9a-fA-F]{6}", h):
        raise ValueError(f"cor hex inválida: {cor!r}")
    r, g, b = (_canal(int(h[i:i + 2], 16) / 255.0) for i in (0, 2, 4))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def racio_contraste(cor1: str, cor2: str) -> float:
    l1, l2 = luminancia(cor1), luminancia(cor2)
    claro, escuro = max(l1, l2), min(l1, l2)
    return (claro + 0.05) / (escuro + 0.05)


def variaveis_css(css: str) -> dict[str, str]:
    bloco = css[css.index(":root"):css.index("}", css.index(":root"))]
    return {m.group(1): m.group(2) for m in re.finditer(r"--([\w-]+)\s*:\s*(#[0-9a-fA-F]{3,8})\s*;", bloco)}


def regra_css(css: str, seletor_regex: str) -> str:
    for m in re.finditer(r"([^{}]+)\{([^{}]*)\}", css):
        if re.search(seletor_regex, m.group(1)):
            return m.group(2)
    raise AssertionError(f"regra CSS não encontrada: {seletor_regex}")


def cor_declaracao(declaracoes: str, variaveis: dict[str, str], propriedade: str = "color") -> str:
    m = re.search(rf"(?<![\w-]){re.escape(propriedade)}\s*:\s*([^;]+);", declaracoes)
    if not m:
        raise AssertionError(f"{propriedade} não declarada em: {declaracoes!r}")
    valor = m.group(1).strip()
    mv = re.fullmatch(r"var\(--([\w-]+)\)", valor)
    if mv:
        return variaveis[mv.group(1)]
    return valor


class ContrasteWCAG(unittest.TestCase):
    """UI-09: foco >= 3:1; placeholder e rodapé >= 4,5:1 (texto normal)."""

    @classmethod
    def setUpClass(cls):
        cls.css = ler("estilo.css")
        cls.vars = variaveis_css(cls.css)

    def test_foco_minimo_3_para_1_em_papel_creme_e_cabecalho(self):
        foco = self.vars["foco"]
        fundos = {
            "papel": self.vars["papel"],
            "creme": self.vars["creme"],
            "creme-claro": self.vars["creme-claro"],
            "topo-inicio": "#123f39",
            "topo-fim": "#0f3631",
            "teal-900": self.vars["teal-900"],
        }
        for nome, fundo in fundos.items():
            with self.subTest(fundo=nome):
                racio = racio_contraste(foco, fundo)
                self.assertGreaterEqual(
                    racio, 3.0, f"--foco {foco} sobre {nome} {fundo}: {racio:.2f}:1 (< 3:1)"
                )

    def test_placeholder_minimo_4_5_para_1(self):
        regras = [
            m.group(2)
            for m in re.finditer(r"([^{}]+)\{([^{}]*)\}", self.css)
            if "::placeholder" in m.group(1)
            and "color" in m.group(2)
            and ("input" in m.group(1) or "textarea" in m.group(1))
        ]
        self.assertTrue(regras, "nenhuma regra ::placeholder com cor encontrada")
        for declaracoes in regras:
            cor = cor_declaracao(declaracoes, self.vars)
            for nome in ("papel", "creme-claro"):
                with self.subTest(cor=cor, fundo=nome):
                    racio = racio_contraste(cor, self.vars[nome])
                    self.assertGreaterEqual(
                        racio, 4.5, f"placeholder {cor} sobre {nome}: {racio:.2f}:1 (< 4,5:1)"
                    )

    def test_rodape_minimo_4_5_para_1(self):
        cor = cor_declaracao(regra_css(self.css, r"\.rodape\b(?!-)"), self.vars)
        for nome in ("creme", "creme-claro", "areia"):
            with self.subTest(fundo=nome):
                racio = racio_contraste(cor, self.vars[nome])
                self.assertGreaterEqual(
                    racio, 4.5, f"rodapé {cor} sobre {nome}: {racio:.2f}:1 (< 4,5:1)"
                )

    def test_toast_aviso_tem_fundo_proprio_e_contraste(self):
        ok = regra_css(self.css, r"\.toast\s*$")
        erro = regra_css(self.css, r"\.toast\.erro\s*$")
        aviso = regra_css(self.css, r"\.toast\.aviso\s*$")
        fundo_ok = cor_declaracao(ok, self.vars, "background")
        fundo_erro = cor_declaracao(erro, self.vars, "background")
        fundo_aviso = cor_declaracao(aviso, self.vars, "background")
        self.assertNotEqual(fundo_aviso, fundo_ok, "toast de aviso ainda usa o estilo de sucesso")
        self.assertNotEqual(fundo_aviso, fundo_erro)
        cor_texto = cor_declaracao(aviso, self.vars) if "color:" in aviso else cor_declaracao(ok, self.vars)
        self.assertGreaterEqual(racio_contraste(cor_texto, fundo_aviso), 4.5)
        self.assertGreaterEqual(racio_contraste(cor_texto, fundo_ok), 4.5)
        self.assertGreaterEqual(racio_contraste(cor_texto, fundo_erro), 4.5)


class ToastComClasses(unittest.TestCase):
    def test_toast_aplica_classes_ok_aviso_erro(self):
        corpo = bloco_funcao(ler("app.js"), "toast")
        self.assertIn("t.classList.toggle('erro', tipo === 'erro')", corpo)
        self.assertIn("t.classList.toggle('aviso', tipo === 'aviso')", corpo)
        self.assertIn("t.classList.remove('oculto')", corpo)


class FocoEConsciencia(unittest.TestCase):
    """UI-08: foco visível/preservado nas mudanças e re-renderizações."""

    @classmethod
    def setUpClass(cls):
        cls.app = ler("app.js")

    def test_ajudantes_de_foco_existem(self):
        for nome in ("capturarFoco", "localizarFoco", "restaurarFoco"):
            with self.subTest(funcao=nome):
                self.assertIn(f"function {nome}(", self.app)
        restaurar = bloco_funcao(self.app, "restaurarFoco")
        self.assertIn(".focus({ preventScroll: true })", restaurar)
        self.assertIn("setAttribute('tabindex', '-1')", restaurar)

    def test_mostrar_tela_foca_cabecalho_ao_mudar_de_ecra(self):
        corpo = bloco_funcao(self.app, "mostrarTela")
        self.assertIn("const telaAnterior = estado.tela;", corpo)
        self.assertIn("telaAnterior !== nome", corpo)
        self.assertIn("focarTituloTela(", corpo)
        self.assertIn("nome !== 'carregando'", corpo)
        self.assertIn("!interfaceBloqueada()", corpo)
        # O foco não pode ser roubado em re-chamadas do mesmo ecrã.
        self.assertRegex(corpo, r"if\s*\([^\n]*telaAnterior !== nome[^\n]*\)\s*\{")
        self.assertLess(corpo.index("telaAnterior !== nome"), corpo.index("focarTituloTela(secao)"))
        titulo = bloco_funcao(self.app, "focarTituloTela")
        self.assertIn("setAttribute('tabindex', '-1')", titulo)
        self.assertIn(".focus({ preventScroll: true })", titulo)

    def test_ocupado_guarda_e_restaura_foco_e_mantem_inert(self):
        ocupado = bloco_funcao(self.app, "ocupado")
        for trecho in (
            "capturarFoco()",
            "focoAntesOcupado",
            "o.classList.remove('oculto')",
            "o.focus({ preventScroll: true })",
            "atualizarInert()",
            "restaurarFoco(anterior",
            "setTimeout(() => { talvezAbrirPendente(); }, 0)",
        ):
            with self.subTest(trecho=trecho):
                self.assertIn(trecho, ocupado)
        self.assertLess(ocupado.index("capturarFoco()"), ocupado.index("o.classList.remove('oculto')"))
        self.assertIn("if (!o.hasAttribute('tabindex')) o.setAttribute('tabindex', '-1')", ocupado)
        inerts = self.app[self.app.index("function atualizarInert()"):self.app.index("function focaveis(")]
        self.assertIn("Boolean(modalAtual) || ocupadoVisivel()", inerts)
        for alvo in ("'header.topo'", "'#conteudo'", "'footer.rodape'"):
            self.assertIn(alvo, inerts)
        html = ler("index.html")
        self.assertIn('id="ocupado"', html)

    def test_wizard_preserva_foco_em_rerender_e_foca_titulo(self):
        moldura = bloco_funcao(self.app, "molduraWizard")
        self.assertIn("capturarFoco(raiz)", moldura)
        self.assertIn("restaurarFoco(foco", moldura)
        self.assertIn("focarTituloTela(raiz, '#wizard-titulo')", moldura)
        self.assertRegex(moldura, r"id: 'wizard-titulo'[^)]*tabindex: '-1'")
        # Os handlers que re-renderizam o passo continuam ativos (o foco é restaurado por molduraWizard).
        passo1 = bloco_funcao(self.app, "renderWizardPasso1")
        passo3 = bloco_funcao(self.app, "renderWizardPasso3")
        self.assertIn("renderWizardPasso1();", passo1)
        self.assertIn("renderWizardPasso3();", passo3)

    def test_revisao_e_divisao_preservam_foco_ao_alterar_corte(self):
        revisao = bloco_funcao(self.app, "renderRevisao")
        self.assertLess(revisao.index("capturarFoco(raiz)"), revisao.index("limpar(raiz)"))
        self.assertIn("eraDivisao", revisao)
        self.assertIn("restaurarFoco(foco", revisao)
        self.assertIn("'#divisao-titulo'", revisao)
        self.assertIn("'#revisao-titulo'", revisao)
        suportes = bloco_funcao(self.app, "blocoSuportesDivisao")
        self.assertRegex(suportes, r"id: 'divisao-titulo', tabindex: '-1'")
        # Alterar o formulário de corte continua a re-renderizar a revisão; o foco é restaurado.
        self.assertIn("if (renderizar && estado.tela === 'revisao') renderRevisao();", self.app)
        resultado = bloco_funcao(self.app, "renderResultado")
        self.assertLess(resultado.index("capturarFoco(raiz)"), resultado.index("limpar(raiz)"))
        self.assertIn("restaurarFoco(foco, '#resultado-titulo')", resultado)

    def test_paineis_ia_e_maquina_preservam_foco(self):
        for nome in ("renderPainelIA", "renderPainelMaquina"):
            with self.subTest(funcao=nome):
                corpo = bloco_funcao(self.app, nome)
                self.assertLess(corpo.index("capturarFoco(painel)"), corpo.index("limpar(painel)"))
                self.assertIn("restaurarFoco(foco", corpo)
        for nome in ("guardarIAAvancado", "apagarChaveIA", "salvarMaquinaAvancado", "procurarMaquinaNovamente"):
            with self.subTest(funcao=nome):
                corpo = bloco_funcao(self.app, nome)
                self.assertIn("capturarFoco(", corpo)
                self.assertIn("restaurarFoco(", corpo)

    def test_historico_pesquisa_preserva_foco_e_cancela_debounce_antigo(self):
        self.assertIn("let temporizadorBuscaHistorico = null;", self.app)
        render = bloco_funcao(self.app, "renderPainelHistorico")
        self.assertLess(render.index("clearTimeout(temporizadorBuscaHistorico)"), render.index("limpar(painel)"))
        self.assertLess(render.index("capturarFoco(painel)"), render.index("limpar(painel)"))
        self.assertIn("restaurarFoco(foco, '#hist-busca')", render)
        gestao = bloco_funcao(self.app, "blocoGestaoHistorico")
        self.assertIn("temporizadorBuscaHistorico = setTimeout(", gestao)
        self.assertIn("inpBusca.isConnected", gestao)
        self.assertIn("document.getElementById('hist-busca') !== inpBusca", gestao)
        self.assertLess(
            gestao.index("estado.avancado.historico.busca = inpBusca.value"),
            gestao.index("temporizadorBuscaHistorico = setTimeout("),
        )
        carregar = bloco_funcao(self.app, "carregarPainelHistorico")
        self.assertLess(carregar.index("capturarFoco(painel)"), carregar.index("mostrarCarregandoPainel(painel"))
        self.assertLess(carregar.index("renderPainelHistorico(painel)"), carregar.index("restaurarFoco(foco, '#hist-busca')"))
        self.assertIn("comparacaoA:", carregar)
        self.assertIn("comparacaoB:", carregar)

    def test_tabelas_rolaveis_tem_regiao_focavel_com_rotulo(self):
        helper = bloco_funcao(self.app, "regiaoRolavel")
        for trecho in ("tabindex: '0'", "role: 'region'", "'aria-label': rotulo", "class: `tabela-rolagem"):
            with self.subTest(trecho=trecho):
                self.assertIn(trecho, helper)
        rotulos = (
            "Comparação lado a lado dos planos A e B",
            "Diferenças de configuração entre os planos A e B",
            "Orientações candidatas e medidas",
            "Resultado do fatiamento real no slicer",
            "Partes do plano de corte",
        )
        chamadas = chamadas_com_parenteses(self.app, "regiaoRolavel")
        textos = "\n".join(chamadas)
        for rotulo in rotulos:
            with self.subTest(rotulo=rotulo):
                self.assertIn(rotulo, textos)
        self.assertGreaterEqual(len(chamadas), 5)
        # As regiões que já existiam continuam presentes.
        for rotulo in ("Alterações propostas face aos valores atuais", "Mapeamento de cores para slots",
                       "Slots da ACE 2 Pro", "Alterações propostas pelo assistente"):
            with self.subTest(regiao_existente=rotulo):
                self.assertIn(rotulo, self.app)


class HistoricoUI(unittest.TestCase):
    """UI-11: seleção A/B, confirmação na remoção e proteção contra duplo clique."""

    @classmethod
    def setUpClass(cls):
        cls.app = ler("app.js")
        cls.gestao = bloco_funcao(cls.app, "blocoGestaoHistorico")

    def test_selecao_ab_vive_no_estado_e_as_opcoes_sao_independentes(self):
        self.assertRegex(self.app, r"comparacaoA: '', comparacaoB: ''")
        self.assertIn("comparacaoA", self.gestao)
        self.assertIn("comparacaoB", self.gestao)
        # Cada select recebe as suas próprias opções (nós DOM não podem ser partilhados/movidos).
        self.assertIn("opcoesPlanosHistorico(hist, hist.comparacaoA)", self.gestao)
        self.assertIn("opcoesPlanosHistorico(hist, hist.comparacaoB)", self.gestao)
        self.assertNotRegex(self.gestao, r"\.\.\.opts\b")
        self.assertIn("estado.avancado.historico.comparacaoA = selA.value;", self.gestao)
        self.assertIn("estado.avancado.historico.comparacaoB = selB.value;", self.gestao)

    def test_remover_preset_pede_confirmacao_e_bloqueia_duplo_clique(self):
        inicio = self.gestao.index("const btnRem =")
        fim = self.gestao.index("const inpNome =", inicio)
        rem = self.gestao[inicio:fim]
        for trecho in (
            "if (removendoPreset) return;",
            "removendoPreset = true;",
            "await pedirConfirmacao({",
            "titulo: 'Remover este preset?'",
            "confirmar: 'Remover'",
            "if (!confirmado) return;",
            "btnRem.disabled = true;",
            "await api('POST', '/api/presets/remover', { id: pr.id });",
            "removendoPreset = false;",
            "if (btnRem.isConnected) {",
        ):
            with self.subTest(trecho=trecho):
                self.assertIn(trecho, rem)
        self.assertLess(rem.index("removendoPreset = true;"), rem.index("await pedirConfirmacao({"))
        self.assertLess(rem.index("await pedirConfirmacao({"), rem.index("await api('POST', '/api/presets/remover'"))
        self.assertLess(rem.index("if (!confirmado) return;"), rem.index("await api('POST', '/api/presets/remover'"))
        self.assertNotIn("btnRem.disabled = true", rem[:rem.index("await pedirConfirmacao({")])

    def test_aplicar_preset_tambem_bloqueia_duplo_clique(self):
        inicio = self.gestao.index("const btnUsar =")
        fim = self.gestao.index("const btnRem =", inicio)
        usar = self.gestao[inicio:fim]
        self.assertIn("if (aplicandoPreset) return;", usar)
        self.assertIn("aplicandoPreset = true;", usar)
        self.assertIn("aplicandoPreset = false;", usar)


class CalibracaoUI(unittest.TestCase):
    """UI-12: campos-chave bloqueados em edição e referência invalidada."""

    @classmethod
    def setUpClass(cls):
        cls.app = ler("app.js")

    def test_campos_chave_so_editaveis_em_criacao(self):
        helper = bloco_funcao(self.app, "definirCamposChaveCalibracao")
        for ident in ("'cal-slot'", "'cal-material'", "'cal-bico'"):
            self.assertIn(ident, helper)
        self.assertIn("Boolean(bloqueados)", helper)
        self.assertIn("definirCamposChaveCalibracao(true);", bloco_funcao(self.app, "carregarCalibracaoNoFormulario"))
        self.assertIn("definirCamposChaveCalibracao(false);", bloco_funcao(self.app, "limparFormCalibracao"))
        self.assertIn("if (id) payload.id = id;", bloco_funcao(self.app, "salvarCalibracaoPainel"))

    def test_material_ou_bico_invalida_origem_e_perfil_oficial(self):
        painel = bloco_funcao(self.app, "renderPainelCalibracoes")
        self.assertIn("const invalidarReferenciaPorMudanca = () => {", painel)
        self.assertIn("'#cal-material'", painel)
        self.assertIn("'#cal-bico'", painel)
        self.assertRegex(painel, r"for \(const campo of \[[^\]]*material[^\]]*bico[^\]]*\]\)")
        self.assertIn("campo.addEventListener('change', invalidarReferenciaPorMudanca)", painel)
        self.assertIn("definirOrigemCalibracao('medicao', null);", painel)
        self.assertIn("cal-referencia-estado", painel)
        definir = bloco_funcao(self.app, "definirOrigemCalibracao")
        self.assertIn("$('#cal-perfil-oficial')", definir)
        self.assertIn(": ''", definir)
        salvar = bloco_funcao(self.app, "salvarCalibracaoPainel")
        self.assertIn("payload.origem = origem;", salvar)
        self.assertIn("if (origem === 'referencia_oficial') payload.perfil_oficial = perfilOficial;", salvar)


if __name__ == "__main__":
    unittest.main()
