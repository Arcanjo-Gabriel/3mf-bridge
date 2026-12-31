"""Regressões UI 0.7.4 — botão «Ler cores do slicer» em Avançado > Bobinas e slots."""
from __future__ import annotations

import os
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
WEB = Path(os.environ.get("P3MF_WEB_DIR") or (RAIZ / "recursos" / "web"))


def bloco_funcao(fonte: str, nome: str) -> str:
    marcas = [f"function {nome}(", f"async function {nome}("]
    inicio = next((fonte.index(m) for m in marcas if m in fonte), None)
    if inicio is None:
        raise AssertionError(f"função {nome} não encontrada")
    fim = fonte.index("\n}", inicio) + 2
    return fonte[inicio:fim]


class LerCoresDoSlicerUI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = (WEB / "app.js").read_text(encoding="utf-8")

    def test_botao_existe_no_painel_de_slots(self):
        painel = bloco_funcao(self.app, "renderPainelSlots")
        self.assertIn("id: 'btn-ler-cores-slicer'", painel)
        self.assertIn("Ler cores do slicer", painel)
        self.assertIn("btnSlicer.addEventListener('click', lerCoresDoSlicer);", painel)

    def test_funcao_le_a_rota_e_nao_grava_sozinha(self):
        f = bloco_funcao(self.app, "lerCoresDoSlicer")
        self.assertIn("/api/slots/do-slicer?impressora=", f)
        self.assertIn("&marca=", f)
        self.assertIn("estado.avancado.slotsDraft", f)
        self.assertIn("marcarSlotsAlterados();", f)
        # Não pode gravar os slots diretamente: o utilizador tem de confirmar/guardar.
        self.assertNotIn("guardarSlotsAvancado()", f)
        self.assertNotIn("api('POST', '/api/slots'", f)
        self.assertIn("estado.avancado.slotsLendoSlicer = false;", f)

    def test_mensagens_de_erro_e_vazio_tratadas(self):
        f = bloco_funcao(self.app, "lerCoresDoSlicer")
        self.assertIn("Não encontrei cores no slicer", f)
        self.assertIn("Não consegui ler as cores do slicer", f)
        self.assertIn("resp.disponivel", f)

    def test_traducoes_existem_em_en_e_fr(self):
        catalogo = (WEB / "idiomas.js").read_text(encoding="utf-8")
        for chave in ("Ler cores do slicer", "Cores lidas do slicer",
                      "Não consegui ler as cores do slicer"):
            self.assertGreaterEqual(catalogo.count(chave), 2, chave)  # original em app + chave no dicionário

    def test_aviso_de_cores_automaticas_e_manual(self):
        aviso = ("Podes ler as cores dos filamentos do slicer instalado "
                 "(Anycubic Slicer Next, Bambu Studio ou OrcaSlicer) com o botão «Ler cores do slicer» "
                 "em Avançado > Bobinas e slots; a leitura só preenche o rascunho e só fica guardada "
                 "quando clicares em «Guardar slots». Mantém essas cores atualizadas no slicer; "
                 "se quiseres cores diferentes, podes introduzi-las ou editá-las manualmente aqui.")
        antigo = ("O programa lê automaticamente as cores dos filamentos do slicer instalado "
                  "(Anycubic Slicer Next, Bambu Studio ou OrcaSlicer). Mantém essas cores atualizadas "
                  "no slicer; se quiseres cores diferentes, podes introduzi-las manualmente aqui.")
        painel = bloco_funcao(self.app, "renderPainelSlots")
        self.assertIn("slots-aviso-slicer", painel)
        self.assertIn(aviso, painel)
        self.assertNotIn(antigo, painel)
        wizard = bloco_funcao(self.app, "renderWizardPasso2")
        self.assertIn("wiz-aviso-slicer", wizard)
        # No assistente inicial o botão está no próprio passo 2 (Lote A).
        self.assertIn("«Ler cores do slicer»", wizard)
        self.assertIn("btn-ler-cores-slicer-wizard", wizard)
        self.assertIn("só preenche este rascunho", wizard)
        self.assertNotIn(antigo, wizard)
        catalogo = (WEB / "idiomas.js").read_text(encoding="utf-8")
        self.assertIn(aviso, catalogo)
        self.assertNotIn(antigo, catalogo)


if __name__ == "__main__":
    unittest.main(verbosity=2)
