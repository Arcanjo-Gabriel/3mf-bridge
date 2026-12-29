"""Regressões UI 0.7.3: lista de slicers agrupada por executável real.

Em 0.7.2 o assistente e Avançado > Máquina mostravam uma linha por marca;
como Creality, Prusa, Elegoo e Voron usam todos o mesmo OrcaSlicer, apareciam
quatro linhas "OrcaSlicer detetado" idênticas. A partir da 0.7.3 a lista é
agrupada por slicer (uma linha OrcaSlicer com as marcas associadas) e a escolha
de marca/impressora continua separada.
"""
from __future__ import annotations

import os
import shutil
import subprocess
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


class SlicersAgrupadosUI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = (WEB / "app.js").read_text(encoding="utf-8")

    def test_assistente_agrupa_e_mostra_marcas_associadas(self):
        passo = bloco_funcao(self.app, "renderWizardPasso1")
        self.assertIn("const slicersLista = agruparSlicersDeteccao(det);", passo)
        self.assertIn("const itensSlicer = slicersLista.map(", passo)
        self.assertIn("usadosPor", passo)
        self.assertIn("m.marcas_nomes.join(", passo)

    def test_maquina_avancado_agrupa_e_mostra_marcas_associadas(self):
        painel = bloco_funcao(self.app, "renderPainelMaquina")
        self.assertIn("const slicersLista = agruparSlicersDeteccao(det);", painel)
        self.assertIn("...slicersLista.map(", painel)
        self.assertIn("Usado por:", painel)
        # A escolha de marca/impressora continua por marca (selectMarca usa marcas).
        self.assertIn("marcas.map((m) => h('option', { value: m.marca_id", painel)

    def test_agrupamento_nao_altera_dados_do_backend(self):
        g = bloco_funcao(self.app, "agruparSlicersDeteccao")
        self.assertIn("backend", g)
        self.assertIn("exe", g)
        for proibido in ("fetch(", "api(", "estado.assistente ="):
            self.assertNotIn(proibido, g)

    @unittest.skipUnless(shutil.which("node"), "node não está instalado")
    def test_funcao_de_agrupamento_em_node(self):
        script = RAIZ / "testes" / "slicers_deteccao.test.cjs"
        r = subprocess.run(["node", str(script)], capture_output=True, text=True, encoding="utf-8", errors="replace")
        self.assertEqual(r.returncode, 0, r.stdout + "\n" + r.stderr)
        self.assertIn("slicers_deteccao: OK", r.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
