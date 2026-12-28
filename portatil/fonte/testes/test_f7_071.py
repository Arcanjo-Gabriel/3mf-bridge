"""Testes estáticos do F7 (ciclo local 0.7.1): CSS sem classes mortas e UI deduplicada.

Não alteram comportamento: fixam a limpeza de CSS cujas classes não aparecem em
app.js/index.html/divisao_numeros.js (exceto a família dinâmica ``badge-*``) e
que os helpers de UI partilham uma única implementação.
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
WEB = RAIZ / "recursos" / "web"

CLASSES_MORTAS_REMOVIDAS = (
    "acoes-fim", "bloco-ia-status", "bloco-ok", "campo-largo", "cartao-suave",
    "ia-resumo", "modal-ficha", "obrigatorio", "passos-final",
)


class CssSemClassesMortas(unittest.TestCase):
    def _css(self) -> str:
        return (WEB / "estilo.css").read_text(encoding="utf-8")

    def _fontes_ui(self) -> str:
        return "".join(
            (WEB / nome).read_text(encoding="utf-8")
            for nome in ("app.js", "index.html", "divisao_numeros.js")
        )

    def test_classes_css_estao_em_uso_ou_sao_a_familia_badge_dinamica(self):
        css = self._css()
        fontes = self._fontes_ui()
        classes = sorted(set(re.findall(r"\.([A-Za-z_][\w-]*)", css)))
        orfas = [c for c in classes if c not in fontes and not c.startswith("badge-")]
        self.assertEqual(orfas, [])
        # A família badge-* é construída por badge(texto, tipo): `badge badge-${tipo}`.
        app = (WEB / "app.js").read_text(encoding="utf-8")
        self.assertIn("`badge badge-${tipo}`", app)
        for tipo in ("aviso", "erro", "info", "neutro", "ok"):
            self.assertIn(f".badge-{tipo}", css)

    def test_classes_mortas_removidas_nao_voltam(self):
        css = self._css()
        for classe in CLASSES_MORTAS_REMOVIDAS:
            with self.subTest(classe=classe):
                self.assertIsNone(
                    re.search(rf"\.{re.escape(classe)}(?![\w-])", css),
                    f"a classe CSS morta .{classe} voltou ao estilo.css",
                )

    def test_regras_identicas_no_mesmo_contexto_nao_se_repetem(self):
        css = re.sub(r"/\*.*?\*/", "", self._css(), flags=re.S)
        # Percorre blocos folha (fora de @media/@supports) e compara selector+corpo.
        vistos: dict[tuple[str, str], int] = {}
        pilha: list[str] = []
        buf = ""
        i = 0
        while i < len(css):
            ch = css[i]
            if ch == "{":
                cabeca = buf.strip()
                buf = ""
                if cabeca.startswith("@media") or cabeca.startswith("@supports"):
                    pilha.append(cabeca)
                    i += 1
                    continue
                fim = css.find("}", i)
                corpo = " ".join(css[i + 1:fim].split())
                chave = (" / ".join(pilha), re.sub(r"\s+", " ", cabeca), corpo)
                vistos[chave] = vistos.get(chave, 0) + 1
                i = fim + 1
                continue
            if ch == "}":
                if pilha:
                    pilha.pop()
                buf = ""
                i += 1
                continue
            buf += ch
            i += 1
        repetidas = [k for k, n in vistos.items() if n > 1]
        self.assertEqual(repetidas, [])


class UiDeduplicada(unittest.TestCase):
    def _app(self) -> str:
        return (WEB / "app.js").read_text(encoding="utf-8")

    def test_validar_usa_uma_unica_implementacao(self):
        app = self._app()
        self.assertNotIn("function validarEAbrirExistente", app)
        self.assertEqual(app.count("async function validarResultado()"), 1)
        # O único sítio que chamava o alias passa a chamar a função canónica.
        self.assertIn("if (plano.aplicado_em) { validarResultado(); return; }", app)

    def test_mostrar_estado_usa_o_helper_inline(self):
        app = self._app()
        self.assertEqual(app.count("function mostrarEstadoInline(box, tipo, titulo, texto)"), 1)
        inicio = app.index("function mostrarEstadoInline(")
        bloco = app[inicio:app.index("\n}", inicio)]
        for trecho in (
            "if (!box) return;",
            "limpar(box);",
            "box.className = `aviso-inline${tipo ? ' ' + tipo : ''}`;",
            "if (titulo) box.append(h('strong', {}, titulo));",
            "if (texto) box.append(h('p', {}, texto));",
            "box.scrollIntoView({ block: 'nearest', behavior: 'smooth' });",
        ):
            self.assertIn(trecho, bloco)
        self.assertIn(
            "function mostrarEstadoCalib(tipo, titulo, texto) "
            "{ mostrarEstadoInline($('#calib-estado'), tipo, titulo, texto); }",
            app,
        )
        self.assertIn(
            "function mostrarEstadoRegras(tipo, titulo, texto) "
            "{ mostrarEstadoInline($('#regras-estado'), tipo, titulo, texto); }",
            app,
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)