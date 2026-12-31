"""Regressões do Lote 2A: marca/referência, catálogo, OPC e cores dos slicers."""

from __future__ import annotations

import json
import os
import shutil
import struct
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from ambiente import preparar_ambiente  # noqa: E402

preparar_ambiente("p3mf-lote2a-")

from motor.erros import ErroPreparacao  # noqa: E402
from ponte_slicer import catalogo, cli, orca_opc  # noqa: E402
from ponte_slicer.catalogo import PresetStore  # noqa: E402
from servidor import cores_slicer  # noqa: E402


def _3mf_com_config(path: Path, config: dict) -> Path:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("Metadata/project_settings.config", json.dumps(config, ensure_ascii=False))
    return path


class MarcaDo3MFTests(unittest.TestCase):
    def test_reconhece_todas_as_marcas_e_orca_vendor(self):
        casos = {
            "anycubic": {"printer_settings_id": "Anycubic Kobra S1 Max 0.4 nozzle"},
            "bambu": {"printer_settings_id": "Bambu Lab P1S 0.4 nozzle"},
            "creality": {
                "printer_settings_id": "Creality K2 Plus 0.4 nozzle",
                "printer_vendor": "OrcaSlicer",
            },
            "prusa": {
                "printer_settings_id": "Prusa MK4 0.4 nozzle",
                "printer_model": "Prusa MK4",
                "printer_vendor": "OrcaSlicer",
            },
            "elegoo": {
                "printer_settings_id": "Elegoo Centauri Carbon 0.4 nozzle",
                "printer_vendor": "OrcaSlicer",
            },
            "voron": {
                "printer_settings_id": "Voron 2.4 350 0.4 nozzle",
                "printer_model": "Voron 2.4 350",
                "printer_vendor": "OrcaSlicer",
            },
        }
        with tempfile.TemporaryDirectory(prefix="p3mf-lote2a-marca-") as d:
            tmp = Path(d)
            for esperado, cfg in casos.items():
                with self.subTest(marca=esperado):
                    p = _3mf_com_config(tmp / f"{esperado}.3mf", cfg)
                    self.assertEqual(cli._marca_do_3mf(p), esperado)

    def test_vendor_e_lista_de_identidade(self):
        with tempfile.TemporaryDirectory(prefix="p3mf-lote2a-vendor-") as d:
            tmp = Path(d)
            p = _3mf_com_config(tmp / "vendor-anycubic.3mf", {
                "printer_settings_id": "Generica 0.4 nozzle",
                "printer_model": "Generica",
                "printer_vendor": "Anycubic",
            })
            self.assertEqual(cli._marca_do_3mf(p), "anycubic")
            p = _3mf_com_config(tmp / "vendor-bbl.3mf", {
                "printer_settings_id": ["Generica 0.4 nozzle"],
                "printer_model": "Generica",
                "printer_vendor": "BBL",
            })
            self.assertEqual(cli._marca_do_3mf(p), "bambu")

    def test_marca_desconhecida_ou_apenas_orca_devolve_none(self):
        with tempfile.TemporaryDirectory(prefix="p3mf-lote2a-desconhecida-") as d:
            tmp = Path(d)
            for nome, cfg in (
                ("desconhecida.3mf", {
                    "printer_settings_id": "Mystery 0.4 nozzle",
                    "printer_model": "Mystery",
                    "printer_vendor": "Acme",
                }),
                ("orca-sem-fabricante.3mf", {
                    "printer_settings_id": "Custom Printer 0.4 nozzle",
                    "printer_model": "Custom Printer",
                    "printer_vendor": "OrcaSlicer",
                }),
            ):
                with self.subTest(ficheiro=nome):
                    self.assertIsNone(cli._marca_do_3mf(_3mf_com_config(tmp / nome, cfg)))

    def test_fixtures_reais_mantem_deteccao_anterior(self):
        self.assertEqual(cli._marca_do_3mf(RAIZ / "amostras" / "bambu-multicor-pintado.3mf"), "bambu")
        self.assertEqual(
            cli._marca_do_3mf(RAIZ / "testes" / "fixtures" / "pintura-costuras-suportes.3mf"),
            "anycubic",
        )


class MarcaIndeterminadaFalhaFechadoTests(unittest.TestCase):
    def _sem_marca(self, tmp: Path) -> Path:
        return _3mf_com_config(tmp / "sem-marca.3mf", {
            "printer_settings_id": "Mystery 0.4 nozzle",
            "printer_model": "Mystery",
            "printer_vendor": "Acme",
        })

    def test_fatiar_teste_falha_sem_marca_explicita(self):
        with tempfile.TemporaryDirectory(prefix="p3mf-lote2a-fatiar-") as d:
            tmp = Path(d)
            p = self._sem_marca(tmp)
            with patch.dict(os.environ, {"PREPARAR3MF_IGNORAR_SLICER": "1"}):
                with self.assertRaises(ErroPreparacao) as cm:
                    cli.fatiar_teste(p, tmp / "out", output_name="teste")
            self.assertEqual(cm.exception.codigo, "marca-indeterminada")

    def test_abrir_no_slicer_falha_sem_marca_explicita(self):
        with tempfile.TemporaryDirectory(prefix="p3mf-lote2a-abrir-") as d:
            tmp = Path(d)
            p = self._sem_marca(tmp)
            with patch.dict(os.environ, {"PREPARAR3MF_IGNORAR_SLICER": "1"}):
                with self.assertRaises(ErroPreparacao) as cm:
                    cli.abrir_no_slicer(p)
            self.assertEqual(cm.exception.codigo, "marca-indeterminada")

    def test_marca_explicita_continua_a_ser_respeitada(self):
        with tempfile.TemporaryDirectory(prefix="p3mf-lote2a-explicita-") as d:
            tmp = Path(d)
            p = self._sem_marca(tmp)
            with patch.dict(os.environ, {"PREPARAR3MF_IGNORAR_SLICER": "1"}):
                with self.assertRaises(ErroPreparacao) as cm:
                    cli.abrir_no_slicer(p, marca="anycubic")
            self.assertEqual(cm.exception.codigo, "slicer-ausente")


def _recursos_com_referencia(tmp: Path, estado: str) -> Path:
    recursos = tmp / "recursos"
    pasta = recursos / "projetos-referencia"
    pasta.mkdir(parents=True)
    ref = pasta / cli._REFERENCIA_3MF
    if estado == "ausente":
        pass
    elif estado == "corrompida":
        ref.write_bytes(b"isto nao e um zip")
    elif estado == "vazia":
        _3mf_com_config(ref, {})
    elif estado == "sem-config":
        with zipfile.ZipFile(ref, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("3D/3dmodel.model", "x")
    else:
        shutil.copy2(RAIZ / "recursos" / "projetos-referencia" / cli._REFERENCIA_3MF, ref)
    return recursos


def _preset_configs_minimos():
    configs = {
        "machine": {"name": "m", "nozzle_diameter": ["0.4"]},
        "process": {"name": "p", "layer_height": "0.2"},
        "filament": {"name": "f", "filament_type": ["PLA"]},
    }
    fil_cfgs = [{
        "name": "f", "filament_type": ["PLA"], "default_filament_colour": ["#000000"],
    }]
    return configs, fil_cfgs


class ReferenciaObrigatoriaTests(unittest.TestCase):
    def test_config_projeto_falha_ausente_corrompida_ou_vazia(self):
        for estado in ("ausente", "corrompida", "vazia", "sem-config"):
            with self.subTest(estado=estado), tempfile.TemporaryDirectory(prefix="p3mf-lote2a-ref-") as d:
                recursos = _recursos_com_referencia(Path(d), estado)
                with patch.object(cli, "recursos_dir", return_value=recursos), \
                        patch.object(cli, "_preset_configs", return_value=_preset_configs_minimos()):
                    with self.assertRaises(ErroPreparacao) as cm:
                        cli._config_projeto(object(), "m", "p", ["f"])
                esperado = "referencia-ausente" if estado == "ausente" else "referencia-invalida"
                self.assertEqual(cm.exception.codigo, esperado)

    def test_escrever_projeto_sem_modelo_falha_com_referencia_ausente_ou_corrompida(self):
        for estado in ("ausente", "corrompida", "vazia", "sem-config"):
            with self.subTest(estado=estado), tempfile.TemporaryDirectory(prefix="p3mf-lote2a-escrever-") as d:
                tmp = Path(d)
                recursos = _recursos_com_referencia(tmp, estado)
                destino = tmp / "saida.3mf"
                with patch.object(cli, "recursos_dir", return_value=recursos):
                    with self.assertRaises(ErroPreparacao) as cm:
                        cli._escrever_projeto_puro_sem_cli(destino, None, {"printer_settings_id": "m"})
                esperado = "referencia-ausente" if estado == "ausente" else "referencia-invalida"
                self.assertEqual(cm.exception.codigo, esperado)
                self.assertFalse(destino.exists())

    def test_gerar_projeto_oficial_sem_slicer_falha_com_referencia_ousada(self):
        with tempfile.TemporaryDirectory(prefix="p3mf-lote2a-gerar-") as d:
            tmp = Path(d)
            recursos = _recursos_com_referencia(tmp, "corrompida")
            with patch.dict(os.environ, {"PREPARAR3MF_IGNORAR_SLICER": "1"}), \
                    patch.object(cli, "recursos_dir", return_value=recursos), \
                    patch.object(cli, "_preset_configs", return_value=_preset_configs_minimos()):
                with self.assertRaises(ErroPreparacao) as cm:
                    cli.gerar_projeto_oficial(
                        "Anycubic Kobra S1 Max 0.4 nozzle",
                        "0.20mm Standard @Anycubic Kobra S1 Max 0.4 nozzle",
                        ["Anycubic PLA @Anycubic Kobra S1 Max 0.4 nozzle"],
                        output_dir=tmp / "out", output_name="referencia",
                    )
            self.assertEqual(cm.exception.codigo, "referencia-invalida")


def _escrever_json(path: Path, obj: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")


def _instalar_bambu_sintetica(raiz: Path, include_maquina: list[str], templates: dict | None = None) -> Path:
    base = raiz / "system" / "BBL"
    maquina = "Bambu Lab Test 0.4 nozzle"
    _escrever_json(base / "machine" / "base_machine.json", {
        "type": "machine", "name": "base_machine", "instantiation": "false",
        "nozzle_diameter": ["0.4"], "printable_height": "100",
        "max_layer_height": ["0.4"], "min_layer_height": ["0.04"],
        "machine_start_gcode": "",
    })
    for nome, obj in (templates or {}).items():
        _escrever_json(base / "machine" / f"{nome}.json", obj)
    _escrever_json(base / "machine" / f"{maquina}.json", {
        "type": "machine", "name": maquina, "inherits": "base_machine",
        "instantiation": "true", "include": include_maquina,
        "printer_model": "Bambu Lab Test", "printer_variant": "0.4",
        "default_filament_profile": ["Bambu PLA Basic @BBL Test"],
        "default_print_profile": "0.20mm Standard @BBL Test 0.4 nozzle",
    })
    _escrever_json(base / "process" / "base_process.json", {
        "type": "process", "name": "base_process", "instantiation": "false",
        "layer_height": "0.2", "compatible_printers": [maquina],
    })
    _escrever_json(base / "process" / "processo.json", {
        "type": "process", "name": "0.20mm Standard @BBL Test 0.4 nozzle",
        "inherits": "base_process", "instantiation": "true", "compatible_printers": [maquina],
    })
    _escrever_json(base / "filament" / "base_filament.json", {
        "type": "filament", "name": "base_filament", "instantiation": "false",
        "nozzle_temperature": ["220"], "textured_plate_temp": ["65"],
    })
    _escrever_json(base / "filament" / "filamento.json", {
        "type": "filament", "name": "Bambu PLA Basic @BBL Test",
        "inherits": "base_filament", "instantiation": "true",
        "filament_type": ["PLA"], "compatible_printers": [maquina],
    })
    exe = raiz / "bambu-studio.exe"
    exe.write_bytes(b"fake")
    return exe


class IncludeCatalogoTests(unittest.TestCase):
    def _store_bambu(self, raiz: Path, exe: Path) -> PresetStore:
        env = {
            "PREPARAR3MF_BAMBU_DATA": str(raiz),
            "PREPARAR3MF_BAMBU_EXE": str(exe),
        }
        with patch.dict(os.environ, env, clear=False):
            os.environ.pop("PREPARAR3MF_IGNORAR_SLICER", None)
            return PresetStore("bambu")

    def test_include_inexistente_falha_fechado(self):
        with tempfile.TemporaryDirectory(prefix="p3mf-lote2a-inc-miss-") as d:
            raiz = Path(d)
            exe = _instalar_bambu_sintetica(raiz, ["template-inexistente"])
            store = self._store_bambu(raiz, exe)
            with self.assertRaises(LookupError) as cm:
                store.resolve("machine", "Bambu Lab Test 0.4 nozzle")
            self.assertIn("inclui", str(cm.exception).lower())

    def test_include_em_ciclo_falha_fechado(self):
        with tempfile.TemporaryDirectory(prefix="p3mf-lote2a-inc-ciclo-") as d:
            raiz = Path(d)
            templates = {
                "inc_a": {
                    "type": "machine", "name": "inc_a", "instantiation": "false",
                    "include": ["inc_b"], "machine_start_gcode": ";A",
                },
                "inc_b": {
                    "type": "machine", "name": "inc_b", "instantiation": "false",
                    "include": ["inc_a"], "machine_start_gcode": ";B",
                },
            }
            exe = _instalar_bambu_sintetica(raiz, ["inc_a"], templates)
            store = self._store_bambu(raiz, exe)
            with self.assertRaises(ValueError) as cm:
                store.resolve("machine", "Bambu Lab Test 0.4 nozzle")
            self.assertIn("include", str(cm.exception).lower())


class ConfCatalogoTests(unittest.TestCase):
    def _data_com_conf(self, tmp: Path, texto: str | None) -> tuple[Path, Path]:
        data = tmp / "data"
        (data / "system").mkdir(parents=True)
        if texto is not None:
            (data / "AnycubicSlicerNext.conf").write_text(texto, encoding="utf-8")
        exe = tmp / "fake-slicer.exe"
        exe.write_bytes(b"fake")
        return data, exe

    def _store_anycubic(self, data: Path, exe: Path) -> PresetStore:
        env = {
            "ANYCUBIC_SLICER_DATA": str(data),
            "PREPARAR3MF_SLICER_EXE": str(exe),
        }
        with patch.dict(os.environ, env, clear=False):
            os.environ.pop("PREPARAR3MF_IGNORAR_SLICER", None)
            return PresetStore("anycubic")

    def test_conf_com_lixo_depois_do_json_e_lido_com_raw_decode(self):
        with tempfile.TemporaryDirectory(prefix="p3mf-lote2a-conf-lixo-") as d:
            tmp = Path(d)
            texto = (
                '{\n  "app": {"version": "9.9.9", "preset_folder": "custom"}\n}\n'
                '# MD5 checksum ABC\nlixo extra depois do JSON\n{"outro": 1}\n'
            )
            data, exe = self._data_com_conf(tmp, texto)
            conf = catalogo._ler_conf(data, "AnycubicSlicerNext.conf")
            self.assertEqual(conf["app"]["version"], "9.9.9")
            self.assertEqual(conf["app"]["preset_folder"], "custom")
            store = self._store_anycubic(data, exe)
            self.assertEqual(store.erro_carga, "")
            self.assertEqual(store.conf["app"]["version"], "9.9.9")
            self.assertEqual(store.user_folder, "custom")

    def test_conf_corrompido_regista_erro_sem_quebrar_arranque(self):
        with tempfile.TemporaryDirectory(prefix="p3mf-lote2a-conf-mau-") as d:
            tmp = Path(d)
            data, exe = self._data_com_conf(tmp, "{isto nao e json\n# MD5\n")
            with self.assertRaises(ValueError):
                catalogo._ler_conf(data, "AnycubicSlicerNext.conf")
            store = self._store_anycubic(data, exe)
            self.assertEqual(store.conf, {})
            self.assertTrue(store.erro_carga)

    def test_conf_ausente_nao_e_erro(self):
        with tempfile.TemporaryDirectory(prefix="p3mf-lote2a-conf-falta-") as d:
            tmp = Path(d)
            data, exe = self._data_com_conf(tmp, None)
            self.assertEqual(catalogo._ler_conf(data, "AnycubicSlicerNext.conf"), {})
            store = self._store_anycubic(data, exe)
            self.assertEqual(store.conf, {})
            self.assertEqual(store.erro_carga, "")

    def test_orca_sem_conf_nome_nao_e_erro(self):
        with tempfile.TemporaryDirectory(prefix="p3mf-lote2a-conf-orca-") as d:
            data = Path(d)
            self.assertEqual(catalogo._ler_conf(data, ""), {})


_CHAVES = (
    ("layer_height", 1),
    ("printer_model", 3),
    ("nozzle_diameter", 0x4001),
    ("filament_type", 0x4003),
)
_INDICE = {nome: i for i, (nome, _) in enumerate(_CHAVES)}
_TIPO = dict(_CHAVES)


def _s(texto: str) -> bytes:
    bruto = texto.encode("utf-8")
    return struct.pack("<Q", len(bruto)) + bruto


def _valor(tipo: int, valor) -> bytes:
    if tipo == 1:
        return struct.pack("<d", float(valor))
    if tipo == 3:
        return _s(str(valor))
    if tipo == 0x4001:
        return struct.pack("<Q", len(valor)) + b"".join(struct.pack("<d", float(x)) for x in valor)
    if tipo == 0x4003:
        return struct.pack("<Q", len(valor)) + b"".join(_s(str(x)) for x in valor)
    raise AssertionError(tipo)


def _registo(nome: str, caminho: str, opcoes: dict, inherits: str = "", visivel: bool = True) -> bytes:
    corpo = _s(nome) + _s(caminho) + struct.pack("<I", len(opcoes))
    for chave, valor in opcoes.items():
        corpo += struct.pack("<H", _INDICE[chave]) + _valor(_TIPO[chave], valor)
    corpo += _s(inherits) + struct.pack("<Q", 0) + _s("") + _s("true" if visivel else "false")
    return corpo


def _pacote(destino: Path, registos: list[bytes], versao: int = 2) -> None:
    corpo = struct.pack("<I", 2) + _s("Creality") + _s("2.5.5")
    corpo += struct.pack("<Q", len(_CHAVES)) + b"".join(_s(nome) for nome, _ in _CHAVES)
    corpo += struct.pack("<Q", len(_CHAVES))
    corpo += struct.pack("<" + "H" * len(_CHAVES), *(_tipo for _, _tipo in _CHAVES))
    corpo += struct.pack("<Q", 0)
    corpo += b"".join(registos)
    destino.write_bytes(b"ZCRO" + struct.pack("<IQI", versao, len(corpo), 0) + corpo)


class CatalogoOPCFailClosedTests(unittest.TestCase):
    def test_pacote_sem_registos_falha_fechado(self):
        with tempfile.TemporaryDirectory(prefix="p3mf-lote2a-opc-vazio-") as d:
            raiz = Path(d)
            _pacote(raiz / "Creality.opc", [])
            with self.assertRaises(orca_opc.ErroOPC) as cm:
                orca_opc.perfis_orca(raiz, "Creality")
            self.assertIn("registos", str(cm.exception).lower())

    def test_caminhos_com_case_diferente_falham_fechado(self):
        with tempfile.TemporaryDirectory(prefix="p3mf-lote2a-opc-case-") as d:
            raiz = Path(d)
            _pacote(raiz / "Creality.opc", [_registo(
                "Marca Teste 0.4 nozzle", "Machine/Marca Teste 0.4 nozzle.json",
                {"printer_model": "Marca Teste", "nozzle_diameter": [0.4]},
            )])
            with self.assertRaises(orca_opc.ErroOPC):
                orca_opc.perfis_orca(raiz, "Creality")

    def test_registo_invalido_falha_fechado(self):
        with tempfile.TemporaryDirectory(prefix="p3mf-lote2a-opc-mau-") as d:
            raiz = Path(d)
            valido = _registo(
                "Marca Teste 0.4 nozzle", "machine/Marca Teste 0.4 nozzle.json",
                {"printer_model": "Marca Teste", "nozzle_diameter": [0.4]},
            )
            _pacote(raiz / "Creality.opc", [valido[:-6]])
            with self.assertRaises(orca_opc.ErroOPC):
                orca_opc.PacoteOPC(raiz / "Creality.opc")

    def test_pacote_sem_impressoras_falha_fechado(self):
        with tempfile.TemporaryDirectory(prefix="p3mf-lote2a-opc-sem-maq-") as d:
            raiz = Path(d)
            _pacote(raiz / "Creality.opc", [
                _registo("proc_teste", "process/proc_teste.json", {"layer_height": 0.2}),
                _registo("fil_teste", "filament/fil_teste.json", {"filament_type": ["PLA"]}),
            ])
            with self.assertRaises(orca_opc.ErroOPC):
                orca_opc.perfis_orca(raiz, "Creality")

    def test_pacote_so_com_impressoras_falha_fechado(self):
        with tempfile.TemporaryDirectory(prefix="p3mf-lote2a-opc-incompleto-") as d:
            raiz = Path(d)
            _pacote(raiz / "Creality.opc", [_registo(
                "Marca Teste 0.4 nozzle", "machine/Marca Teste 0.4 nozzle.json",
                {"printer_model": "Marca Teste", "nozzle_diameter": [0.4]},
            )])
            with self.assertRaises(orca_opc.ErroOPC):
                orca_opc.perfis_orca(raiz, "Creality")

    def test_store_orca_com_pacote_vazio_regista_erro_carga(self):
        with tempfile.TemporaryDirectory(prefix="p3mf-lote2a-opc-store-") as d:
            raiz = Path(d)
            perfis = raiz / "profiles"
            perfis.mkdir()
            _pacote(perfis / "Creality.opc", [])
            exe = raiz / "OrcaSlicer.exe"
            exe.write_bytes(b"fake")
            env = {
                "PREPARAR3MF_ORCA_PROFILES": str(perfis),
                "PREPARAR3MF_CREALITY_EXE": str(exe),
            }
            with patch.dict(os.environ, env, clear=False):
                os.environ.pop("PREPARAR3MF_IGNORAR_SLICER", None)
                store = PresetStore("creality")
            self.assertTrue(store.erro_carga)
            self.assertEqual(sum(len(v) for v in store.presets.values()), 0)


def _conf_cores(tmp: Path, nome: str, obj: dict) -> Path:
    p = tmp / nome
    p.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n# MD5 checksum ABC\n", encoding="utf-8")
    return p


class CoresPresetExatoTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="p3mf-lote2a-cores-")
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)

    def test_anycubic_nao_confunde_kobra_s1_com_s1_max_nem_bicos(self):
        conf = _conf_cores(self.tmp, "AnycubicSlicerNext.conf", {"anycubic_presets": [
            {"machine": "Anycubic Kobra S1 Max 0.4 nozzle", "filament_colors": "#111111"},
            {"machine": "Anycubic Kobra S1 0.4 nozzle", "filament_colors": "#222222"},
            {"machine": "Anycubic Kobra S1 Max 0.25 nozzle", "filament_colors": "#333333"},
            {"machine": "Anycubic Kobra S1 Max 0.6 nozzle", "filament_colors": "#444444"},
        ]})
        s1 = cores_slicer.ler_cores_slicer(impressora="Anycubic Kobra S1", bico="0.4", conf_path=conf)
        self.assertTrue(s1["disponivel"], s1)
        self.assertEqual(s1["maquina"], "Anycubic Kobra S1 0.4 nozzle")
        self.assertEqual([s["cor"] for s in s1["slots"]], ["#222222"])
        maxi = cores_slicer.ler_cores_slicer(impressora="Anycubic Kobra S1 Max", bico="0.4", conf_path=conf)
        self.assertEqual(maxi["maquina"], "Anycubic Kobra S1 Max 0.4 nozzle")
        self.assertEqual([s["cor"] for s in maxi["slots"]], ["#111111"])
        b025 = cores_slicer.ler_cores_slicer(impressora="Anycubic Kobra S1 Max", bico="0.25", conf_path=conf)
        self.assertEqual([s["cor"] for s in b025["slots"]], ["#333333"])
        b06 = cores_slicer.ler_cores_slicer(impressora="Anycubic Kobra S1 Max", bico="0.6", conf_path=conf)
        self.assertEqual([s["cor"] for s in b06["slots"]], ["#444444"])
        # Bico pedido diferente não pode cair no fallback para outro bico.
        outro = cores_slicer.ler_cores_slicer(impressora="Anycubic Kobra S1 Max", bico="0.5", conf_path=conf)
        self.assertFalse(outro["disponivel"], outro)
        self.assertEqual(outro["slots"], [])

    def test_bambu_presets_dict_valida_machine_e_bico(self):
        mini = _conf_cores(self.tmp, "BambuMini.conf", {"presets": {
            "machine": "Bambu Lab A1 mini 0.4 nozzle",
            "filament_colors": "#aaaaaa",
        }})
        r = cores_slicer.ler_cores_slicer(
            impressora="Bambu Lab A1", bico="0.4", marca="bambu", conf_path=mini)
        self.assertFalse(r["disponivel"], r)
        self.assertEqual(r["slots"], [])
        ok = cores_slicer.ler_cores_slicer(
            impressora="Bambu Lab A1 mini", bico="0.4", marca="bambu", conf_path=mini)
        self.assertTrue(ok["disponivel"], ok)
        self.assertEqual([s["cor"] for s in ok["slots"]], ["#aaaaaa"])
        bico_errado = cores_slicer.ler_cores_slicer(
            impressora="Bambu Lab A1 mini", bico="0.6", marca="bambu", conf_path=mini)
        self.assertFalse(bico_errado["disponivel"], bico_errado)
        self.assertEqual(bico_errado["slots"], [])

    def test_bambu_lista_exige_correspondencia_exata(self):
        conf = _conf_cores(self.tmp, "BambuLista.conf", {"bambu_presets": [
            {"machine": "Bambu Lab A1 0.4 nozzle", "filament_colors": "#123456"},
            {"machine": "Bambu Lab A1 mini 0.4 nozzle", "filament_colors": "#654321"},
            {"machine": "Bambu Lab A1 0.6 nozzle", "filament_colors": "#999999"},
        ]})
        a1 = cores_slicer.ler_cores_slicer(
            impressora="Bambu Lab A1", bico="0.4", marca="bambu", conf_path=conf)
        self.assertEqual([s["cor"] for s in a1["slots"]], ["#123456"])
        mini = cores_slicer.ler_cores_slicer(
            impressora="Bambu Lab A1 mini", bico="0.4", marca="bambu", conf_path=conf)
        self.assertEqual([s["cor"] for s in mini["slots"]], ["#654321"])
        a1_06 = cores_slicer.ler_cores_slicer(
            impressora="Bambu Lab A1", bico="0.6", marca="bambu", conf_path=conf)
        self.assertEqual([s["cor"] for s in a1_06["slots"]], ["#999999"])
        sem = cores_slicer.ler_cores_slicer(
            impressora="Bambu Lab A1", bico="0.5", marca="bambu", conf_path=conf)
        self.assertFalse(sem["disponivel"], sem)
        self.assertEqual(sem["slots"], [])

    def test_impressora_ausente_ou_sem_bico_nao_escolhe_outra_maquina(self):
        conf = _conf_cores(self.tmp, "AnycubicSemBico.conf", {"anycubic_presets": [
            {"machine": "Anycubic Kobra S1 Max 0.4 nozzle", "filament_colors": "#111111"},
            {"machine": "Bambu Lab A1 mini 0.4 nozzle", "filament_colors": "#222222"},
        ]})
        sem_imp = cores_slicer.ler_cores_slicer(
            impressora=None, bico="0.4", marca="anycubic", conf_path=conf)
        self.assertFalse(sem_imp["disponivel"], sem_imp)
        sem_bico = cores_slicer.ler_cores_slicer(
            impressora="Anycubic Kobra S1 Max", bico=None, marca="anycubic", conf_path=conf)
        self.assertFalse(sem_bico["disponivel"], sem_bico)
        # O nome já traz o bico: continua a haver correspondência exata.
        com_bico_no_nome = cores_slicer.ler_cores_slicer(
            impressora="Anycubic Kobra S1 Max 0.4 nozzle", bico=None, marca="anycubic", conf_path=conf)
        self.assertTrue(com_bico_no_nome["disponivel"], com_bico_no_nome)
        self.assertEqual([s["cor"] for s in com_bico_no_nome["slots"]], ["#111111"])


class ServicoCoresDefaultTests(unittest.TestCase):
    def test_sem_impressora_usa_impressora_id_em_vez_do_rotulo(self):
        from servidor import servico

        cfg = {
            "impressora": "Bambu Lab A1 (rótulo)",
            "impressora_id": "Bambu Lab A1 mini",
            "bico_mm": "0.4",
            "marca_id": "bambu",
        }
        esperado = {"disponivel": True, "marca": "bambu", "slots": []}
        with patch.object(servico.assistente, "ler", return_value=cfg), \
                patch.object(servico.cores_slicer, "ler_cores_slicer", return_value=esperado) as ler:
            r = servico.ler_cores_do_slicer()
        self.assertEqual(r, esperado)
        ler.assert_called_once_with(
            impressora="Bambu Lab A1 mini", bico="0.4", marca="bambu")


if __name__ == "__main__":
    unittest.main(verbosity=2)
