"""Testes da v0.8.1 — glossário educativo local (PT/EN/FR) na revisão e nos relatórios.

Cobre:
- presença e qualidade das definições essenciais dos 14 termos (1-2 frases + efeito prático);
- alinhamento total PT/EN/FR em idiomas.js, sem chaves em falta nem vazias;
- seleção de termos relevantes para um plano;
- bloco recolhível na revisão (details, acessível, sem HTML inseguro);
- relatório HTML com glossário recolhido só de termos relevantes;
- relatório PDF com glossário compacto sem quebrar a geração;
- sintaxe JS (node --check) e offline (sem recursos externos).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))
sys.path.insert(0, str(Path(__file__).resolve().parent))

_AMBIENTE = tempfile.TemporaryDirectory(prefix="p3mf-gl081-amb-")
for _n in ("slots.json", "regras.yaml", "calibracoes.json"):
    _o = RAIZ / "dados-base" / _n
    if _o.is_file():
        shutil.copy2(_o, Path(_AMBIENTE.name) / _n)
os.environ["PREPARAR3MF_DADOS"] = _AMBIENTE.name

from motor import glossario  # noqa: E402
from motor.erros import ErroPreparacao  # noqa: E402
from motor.relatorio_prep import html_relatorio, pdf_relatorio  # noqa: E402
from servidor import servico  # noqa: E402

WEB = RAIZ / "recursos" / "web"
IDIOMAS = ("pt", "en", "fr")
TERMOS_ESSENCIAIS = {
    "altura_camada": ("altura de camada", "layer height", "hauteur de couche"),
    "paredes_exteriores": ("paredes exteriores", "outer walls", "parois"),
    "enchimento": ("enchimento", "infill", "remplissage"),
    "bico": ("bico", "nozzle", "buse"),
    "brim": ("brim", "brim", "brim"),
    "suportes": ("suportes", "supports", "supports"),
    "saliencia": ("saliência", "overhang", "surplomb"),
    "malha_aberta": ("malha aberta", "open mesh", "maillage ouvert"),
    "parede_fina": ("parede fina", "thin wall", "paroi fine"),
    "modo_vaso": ("modo vaso", "vase mode", "mode vase"),
    "gcode_personalizado": ("g-code personalizado", "custom g-code", "g-code personnalisé"),
    "modificador": ("modificador", "modifier", "modificateur"),
    "diferenca_cor": ("diferença de cor", "colour difference", "différence de couleur"),
    "purga": ("purga", "purge", "purge"),
}


class ConteudoDoGlossario(unittest.TestCase):
    def test_cobre_os_14_termos_essenciais(self):
        ids = {t["id"] for t in glossario.TERMOS}
        self.assertEqual(ids, set(TERMOS_ESSENCIAIS))

    def test_cada_termo_tem_nome_e_definicao_curta_nas_tres_linguas(self):
        for t in glossario.TERMOS:
            for lang in IDIOMAS:
                self.assertIn(lang, t, t["id"])
                nome = str(t[lang].get("nome") or "").strip()
                definicao = str(t[lang].get("definicao") or "").strip()
                self.assertTrue(nome, f"{t['id']} sem nome em {lang}")
                self.assertTrue(definicao, f"{t['id']} sem definição em {lang}")
                self.assertGreaterEqual(len(definicao), 40, f"{t['id']} definição curta demais em {lang}")
                self.assertLessEqual(definicao.count(". ") + definicao.count("! ") + definicao.count("? "), 2,
                                     f"{t['id']} definição longa demais em {lang}")

    def test_nomes_contem_as_palavras_chave_esperadas(self):
        por = {t["id"]: t for t in glossario.TERMOS}
        for tid, palavras in TERMOS_ESSENCIAIS.items():
            for lang, palavra in zip(IDIOMAS, palavras):
                self.assertIn(palavra, (por[tid][lang]["nome"] + " " + por[tid][lang]["definicao"]).casefold(),
                              f"{tid}/{lang}: falta {palavra!r}")

    def test_definicoes_pt_nao_tem_jargao_desnecessario(self):
        # Os nomes técnicos obrigatórios (ex.: «não manifold», «G-code», «ΔE00»)
        # são permitidos; o jargão não deve estar nas definições explicativas.
        proibidos = ("manifold", "ΔE", "G-code", "slicer", "camada de corte", "extrusora")
        for t in glossario.TERMOS:
            d = t["pt"]["definicao"]
            for p in proibidos:
                self.assertNotIn(p, d, f"{t['id']}: jargão {p!r} na definição PT")


class ParidadeEmIdiomasJs(unittest.TestCase):
    def _textos(self) -> dict:
        cat = (WEB / "idiomas.js").read_text(encoding="utf-8")
        a = cat.index("const TEXTOS = ") + len("const TEXTOS = ")
        b = cat.index(";\n  const REGRAS", a)
        return json.loads(cat[a:b])

    def test_paridade_total_en_fr_e_todas_as_chaves_do_glossario(self):
        textos = self._textos()
        self.assertEqual(set(textos["en"]), set(textos["fr"]))
        self.assertEqual(len(textos["en"]), len(textos["fr"]))
        mapa = glossario.termos_para_idiomas_js()
        for lang in ("en", "fr"):
            for chave, valor in mapa[lang].items():
                self.assertIn(chave, textos[lang], f"falta {chave!r} em {lang}")
                self.assertEqual(textos[lang][chave], valor, f"{chave!r} diverge em {lang}")
                self.assertTrue(str(textos[lang][chave]).strip(), f"{chave!r} vazia em {lang}")

    def test_nenhuma_chave_vazia_nos_tres_idiomas(self):
        textos = self._textos()
        for lang in ("en", "fr"):
            for chave, valor in textos[lang].items():
                self.assertTrue(str(chave).strip(), f"chave vazia em {lang}")
                self.assertTrue(str(valor).strip(), f"chave {chave!r} sem valor em {lang}")

    def test_nomes_do_glossario_js_refletem_as_traducoes(self):
        app = (WEB / "app.js").read_text(encoding="utf-8")
        inicio = app.index("const GLOSSARIO_TERMOS = [")
        fim = app.index("];", inicio)
        bloco = app[inicio:fim]
        for t in glossario.TERMOS:
            self.assertIn(t["pt"]["nome"], bloco, f"app.js: falta {t['pt']['nome']!r}")
            # a definição PT tem de estar no array (será traduzida por idiomas.js)
            self.assertIn(t["pt"]["definicao"], bloco, f"app.js: falta definição de {t['pt']['nome']!r}")


class Relevancia(unittest.TestCase):
    def test_plano_com_gcode_e_purga_seleciona_termos_respetivos(self):
        plano = {
            "opcoes": {"bico_mm": "0.4"},
            "avisos": [{"codigo": "gcode-estrangeiro-marca",
                        "mensagem": "Há G-code personalizado escrito para outra marca; pausas estranhas."}],
            "diff": {"alteracoes": [{"chave": "layer_height"}, {"chave": "wall_loops"},
                                    {"chave": "sparse_infill_density"}, {"chave": "brim_width"},
                                    {"chave": "spiral_mode"}],
                     "removidas": [{"chave": "enable_support"}], "adicionadas": [], "mantidas": []},
            "mapeamento_filamentos": [{"slot": 1}, {"slot": 2}],
            "gcode_estrangeiro": {"presente": True, "aplicavel": True},
        }
        nomes = {t["id"] for t in glossario.termos_relevantes_para_plano(plano)}
        for esperado in ("bico", "altura_camada", "paredes_exteriores", "enchimento", "brim",
                         "suportes", "modo_vaso", "gcode_personalizado", "purga", "diferenca_cor"):
            self.assertIn(esperado, nomes, esperado)

    def test_plano_minimo_nunca_fica_vazio(self):
        nomes = glossario.termos_relevantes_para_plano({"opcoes": {"bico_mm": "0.4"}})
        self.assertGreaterEqual(len(nomes), 4)
        self.assertIn("Bico", {t["nome"] for t in nomes})

    def test_termos_por_texto_detetam_mencoes_do_relatorio(self):
        nomes = {t["id"] for t in glossario.termos_relevantes_para_texto(
            "Avisos: parede fina; saliências; suporte ativo; altura de camada; bico; purga")}
        for esperado in ("parede_fina", "saliencia", "suportes", "altura_camada", "bico", "purga"):
            self.assertIn(esperado, nomes)


class GlossarioNaRevisao(unittest.TestCase):
    def test_app_tem_bloco_recolhido_acessivel_e_sem_html_inseguro(self):
        app = (WEB / "app.js").read_text(encoding="utf-8")
        for trecho in ("const GLOSSARIO_TERMOS", "function blocoGlossario",
                       "Glossário de termos", "wrapp.append(blocoGlossario(plano))",
                       "h('details', {}", "h('summary', {}"):
            self.assertIn(trecho, app)
        inicio = app.index("function blocoGlossario(")
        fim = app.index("function blocoGcodeEstrangeiro", inicio)
        bloco = app[inicio:fim]
        for proibido in ("innerHTML", "outerHTML", "document.write", "eval(", "new Function"):
            self.assertNotIn(proibido, bloco)

    def test_glossario_no_app_usa_texto_simples_nao_html(self):
        app = (WEB / "app.js").read_text(encoding="utf-8")
        inicio = app.index("function blocoGlossario(")
        fim = app.index("function blocoGcodeEstrangeiro", inicio)
        bloco = app[inicio:fim]
        self.assertIn("h('dt'", bloco)
        self.assertIn("h('dd'", bloco)
        self.assertIn("h('strong'", bloco)

    def test_css_tem_estilos_do_glossario(self):
        css = (WEB / "estilo.css").read_text(encoding="utf-8")
        for trecho in (".bloco-glossario", ".glossario-lista", ".bloco-glossario dt", ".bloco-glossario dd"):
            self.assertIn(trecho, css)

    def test_sintaxe_js_valida(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node não está disponível")
        for nome in ("idiomas.js", "divisao_numeros.js", "app.js"):
            r = subprocess.run([node, "--check", str(WEB / nome)], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, f"{nome}: {r.stderr}")

    def test_sem_dependencias_externas_offline(self):
        html = (WEB / "index.html").read_text(encoding="utf-8")
        for marca in ("http://", "https://", "//cdn", "googleapis", "cdnjs", "unpkg"):
            self.assertNotIn(marca, html, f"index.html usa recurso externo: {marca}")
        app = (WEB / "app.js").read_text(encoding="utf-8")
        # «http://»/«https://» aparecem apenas em exemplos de endereços locais
        # (Ollama/LM Studio/llama.cpp), não como dependências externas.
        for marca in ("//cdn", "cdnjs", "unpkg", "googleapis"):
            self.assertNotIn(marca, app, f"app.js usa recurso externo: {marca}")
        # Os scripts e estilos do index.html são todos locais (caminhos «/...»);
        # não pode haver carregamentos a partir de outro domínio ou protocolo.
        idx = (WEB / "index.html").read_text(encoding="utf-8")
        for proibido in ("<iframe", "@import", "src=\"http", "src='http", "src=\"//", "src='//",
                         "href=\"http", "href='http"):
            self.assertNotIn(proibido, idx, f"index.html: {proibido}")


class RelatoriosComGlossario(unittest.TestCase):
    def _ctx(self) -> dict:
        return {
            "titulo": "Relatório de preparação", "subtitulo": "peca.stl · plano 12345678",
            "gerado_em": "2026-12-31T16:00:00+00:00", "versao_app": "0.8.0",
            "identificacao": [("Plano", "p1")],
            "parametros": [("Bico", "0.4 mm"), ("Cabe na mesa", "Sim")],
            "perfis": [], "hashes": [], "avisos": ["Aviso: parede fina; saliências"],
            "checklist": ["Confirmar orientação."], "alteracoes": [], "partes": [], "cortes": [],
            "glossario": [
                {"id": "paredes_exteriores", "nome": "Paredes exteriores",
                 "definicao": "Contornos de plástico que formam a superfície da peça."},
                {"id": "parede_fina", "nome": "Parede fina",
                 "definicao": "Zona da peça mais estreita do que o bico consegue desenhar."},
            ],
        }

    def test_html_tem_glossario_recolhido_e_escapa_html(self):
        ctx = self._ctx()
        ctx["glossario"][0]["definicao"] = "Contornos <script>alert(1)</script> de plástico."
        html = html_relatorio(ctx)
        self.assertIn("<details class='glossario'>", html)
        self.assertIn("Glossário de termos usados", html)
        self.assertIn("Paredes exteriores", html)
        self.assertNotIn("<script>alert(1)</script>", html)
        self.assertIn("&lt;script&gt;", html)
        # Só devem aparecer os termos relevantes recebidos no contexto.
        self.assertNotIn("Altura de camada", html)
        self.assertNotIn("Modo vaso", html)

    def test_html_sem_glossario_nao_acrescenta_bloco(self):
        ctx = self._ctx()
        ctx["glossario"] = []
        html = html_relatorio(ctx)
        self.assertNotIn("details class='glossario'", html)
        self.assertNotIn("Glossário de termos usados", html)

    def test_html_escapa_nomes_e_nao_gera_tags_soltas(self):
        ctx = self._ctx()
        ctx["glossario"] = [{"id": "x", "nome": "<b>Nome</b>", "definicao": "A & B < C"}]
        html = html_relatorio(ctx)
        self.assertIn("&lt;b&gt;Nome&lt;/b&gt;", html)
        self.assertIn("A &amp; B &lt; C", html)
        self.assertNotIn("<dt><b>", html)

    def test_pdf_gera_sem_erro_com_e_sem_glossario(self):
        with_gl = pdf_relatorio(self._ctx())
        self.assertTrue(with_gl.startswith(b"%PDF-1.4"))
        self.assertIn(b"Gloss", with_gl)  # «Glossário» em WINANSI não tem acento; pelo menos «Gloss»
        sem = self._ctx()
        sem["glossario"] = []
        sem_pdf = pdf_relatorio(sem)
        self.assertTrue(sem_pdf.startswith(b"%PDF-1.4"))
        self.assertGreater(len(with_gl), len(sem_pdf))

    def test_pdf_glossario_nao_quebra_layout_minimalista(self):
        ctx = self._ctx()
        ctx["glossario"] = [{"id": t["id"], "nome": t["pt"]["nome"], "definicao": t["pt"]["definicao"]}
                            for t in glossario.TERMOS]
        pdf = pdf_relatorio(ctx)
        self.assertTrue(pdf.startswith(b"%PDF-1.4"))
        self.assertIn(b"%%EOF", pdf)
        self.assertLess(len(pdf), 60000, "PDF com glossário completo não deve ficar pesado")

    def test_relatorio_real_por_servico_tem_glossario_relevante(self):
        with tempfile.TemporaryDirectory(prefix="p3mf-glrep-") as d:
            env = {"PREPARAR3MF_DADOS": d}
            import contextlib
            with unittest.mock.patch.dict(os.environ, env):
                for n in ("slots.json", "regras.yaml", "calibracoes.json"):
                    shutil.copy2(RAIZ / "dados-base" / n, Path(d) / n)
                from ambiente import slots_pla_anycubic
                servico.guardar_slots(slots_pla_anycubic())
                amostra = RAIZ / "amostras" / "bambu-multicor-pintado.3mf"
                tid, pasta = servico.novo_trabalho_dir()
                shutil.copy2(amostra, pasta / amostra.name)
                plano = servico.propor_trabalho(tid, "0.4", "funcional", False, impressora="Anycubic Kobra S1 Max")
                for fmt in ("html", "pdf"):
                    corpo, ctype, _nome = servico.relatorio_plano(plano["plano_id"], fmt)
                    txt = corpo.decode("latin-1", "ignore") if isinstance(corpo, bytes) else str(corpo)
                    self.assertIn("Gloss", txt, f"{fmt} sem glossário")
                    # deve incluir termos relevantes para este plano (ex.: G-code personalizado) e não todos
                    self.assertIn("G-code personalizado", txt)
                    self.assertNotIn("Modificadores", txt)


if __name__ == "__main__":
    unittest.main()