"""Caracterização das consolidações F2 (D2/D3/D5/D9), sem alteração de contrato."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))
sys.path.insert(0, str(Path(__file__).resolve().parent))

class F2Hashing(unittest.TestCase):
    def test_sha256_ficheiro_e_wrappers_mantem_resultado(self):
        from motor import analisar, hashing, preparar
        from mcp_servidor import _sha256
        from ponte_slicer import cli

        with tempfile.TemporaryDirectory(prefix="p3mf-f2-sha-") as d:
            base = Path(d)
            casos = {
                "vazio": b"",
                "pequeno": b"abc\x00\xff",
                "milhao": bytes(range(256)) * 4500,  # > 1 MiB para atravessar blocos
            }
            for nome, dados in casos.items():
                p = base / nome
                p.write_bytes(dados)
                esperado = hashlib.sha256(dados).hexdigest()
                with self.subTest(nome=nome):
                    self.assertEqual(hashing.sha256_ficheiro(p), esperado)
                    self.assertEqual(hashing.sha256_bytes(dados), esperado)
                    self.assertEqual(analisar._hash_ficheiro(p), esperado)
                    self.assertEqual(preparar._sha_file(p), esperado)
                    self.assertEqual(preparar._sha_bytes(dados), esperado)
                    self.assertEqual(cli._hash(p), esperado)
                    self.assertEqual(_sha256(p), esperado)


class F2Tempo(unittest.TestCase):
    def test_agora_iso_utc_segundos_e_wrappers(self):
        from motor import abrir, calibracoes, preparar, tempo
        from servidor import assistente, http, ligacoes, migracao, servico, sessao
        from ia import cliente
        from servidor import pendentes

        padrao = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+00:00$")
        valor = tempo.agora_iso()
        self.assertRegex(valor, padrao)
        for mod in (abrir, calibracoes, preparar, assistente, http, ligacoes, migracao, servico, sessao, cliente):
            with self.subTest(modulo=mod.__name__):
                self.assertRegex(mod._agora(), padrao)
        # Exceções documentadas: pendentes._agora devolve datetime, cli._agora usa Z.
        self.assertIsInstance(pendentes._agora(), datetime)
        from ponte_slicer import cli
        self.assertTrue(cli._agora().endswith("Z"))


class F2Numeros(unittest.TestCase):
    def test_num_percentual_preserva_contrato_dos_dois_consumidores(self):
        from ia import esquema
        from motor import numeros
        from ponte_slicer import cli

        casos = [
            ("12", 12.0), ("12%", 12.0), (" 7.5 % ", 7.5), (["15%", "9"], 15.0),
            ([], None), (None, None), ("", None), ("1,5", None), ("x", None),
            (True, None), (False, None),
        ]
        for valor, esperado in casos:
            with self.subTest(valor=valor):
                self.assertEqual(numeros.num_percentual(valor, "PADRAO"),
                                 "PADRAO" if esperado is None else esperado)
                self.assertEqual(esquema._num(valor, "PADRAO"),
                                 "PADRAO" if esperado is None else esperado)
                self.assertEqual(cli._num(valor, "PADRAO"),
                                 "PADRAO" if esperado is None else esperado)


class F2Dominio(unittest.TestCase):
    def test_constantes_inalteradas(self):
        from motor import calibracoes, dominio, impressoras, recomendacoes, regras
        from ponte_slicer import cli

        self.assertEqual(dominio.BICOS, ("0.25", "0.4", "0.6"))
        self.assertEqual(dominio.MATERIAIS, ("PLA", "PLA+", "PETG"))
        self.assertIs(calibracoes.BICOS, dominio.BICOS)
        self.assertIs(calibracoes.MATERIAIS, dominio.MATERIAIS)
        self.assertIs(recomendacoes.BICOS, dominio.BICOS)
        self.assertIs(recomendacoes.MATERIAIS, dominio.MATERIAIS)
        self.assertIs(impressoras.BICOS_SUPORTADOS, dominio.BICOS)
        self.assertIs(regras._BICOS, dominio.BICOS)
        self.assertEqual(cli.BED_KEYS, dominio.BED_KEYS)
        self.assertEqual(set(dominio.BED_KEYS.values()), {
            "cool_plate_temp", "eng_plate_temp", "hot_plate_temp", "textured_plate_temp",
            "textured_cool_plate_temp", "supertack_plate_temp",
        })


class F2MigracaoD6(unittest.TestCase):
    def test_helper_de_expiracao_e_arquivo_continua_unico(self):
        from servidor import pendentes

        texto = Path(pendentes.__file__).read_text(encoding="utf-8")
        self.assertEqual(texto.count("def _expirar("), 1)
        self.assertGreaterEqual(texto.count("_expirar(obj, p)"), 3)
        self.assertIn("def _recuperar_interrompido(", texto)


class F2EscritaAtomica(unittest.TestCase):
    def test_formato_json_indent_newline_e_permissoes(self):
        from motor import ficheiro

        with tempfile.TemporaryDirectory(prefix="p3mf-f2-atomico-") as d:
            base = Path(d)
            obj = {"b": "çã\n", "a": [1, 2]}
            p2 = base / "indent2.json"
            p4 = base / "indent4.json"
            ficheiro.escrever_json_atomico(p2, obj, indent=2)
            ficheiro.escrever_json_atomico(p4, obj, indent=4)
            self.assertEqual(p2.read_text(encoding="utf-8"),
                             json.dumps(obj, ensure_ascii=False, indent=2) + "\n")
            self.assertEqual(p4.read_text(encoding="utf-8"),
                             json.dumps(obj, ensure_ascii=False, indent=4) + "\n")
            self.assertNotEqual(p2.read_bytes(), p4.read_bytes())
            p6 = base / "modo.txt"
            ficheiro.escrever_texto_atomico(p6, "a\r\nb\n", newline="", modo=0o600)
            self.assertEqual(p6.read_bytes(), b"a\r\nb\n")
            if os.name != "nt":
                self.assertEqual(p6.stat().st_mode & 0o777, 0o600)

    def test_wrappers_mantem_contrato_de_json(self):
        from motor import VERSAO, preparar
        from servidor import pendentes, sessao
        import json as _json

        with tempfile.TemporaryDirectory(prefix="p3mf-f2-wrappers-") as d:
            base = Path(d)
            obj = {"x": "ç", "n": 1}
            p = base / "prep.json"
            preparar._escrever_json(p, obj)
            self.assertEqual(p.read_text(encoding="utf-8"), _json.dumps(obj, ensure_ascii=False, indent=4) + "\n")
            pp = base / "pendente.json"
            pendentes._escrever(pp, obj)
            self.assertEqual(pp.read_text(encoding="utf-8"), _json.dumps(obj, ensure_ascii=False, indent=2) + "\n")
            env = patch.dict(os.environ, {"PREPARAR3MF_DADOS": str(base)})
            env.start()
            try:
                sp = sessao.escrever(1234, "token-teste")
                self.assertEqual(sp.read_text(encoding="utf-8"), _json.dumps(
                    {"schema": 1, "pid": os.getpid(), "porta": 1234, "token": "token-teste",
                     "iniciado_em": _json.loads(sp.read_text(encoding="utf-8"))["iniciado_em"],
                     "versao": VERSAO}, ensure_ascii=False) + "\n")
                if os.name != "nt":
                    self.assertEqual(sp.stat().st_mode & 0o777, 0o600)
            finally:
                env.stop()

    def test_falha_no_replace_preserva_original_e_limpa_temporario(self):
        from motor import ficheiro

        with tempfile.TemporaryDirectory(prefix="p3mf-f2-falha-") as d:
            p = Path(d) / "x.txt"
            p.write_text("original\n", encoding="utf-8")
            with patch.object(ficheiro.os, "replace", side_effect=OSError("falha simulada")):
                with self.assertRaises(OSError):
                    ficheiro.escrever_texto_atomico(p, "novo\n")
            self.assertEqual(p.read_text(encoding="utf-8"), "original\n")
            self.assertEqual([x.name for x in p.parent.iterdir() if ".tmp" in x.name], [])


if __name__ == "__main__":
    unittest.main()
