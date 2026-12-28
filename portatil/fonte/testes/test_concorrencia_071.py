"""Testes de concorrência/reconciliação CON-03 (planos e divisões)."""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from ambiente import preparar_ambiente  # noqa: E402

from motor.erros import ErroPreparacao  # noqa: E402
from motor.malha import normalizar  # noqa: E402


def _caixa_malha(dx=20.0, dy=20.0, dz=20.0):
    v = [(0, 0, 0), (dx, 0, 0), (dx, dy, 0), (0, dy, 0),
         (0, 0, dz), (dx, 0, dz), (dx, dy, dz), (0, dy, dz)]
    f = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4),
         (1, 2, 6), (1, 6, 5), (2, 3, 7), (2, 7, 6), (3, 0, 4), (3, 4, 7)]
    return normalizar(v, f)


class Con03Planos(unittest.TestCase):
    def setUp(self):
        self.dados = preparar_ambiente("p3mf-con03-")
        from servidor import servico

        self.servico = servico
        self.pid = str(uuid.uuid4())
        self.plano = {
            "schema": 1, "plano_id": self.pid, "tipo": "stl",
            "opcoes": {}, "sha256_original": "a" * 64, "criado_em": "2026-12-28T00:00:00+00:00",
        }
        self.servico.salvar_plano(self.plano)
        self.caminho = self.servico._caminho_plano(self.pid)
        self.sha = self.servico._sha_file(self.caminho)
        self.criados = []

    def _aplicar_falso(self, plano_path, saida_dir, confirmacao=None):
        self.criados.append(Path(saida_dir))
        Path(saida_dir).mkdir(parents=True, exist_ok=True)
        arq = Path(saida_dir) / "parte.3mf"
        arq.write_bytes(b"saida-falsa")
        return {
            "arquivo_saida": str(arq), "arquivo_saida_sha256": "b" * 64,
            "pasta_saida": str(saida_dir), "perfis_dir": str(Path(saida_dir) / "perfis"),
            "relatorio": str(Path(saida_dir) / "relatorio.json"),
        }

    def test_dois_aplicar_concorrentes_executam_uma_vez(self):
        entrou = threading.Event()
        liberar = threading.Event()
        chamadas = []

        def aplicar_lento(plano_path, saida_dir, confirmacao=None):
            chamadas.append(1)
            entrou.set()
            liberar.wait(timeout=5)
            return self._aplicar_falso(plano_path, saida_dir, confirmacao)

        resultados, erros = [], []

        def correr():
            try:
                resultados.append(self.servico.aplicar_plano(self.pid, True, self.sha))
            except Exception as e:  # noqa: BLE001
                erros.append(e)

        with patch.object(self.servico, "aplicar", side_effect=aplicar_lento):
            t1 = threading.Thread(target=correr); t2 = threading.Thread(target=correr)
            t1.start(); self.assertTrue(entrou.wait(5)); t2.start()
            time.sleep(0.25); liberar.set(); t1.join(10); t2.join(10)
        self.assertEqual(len(chamadas), 1)
        self.assertEqual(len(resultados), 1)
        self.assertEqual(len(erros), 1)
        self.assertIsInstance(erros[0], ErroPreparacao)
        self.assertEqual(erros[0].codigo, "plano-ja-aplicado")

    def test_validar_espera_pelo_apply_e_nao_perde_estado(self):
        entrou = threading.Event()
        liberar = threading.Event()
        resultado_val = {}

        def aplicar_lento(plano_path, saida_dir, confirmacao=None):
            entrou.set(); liberar.wait(timeout=5)
            return self._aplicar_falso(plano_path, saida_dir, confirmacao)

        def validar():
            resultado_val["r"] = self.servico.validar_plano(self.pid)

        with patch.object(self.servico, "aplicar", side_effect=aplicar_lento), \
                patch.object(self.servico, "validar", return_value={"ok": True, "valido": True}):
            t1 = threading.Thread(target=lambda: self.servico.aplicar_plano(self.pid, True, self.sha))
            t1.start(); self.assertTrue(entrou.wait(5))
            t2 = threading.Thread(target=validar); t2.start()
            time.sleep(0.25)
            self.assertTrue(t2.is_alive(), "validar devia esperar pelo lock do plano")
            liberar.set(); t1.join(10); t2.join(10)
        self.assertFalse(t2.is_alive())
        self.assertIn("r", resultado_val)
        final = self.servico.carregar_plano(self.pid)
        self.assertTrue(final.get("aplicado_em"))
        self.assertTrue(final.get("validacao", {}).get("valido"))

    def test_falha_ao_gravar_plano_remove_saida_orfa(self):
        with patch.object(self.servico, "aplicar", side_effect=self._aplicar_falso), \
                patch.object(self.servico, "salvar_plano", side_effect=OSError("disco cheio")):
            with self.assertRaises(OSError):
                self.servico.aplicar_plano(self.pid, True, self.sha)
        self.assertEqual(len(self.criados), 1)
        self.assertFalse(self.criados[0].exists())
        self.assertFalse(self.servico.carregar_plano(self.pid).get("aplicado_em"))


class Con03Divisoes(unittest.TestCase):
    def test_falha_ao_gravar_divisao_remove_pasta_final(self):
        from motor.malha import escrever_stl
        from servidor import divisao as svc_div, servico

        dados = preparar_ambiente("p3mf-con03-div-")
        tid, pasta = servico.novo_trabalho_dir()
        stl = pasta / "caixa.stl"
        escrever_stl(_caixa_malha(), stl)
        plano = svc_div.planear({
            "trabalho_id": tid, "bico_mm": "0.4", "objetivo": "funcional",
            "impressora": "Anycubic Kobra S1 Max", "eixo": "x", "posicao_mm": 10,
            "conectores": {"ativo": False}, "suporte_variante": "sem_suportes",
        })
        did = plano["divisao_id"]
        with patch.dict(os.environ, {"PREPARAR3MF_IGNORAR_SLICER": "1"}), \
                patch.object(svc_div, "_guardar_divisao", side_effect=OSError("falha simulada")):
            with self.assertRaises(OSError):
                svc_div.aplicar_divisao({
                    "divisao_id": did, "confirmado": True, "sha256_plano": plano["sha256_plano"],
                })
        base = dados / "saidas" / did
        self.assertFalse(base.exists() and any(base.iterdir()),
                         "a pasta final não pode ficar órfã: " + repr(list(base.iterdir()) if base.exists() else []))
        guardado = svc_div._ler_divisao(did)
        self.assertEqual(guardado.get("estado"), "planeado")
        self.assertNotIn("aplicado_em", guardado)


if __name__ == "__main__":
    unittest.main()
