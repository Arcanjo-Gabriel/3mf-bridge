"""Caracterização do D8: listagens/pesquisa de planos e divisões e formatos de relatório.

Fixa mensagens de erro, ordem/paginação/pesquisa, forma dos itens e os formatos
de saída (conteúdo, Content-Type e nome do ficheiro) antes de extrair helpers.
Tudo com dados temporários.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from motor.erros import ErroPreparacao  # noqa: E402

PID1 = "11111111-1111-1111-1111-111111111111"
PID2 = "22222222-2222-2222-2222-222222222222"
PID3 = "33333333-3333-3333-3333-333333333333"


class _BaseD8(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="p3mf-d8-")
        self.addCleanup(self.tmp.cleanup)
        # Caminho canónico: no Windows CI o TEMP pode chegar como alias 8.3.
        self.d = Path(self.tmp.name).resolve()
        self.env = patch.dict(os.environ, {
            "PREPARAR3MF_DADOS": str(self.d),
            "PREPARAR3MF_HOME": str(self.d / "home"),
            "PREPARAR3MF_IGNORAR_SLICER": "1",
        })
        self.env.start()
        self.addCleanup(self.env.stop)
        from servidor import divisao, servico
        self.servico = servico
        self.divisao = divisao

    def _escrever(self, pasta: str, nome: str, obj, mtime: float) -> Path:
        p = self.d / pasta / nome
        p.parent.mkdir(parents=True, exist_ok=True)
        texto = obj if isinstance(obj, str) else json.dumps(obj, ensure_ascii=False)
        p.write_text(texto, encoding="utf-8")
        os.utime(p, (mtime, mtime))
        return p

    def _planos(self) -> None:
        self._escrever("planos", "p1.json", {
            "plano_id": PID1, "tipo": "stl", "criado_em": "2026-12-28T10:00:00+00:00",
            "atualizado_em": "2026-12-28T10:01:00+00:00",
            "opcoes": {"objetivo": "equilibrado", "bico_mm": "0.4", "marca": "Anycubic", "marca_id": "anycubic"},
            "analise": {"ficheiro": {"nome": "cubo-estrela.stl"}}, "pode_aplicar": True,
            "ia": {"estado": "ok"}, "aplicado_em": "2026-12-28T10:05:00+00:00",
            "validacao": {"valido": True}, "aberto_em": "2026-12-28T10:06:00+00:00",
        }, 1_000)
        self._escrever("planos", "p2.json", {
            "plano_id": PID2, "tipo": "3mf", "criado_em": "2026-12-28T11:00:00+00:00",
            "opcoes": {"objetivo": "funcional", "bico_mm": "0.6"},
            "analise": {"ficheiro": {"nome": "caixa-azul.3mf"}}, "pode_aplicar": False,
        }, 2_000)
        self._escrever("planos", "p3.json", {
            "plano_id": PID3, "tipo": "stl", "criado_em": "2026-12-28T12:00:00+00:00",
            "opcoes": {"objetivo": "rapido", "bico_mm": "0.4", "marca": "Creality", "marca_id": "creality"},
            "analise": {"ficheiro": {"nome": "torre.stl"}}, "pode_aplicar": True,
        }, 3_000)
        self._escrever("planos", "ignorar.txt", "texto", 4_000)

    def _divisoes(self) -> None:
        self._escrever("divisoes", "d1.json", {
            "divisao_id": "d1", "tipo": "divisao", "estado": "aplicado",
            "criado_em": "2026-12-28T10:00:00+00:00", "atualizado_em": "2026-12-28T10:10:00+00:00",
            "trabalho": {"nome": "caixa-azul.stl"},
            "opcoes": {"eixo": "X", "marca": "Creality", "suporte_variante": "auto", "multiplo": True, "posicao_mm": 10},
            "resumo": {"todas_validadas": True}, "partes": [{}, {}, {}],
        }, 1_000)
        self._escrever("divisoes", "d2.json", {
            "divisao_id": "d2", "tipo": "divisao", "estado": "planeado",
            "criado_em": "2026-12-28T11:00:00+00:00",
            "trabalho": {"nome": "peca-verde.stl"},
            "opcoes": {"eixo": "Z", "marca": "Anycubic", "suporte_variante": "sem_suportes", "multiplo": False, "posicao_mm": 5},
            "resumo": {}, "partes": [],
        }, 2_000)
        self._escrever("divisoes", "d3.json", {
            "divisao_id": "d3", "tipo": "divisao", "estado": "planeado",
            "criado_em": "2026-12-28T12:00:00+00:00",
            "trabalho": {"nome": "torre.stl"},
            "opcoes": {"eixo": "Y", "marca": "Bambu Lab", "suporte_variante": "tree_30", "multiplo": True, "posicao_mm": 7},
            "resumo": {}, "partes": [{}],
        }, 3_000)
        self._escrever("divisoes", "ignorar.txt", "texto", 4_000)


class ListagemPlanos(_BaseD8):
    def test_ordem_paginacao_e_clamp(self):
        self._planos()
        self.assertEqual([p["plano_id"] for p in self.servico.listar_planos()], [PID3, PID2, PID1])
        self.assertEqual([p["plano_id"] for p in self.servico.listar_planos(limite=2)], [PID3, PID2])
        self.assertEqual([p["plano_id"] for p in self.servico.listar_planos(limite=1)], [PID3])
        self.assertEqual([p["plano_id"] for p in self.servico.listar_planos(limite=-5)], [PID3])
        self.assertEqual([p["plano_id"] for p in self.servico.listar_planos(limite=0)], [PID3, PID2, PID1])
        self.assertEqual([p["plano_id"] for p in self.servico.listar_planos(limite="2")], [PID3, PID2])

    def test_forma_exata_do_item_e_booleanos(self):
        self._planos()
        plano1 = next(p for p in self.servico.listar_planos() if p["plano_id"] == PID1)
        self.assertEqual(plano1, {
            "plano_id": PID1, "criado_em": "2026-12-28T10:00:00+00:00",
            "atualizado_em": "2026-12-28T10:01:00+00:00", "tipo": "stl",
            "objetivo": "equilibrado", "bico_mm": "0.4",
            "tipo_peca": "auto", "nota_utilizador": "",
            "marca": "Anycubic", "marca_id": "anycubic",
            "nome_ficheiro": "cubo-estrela.stl", "pode_aplicar": True, "ia": "ok",
            "aplicado": True, "validado": True, "aberto": True,
        })
        plano2 = next(p for p in self.servico.listar_planos() if p["plano_id"] == PID2)
        self.assertEqual(plano2, {
            "plano_id": PID2, "criado_em": "2026-12-28T11:00:00+00:00",
            "atualizado_em": None, "tipo": "3mf", "objetivo": "funcional", "bico_mm": "0.6",
            "tipo_peca": "auto", "nota_utilizador": "",
            "marca": "Anycubic", "marca_id": "anycubic", "nome_ficheiro": "caixa-azul.3mf",
            "pode_aplicar": False, "ia": None, "aplicado": False, "validado": False, "aberto": False,
        })

    def test_pesquisa_normalizada_em_todos_os_campos_e_ausencia(self):
        self._planos()
        self.assertEqual([p["plano_id"] for p in self.servico.listar_planos(q="  ESTRELA ")], [PID1])
        self.assertEqual([p["plano_id"] for p in self.servico.listar_planos(q="caixa")], [PID2])
        self.assertEqual([p["plano_id"] for p in self.servico.listar_planos(q="funcional")], [PID2])
        self.assertEqual([p["plano_id"] for p in self.servico.listar_planos(q="creality")], [PID3])
        self.assertEqual([p["plano_id"] for p in self.servico.listar_planos(q="2026-12-28t12")], [PID3])
        self.assertEqual([p["plano_id"] for p in self.servico.listar_planos(q="3mf")], [PID2])
        self.assertEqual(self.servico.listar_planos(q="nao-existe"), [])
        self.assertEqual(self.servico.listar_planos(), self.servico.listar_planos(q=""))

    def test_pasta_ausente_devolve_lista_vazia_e_nao_cria(self):
        self.assertEqual(self.servico.listar_planos(), [])
        self.assertFalse((self.d / "planos").exists())

    def test_ficheiro_corrompido_e_forma_invalida_falham_fechado(self):
        self._escrever("planos", "quebrado.json", "{nao json", 1_000)
        with self.assertRaises(ErroPreparacao) as ctx:
            self.servico.listar_planos()
        self.assertEqual(ctx.exception.codigo, "plano-corrompido")
        self.assertEqual(
            ctx.exception.mensagem,
            "O ficheiro de plano quebrado.json existe mas não é legível ou não contém JSON válido; "
            "não foi ignorado em silêncio. Corrige ou remove o ficheiro.",
        )
        (self.d / "planos" / "quebrado.json").unlink()
        for nome, conteudo in (("sem_id.json", {"tipo": "stl"}), ("lista.json", [])):
            with self.subTest(nome=nome):
                p = self.d / "planos" / nome
                p.write_text(json.dumps(conteudo), encoding="utf-8")
                os.utime(p, (500, 500))
                with self.assertRaises(ErroPreparacao) as ctx:
                    self.servico.listar_planos()
                self.assertEqual(ctx.exception.codigo, "plano-corrompido")
                self.assertEqual(
                    ctx.exception.mensagem,
                    f"O ficheiro de plano {nome} existe mas não tem a forma esperada (objeto com plano_id).",
                )
                p.unlink()

    def test_limite_maximo_100(self):
        for i in range(105):
            self._escrever("planos", f"m{i:03d}.json", {"plano_id": f"id-{i:03d}", "tipo": "stl"}, 1_000 + i)
        self.assertEqual(len(self.servico.listar_planos(limite=1000)), 100)
        self.assertEqual(len(self.servico.listar_planos(limite=100)), 100)
        ids = [p["plano_id"] for p in self.servico.listar_planos(limite=1000)]
        self.assertEqual(ids, [f"id-{i:03d}" for i in range(104, 4, -1)])


class ListagemDivisoes(_BaseD8):
    def test_ordem_paginacao_clamp_e_forma_exata_do_item(self):
        self._divisoes()
        self.assertEqual([x["divisao_id"] for x in self.divisao.listar()], ["d3", "d2", "d1"])
        self.assertEqual([x["divisao_id"] for x in self.divisao.listar(limite=2)], ["d3", "d2"])
        self.assertEqual([x["divisao_id"] for x in self.divisao.listar(limite=-5)], ["d3"])
        d1 = next(x for x in self.divisao.listar() if x["divisao_id"] == "d1")
        self.assertEqual(d1, {
            "divisao_id": "d1", "criado_em": "2026-12-28T10:00:00+00:00",
            "atualizado_em": "2026-12-28T10:10:00+00:00", "estado": "aplicado",
            "nome_ficheiro": "caixa-azul.stl", "eixo": "X", "posicao_mm": 10,
            "marca": "Creality", "suporte_variante": "auto", "validado": True,
            "partes": 3, "multiplo": True,
        })
        d2 = next(x for x in self.divisao.listar() if x["divisao_id"] == "d2")
        self.assertEqual(d2, {
            "divisao_id": "d2", "criado_em": "2026-12-28T11:00:00+00:00",
            "atualizado_em": None, "estado": "planeado", "nome_ficheiro": "peca-verde.stl",
            "eixo": "Z", "posicao_mm": 5, "marca": "Anycubic", "suporte_variante": "sem_suportes",
            "validado": False, "partes": 0, "multiplo": False,
        })

    def test_pesquisa_normalizada_em_todos_os_campos(self):
        self._divisoes()
        self.assertEqual([x["divisao_id"] for x in self.divisao.listar(q="  AZUL ")], ["d1"])
        self.assertEqual([x["divisao_id"] for x in self.divisao.listar(q="ANYCUBIC")], ["d2"])
        self.assertEqual([x["divisao_id"] for x in self.divisao.listar(q="planeado")], ["d3", "d2"])
        self.assertEqual([x["divisao_id"] for x in self.divisao.listar(q="tree_30")], ["d3"])
        self.assertEqual([x["divisao_id"] for x in self.divisao.listar(q="10")], ["d1"])
        self.assertEqual(self.divisao.listar(q="inexistente"), [])

    def test_pasta_ausente_devolve_vazio(self):
        self.assertEqual(self.divisao.listar(), [])

    def test_ignora_ilegiveis_e_outros_tipos_sem_os_mostrar(self):
        self._divisoes()
        self._escrever("divisoes", "mau.json", "{nao json", 4_000)
        self._escrever("divisoes", "lista.json", [], 4_100)
        self._escrever("divisoes", "plano.json", {"plano_id": PID1, "tipo": "stl"}, 4_200)
        self.assertEqual([x["divisao_id"] for x in self.divisao.listar()], ["d3", "d2", "d1"])
        # Um item válido por trás de ficheiros maus continua a aparecer.
        self.assertEqual([x["divisao_id"] for x in self.divisao.listar(q="d1")], ["d1"])

    def test_limite_maximo_100(self):
        for i in range(105):
            self._escrever("divisoes", f"m{i:03d}.json", {"divisao_id": f"id-{i:03d}", "tipo": "divisao"}, 1_000 + i)
        self.assertEqual(len(self.divisao.listar(limite=1000)), 100)
        ids = [x["divisao_id"] for x in self.divisao.listar(limite=1000)]
        self.assertEqual(ids, [f"id-{i:03d}" for i in range(104, 4, -1)])


class FormatosRelatorio(_BaseD8):
    def _divisao_report(self, did: str, formato: str) -> tuple:
        plano = {
            "divisao_id": did, "tipo": "divisao", "estado": "planeado",
            "criado_em": "2026-12-28T10:00:00+00:00",
            "trabalho": {"nome": "caixa.stl"},
            "opcoes": {"bico_mm": "0.4", "objetivo": "funcional", "suporte_variante": "sem_suportes",
                       "angulo_suporte_graus": 45},
            "avisos": [],
        }
        with patch.object(self.divisao, "_ler_divisao", return_value=plano), \
                patch.object(self.divisao, "_caminho_divisao", return_value=self.d / "divisao.json"), \
                patch.object(self.divisao, "_sha_file", return_value="b" * 64), \
                patch.object(self.divisao, "_reexecutar_corte_plano", return_value=({}, [])):
            return self.divisao.relatorio_preparacao(did, formato)

    def test_relatorio_de_plano_normal_html_e_pdf(self):
        pid = "12345678-1111-1111-1111-111111111111"
        for formato, ctype, ext in (
            ("html", "text/html; charset=utf-8", "html"),
            ("PDF", "application/pdf", "pdf"),
            ("desconhecido", "text/html; charset=utf-8", "html"),
        ):
            with self.subTest(formato=formato):
                corpo, ct, nome = self._relatorio_normal(pid, formato)
                self.assertEqual(ct, ctype)
                self.assertEqual(nome, f"relatorio_{pid[:8]}.{ext}")
                if ext == "pdf":
                    self.assertTrue(corpo.startswith(b"%PDF-1.4"))
                else:
                    self.assertTrue(corpo.startswith("<!doctype html>"))
                    self.assertIn("<title>Relatório de preparação</title>", corpo)
                    self.assertIn("Checklist", corpo)

    def _relatorio_normal(self, pid: str, formato: str) -> tuple:
        plano = {
            "plano_id": pid, "tipo": "stl", "criado_em": "2026-12-28T10:00:00+00:00",
            "opcoes": {"bico_mm": "0.4", "objetivo": "funcional", "impressora": "Anycubic Kobra S1 Max"},
            "fonte": {}, "avisos": [], "caminho_entrada": str(self.d / "original.stl"),
        }
        caminho = self.d / "plano.json"
        caminho.write_text("{}", encoding="utf-8")
        with patch.object(self.servico, "carregar_plano", return_value=plano), \
                patch.object(self.servico, "_caminho_plano", return_value=caminho), \
                patch.object(self.servico, "_sha_file", return_value="a" * 64):
            return self.servico.relatorio_plano(pid, formato)

    def test_relatorio_de_divisao_html_e_pdf(self):
        did = "abcdef12-2222-2222-2222-222222222222"
        for formato, ctype, ext in (
            ("html", "text/html; charset=utf-8", "html"),
            ("pdf", "application/pdf", "pdf"),
            ("XYZ", "text/html; charset=utf-8", "html"),
        ):
            with self.subTest(formato=formato):
                corpo, ct, nome = self._divisao_report(did, formato)
                self.assertEqual(ct, ctype)
                self.assertEqual(nome, f"relatorio_divisao_{did[:8]}.{ext}")
                if ext == "pdf":
                    self.assertTrue(corpo.startswith(b"%PDF-1.4"))
                else:
                    self.assertTrue(corpo.startswith("<!doctype html>"))
                    self.assertIn("<title>Relatório de preparação — divisão</title>", corpo)
                    self.assertIn("Checklist", corpo)


if __name__ == "__main__":
    unittest.main(verbosity=2)
