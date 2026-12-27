"""Testes estáticos dos recursos de português, inglês e francês da interface web."""

from __future__ import annotations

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


if __name__ == "__main__":
    unittest.main()
