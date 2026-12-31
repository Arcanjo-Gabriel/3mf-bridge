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
from motor.comparacao import _gramas, _resumo, _segundos, comparar_plano  # noqa: E402
from motor.erros import ErroPreparacao  # noqa: E402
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


def _perfis_sinteticos(raiz: Path, *, com_pla_plus: bool = True) -> Path:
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
    materiais = ("PLA", "PETG", "PLA+") if com_pla_plus else ("PLA", "PETG")
    for material in materiais:
        base = f"fil_base_{material}"
        filamentos.append(_registo(base, f"filament/{base}.json", {
            "filament_type": [material],
            "compatible_printers": ["Marca Teste 0.4 nozzle", "Marca Teste 0.6 nozzle"],
        }, visivel=False))
        nome = f"Teste {material} @Teste"
        filamentos.append(_registo(nome, f"filament/{nome}.json", {}, inherits=base))
    _pacote(perfis / "Creality.opc", maquinas + processos + filamentos)
    return perfis


def _pacote_pla_plus_por_nome(raiz: Path) -> Path:
    """Mini pacote com um PLA+ oficial só pelo nome (filament_type: PLA)."""
    perfis = _perfis_sinteticos(raiz, com_pla_plus=False)
    maquinas = [
        _registo("marca_base", "machine/marca_base.json", {
            "printer_model": "Marca Teste", "printer_notes": "PRINTER_MODEL_TESTE\nMK",
            "nozzle_diameter": [0.4], "default_print_profile": "0.20mm Standard @Marca Teste 0.4 nozzle",
            "default_filament_profile": ["Teste PLA @Teste"],
        }, visivel=False),
    ]
    for bico in ("0.4", "0.6"):
        maquinas.append(_registo(
            f"Marca Teste {bico} nozzle", f"machine/Marca Teste {bico} nozzle.json",
            {"nozzle_diameter": [float(bico)]}, inherits="marca_base"))
    base_proc = {"layer_height": 0.2, "print_sequence": 1,
                 "compatible_printers": ["Marca Teste 0.4 nozzle", "Marca Teste 0.6 nozzle"]}
    processos = [_registo("proc_base", "process/proc_base.json", base_proc, visivel=False)]
    for bico, itens in {"0.4": [("0.20mm Standard", 0.2), ("0.12mm Fine", 0.12), ("0.28mm Draft", 0.28)],
                        "0.6": [("0.30mm Standard", 0.3), ("0.18mm Fine", 0.18), ("0.42mm Draft", 0.42)]}.items():
        for rotulo, altura in itens:
            nome = f"{rotulo} @Marca Teste {bico} nozzle"
            processos.append(_registo(nome, f"process/{nome}.json",
                                      {"layer_height": altura,
                                       "compatible_printers_condition": f"nozzle_diameter[0]=={bico}"},
                                      inherits="proc_base"))
    filamentos = []
    for material, tipo in (("PLA", "PLA"), ("PETG", "PETG"), ("PLA+", "PLA")):
        base = f"fil_base_{material}"
        filamentos.append(_registo(base, f"filament/{base}.json", {
            "filament_type": [tipo],
            "compatible_printers": ["Marca Teste 0.4 nozzle", "Marca Teste 0.6 nozzle"],
        }, visivel=False))
        nome = f"Teste {material} @Teste"
        filamentos.append(_registo(nome, f"filament/{nome}.json", {}, inherits=base))
    # PLA+ real do sistema (outra marca, sem lista de compatibilidade) e uma
    # variante de outra impressora que nunca pode ser aceite.
    filamentos += [
        _registo("EN-PLA+ @System", "filament/EN-PLA+ @System.json",
                 {"filament_type": ["PLA"]}, visivel=True),
        _registo("COEX PLA+Silk @BBL A1", "filament/COEX PLA+Silk @BBL A1.json",
                 {"filament_type": ["PLA"]}, visivel=True),
    ]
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
            for versao in (0, 1, 3, 99):
                arq = Path(d) / "Creality.opc"
                arq.write_bytes(b"ZCRO" + struct.pack("<I", versao) + b"\0" * 80)
                with self.assertRaises(orca_opc.ErroOPC) as cm:
                    orca_opc.perfis_orca(Path(d), "Creality")
                self.assertIn(f"Versão de OPC não suportada: {versao}", str(cm.exception))

    def test_biblioteca_de_filamentos_com_versao_futura_falha_fechado(self):
        with tempfile.TemporaryDirectory(prefix="p3mf-opc-lib-") as d:
            raiz = Path(d)
            _pacote(raiz / "Creality.opc", [
                _registo("Marca Teste 0.4 nozzle", "machine/Marca Teste 0.4 nozzle.json",
                         {"printer_model": "Marca Teste", "nozzle_diameter": [0.4]}),
            ])
            (raiz / "OrcaFilamentLibrary.opc").write_bytes(
                b"ZCRO" + struct.pack("<I", 3) + b"\0" * 80)
            with self.assertRaises(orca_opc.ErroOPC) as cm:
                orca_opc.perfis_orca(raiz, "Creality")
            self.assertIn("Versão de OPC não suportada: 3", str(cm.exception))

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
    def test_catalogo_tolera_pla_plus_opcional_sem_perfil(self):
        with tempfile.TemporaryDirectory(prefix="p3mf-orca-sem-pla-plus-") as d:
            raiz = Path(d)
            perfis = _perfis_sinteticos(raiz, com_pla_plus=False)
            exe = raiz / "OrcaSlicer.exe"
            exe.write_bytes(b"fake")
            env = {"PREPARAR3MF_ORCA_PROFILES": str(perfis), "PREPARAR3MF_CREALITY_EXE": str(exe)}
            with patch.dict(os.environ, env, clear=False), \
                    patch.dict(adaptadores.ORCA_MODELOS_VALIDADOS, {"creality": frozenset({"Marca Teste"})}):
                os.environ.pop("PREPARAR3MF_IGNORAR_SLICER", None)
                store = PresetStore("creality")
                # PLA/PETG continuam a listar a impressora; PLA+ fica bloqueado,
                # sem nome inventado, porque não há perfil oficial PLA+.
                self.assertEqual([(x["id"], x["bicos"]) for x in adaptadores.listar_impressoras("creality", store=store)],
                                 [("Marca Teste", ["0.4", "0.6"])])
                self.assertIsNone(adaptadores.filamento_para("creality", "Marca Teste", "0.4", "PLA+"))
                with self.assertRaises(LookupError):
                    adaptadores.nomes_perfis("creality", "Marca Teste", "0.4", "PLA+", "0.20")

    def test_pla_plus_por_nome_sem_compatibilidade_nao_aceita_outra_maquina(self):
        with tempfile.TemporaryDirectory(prefix="p3mf-orca-pla-plus-nome-") as d:
            raiz = Path(d)
            perfis = _pacote_pla_plus_por_nome(raiz)
            exe = raiz / "OrcaSlicer.exe"
            exe.write_bytes(b"fake")
            env = {"PREPARAR3MF_ORCA_PROFILES": str(perfis), "PREPARAR3MF_CREALITY_EXE": str(exe)}
            with patch.dict(os.environ, env, clear=False), \
                    patch.dict(adaptadores.ORCA_MODELOS_VALIDADOS, {"creality": frozenset({"Marca Teste"})}):
                os.environ.pop("PREPARAR3MF_IGNORAR_SLICER", None)
                store = PresetStore("creality")
                # Um preset PLA+ com filament_type PLA é detetado pelo nome e
                # usado apenas se for compatível; o @BBL A1 nunca é aceite.
                self.assertTrue(adaptadores._e_pla_plus_orca("Teste PLA+ @Teste", {"PLA"}))
                fil_plus = adaptadores.filamento_orca(store, "Marca Teste 0.4 nozzle", "PLA+", "creality")
                self.assertIn(fil_plus, store.presets["filament"])
                self.assertIn("PLA+", fil_plus.upper())
                self.assertNotEqual(fil_plus, "COEX PLA+Silk @BBL A1")
                self.assertEqual(adaptadores.filamento_orca(store, "Marca Teste 0.4 nozzle", "PLA", "creality"),
                                 "Teste PLA @Teste")
                self.assertFalse(adaptadores._compat_orca(
                    store.presets["filament"]["COEX PLA+Silk @BBL A1"], "Marca Teste 0.4 nozzle"))
                self.assertNotEqual(adaptadores.filamento_orca(store, "Outra Maquina 0.4 nozzle", "PLA+", "creality"),
                                    "COEX PLA+Silk @BBL A1")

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
                self.assertEqual(adaptadores.filamento_para("creality", "Marca Teste", "0.4", "PLA+"),
                                 "Teste PLA+ @Teste")
                self.assertEqual(adaptadores.nomes_perfis("creality", "Marca Teste", "0.4", "PLA+", "0.20")["filamento"],
                                 "Teste PLA+ @Teste")
                self.assertEqual(impressoras.listar_disponiveis()[0]["id"], "Anycubic Kobra S1 Max")

    def test_perfis_em_falta_falha_fechado(self):
        with tempfile.TemporaryDirectory(prefix="p3mf-orca-falta-") as d:
            raiz = Path(d)
            vazia = raiz / "profiles"
            vazia.mkdir()
            exe = raiz / "OrcaSlicer.exe"
            exe.write_bytes(b"fake")
            env = {
                "PREPARAR3MF_ORCA_PROFILES": str(vazia),
                "PREPARAR3MF_CREALITY_EXE": str(exe),
            }
            with patch.dict(os.environ, env, clear=False), \
                    patch("ponte_slicer.marcas._orca_exe_candidates", return_value=[exe]):
                os.environ.pop("PREPARAR3MF_IGNORAR_SLICER", None)
                os.environ.pop("PREPARAR3MF_ORCA_EXE", None)
                os.environ.pop("ORCA_SLICER_EXE", None)
                store = PresetStore("creality")
                self.assertIsNotNone(store.exe)
                self.assertIsNone(store.data)
                self.assertEqual(sum(len(v) for v in store.presets.values()), 0)
                with self.assertRaises(LookupError):
                    adaptadores.nomes_perfis("creality", "Creality K2 Plus", "0.4", "PLA", "0.20")
                self.assertIsNone(adaptadores.filamento_para("creality", "Creality K2 Plus", "0.4", "PLA"))
                with self.assertRaises(ErroPreparacao) as cm:
                    cli.gerar_projeto_oficial(
                        "Creality K2 Plus 0.4 nozzle",
                        "0.20mm Standard @Creality K2 Plus 0.4 nozzle",
                        ["CR-PLA @K2 Plus-all"], modelo=RAIZ / "amostras" / "cubo.stl",
                        output_dir=raiz / "out", output_name="falta", marca="creality")
                self.assertEqual(cm.exception.codigo, "perfil-oficial-indisponivel")

    def test_catalogo_orca_configuravel_e_falha_fechada(self):
        with tempfile.TemporaryDirectory(prefix="p3mf-orca-cfg-") as d:
            raiz = Path(d)
            perfis = _perfis_sinteticos(raiz)
            exe = raiz / "OrcaSlicer.exe"
            exe.write_bytes(b"fake")
            base_env = {
                "PREPARAR3MF_ORCA_PROFILES": str(perfis),
                "PREPARAR3MF_CREALITY_EXE": str(exe),
            }
            with patch.dict(adaptadores.ORCA_MODELOS_VALIDADOS, {"creality": frozenset({"Marca Teste"})}):
                with patch.dict(os.environ, {**base_env, "PREPARAR3MF_ORCA_MODELOS_VALIDADOS":
                                             '{"creality": ["Marca Teste"]}'}, clear=False):
                    os.environ.pop("PREPARAR3MF_IGNORAR_SLICER", None)
                    os.environ.pop("PREPARAR3MF_ORCA_EXE", None)
                    os.environ.pop("ORCA_SLICER_EXE", None)
                    self.assertEqual([x["id"] for x in impressoras.listar_disponiveis(marca="creality")],
                                     ["Marca Teste"])
                with patch.dict(os.environ, {**base_env, "PREPARAR3MF_ORCA_MODELOS_VALIDADOS":
                                             '{"creality": []}'}, clear=False):
                    self.assertEqual(impressoras.listar_disponiveis(marca="creality"), [])
                with patch.dict(os.environ, {**base_env, "PREPARAR3MF_ORCA_MODELOS_VALIDADOS":
                                             '{"creality": ["Outro Modelo"]}'}, clear=False):
                    self.assertEqual(impressoras.listar_disponiveis(marca="creality"), [])
                    _filtro, erro = adaptadores.catalogo_orca_configurado()
                    self.assertIn("não validados", erro)
                with patch.dict(os.environ, {**base_env, "PREPARAR3MF_ORCA_MODELOS_VALIDADOS":
                                             'nao-json'}, clear=False):
                    self.assertEqual(impressoras.listar_disponiveis(marca="creality"), [])
                    _filtro, erro = adaptadores.catalogo_orca_configurado()
                    self.assertIn("JSON válido", erro)
                    self.assertFalse(adaptadores.dentro_do_catalogo("Marca Teste", "creality"))
                with patch.dict(os.environ, {**base_env, "PREPARAR3MF_ORCA_MODELOS_VALIDADOS":
                                             '{"marca-inexistente": []}'}, clear=False):
                    self.assertEqual(impressoras.listar_disponiveis(marca="creality"), [])
                    _filtro, erro = adaptadores.catalogo_orca_configurado()
                    self.assertIn("desconhecida", erro)

    def test_versao_futura_do_opc_falha_fechado_no_catalogo(self):
        with tempfile.TemporaryDirectory(prefix="p3mf-orca-futuro-") as d:
            raiz = Path(d)
            perfis = raiz / "profiles"
            perfis.mkdir()
            exe = raiz / "OrcaSlicer.exe"
            exe.write_bytes(b"fake")
            _pacote(perfis / "Creality.opc", [], versao=3)
            env = {
                "PREPARAR3MF_ORCA_PROFILES": str(perfis),
                "PREPARAR3MF_CREALITY_EXE": str(exe),
            }
            with patch.dict(os.environ, env, clear=False):
                os.environ.pop("PREPARAR3MF_IGNORAR_SLICER", None)
                os.environ.pop("PREPARAR3MF_ORCA_EXE", None)
                os.environ.pop("ORCA_SLICER_EXE", None)
                store = PresetStore("creality")
                self.assertIsNotNone(store.exe)
                self.assertIn("Versão de OPC não suportada: 3", store.erro_carga)
                self.assertEqual(sum(len(v) for v in store.presets.values()), 0)
                with self.assertRaises(LookupError) as cm:
                    adaptadores.nomes_perfis("creality", "Creality K2 Pro", "0.4", "PLA", "0.20")
                self.assertIn("Versão de OPC não suportada", str(cm.exception))
                with self.assertRaises(ErroPreparacao) as cm:
                    cli.gerar_projeto_oficial(
                        "Creality K2 Pro 0.4 nozzle",
                        "0.20mm Standard @Creality K2 Pro 0.4 nozzle",
                        ["CR-PLA @K2 Pro-all"], modelo=RAIZ / "amostras" / "cubo.stl",
                        output_dir=raiz / "out", output_name="futuro", marca="creality")
                self.assertEqual(cm.exception.codigo, "perfil-oficial-indisponivel")


class GcodeOrcaSintetico(unittest.TestCase):
    def test_metadados_depois_do_bloco_de_configuracao(self):
        """Regressão: o OrcaSlicer escreve tempo/consumo depois de CONFIG_BLOCK_END."""
        with tempfile.TemporaryDirectory(prefix="p3mf-gcode-orca-") as d:
            p = Path(d) / "plate_1.gcode"
            p.write_text(
                "; HEADER_BLOCK_START\n"
                "; generated by OrcaSlicer 2.5.5\n"
                "; total layer number: 100\n"
                "; HEADER_BLOCK_END\n"
                "G1 X0 Y0 E1\n"
                "; CONFIG_BLOCK_START\n"
                "; printer_settings_id = Creality K2 Plus 0.4 nozzle\n"
                "; print_settings_id = 0.20mm Standard @Creality K2 Plus 0.4 nozzle\n"
                "; filament_settings_id = CR-PLA @K2 Plus-all\n"
                "; filament_type = PLA\n"
                "; layer_height = 0.2\n"
                "; filament used [g] = 999.99\n"
                "; estimated printing time (normal mode) = 99h 99m 99s\n"
                "; CONFIG_BLOCK_END\n"
                "; filament used [mm] = 1287.61\n"
                "; filament used [cm3] = 3.10\n"
                "; filament used [g] = 3.84\n"
                "; filament cost = 0.07\n"
                "; total filament used [g] = 3.84\n"
                "; total filament cost = 0.07\n"
                "; total layers count = 100\n"
                "; estimated printing time (normal mode) = 9m 4s\n"
                "; estimated first layer printing time (normal mode) = 43s\n",
                encoding="utf-8",
            )
            st = cli.gcode_stats(p)
            self.assertEqual(st["time_normal"], "9m 4s")
            self.assertEqual(st["filament_g"], "3.84")
            self.assertEqual(st["filament_mm"], "1287.61")
            self.assertEqual(st["filament_cost"], "0.07")
            self.assertEqual(st["layers"], 100)
            self.assertEqual(st["first_layer_time"], "43s")
            self.assertEqual(st["printer"], "Creality K2 Plus 0.4 nozzle")
            self.assertEqual(st["process"], "0.20mm Standard @Creality K2 Plus 0.4 nozzle")
            self.assertEqual(st["filament"], "CR-PLA @K2 Plus-all")
            self.assertEqual(st["filament_type"], "PLA")
            self.assertEqual(st["layer_height"], 0.2)

    def test_resumo_da_comparacao_soma_varios_filamentos(self):
        r = _resumo(
            [{"time_normal": "9m 4s", "filament_g": "2.50, 1.00", "layers": 100}], "OrcaSlicer")
        self.assertEqual(_segundos("9m 4s"), 544.0)
        self.assertEqual(_gramas("2.50, 1.00"), 3.5)
        self.assertEqual(r["tempo_s"], 544.0)
        self.assertEqual(r["consumo_g"], 3.5)
        self.assertEqual(r["camadas"], 100)
        self.assertIn("OrcaSlicer", r["fonte"])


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
                    for material in ("PLA", "PETG", "PLA+"):
                        for camada in camadas:
                            nomes = adaptadores.nomes_perfis(mid, item["id"], bico, material, camada)
                            self.assertTrue(nomes["maquina"])
                            self.assertTrue(nomes["processo"])
                            self.assertTrue(nomes["filamento"])
                    pla_plus = adaptadores.filamento_para(mid, item["id"], bico, "PLA+")
                    self.assertIsNotNone(pla_plus)
                    self.assertIn("PLA+", pla_plus.upper())

    def test_pla_plus_oferecido_so_com_perfil_oficial_compativel_nas_marcas_orca(self):
        from motor.preparar import propor

        slots = [{"nome": "preto", "marca": "X", "cor": "#000000", "material": "PLA+"}]
        for mid, modelo, bico, esperado in (
            ("creality", "Creality K2 Pro", "0.4", "EN-PLA+ @K2 Pro-all"),
            ("voron", "Voron Trident 300", "0.4", "eSUN PLA+ @System"),
            ("voron", "Voron Trident 300", "0.6", "eSUN PLA+ @System"),
            ("prusa", "Prusa MK4", "0.4", "eSUN PLA+ @System"),
        ):
            fil = adaptadores.filamento_para(mid, modelo, bico, "PLA+")
            self.assertEqual(fil, esperado, (mid, modelo, bico))
            self.assertIn("PLA+", fil.upper())
            camada = "0.20" if bico == "0.4" else "0.30"
            nomes = adaptadores.nomes_perfis(mid, modelo, bico, "PLA+", camada)
            self.assertEqual(nomes["filamento"], fil)
            p = propor(str(RAIZ / "amostras" / "cubo.stl"), slots, bico, "equilibrado", impressora=modelo)
            self.assertTrue(p.get("pode_aplicar"), (mid, modelo, bico, p.get("bloqueios")))
            self.assertEqual(p["fonte"]["filamento"], fil)

    def test_fatiamento_real_representativo(self):
        casos = [
            ("creality", "Creality K2 Plus", "0.4", "PLA", "0.20"),
            ("creality", "Creality K2 Plus", "0.6", "PLA", "0.30"),
            ("creality", "Creality K2 Pro", "0.4", "PLA", "0.20"),
            ("creality", "Creality K2 Pro", "0.6", "PETG", "0.30"),
            ("elegoo", "Elegoo Centauri Carbon", "0.4", "PLA", "0.20"),
            ("elegoo", "Elegoo Centauri Carbon", "0.6", "PLA", "0.30"),
            ("prusa", "Prusa MK4", "0.4", "PLA", "0.20"),
            ("prusa", "Prusa MK4", "0.4", "PETG", "0.20"),
            ("voron", "Voron 2.4 350", "0.4", "PLA", "0.20"),
            ("voron", "Voron 2.4 350", "0.6", "PLA", "0.30"),
            ("voron", "Voron Trident 300", "0.4", "PLA", "0.20"),
            ("voron", "Voron Trident 300", "0.6", "PETG", "0.30"),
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
                plate = res["plates"][0]
                self.assertGreaterEqual(plate.get("layers", 0), 1)
                # Regressão: tempo/consumo no OrcaSlicer ficam depois do
                # CONFIG_BLOCK_END e têm de ser extraídos do G-code.
                self.assertTrue(plate.get("time_normal"), (mid, base, bico, material, plate))
                self.assertGreater(_segundos(plate["time_normal"]) or 0, 0)
                self.assertIsNotNone(plate.get("filament_g"), (mid, base, bico, material, plate))
                self.assertGreater(_gramas(plate["filament_g"]) or 0, 0)
                self.assertEqual(res.get("slicer_nome"), "OrcaSlicer")

    def test_comparacao_real_antes_depois_orca(self):
        from motor.preparar import propor

        slots = [{"nome": "preto", "marca": "X", "cor": "#000000", "material": "PLA"}]
        plano = propor(str(RAIZ / "amostras" / "cubo.stl"), slots, "0.4", "equilibrado",
                       impressora="Creality K2 Pro")
        self.assertTrue(plano.get("pode_aplicar"), plano.get("bloqueios"))
        comp = comparar_plano(plano)
        self.assertTrue(comp.get("disponivel"), comp.get("motivo"))
        self.assertTrue(comp.get("executado"))
        for lado in ("antes", "depois"):
            self.assertGreater(comp[lado]["tempo_s"], 0, (lado, comp[lado]))
            self.assertIsNotNone(comp[lado]["consumo_g"], (lado, comp[lado]))
            self.assertGreater(comp[lado]["consumo_g"], 0, (lado, comp[lado]))
            self.assertIn("OrcaSlicer", comp[lado]["fonte"])
        self.assertIsNotNone(comp["diferenca"]["tempo_s"]["valor"])
        self.assertIsNotNone(comp["diferenca"]["consumo_g"]["valor"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
