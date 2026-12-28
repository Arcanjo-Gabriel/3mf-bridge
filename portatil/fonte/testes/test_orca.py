"""Testes do suporte OrcaSlicer: leitura OPC, catálogo e fatiamento real."""

from __future__ import annotations

import hashlib
import os
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

RAIZ = Path(__file__).resolve().parent.parent
import sys  # noqa: E402

sys.path.insert(0, str(RAIZ))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from ambiente import preparar_ambiente  # noqa: E402

preparar_ambiente("p3mf-orca-")

from motor import impressoras  # noqa: E402
from motor.regras import obter_regras  # noqa: E402
from ponte_slicer import adaptadores, cli, orca_opc  # noqa: E402
from ponte_slicer.catalogo import PresetStore  # noqa: E402
from ponte_slicer.marcas import localizar_dados, localizar_exe  # noqa: E402


_CHAVES = (
    ("layer_height", 1),
    ("printer_model", 3),
    ("nozzle_diameter", 0x4001),
    ("compatible_printers", 0x4003),
    ("compatible_printers_condition", 3),
    ("print_sequence", 9),
    ("filament_type", 0x4003),
    ("printer_notes", 3),
    ("default_print_profile", 3),
    ("default_filament_profile", 0x4003),
)
_INDICE = {nome: i for i, (nome, _) in enumerate(_CHAVES)}
_TIPO = dict(_CHAVES)
_ETIQUETAS = ["", "by layer", "by object"]


def _s(texto: str) -> bytes:
    bruto = texto.encode("utf-8")
    return struct.pack("<Q", len(bruto)) + bruto


def _valor(tipo: int, valor) -> bytes:
    if tipo == 1:
        return struct.pack("<d", float(valor))
    if tipo == 3:
        return _s(str(valor))
    if tipo == 9:
        return struct.pack("<IH", 1, int(valor))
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
    corpo += struct.pack("<Q", len(_ETIQUETAS)) + b"".join(_s(x) for x in _ETIQUETAS)
    corpo += b"".join(registos)
    destino.write_bytes(b"ZCRO" + struct.pack("<IQI", versao, len(corpo), 0) + corpo)


def _perfis_sinteticos(raiz: Path) -> Path:
    perfis = raiz / "profiles"
    perfis.mkdir()
    maquinas = [
        _registo("marca_base", "machine/marca_base.json", {
            "printer_model": "Marca Teste",
            "printer_notes": "PRINTER_MODEL_TESTE\nMK",
            "nozzle_diameter": [0.4],
            "default_print_profile": "0.20mm Standard @Marca Teste 0.4 nozzle",
            "default_filament_profile": ["Teste PLA @Teste"],
        }, visivel=False),
    ]
    for bico in ("0.4", "0.6"):
        maquinas.append(_registo(
            f"Marca Teste {bico} nozzle",
            f"machine/Marca Teste {bico} nozzle.json",
            {"nozzle_diameter": [float(bico)]},
            inherits="marca_base",
        ))
    base_proc = {
        "layer_height": 0.2,
        "print_sequence": 1,
        "compatible_printers": ["Marca Teste 0.4 nozzle", "Marca Teste 0.6 nozzle"],
    }
    processos = [_registo("proc_base", "process/proc_base.json", base_proc, visivel=False)]
    camadas = {
        "0.4": [("0.20mm Standard", 0.2), ("0.12mm Fine", 0.12), ("0.28mm Draft", 0.28)],
        "0.6": [("0.30mm Standard", 0.3), ("0.18mm Fine", 0.18), ("0.42mm Draft", 0.42)],
    }
    for bico, itens in camadas.items():
        for rotulo, altura in itens:
            nome = f"{rotulo} @Marca Teste {bico} nozzle"
            processos.append(_registo(
                nome, f"process/{nome}.json",
                {
                    "layer_height": altura,
                    "compatible_printers_condition": f"nozzle_diameter[0]=={bico}",
                },
                inherits="proc_base",
            ))
    processos.append(_registo(
        "0.40mm Experimental @Marca Teste 0.4 nozzle",
        "process/0.40mm Experimental @Marca Teste 0.4 nozzle.json",
        {"layer_height": 0.4, "compatible_printers_condition": "condicao_desconhecida==1"},
        inherits="proc_base",
    ))
    filamentos = []
    for material in ("PLA", "PETG", "PLA+"):
        base = f"fil_base_{material}"
        filamentos.append(_registo(base, f"filament/{base}.json", {
            "filament_type": [material],
            "compatible_printers": ["Marca Teste 0.4 nozzle", "Marca Teste 0.6 nozzle"],
        }, visivel=False))
        nome = f"Teste {material} @Teste"
        filamentos.append(_registo(nome, f"filament/{nome}.json", {}, inherits=base))
    _pacote(perfis / "Creality.opc", maquinas + processos + filamentos)
    return perfis


def _hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class LeituraOrcaOPC(unittest.TestCase):
    def test_resolve_heranca_enum_condicoes_e_visibilidade(self):
        with tempfile.TemporaryDirectory(prefix="p3mf-opc-sint-") as d:
            perfis = _perfis_sinteticos(Path(d))
            antes = _hash(perfis / "Creality.opc")
            dados = orca_opc.perfis_orca(perfis, "Creality")
            self.assertEqual(antes, _hash(perfis / "Creality.opc"))
            maquina = dados["machine"]["Marca Teste 0.4 nozzle"]
            self.assertEqual(maquina["printer_model"], "Marca Teste")
            self.assertEqual(maquina["nozzle_diameter"], ["0.4"])
            self.assertEqual(maquina["default_filament_profile"], ["Teste PLA @Teste"])
            processo = dados["process"]["0.20mm Standard @Marca Teste 0.4 nozzle"]
            self.assertEqual(processo["layer_height"], "0.2")
            self.assertEqual(processo["print_sequence"], "by layer")
            self.assertEqual(processo["instantiation"], "true")
            self.assertEqual(dados["process"]["proc_base"]["instantiation"], "false")
            filamento = dados["filament"]["Teste PLA @Teste"]
            self.assertEqual(filamento["filament_type"], ["PLA"])
            condicional = dados["process"]["0.12mm Fine @Marca Teste 0.4 nozzle"]
            self.assertEqual(condicional["compatible_printers"], ["Marca Teste 0.4 nozzle"])
            desconhecido = dados["process"]["0.40mm Experimental @Marca Teste 0.4 nozzle"]
            self.assertEqual(desconhecido["instantiation"], "false")
            self.assertTrue(desconhecido.get("_opc_condicao_desconhecida"))

    def test_versao_desconhecida_falha_fechado(self):
        with tempfile.TemporaryDirectory(prefix="p3mf-opc-ver-") as d:
            arq = Path(d) / "Creality.opc"
            arq.write_bytes(b"ZCRO" + struct.pack("<I", 99) + b"\0" * 80)
            with self.assertRaises(orca_opc.ErroOPC):
                orca_opc.perfis_orca(Path(d), "Creality")

    def test_heranca_em_falta_falha_fechado(self):
        with tempfile.TemporaryDirectory(prefix="p3mf-opc-pai-") as d:
            raiz = Path(d)
            _pacote(raiz / "Creality.opc", [
                _registo("Marca Teste 0.4 nozzle", "machine/Marca Teste 0.4 nozzle.json",
                         {"printer_model": "Marca Teste", "nozzle_diameter": [0.4]},
                         inherits="pai_inexistente"),
            ])
            with self.assertRaises(orca_opc.ErroOPC):
                orca_opc.perfis_orca(raiz, "Creality")


class CatalogoOrcaSintetico(unittest.TestCase):
    def test_catalogo_completo_e_materiais_suportados(self):
        with tempfile.TemporaryDirectory(prefix="p3mf-orca-cat-") as d:
            raiz = Path(d)
            perfis = _perfis_sinteticos(raiz)
            exe = raiz / "OrcaSlicer.exe"
            exe.write_bytes(b"fake")
            env = {
                "PREPARAR3MF_ORCA_PROFILES": str(perfis),
                "PREPARAR3MF_CREALITY_EXE": str(exe),
            }
            with patch.dict(os.environ, env, clear=False), \
                    patch.dict(adaptadores.ORCA_MODELOS_VALIDADOS, {"creality": frozenset({"Marca Teste"})}):
                os.environ.pop("PREPARAR3MF_IGNORAR_SLICER", None)
                store = PresetStore("creality")
                self.assertIsNotNone(store.exe)
                self.assertEqual(store.erro_carga, "")
                self.assertFalse(store.get("process", "0.40mm Experimental @Marca Teste 0.4 nozzle").visible)
                lista = adaptadores.listar_impressoras("creality", store=store)
                self.assertEqual([(x["id"], x["bicos"]) for x in lista], [("Marca Teste", ["0.4", "0.6"])])
                nomes = adaptadores.nomes_perfis("creality", "Marca Teste", "0.4", "PLA", "0.20")
                self.assertEqual(nomes["processo"], "0.20mm Standard @Marca Teste 0.4 nozzle")
                self.assertEqual(nomes["filamento"], "Teste PLA @Teste")
                self.assertEqual(adaptadores.filamento_para("creality", "Marca Teste", "0.6", "PETG"),
                                 "Teste PETG @Teste")
                self.assertIsNone(adaptadores.filamento_para("creality", "Marca Teste", "0.4", "PLA+"))
                with self.assertRaises(LookupError):
                    adaptadores.nomes_perfis("creality", "Marca Teste", "0.4", "PLA+", "0.20")
                self.assertEqual(impressoras.listar_disponiveis()[0]["id"], "Anycubic Kobra S1 Max")


def _orca_real() -> bool:
    if os.environ.get("PREPARAR3MF_IGNORAR_SLICER") == "1":
        return False
    try:
        return all(localizar_exe(mid) is not None and localizar_dados(mid) is not None
                   for mid in ("creality", "prusa", "elegoo", "voron"))
    except Exception:
        return False


@unittest.skipUnless(_orca_real(), "OrcaSlicer ou perfis oficiais não estão instalados")
class OrcaSlicerReal(unittest.TestCase):
    def test_catalogo_real_so_modelos_validados(self):
        esperado = {
            "creality": {"Creality K2", "Creality K2 Plus", "Creality K2 Pro"},
            "elegoo": {"Elegoo Centauri", "Elegoo Centauri 2", "Elegoo Centauri Carbon", "Elegoo Centauri Carbon 2"},
            "prusa": {"Prusa MK4"},
            "voron": {
                "Voron 0.1", "Voron 2.4 250", "Voron 2.4 300", "Voron 2.4 350",
                "Voron Switchwire 250", "Voron Trident 250", "Voron Trident 300", "Voron Trident 350",
            },
        }
        for mid, modelos in esperado.items():
            lista = impressoras.listar_disponiveis(marca=mid)
            self.assertEqual({x["id"] for x in lista}, modelos, mid)
            for item in lista:
                if mid == "prusa":
                    self.assertEqual(item["bicos"], ["0.4"])
                else:
                    self.assertEqual(item["bicos"], ["0.4", "0.6"])

    def test_todas_as_combinacoes_do_escopo_resolvem_perfis(self):
        objetivos = obter_regras()["stl"]["objetivos"]
        for mid in ("creality", "elegoo", "prusa", "voron"):
            for item in impressoras.listar_disponiveis(marca=mid):
                for bico in item["bicos"]:
                    camadas = {f"{float(o['camadas'][bico]):.2f}"
                               for o in objetivos.values()
                               if isinstance(o, dict) and bico in (o.get("camadas") or {})}
                    for material in ("PLA", "PETG"):
                        for camada in camadas:
                            nomes = adaptadores.nomes_perfis(mid, item["id"], bico, material, camada)
                            self.assertTrue(nomes["maquina"])
                            self.assertTrue(nomes["processo"])
                            self.assertTrue(nomes["filamento"])
                    self.assertIsNone(adaptadores.filamento_para(mid, item["id"], bico, "PLA+"))

    def test_fatiamento_real_representativo(self):
        casos = [
            ("creality", "Creality K2 Plus", "0.4", "PLA", "0.20"),
            ("creality", "Creality K2 Plus", "0.6", "PLA", "0.30"),
            ("elegoo", "Elegoo Centauri Carbon", "0.4", "PLA", "0.20"),
            ("elegoo", "Elegoo Centauri Carbon", "0.6", "PLA", "0.30"),
            ("prusa", "Prusa MK4", "0.4", "PLA", "0.20"),
            ("voron", "Voron 2.4 350", "0.4", "PLA", "0.20"),
            ("voron", "Voron 2.4 350", "0.6", "PLA", "0.30"),
        ]
        modelo = RAIZ / "amostras" / "cubo.stl"
        with tempfile.TemporaryDirectory(prefix="p3mf-orca-real-") as d:
            for i, (mid, base, bico, material, camada) in enumerate(casos):
                nomes = adaptadores.nomes_perfis(mid, base, bico, material, camada)
                res = cli.gerar_projeto_oficial(
                    nomes["maquina"], nomes["processo"], [nomes["filamento"]],
                    modelo=modelo, output_dir=Path(d) / f"out-{i}", output_name=f"teste-{i}", marca=mid,
                )
                self.assertTrue(res.get("ok"), (mid, base, bico, res))
                self.assertTrue(res.get("plates"), (mid, base, bico))
                self.assertGreaterEqual(res["plates"][0].get("layers", 0), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
