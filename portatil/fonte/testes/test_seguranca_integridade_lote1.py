"""Regressões do Lote 1: post_process, limites ZIP, SHA-256 e contenção de caminhos."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
import uuid
import zipfile
from pathlib import Path
from unittest.mock import patch

RAIZ = Path(__file__).resolve().parent.parent
FIX = RAIZ / "testes" / "fixtures"
sys.path.insert(0, str(RAIZ))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from ambiente import (  # noqa: E402
    confirmar, copiar_dados_base, slots_pla_anycubic, slots_vermelho_azul_anycubic,
)

from motor.erros import ErroPreparacao  # noqa: E402
from motor.preparar import _sha_file, aplicar, propor, validar  # noqa: E402
from ponte_slicer import cli  # noqa: E402


def _criar_3mf(caminho: Path, membros: dict[str, bytes]) -> None:
    with zipfile.ZipFile(caminho, "w", zipfile.ZIP_DEFLATED) as z:
        for nome, dados in membros.items():
            z.writestr(nome, dados)


def _reescrever_3mf(caminho: Path, novos: dict[str, bytes]) -> None:
    with zipfile.ZipFile(caminho) as z:
        itens = [(info, z.read(info)) for info in z.infolist()]
    existentes = {info.filename for info, _ in itens}
    with zipfile.ZipFile(caminho, "w", zipfile.ZIP_DEFLATED) as z:
        for info, dados in itens:
            z.writestr(info, novos.get(info.filename, dados))
        for nome, dados in novos.items():
            if nome not in existentes:
                z.writestr(nome, dados)


class ScriptsConfigTests(unittest.TestCase):
    def test_scripts_in_config_detecta_chave_json_escapada(self):
        # A chave JSON "post\u005fprocess" decodifica para post_process.
        self.assertTrue(cli._scripts_in_config(rb'{"post\u005fprocess": ["calc.exe"]}'))
        self.assertTrue(cli._scripts_in_config(b'{"POST_PROCESS": ["calc.exe"]}'))
        self.assertFalse(cli._scripts_in_config(b'{"post_process": []}'))
        self.assertTrue(cli._scripts_in_config(b'{"post_process": [1'))
        self.assertFalse(cli._scripts_in_config(b"<config><plate/></config>"))

    def test_3mf_com_post_process_escapado_e_bloqueado(self):
        with tempfile.TemporaryDirectory(prefix="p3mf-lote1-post-") as d:
            p = Path(d) / "escapado.3mf"
            _criar_3mf(p, {
                "Metadata/project_settings.config": rb'{"post\u005fprocess": ["calc.exe"]}',
            })
            with self.assertRaises(ErroPreparacao) as cm:
                cli.garantir_sem_scripts(p)
            self.assertEqual(cm.exception.codigo, "post-process-ativo")

    def test_3mf_normal_com_configuracoes_xml_nao_e_bloqueado(self):
        with tempfile.TemporaryDirectory(prefix="p3mf-lote1-normal-") as d:
            p = Path(d) / "normal.3mf"
            _criar_3mf(p, {
                "Metadata/project_settings.config": b'{"post_process": []}',
                "Metadata/model_settings.config": b'<config><object id="1"><part subtype="normal_part"/></object></config>',
                "Metadata/slice_info.config": b"<config/>",
                "Metadata/plate_1.png": b"\x89PNG\r\n\x1a\n\x00\x00",
            })
            cli.garantir_sem_scripts(p)  # não levanta

    def test_garantir_sem_scripts_aplica_limites_do_zip(self):
        with tempfile.TemporaryDirectory(prefix="p3mf-lote1-zip-") as d:
            p = Path(d) / "demasiadas.3mf"
            with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as z:
                for i in range(5001):
                    z.writestr(f"Metadata/f{i}.txt", b"x")
            with self.assertRaises(ErroPreparacao) as cm:
                cli.garantir_sem_scripts(p)
            self.assertEqual(cm.exception.codigo, "zip-demasiadas-entradas")


class PerfilSettingsTests(unittest.TestCase):
    def test_write_settings_remove_post_process_antes_de_serializar(self):
        with tempfile.TemporaryDirectory(prefix="p3mf-lote1-write-") as d:
            work = Path(d)
            configs = {
                "machine": {"name": "m", "post_process": ["calc.exe"], "machine_start_gcode": "G28"},
                "process": {"name": "p", "POST_PROCESS": "calc.exe", "layer_height": "0.2"},
                "filament": {"post_process": "x"},
            }
            fil = [{"name": "f", "post_process": ["calc.exe"], "filament_type": ["PLA"]}]
            args = cli._write_settings(work, configs, fil)
            self.assertIn("--load-settings", args)
            for nome in ("machine.json", "process.json", "filament_0.json"):
                dados = (work / nome).read_bytes()
                obj = json.loads(dados)
                self.assertFalse(any(str(k).casefold() == "post_process" for k in obj), nome)
                self.assertFalse(cli._scripts_in_config(dados), nome)

    def test_config_projeto_remove_post_process_dos_perfis_resolvidos(self):
        cfg_fil = {"name": "f", "post_process": ["calc.exe"], "filament_type": ["PLA"],
                   "default_filament_colour": ["#000000"]}
        configs = {
            "machine": {"name": "m", "post_process": ["calc.exe"], "nozzle_diameter": ["0.4"]},
            "process": {"name": "p", "post_process": "calc.exe", "layer_height": "0.2"},
            "filament": dict(cfg_fil),
        }
        with patch.object(cli, "_preset_configs", return_value=(configs, [dict(cfg_fil)])):
            cfg = cli._config_projeto(object(), "m", "p", ["f"])
        self.assertFalse(any(str(k).casefold() == "post_process" for k in cfg))


class ValidarHashEContencaoTests(unittest.TestCase):
    def _aplicar_3mf_em(self, tmp: Path):
        dados = tmp / "dados"
        copiar_dados_base(dados)
        with patch.dict(os.environ, {"PREPARAR3MF_DADOS": str(dados),
                                     "PREPARAR3MF_IGNORAR_SLICER": "1"}):
            plano = propor(str(FIX / "pintura-costuras-suportes.3mf"),
                           slots_vermelho_azul_anycubic(), "0.4", "equilibrado")
            p = tmp / "plano.json"
            p.write_text(json.dumps(plano, ensure_ascii=False), encoding="utf-8")
            app = aplicar(str(p), str(tmp / "saida"), confirmacao=confirmar(p))
        return plano, p, Path(app["arquivo_saida"]), dados

    def test_validar_plano_normal_rejeita_ficheiro_substituido_e_mantem_hash(self):
        with tempfile.TemporaryDirectory(prefix="p3mf-lote1-svc-") as d:
            dados = Path(d)
            copiar_dados_base(dados)
            with patch.dict(os.environ, {"PREPARAR3MF_DADOS": str(dados),
                                         "PREPARAR3MF_IGNORAR_SLICER": "1"}):
                from servidor import servico

                plano = propor(str(RAIZ / "amostras" / "cubo.stl"),
                               slots_pla_anycubic(indexados=True), "0.4", "funcional")
                p, _ = servico.salvar_plano(plano)
                pid = plano["plano_id"]
                app = servico.aplicar_plano(pid, True, _sha_file(p))
                saida = Path(app["resultado"]["arquivo_saida"])
                hash_original = app["resultado"]["arquivo_saida_sha256"]
                saida.write_bytes(b"conteudo-substituido")
                with self.assertRaises(ErroPreparacao) as cm:
                    servico.validar_plano(pid)
                self.assertEqual(cm.exception.codigo, "saida-alterada-desde-aplicar")
                plano_lido = servico.carregar_plano(pid)
                self.assertEqual(plano_lido["saida_3mf_sha256"], hash_original)
                self.assertNotIn("validacao", plano_lido)

    def test_validar_plano_rejeita_saida_fora_das_saidas(self):
        with tempfile.TemporaryDirectory(prefix="p3mf-lote1-svc-path-") as d:
            base = Path(d)
            dados = base / "dados"
            dados.mkdir()
            copiar_dados_base(dados)
            externo = base / "fora.3mf"
            externo.write_bytes(b"x")
            with patch.dict(os.environ, {"PREPARAR3MF_DADOS": str(dados),
                                         "PREPARAR3MF_IGNORAR_SLICER": "1"}):
                from servidor import servico

                plano = propor(str(RAIZ / "amostras" / "cubo.stl"),
                               slots_pla_anycubic(indexados=True), "0.4", "funcional")
                plano["saida_3mf"] = str(externo)
                plano["saida_3mf_sha256"] = _sha_file(externo)
                servico.salvar_plano(plano)
                pid = plano["plano_id"]
                with self.assertRaises(ErroPreparacao) as cm:
                    servico.validar_plano(pid)
                self.assertEqual(cm.exception.codigo, "saida-fora-das-saidas")
                self.assertFalse((dados / "validacoes" / pid).exists())

    def test_validar_rejeita_hash_registado_diferente_sem_reescrever(self):
        with tempfile.TemporaryDirectory(prefix="p3mf-lote1-hash-") as d:
            tmp = Path(d)
            plano, p, saida, dados = self._aplicar_3mf_em(tmp)
            with patch.dict(os.environ, {"PREPARAR3MF_DADOS": str(dados),
                                         "PREPARAR3MF_IGNORAR_SLICER": "1"}):
                plano["saida_3mf_sha256"] = "0" * 64
                p.write_text(json.dumps(plano, ensure_ascii=False), encoding="utf-8")
                res = validar(str(p), str(saida), str(tmp / "validacao_hash"))
                self.assertFalse(res["valido"])
                self.assertFalse(res["estrutural"]["ok"])
                self.assertTrue(any("SHA-256" in e for e in res["estrutural"]["erros"]))
                self.assertFalse(res["fatiamento"]["ok"])
                self.assertEqual(_sha_file(saida), res["arquivo_saida_sha256"])

    def test_validar_rejeita_membros_extra_e_config_divergente(self):
        with tempfile.TemporaryDirectory(prefix="p3mf-lote1-extras-") as d:
            tmp = Path(d)
            _, p, saida, dados = self._aplicar_3mf_em(tmp)
            with patch.dict(os.environ, {"PREPARAR3MF_DADOS": str(dados),
                                         "PREPARAR3MF_IGNORAR_SLICER": "1"}):
                _reescrever_3mf(saida, {"Metadata/extra_nao_previsto.json": b'{"x": 1}'})
                res = validar(str(p), str(saida), str(tmp / "validacao_extras"))
                self.assertFalse(res["estrutural"]["ok"])
                self.assertTrue(any("membros não previstos" in e
                                    for e in res["estrutural"]["erros"]))

        with tempfile.TemporaryDirectory(prefix="p3mf-lote1-config-") as d:
            tmp = Path(d)
            _, p, saida, dados = self._aplicar_3mf_em(tmp)
            with patch.dict(os.environ, {"PREPARAR3MF_DADOS": str(dados),
                                         "PREPARAR3MF_IGNORAR_SLICER": "1"}):
                with zipfile.ZipFile(saida) as z:
                    cfg = json.loads(z.read("Metadata/project_settings.config"))
                cfg["chave_divergente"] = "1"
                _reescrever_3mf(saida, {
                    "Metadata/project_settings.config": json.dumps(cfg, ensure_ascii=False).encode("utf-8"),
                })
                res = validar(str(p), str(saida), str(tmp / "validacao_config"))
                self.assertFalse(res["estrutural"]["ok"])
                self.assertTrue(any("project_settings.config" in e
                                    for e in res["estrutural"]["erros"]))

    def test_validar_plano_legado_sem_lista_de_membros_nao_quebra(self):
        with tempfile.TemporaryDirectory(prefix="p3mf-lote1-legado-") as d:
            tmp = Path(d)
            plano, p, saida, dados = self._aplicar_3mf_em(tmp)
            with patch.dict(os.environ, {"PREPARAR3MF_DADOS": str(dados),
                                         "PREPARAR3MF_IGNORAR_SLICER": "1"}):
                plano["_interno"].pop("membros_protegidos", None)
                p.write_text(json.dumps(plano, ensure_ascii=False), encoding="utf-8")
                res = validar(str(p), str(saida), str(tmp / "validacao_legado"))
                self.assertTrue(res["estrutural"]["ok"], res["estrutural"]["erros"])
                self.assertFalse(res["estrutural"].get("membros_protegidos_verificados", True))


class DivisaoHashEContencaoTests(unittest.TestCase):
    def _escrever_plano(self, dados: Path, plano: dict) -> None:
        (dados / "divisoes").mkdir(parents=True, exist_ok=True)
        (dados / "divisoes" / f"{plano['divisao_id']}.json").write_text(
            json.dumps(plano, ensure_ascii=False), encoding="utf-8")

    def test_validar_divisao_rejeita_arquivo_alterado_sem_reescrever_hash(self):
        with tempfile.TemporaryDirectory(prefix="p3mf-lote1-div-hash-") as d:
            dados = Path(d)
            copiar_dados_base(dados)
            did = str(uuid.uuid4())
            pasta = dados / "saidas" / did / "parte_1"
            pasta.mkdir(parents=True)
            saida = pasta / "parte.3mf"
            saida.write_bytes(b"conteudo-substituido")
            pp = pasta / "plano_parte.json"
            pp.write_text("{}", encoding="utf-8")
            rel = pasta.parent / "relatorio.json"
            rel.write_text("{}", encoding="utf-8")
            plano = {
                "schema": 2, "tipo": "divisao", "divisao_id": did, "estado": "aplicado",
                "resultado_confirmado": {"resumo": {}},
                "relatorio": str(rel),
                "partes": [{
                    "indice": 1, "arquivo_3mf": str(saida), "plano_parte": str(pp),
                    "arquivo_3mf_sha256": "0" * 64, "validacao": {"valido": True},
                }],
            }
            self._escrever_plano(dados, plano)
            with patch.dict(os.environ, {"PREPARAR3MF_DADOS": str(dados)}):
                from servidor import divisao as svc_div

                with self.assertRaises(ErroPreparacao) as cm:
                    svc_div.validar_divisao({"divisao_id": did})
                self.assertEqual(cm.exception.codigo, "saida-alterada-desde-aplicar")
                lido = json.loads((dados / "divisoes" / f"{did}.json").read_text(encoding="utf-8"))
                self.assertEqual(lido["partes"][0]["arquivo_3mf_sha256"], "0" * 64)
                self.assertFalse((dados / "saidas" / did / "validacoes").exists())

    def test_validacao_e_abertura_recusam_caminhos_fora_das_saidas(self):
        with tempfile.TemporaryDirectory(prefix="p3mf-lote1-div-path-") as d:
            base = Path(d)
            dados = base / "dados"
            dados.mkdir()
            copiar_dados_base(dados)
            fora = base / "fora"
            fora.mkdir()
            with patch.dict(os.environ, {"PREPARAR3MF_DADOS": str(dados)}):
                from servidor import divisao as svc_div

                def criar(campo: str):
                    did = str(uuid.uuid4())
                    pasta = dados / "saidas" / did / "parte_1"
                    pasta.mkdir(parents=True)
                    saida = pasta / "parte.3mf"
                    saida.write_bytes(b"3mf")
                    pp = pasta / "plano_parte.json"
                    pp.write_text("{}", encoding="utf-8")
                    rel = dados / "saidas" / did / "relatorio.json"
                    rel.write_text("{}", encoding="utf-8")
                    if campo == "arquivo_3mf":
                        externo = fora / "externo.3mf"
                        externo.write_bytes(b"x")
                        saida_ref = externo
                    else:
                        saida_ref = saida
                    if campo == "plano_parte":
                        externo = fora / "externo_plano.json"
                        externo.write_text("{}", encoding="utf-8")
                        pp_ref = externo
                    else:
                        pp_ref = pp
                    if campo == "relatorio":
                        externo = fora / "externo_rel.json"
                        externo.write_text("{}", encoding="utf-8")
                        rel_ref = externo
                    else:
                        rel_ref = rel
                    plano = {
                        "schema": 2, "tipo": "divisao", "divisao_id": did, "estado": "aplicado",
                        "resultado_confirmado": {"resumo": {}}, "relatorio": str(rel_ref),
                        "partes": [{
                            "indice": 1, "arquivo_3mf": str(saida_ref), "plano_parte": str(pp_ref),
                            "arquivo_3mf_sha256": _sha_file(saida_ref),
                            "validacao": {"valido": True},
                        }],
                    }
                    self._escrever_plano(dados, plano)
                    return did

                for campo in ("arquivo_3mf", "plano_parte", "relatorio"):
                    with self.subTest(funcao="validar_divisao", campo=campo):
                        did = criar(campo)
                        with self.assertRaises(ErroPreparacao) as cm:
                            svc_div.validar_divisao({"divisao_id": did})
                        self.assertEqual(cm.exception.codigo, "caminho-fora-das-saidas")
                        self.assertFalse((dados / "saidas" / did / "validacoes").exists())
                    with self.subTest(funcao="abrir_parte", campo=campo):
                        did = criar(campo)
                        with self.assertRaises(ErroPreparacao) as cm:
                            svc_div.abrir_parte({"divisao_id": did, "parte": 1})
                        self.assertEqual(cm.exception.codigo, "caminho-fora-das-saidas")


if __name__ == "__main__":
    unittest.main(verbosity=2)
