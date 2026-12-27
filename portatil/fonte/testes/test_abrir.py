"""Guardas de abertura no Slicer (Fase 3), sem lançar a janela real."""

from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from ambiente import preparar_ambiente  # noqa: E402

preparar_ambiente("p3mf-abrir-")

from motor.abrir import abrir_plano  # noqa: E402
from motor.erros import ErroPreparacao  # noqa: E402


class AbrirGuardas(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="dsh3mf-abrir-")
        self.dir = Path(self.tmp.name)
        self.saidas = self.dir / "saidas"
        self.pasta = self.saidas / "plano-1"
        self.pasta.mkdir(parents=True)
        self.saida = self.pasta / "cubo_preparado.3mf"
        self.saida.write_bytes(b"conteudo de teste do 3mf preparado")
        self.sha = hashlib.sha256(self.saida.read_bytes()).hexdigest()
        self.plano = {
            "schema": 1, "plano_id": "plano-1", "aplicado_em": "2026-12-26T22:00:00+00:00",
            "saida_3mf": str(self.saida), "validado_em": "2026-12-26T22:01:00+00:00",
            "validacao": {
                "valido": True, "plano_id": "plano-1", "arquivo_saida": str(self.saida),
                "arquivo_saida_sha256": self.sha,
                "estrutural": {"ok": True}, "fatiamento": {"ok": True},
            },
        }
        self.plano_path = self.pasta / "plano.json"
        self._gravar()

    def tearDown(self):
        self.tmp.cleanup()

    def _gravar(self, plano=None):
        self.plano_path.write_text(json.dumps(plano or self.plano, ensure_ascii=False), encoding="utf-8")

    def _erro(self, codigo, plano=None, **kwargs):
        if plano is not None:
            self._gravar(plano)
        with patch("ponte_slicer.cli.abrir_no_slicer") as abrir:
            with self.assertRaises(ErroPreparacao) as cm:
                abrir_plano(str(self.plano_path), raiz_saidas=kwargs.pop("raiz_saidas", self.saidas), **kwargs)
            abrir.assert_not_called()
        self.assertEqual(cm.exception.codigo, codigo)

    def test_plano_aplicado_e_validado_abre_uma_vez(self):
        with patch("ponte_slicer.cli.abrir_no_slicer", return_value={"mensagem": "aberto"}) as abrir:
            r = abrir_plano(str(self.plano_path), raiz_saidas=self.saidas)
        abrir.assert_called_once_with(self.saida.resolve(), perfil_dir=None)
        self.assertTrue(r["ok"])
        self.assertTrue(r["nunca_impresso"])
        self.assertTrue(r["nao_fatiado_ao_abrir"])
        self.assertEqual(r["arquivo_sha256"], self.sha)

    def test_nao_abre_sem_aplicar(self):
        p = json.loads(json.dumps(self.plano)); p.pop("aplicado_em")
        self._erro("nao-aplicado", p)

    def test_nao_abre_sem_validacao_valida(self):
        p = json.loads(json.dumps(self.plano)); p["validacao"]["valido"] = False
        self._erro("validacao-em-falta", p)

    def test_nao_abre_se_fatiamento_falhou(self):
        p = json.loads(json.dumps(self.plano)); p["validacao"]["fatiamento"]["ok"] = False
        self._erro("validacao-fatiamento-falhou", p)

    def test_nao_abre_sem_hash_da_validacao(self):
        p = json.loads(json.dumps(self.plano)); p["validacao"].pop("arquivo_saida_sha256")
        self._erro("validacao-sem-hash", p)

    def test_nao_abre_se_o_3mf_mudou_depois_de_validar(self):
        self._gravar()
        self.saida.write_bytes(b"alterado")
        self._erro("saida-alterada-desde-validar")

    def test_nao_abre_ficheiro_fora_das_saidas(self):
        fora = self.dir / "fora.3mf"; fora.write_bytes(self.saida.read_bytes())
        p = json.loads(json.dumps(self.plano))
        p["saida_3mf"] = str(fora); p["validacao"]["arquivo_saida"] = str(fora)
        p["validacao"]["arquivo_saida_sha256"] = hashlib.sha256(fora.read_bytes()).hexdigest()
        self._erro("abertura-fora-das-saidas", p)

    def test_validacao_de_outro_plano_e_recusada(self):
        p = json.loads(json.dumps(self.plano)); p["validacao"]["plano_id"] = "outro"
        self._erro("validacao-de-outro-plano", p)


if __name__ == "__main__":
    unittest.main(verbosity=2)
