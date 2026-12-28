"""Testes do servidor MCP 0.7.1 (stdio, vistas sanitizadas e confirmações).

Não abrem janelas, não usam a pasta de dados real e não falam com a IA externa:
- ``PREPARAR3MF_DADOS`` aponta sempre para uma pasta temporária;
- ``PREPARAR3MF_IGNORAR_SLICER=1`` evita o Slicer real (o apply é real; o
  fatiamento da validação e a abertura no Slicer são simulados nos testes);
- a confirmação é simulada por uma thread que lê o pedido em ``pendentes`` e
  chama ``pendentes.decidir`` como a janela faria.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

RAIZ = Path(__file__).resolve().parent.parent
FIXTURES = RAIZ / "amostras"
sys.path.insert(0, str(RAIZ))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from ambiente import preparar_ambiente, slots_pla_plus_025_anycubic, slots_vermelho_azul_anycubic  # noqa: E402

# Importar o MCP sem tocar na pasta de dados do utilizador. O ambiente é
# restaurado logo depois; cada teste cria a sua própria pasta temporária.
_TMP_IMPORT = Path(tempfile.mkdtemp(prefix="p3mf-mcp-import-"))
_ENV_ANTES_IMPORT = {k: os.environ.get(k) for k in (
    "PREPARAR3MF_DADOS", "PREPARAR3MF_CALIBRACOES", "DSH_3MF_CALIBRACOES",
    "PREPARAR3MF_REGRAS", "DSH_3MF_REGRAS", "PREPARAR3MF_IGNORAR_SLICER",
)}
os.environ["PREPARAR3MF_DADOS"] = str(_TMP_IMPORT)
os.environ["PREPARAR3MF_IGNORAR_SLICER"] = "1"

from mcp import Client, StdioServerParameters  # noqa: E402

import mcp_janela  # noqa: E402
import mcp_servidor  # noqa: E402
from ia.seguranca_chave import guardar_chave  # noqa: E402
from motor import VERSAO  # noqa: E402
from motor.calibracoes import guardar_calibracao  # noqa: E402
from motor.caminhos import configurar_temporarios  # noqa: E402
from motor.erros import ErroPreparacao  # noqa: E402
from servidor import mcp_vista, pendentes, servico  # noqa: E402

configurar_temporarios()

for _k, _v in _ENV_ANTES_IMPORT.items():
    if _v is None:
        os.environ.pop(_k, None)
    else:
        os.environ[_k] = _v

_ENV_CHAVES = tuple(_ENV_ANTES_IMPORT.keys())

# ---- dados de teste --------------------------------------------------------
VALORES_CALIBRACAO = [213, 223, 0.913, 9.3, 0.037]
NOME_CAL = "Bobina Secreta Alfa"
FONTE_CAL = "Fonte Secreta Beta 213C"
DATA_CAL = "2026-12-20"
BOBINA_NOME_CAL = "Bobina Fisica Secreta"


def _calibracao_3mf() -> dict:
    return {
        "slot": 1, "nome": NOME_CAL, "material": "PLA", "bico_mm": "0.4",
        "temperatura_c": 213, "temperatura_primeira_camada_c": 223, "flow_ratio": 0.913,
        "fluxo_maximo_mm3_s": 9.3, "pressure_advance": 0.037,
        "fonte": FONTE_CAL, "data": DATA_CAL, "aceite": True,
        "bobina_marca": "Anycubic", "bobina_cor": "#c83232", "bobina_nome": BOBINA_NOME_CAL,
    }


def _calibracao_stl() -> dict:
    return {
        "slot": 1, "nome": NOME_CAL, "material": "PLA+", "bico_mm": "0.25",
        "temperatura_c": 213, "temperatura_primeira_camada_c": 223, "flow_ratio": 0.913,
        "fluxo_maximo_mm3_s": 9.3, "pressure_advance": 0.037,
        "fonte": FONTE_CAL, "data": DATA_CAL, "aceite": True,
        "bobina_marca": "Anycubic", "bobina_cor": "#000000", "bobina_nome": BOBINA_NOME_CAL,
    }


def _sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for b in iter(lambda: f.read(1024 * 1024), b""):
            h.update(b)
    return h.hexdigest()


def _json(obj) -> str:
    return json.dumps(obj, ensure_ascii=False)


def _variantes(valor):
    f = float(valor)
    out = set()
    if f.is_integer():
        out |= {str(int(f)), f"{int(f)}.0"}
    else:
        for s in (repr(f), f"{f:.6f}".rstrip("0").rstrip("."), f"{f:.4f}".rstrip("0").rstrip("."), f"{f:.3f}".rstrip("0").rstrip(".")):
            try:
                if abs(float(s) - f) <= 1e-12:
                    out.add(s)
            except ValueError:
                pass
    for casas in (2, 3, 4):
        s = f"{f:.{casas}f}"
        try:
            if abs(float(s) - f) <= 1e-12:
                out.add(s)
        except ValueError:
            pass
    out |= {s.replace(".", ",") for s in list(out) if "." in s}
    return out


def _contem_valor_numerico(texto: str, valor) -> bool:
    for var in _variantes(valor):
        if re.search(r"(?<![0-9A-Za-z.])" + re.escape(var) + r"(?![0-9A-Za-z]|\.\d)", texto):
            return True
    return False


def _parece_hash_ou_uuid(s: str) -> bool:
    return bool(re.fullmatch(r"[0-9a-fA-F]{32,}", s) or re.fullmatch(r"[0-9a-fA-F-]{32,}", s))


class _Utilizador:
    """Simula a janela: lê o pedido pendente e decide como um clique humano."""

    def __init__(self, decisao: str, atraso: float = 0.15):
        self.decisao = decisao
        self.atraso = atraso
        self.pedidos: list[dict] = []
        self.threads: list[threading.Thread] = []
        self.erros: list[str] = []

    def acordar(self, timeout_s: float = 0.0) -> dict:
        ativos = pendentes.listar()
        if not ativos:
            return {"ok": False, "mensagem": "sem pedido pendente"}
        pedido = ativos[-1]
        self.pedidos.append(pedido)

        def responder():
            try:
                time.sleep(self.atraso)
                pendentes.decidir(pedido["id"], self.decisao)
            except Exception as e:  # visível no teste se algo falhar
                self.erros.append(f"{type(e).__name__}: {e}")

        t = threading.Thread(target=responder, daemon=True)
        t.start()
        self.threads.append(t)
        return {"ok": True}

    def esperar(self) -> None:
        for t in self.threads:
            t.join(timeout=10)


def _sem_leaks(tc: unittest.TestCase, obj, *, literais=(), valores=VALORES_CALIBRACAO) -> None:
    """Verificação recursiva: chaves proibidas, números e tokens de calibração."""
    pilha = [("$", obj)]
    while pilha:
        caminho, atual = pilha.pop()
        if isinstance(atual, dict):
            for k, v in atual.items():
                tc.assertNotIn(str(k), mcp_vista.CHAVES_PROIBIDAS, f"chave proibida {caminho}.{k}")
                pilha.append((f"{caminho}.{k}", v))
        elif isinstance(atual, list):
            for i, v in enumerate(atual):
                pilha.append((f"{caminho}[{i}]", v))
        elif isinstance(atual, bool) or atual is None:
            continue
        elif isinstance(atual, (int, float)):
            for cv in valores:
                tc.assertFalse(
                    math.isclose(float(atual), float(cv), rel_tol=0.0, abs_tol=1e-9),
                    f"valor de calibração {cv!r} em {caminho}",
                )
        elif isinstance(atual, str):
            low = atual.lower()
            for lit in literais:
                if lit:
                    tc.assertNotIn(lit.lower(), low, f"texto de calibração {lit!r} em {caminho}")
            if not _parece_hash_ou_uuid(atual):
                for cv in valores:
                    tc.assertFalse(_contem_valor_numerico(atual, cv), f"valor de calibração {cv!r} em {caminho}: {atual[:160]!r}")


class _BaseMCP(unittest.TestCase):
    """Ambiente temporário isolado para cada teste."""

    def setUp(self) -> None:
        self._env_antes = {k: os.environ.get(k) for k in _ENV_CHAVES}
        preparar_ambiente("p3mf-mcp-")
        os.environ["PREPARAR3MF_IGNORAR_SLICER"] = "1"
        self.dados = Path(os.environ["PREPARAR3MF_DADOS"]).resolve()

    def tearDown(self) -> None:
        mcp_servidor.fechar_log()
        for k, v in self._env_antes.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    # -- atalhos ------------------------------------------------------------
    def _slots_3mf(self) -> None:
        servico.guardar_slots(slots_vermelho_azul_anycubic(vazios_com_chaves=True))

    def _slots_stl(self) -> None:
        servico.guardar_slots(slots_pla_plus_025_anycubic())

    def _calibrar_3mf(self) -> dict:
        return guardar_calibracao(_calibracao_3mf())

    def _calibrar_stl(self) -> dict:
        return guardar_calibracao(_calibracao_stl())

    def _literais(self, cal: dict) -> tuple:
        # Literais de 1-2 caracteres dariam falsos positivos em qualquer texto.
        return tuple(x for x in (NOME_CAL, FONTE_CAL, DATA_CAL, cal.get("id", ""), BOBINA_NOME_CAL)
                     if isinstance(x, str) and len(x) >= 3)

    def _pendentes(self) -> list[Path]:
        p = self.dados / "pendentes"
        return sorted(p.glob("*.json")) if p.is_dir() else []

    def _copiar_trabalho(self, nome: str) -> str:
        tid, pasta = servico.novo_trabalho_dir()
        shutil.copy2(FIXTURES / nome, pasta / nome)
        return tid


# ---- sanitização da vista --------------------------------------------------
class SanitizacaoVista(_BaseMCP):
    def test_redigir_texto_nao_estraga_numeros_alheios(self):
        sens = {0.037, 213, 9.3, NOME_CAL, FONTE_CAL}
        texto = f"{NOME_CAL}: 213 °C, flow 0.913, 9.3 mm³/s, 0.037; slot 0 e 1 e 9.33."
        limpo = mcp_vista.redigir_texto(texto, sens)
        self.assertNotIn(NOME_CAL, limpo)
        self.assertNotIn(FONTE_CAL, limpo)
        self.assertNotIn("213", limpo)
        self.assertNotIn("0.037", limpo)
        self.assertIn("slot 0 e 1", limpo)  # 0.037 não pode virar "0"
        self.assertIn("9.33", limpo)  # 9.3 não pode estragar 9.33

    def test_vista_diff_filtra_as_tres_listas_e_poe_nota_generica(self):
        diff = {
            "alteracoes": [
                {"chave": "nozzle_temperature", "de": 205, "para": 213, "motivo": f"Calibração {NOME_CAL}"},
                {"chave": "textured_plate_temp", "de": 55, "para": 60, "motivo": "Regra da mesa"},
            ],
            "removidas": [
                {"chave": "filament_flow_ratio", "valor_anterior": 0.98, "motivo": f"{FONTE_CAL}"},
                {"chave": "post_process", "valor_anterior": "rm -rf", "motivo": "removida por segurança"},
            ],
            "mantidas": [
                {"chave": "pressure_advance", "rotulo": "PA", "valor": 0.037, "unidade": "", "origem": "calibracao_usuario"},
                {"chave": "layer_height", "rotulo": "Altura", "valor": 0.2, "unidade": "mm"},
            ],
            "adicionadas": [
                {"chave": "filament_max_volumetric_speed", "valor": 9.3, "motivo": f"{NOME_CAL}"},
                {"chave": "nova_chave", "valor": "ok", "motivo": "adicionada"},
            ],
        }
        vista = mcp_vista.vista_diff(diff, houve_calibracao=True, sensiveis={213, 0.037, 9.3, NOME_CAL, FONTE_CAL})
        self.assertEqual(vista["nota_calibracoes"], mcp_vista.NOTA_CALIBRACAO)
        chaves = {a["chave"] for a in vista["alteracoes"]} | {a["chave"] for a in vista["removidas"]} | {
            a["chave"] for a in vista["mantidas"] if isinstance(a, dict)
        } | {a["chave"] for a in vista["adicionadas"]}
        for proibida in ("nozzle_temperature", "filament_flow_ratio", "pressure_advance", "filament_max_volumetric_speed"):
            self.assertNotIn(proibida, chaves)
        self.assertIn("textured_plate_temp", chaves)
        self.assertIn("post_process", chaves)
        self.assertIn("layer_height", chaves)
        self.assertIn("nova_chave", chaves)
        _sem_leaks(self, vista, literais=(NOME_CAL, FONTE_CAL))

    def test_vista_diff_3mf_mantidas_como_lista_de_chaves(self):
        diff = {"alteracoes": [], "removidas": [], "adicionadas": [],
                "mantidas": ["layer_height", "nozzle_temperature", "pressure_advance", "wall_loops"]}
        vista = mcp_vista.vista_diff(diff, houve_calibracao=True)
        self.assertEqual(vista["mantidas"], ["layer_height", "wall_loops"])
        self.assertEqual(vista["nota_calibracoes"], mcp_vista.NOTA_CALIBRACAO)

    def test_vista_slots_so_booleano_de_calibracao(self):
        self._slots_3mf()
        cal = self._calibrar_3mf()
        vista = mcp_vista.vista_slots(servico.ler_slots(), "0.4")
        self.assertEqual([s["calibracao_ativa"] for s in vista], [True, False, False, False])
        _sem_leaks(self, vista, literais=self._literais(cal))
        self.assertEqual(set(vista[0].keys()), {"indice", "nome", "marca", "cor", "material", "calibracao_ativa"})

    def test_vista_calibracoes_inativa_e_nao_usada(self):
        self._slots_3mf()
        self._calibrar_3mf()
        # O ficheiro usa o slot 2; o slot 1 tem calibração ativa mas não é usado.
        cal = mcp_vista.vista_calibracoes_slots(servico.ler_slots(), "0.4", usados=[2])
        self.assertEqual(cal["ativas"], [1])
        self.assertTrue(any(x["slot"] == 1 for x in cal["nao_usadas"]))
        # Bico diferente: a calibração de 0.4 fica inativa.
        cal2 = mcp_vista.vista_calibracoes_slots(servico.ler_slots(), "0.6", usados=None)
        self.assertEqual(cal2["ativas"], [])
        self.assertTrue(any(x["slot"] == 1 for x in cal2["inativas"]))
        _sem_leaks(self, cal, literais=())
        _sem_leaks(self, cal2, literais=())

    def test_vista_plano_3mf_com_calibracao_nao_expoe_valores(self):
        self._slots_3mf()
        cal = self._calibrar_3mf()
        tid = self._copiar_trabalho("bambu-multicor-pintado.3mf")
        plano = servico.propor_trabalho(tid, "0.4", "equilibrado", True)
        self.assertTrue(plano["pode_aplicar"])
        vista = mcp_vista.vista_plano(plano)
        _sem_leaks(self, vista, literais=self._literais(cal))
        self.assertTrue(vista["calibracoes"]["aplicada"])
        self.assertEqual(vista["calibracoes"]["slots"], [1])
        self.assertEqual(vista["diff"]["nota_calibracoes"], mcp_vista.NOTA_CALIBRACAO)
        self.assertIn("calibracao-aceite", {a["codigo"] for a in vista["avisos"]})
        self.assertTrue(vista["mapeamento"][0]["calibracao_ativa"])
        self.assertNotIn("calibracao", vista["mapeamento"][0])
        self.assertFalse(vista["mapeamento"][1]["calibracao_ativa"])
        for lista in ("alteracoes", "adicionadas", "removidas", "mantidas"):
            for item in vista["diff"][lista]:
                chave = item.get("chave") if isinstance(item, dict) else item
                self.assertNotIn(chave, mcp_vista.CAMPOS_CALIBRACAO)
        self.assertNotIn("recomendacoes_stl", vista["analise"])
        self.assertNotIn("overrides", vista["resultado_previsto"])
        self.assertNotIn("calibracao", vista["fonte"])
        self.assertEqual(vista["ia"]["estado"], "fallback")
        self.assertFalse(vista["ia"]["usou_ia"])
        self.assertIn("Sem IA configurada", vista["ia"]["mensagem"])

    def test_vista_plano_stl_com_calibracao_nao_expoe_valores(self):
        self._slots_stl()
        cal = self._calibrar_stl()
        tid = self._copiar_trabalho("cubo.stl")
        plano = servico.propor_trabalho(tid, "0.25", "funcional", True)
        self.assertTrue(plano["pode_aplicar"], plano.get("bloqueios"))
        vista = mcp_vista.vista_plano(plano)
        _sem_leaks(self, vista, literais=self._literais(cal))
        self.assertTrue(vista["calibracoes"]["aplicada"])
        self.assertEqual(vista["calibracoes"]["slots"], [1])
        self.assertEqual(vista["diff"]["nota_calibracoes"], mcp_vista.NOTA_CALIBRACAO)
        self.assertNotIn("recomendacoes_stl", vista["analise"])
        self.assertNotIn("overrides", vista["resultado_previsto"])
        self.assertNotIn("calibracao", vista["fonte"])
        self.assertIn("calibracao-aceite", {a["codigo"] for a in vista["avisos"]})
        chaves = {a["chave"] for a in vista["diff"]["alteracoes"]}
        self.assertFalse(chaves & mcp_vista.CAMPOS_CALIBRACAO)
        self.assertIn("textured_plate_temp", chaves)
        self.assertNotIn("nozzle_temperature", chaves)
        # A tabela original tinha 5 alterações controladas por calibração; nenhuma sobra.
        self.assertLess(len(chaves), 8)

    def test_vista_analise_stl_nao_expoe_recomendacoes(self):
        self._slots_stl()
        cal = self._calibrar_stl()
        from motor.analisar import analisar as analisar_ficheiro

        analise = analisar_ficheiro(str(FIXTURES / "cubo.stl"), servico.ler_slots(), "0.25", "funcional")
        self.assertIn("recomendacoes_stl", analise)  # a análise crua tem valores...
        vista = mcp_vista.vista_analise(analise)
        self.assertNotIn("recomendacoes_stl", vista)
        self.assertIn("calibracao-aceite", {a["codigo"] for a in vista["avisos"]})
        _sem_leaks(self, vista, literais=self._literais(cal))

    def test_vista_validacao_filtra_temperaturas_das_placas(self):
        self._slots_3mf()
        cal = self._calibrar_3mf()
        plano = {"pode_aplicar": True, "mapeamento_filamentos": [{"slot": 1, "calibracao": _calibracao_3mf()}]}
        resultado = {
            "plano_id": "p", "valido": True, "arquivo_saida_sha256": "a" * 64,
            "estrutural": {"ok": True, "erros": [], "original_intacto": True},
            "fatiamento": {"ok": True, "executado": True, "printer": "Anycubic Kobra S1 Max 0.4 nozzle",
                           "plates": [{"printer": "Anycubic Kobra S1 Max 0.4 nozzle", "layers": 10,
                                       "time_normal": "1h 2m 3s", "filament_g": "5.11",
                                       "bed_temperature": 60, "nozzle_temperature": 213,
                                       "nozzle_temperature_initial_layer": 223,
                                       "filament_flow_ratio": 0.913,
                                       "filament_max_volumetric_speed": 9.3,
                                       "pressure_advance": 0.037,
                                       "gcode": "C:/segredo/validacao.gcode"}]},
            "avisos": [{"codigo": "calibracao-difere-do-oficial", "nivel": "aviso", "mensagem": f"{NOME_CAL}: 213"}],
        }
        vista = mcp_vista.vista_validacao(resultado, plano)
        self.assertTrue(vista["valido"])
        self.assertEqual(vista["arquivo_saida_sha256"], "a" * 64)
        placa = vista["fatiamento"]["plates"][0]
        self.assertEqual(placa["layers"], 10)
        self.assertEqual(placa["time_normal"], "1h 2m 3s")
        self.assertEqual(placa["filament_g"], "5.11")
        for proibido in ("nozzle_temperature", "nozzle_temperature_initial_layer", "filament_flow_ratio",
                         "filament_max_volumetric_speed", "pressure_advance", "gcode"):
            self.assertNotIn(proibido, placa)
        _sem_leaks(self, vista, literais=self._literais(cal))

    def test_vista_abertura_nao_expoe_caminhos_do_slicer(self):
        vista = mcp_vista.vista_abertura({
            "plano_id": "p", "ok": True, "nunca_impresso": True, "nao_fatiado_ao_abrir": True,
            "arquivo": r"C:\data\dados\saidas\p\run\peca_preparado.3mf",
            "arquivo_sha256": "b" * 64,
            "slicer": {"mensagem": "aberto", "slicer_versao": "2.0.0.7", "slicer_exe": r"C:\Slicer\Anycubic.exe",
                       "caminho": r"C:\data\dados\saidas\p\run\peca_preparado.3mf",
                       "nunca_impresso": True, "nao_fatiado_ao_abrir": True},
        })
        self.assertEqual(vista["arquivo_nome"], "peca_preparado.3mf")
        self.assertTrue(vista["nunca_impresso"])
        self.assertTrue(vista["nao_fatiado_ao_abrir"])
        self.assertNotIn("slicer_exe", vista["slicer"])
        self.assertNotIn("caminho", vista["slicer"])
        self.assertNotIn("C:\\Slicer", _json(vista))
        _sem_leaks(self, vista, literais=())


# ---- ferramentas -----------------------------------------------------------
class EstadoEProporSlots(_BaseMCP):
    def test_estado_sem_chave_nem_calibracao(self):
        self._slots_3mf()
        r = mcp_servidor.estado()
        self.assertTrue(r["ok"])
        self.assertEqual(r["versao"], VERSAO)
        self.assertEqual(Path(r["dados_dir"]).resolve(), self.dados)
        self.assertFalse(r["ia"]["configurada"])
        self.assertFalse(r["ia"]["disponivel"])
        self.assertEqual(len(r["slots"]), 4)
        self.assertFalse(any(s["calibracao_ativa"] for s in r["slots"]))
        texto = _json(r)
        self.assertNotIn("chave_guardada", texto)
        self.assertNotIn("api_key", texto)
        _sem_leaks(self, r, literais=())

    def test_estado_com_chave_nao_devolve_chave(self):
        self._slots_3mf()
        segredo = "sk-teste-SUPER-SECRETA-123456"
        guardar_chave(segredo)
        r = mcp_servidor.estado()
        self.assertTrue(r["ia"]["configurada"])
        self.assertNotIn(segredo, _json(r))
        self.assertNotIn("chave_guardada", _json(r))
        self.assertNotIn("SUPER-SECRETA", _json(r))
        _sem_leaks(self, r, literais=(segredo,))

    def test_estado_local_sem_chave_fica_configurada_quando_ha_modelo(self):
        from ia.cliente import guardar_config

        self._slots_3mf()
        guardar_config({"provider": "local", "model": "qwen2.5:7b",
                        "base_url": "http://127.0.0.1:11434/v1", "enabled": True})
        r = mcp_servidor.estado()
        self.assertTrue(r["ia"]["configurada"])
        self.assertTrue(r["ia"]["disponivel"])
        self.assertEqual(r["ia"]["fornecedor"], "local")
        self.assertEqual(r["ia"]["modelo"], "qwen2.5:7b")
        self.assertNotIn("base_url", _json(r))
        guardar_config({"provider": "local", "enabled": False})
        r = mcp_servidor.estado()
        self.assertFalse(r["ia"]["configurada"])
        self.assertFalse(r["ia"]["disponivel"])

    def test_estado_com_calibracao_ativa_nao_expoe_valores(self):
        self._slots_3mf()
        cal = self._calibrar_3mf()
        r = mcp_servidor.estado()
        self.assertTrue(r["slots"][0]["calibracao_ativa"])
        self.assertFalse(r["slots"][1]["calibracao_ativa"])
        _sem_leaks(self, r, literais=self._literais(cal))

    def test_propor_slots_sem_ficheiro_e_leitura_apenas(self):
        self._slots_3mf()
        cal = self._calibrar_3mf()
        r = mcp_servidor.propor_slots()
        self.assertTrue(r["ok"])
        self.assertEqual(len(r["slots_atuais"]), 4)
        self.assertEqual(r["calibracoes"]["ativas"], [1])
        self.assertFalse((self.dados / "planos").exists())
        self.assertFalse((self.dados / "trabalhos").exists())
        _sem_leaks(self, r, literais=self._literais(cal))

    def test_propor_slots_com_3mf_nao_grava_e_nao_altera(self):
        self._slots_3mf()
        cal = self._calibrar_3mf()
        amostra = FIXTURES / "bambu-multicor-pintado.3mf"
        antes = _sha(amostra)
        r = mcp_servidor.propor_slots(str(amostra))
        self.assertTrue(r["ok"])
        self.assertEqual(r["tipo"], "3mf")
        self.assertEqual(len(r["sugestoes_correspondencia"]), 2)
        self.assertEqual([c["slot"] for c in r["sugestoes_correspondencia"]], [1, 2])
        self.assertIn("mistura-pla-petg", {a["codigo"] for a in r["avisos"]})
        self.assertEqual(r["calibracoes"]["ativas"], [1])
        self.assertEqual(_sha(amostra), antes)
        self.assertFalse((self.dados / "trabalhos").exists())
        self.assertFalse((self.dados / "planos").exists())
        _sem_leaks(self, r, literais=self._literais(cal))

    def test_propor_slots_avisa_calibracao_de_outro_bico(self):
        self._slots_3mf()
        cal = guardar_calibracao({**_calibracao_3mf(), "bico_mm": "0.25"})
        r = mcp_servidor.propor_slots(str(FIXTURES / "bambu-multicor-pintado.3mf"))
        self.assertTrue(r["ok"])
        self.assertEqual(r["calibracoes"]["ativas"], [])
        self.assertTrue(any(x["slot"] == 1 for x in r["calibracoes"]["inativas"]))
        self.assertIn("calibracao-inativa", {a["codigo"] for a in r["avisos"]})
        _sem_leaks(self, r, literais=self._literais(cal))

    def test_propor_slots_ficheiro_inexistente(self):
        r = mcp_servidor.propor_slots(str(FIXTURES / "nao-existe.3mf"))
        self.assertFalse(r["ok"])
        self.assertEqual(r["codigo"], "ficheiro-inexistente")

    def test_propor_slots_mais_de_4_cores(self):
        self._slots_3mf()
        r = mcp_servidor.propor_slots(str(RAIZ / "testes" / "fixtures" / "seis-cores.3mf"))
        self.assertTrue(r["ok"], r)
        self.assertIn("mais-de-4-cores", {a["codigo"] for a in r["avisos"]})
        _sem_leaks(self, r, literais=())

    def test_propor_slots_cor_fora_do_limiar(self):
        servico.guardar_slots([
            {"nome": "preto", "marca": "Anycubic", "cor": "#000000", "material": "PLA"},
            {"nome": "preto2", "marca": "Anycubic", "cor": "#000000", "material": "PLA"},
            {"nome": "", "cor": "", "material": ""},
            {"nome": "", "cor": "", "material": ""},
        ])
        r = mcp_servidor.propor_slots(str(FIXTURES / "bambu-multicor-pintado.3mf"))
        self.assertTrue(r["ok"], r)
        self.assertIn("cor-pouco-proxima", {a["codigo"] for a in r["avisos"]})
        _sem_leaks(self, r, literais=())


class AnalisarFerramenta(_BaseMCP):
    def test_analisar_copia_para_trabalhos_e_nao_chama_ia(self):
        self._slots_3mf()
        amostra = FIXTURES / "bambu-multicor-pintado.3mf"
        antes = _sha(amostra)
        with patch("ia.cliente.pedir_ia", side_effect=AssertionError("analisar não pode chamar a IA")):
            r = mcp_servidor.analisar(str(amostra), "0.4", "equilibrado")
        self.assertTrue(r["ok"], r)
        self.assertTrue(r["trabalho_id"])
        copia = self.dados / "trabalhos" / r["trabalho_id"] / "bambu-multicor-pintado.3mf"
        self.assertTrue(copia.is_file())
        self.assertEqual(_sha(amostra), antes)
        self.assertEqual(_sha(copia), antes)
        self.assertTrue(r["analise"]["valido"])
        self.assertNotIn("recomendacoes_stl", r["analise"])
        self.assertNotIn("hashes", r["analise"])
        self.assertIn("proximo_passo", r)

    def test_analisar_stl_com_calibracao_nao_expoe_valores(self):
        self._slots_stl()
        cal = self._calibrar_stl()
        r = mcp_servidor.analisar(str(FIXTURES / "cubo.stl"), "0.25", "funcional")
        self.assertTrue(r["ok"], r)
        self.assertTrue(r["analise"]["valido"])
        self.assertNotIn("recomendacoes_stl", r["analise"])
        self.assertIn("calibracao-aceite", {a["codigo"] for a in r["analise"]["avisos"]})
        _sem_leaks(self, r, literais=self._literais(cal))

    def test_analisar_ficheiro_corrompido_limpa_trabalho(self):
        r = mcp_servidor.analisar(str(FIXTURES / "corrompido.3mf"), "0.4", "equilibrado")
        self.assertFalse(r["ok"])
        self.assertTrue(r["codigo"])
        trabalhos = self.dados / "trabalhos"
        self.assertFalse(trabalhos.exists() and any(trabalhos.iterdir()))

    def test_analisar_extensao_invalida(self):
        r = mcp_servidor.analisar(str(RAIZ / "principal.py"), "0.4", "equilibrado")
        self.assertFalse(r["ok"])
        self.assertEqual(r["codigo"], "extensao-nao-suportada")


class ProporDefinicoesFerramenta(_BaseMCP):
    def test_fluxo_3mf_com_calibracao_nao_expoe_valores(self):
        self._slots_3mf()
        cal = self._calibrar_3mf()
        a = mcp_servidor.analisar(str(FIXTURES / "bambu-multicor-pintado.3mf"), "0.4", "equilibrado")
        self.assertTrue(a["ok"], a)
        r = mcp_servidor.propor_definicoes(a["trabalho_id"], "0.4", "equilibrado", True)
        self.assertTrue(r["ok"], r)
        self.assertTrue(r["pode_aplicar"], r.get("bloqueios"))
        self.assertEqual(len(r["sha256_plano"]), 64)
        self.assertEqual(r["ia"]["estado"], "fallback")
        self.assertFalse(r["ia"]["usou_ia"])
        self.assertTrue(r["calibracoes"]["aplicada"])
        self.assertEqual(r["diff"]["nota_calibracoes"], mcp_vista.NOTA_CALIBRACAO)
        self.assertTrue(any(x["calibracao_ativa"] for x in r["mapeamento"]))
        self.assertNotIn("recomendacoes_stl", r["analise"])
        _sem_leaks(self, r, literais=self._literais(cal))

    def test_fluxo_stl_com_calibracao_nao_expoe_valores(self):
        self._slots_stl()
        cal = self._calibrar_stl()
        a = mcp_servidor.analisar(str(FIXTURES / "cubo.stl"), "0.25", "funcional")
        self.assertTrue(a["ok"], a)
        r = mcp_servidor.propor_definicoes(a["trabalho_id"], "0.25", "funcional", True)
        self.assertTrue(r["ok"], r)
        self.assertTrue(r["pode_aplicar"], r.get("bloqueios"))
        self.assertTrue(r["calibracoes"]["aplicada"])
        self.assertEqual(r["diff"]["nota_calibracoes"], mcp_vista.NOTA_CALIBRACAO)
        self.assertNotIn("recomendacoes_stl", r["analise"])
        _sem_leaks(self, r, literais=self._literais(cal))

    def test_usar_ia_false_indica_nao_solicitada(self):
        self._slots_3mf()
        a = mcp_servidor.analisar(str(FIXTURES / "bambu-multicor-pintado.3mf"), "0.4", "equilibrado")
        r = mcp_servidor.propor_definicoes(a["trabalho_id"], "0.4", "equilibrado", False)
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["ia"]["estado"], "nao_solicitada")
        self.assertFalse(r["ia"]["usou_ia"])

    def test_plano_bloqueado_nao_tem_calibracao_aplicada(self):
        servico.guardar_slots([])
        self._calibrar_3mf()
        a = mcp_servidor.analisar(str(FIXTURES / "bambu-multicor-pintado.3mf"), "0.4", "equilibrado")
        r = mcp_servidor.propor_definicoes(a["trabalho_id"], "0.4", "equilibrado", True)
        self.assertTrue(r["ok"], r)
        self.assertFalse(r["pode_aplicar"])
        self.assertTrue(r["bloqueios"])
        self.assertFalse(r["calibracoes"]["aplicada"])
        self.assertEqual(r["diff"]["nota_calibracoes"] if "nota_calibracoes" in r["diff"] else None, None)
        _sem_leaks(self, r, literais=())

    def test_objetivo_invalido(self):
        a = mcp_servidor.analisar(str(FIXTURES / "bambu-multicor-pintado.3mf"), "0.4", "equilibrado")
        r = mcp_servidor.propor_definicoes(a["trabalho_id"], "0.4", "inexistente", True)
        self.assertFalse(r["ok"])
        self.assertEqual(r["codigo"], "objetivo-invalido")

    def test_trabalho_inexistente(self):
        r = mcp_servidor.propor_definicoes("00000000-0000-0000-0000-000000000000", "0.4", "equilibrado", True)
        self.assertFalse(r["ok"])
        self.assertEqual(r["codigo"], "trabalho-inexistente")


class AlterarSlotsFerramenta(_BaseMCP):
    def test_confirmar_altera_e_normaliza(self):
        self._slots_3mf()
        self._calibrar_3mf()
        u = _Utilizador("confirmar")
        with patch.object(mcp_servidor, "_acordar_app", side_effect=u.acordar):
            r = mcp_servidor.alterar_slots([
                {"slot": 3, "nome": "verde", "marca": "MarcaX", "cor": "verde", "material": "petg", "motivo": "Trocar bobina"},
                {"slot": 4, "cor": "#ABC", "motivo": "Ajustar cor"},
            ])
        u.esperar()
        self.assertEqual(u.erros, [])
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["estado"], "confirmado")
        self.assertEqual(len(u.pedidos), 1)
        dados = u.pedidos[0]["dados"]
        self.assertEqual(len(dados["slots"]), 4)
        self.assertEqual(len(dados["alteracoes"]), 5)
        self.assertTrue(all({"slot", "campo", "de", "para", "motivo"} <= set(a) for a in dados["alteracoes"]))
        self.assertTrue(all({"codigo", "nivel", "mensagem"} <= set(a) for a in dados["avisos"]))
        self.assertEqual(dados["slots"][2]["cor"], "#008000")
        self.assertEqual(dados["slots"][2]["material"], "PETG")
        self.assertEqual(dados["slots"][3]["cor"], "#aabbcc")
        salvos = servico.ler_slots()
        self.assertEqual(salvos[2]["cor"], "#008000")
        self.assertEqual(salvos[2]["material"], "PETG")
        self.assertEqual(salvos[2]["nome"], "verde")
        self.assertEqual(salvos[3]["cor"], "#aabbcc")
        self.assertEqual(salvos[0], {**slots_vermelho_azul_anycubic(vazios_com_chaves=True)[0], "indice": 1})
        self.assertEqual([s["calibracao_ativa"] for s in r["slots"]], [True, False, False, False])
        self.assertEqual(self._pendentes(), [])
        _sem_leaks(self, r, literais=())
        _sem_leaks(self, dados, literais=())

    def test_rejeitar_nao_altera_nada(self):
        self._slots_3mf()
        self._calibrar_3mf()
        antes = servico.ler_slots()
        u = _Utilizador("rejeitar")
        with patch.object(mcp_servidor, "_acordar_app", side_effect=u.acordar):
            r = mcp_servidor.alterar_slots([
                {"slot": 1, "material": "PETG", "cor": "#000000", "motivo": "Mudar de bobina"},
            ])
        u.esperar()
        self.assertEqual(u.erros, [])
        self.assertFalse(r["ok"])
        self.assertEqual(r["estado"], "rejeitado")
        self.assertIn("rejeitou", r["mensagem"])
        self.assertEqual(servico.ler_slots(), antes)
        self.assertEqual(self._pendentes(), [])
        avisos = u.pedidos[0]["dados"]["avisos"]
        self.assertIn("calibracao-inativa", {a["codigo"] for a in avisos})
        _sem_leaks(self, r, literais=())
        _sem_leaks(self, u.pedidos[0]["dados"], literais=())

    def test_sem_alteracoes_nao_cria_pendente(self):
        self._slots_3mf()
        u = _Utilizador("confirmar")
        with patch.object(mcp_servidor, "_acordar_app", side_effect=u.acordar):
            r = mcp_servidor.alterar_slots([{"slot": 1, "cor": "#c83232", "material": "PLA", "motivo": "Igual"}])
        self.assertTrue(r["ok"])
        self.assertEqual(r["estado"], "sem_alteracoes")
        self.assertEqual(u.pedidos, [])
        self.assertEqual(self._pendentes(), [])

    def test_validacoes(self):
        self._slots_3mf()
        casos = [
            ([], "alteracoes-em-falta"),
            ([{"slot": 1, "cor": "azul"}], "motivo-obrigatorio"),
            ([{"slot": 1, "motivo": "x"}], "campos-em-falta"),
            ([{"slot": 5, "nome": "x", "motivo": "x"}], "slot-invalido"),
            ([{"slot": True, "nome": "x", "motivo": "x"}], "slot-invalido"),
            ([{"slot": 1, "material": "ABS", "motivo": "x"}], "material-invalido"),
            ([{"slot": 1, "cor": "roxo-inventado", "motivo": "x"}], "cor-invalida"),
            ([{"slot": 1, "nome": "x", "motivo": "x", "extra": 1}], "campo-desconhecido"),
            ([{"slot": 1, "nome": 123, "motivo": "x"}], "valor-invalido"),
        ]
        for alteracoes, codigo in casos:
            with self.subTest(codigo=codigo, alteracoes=alteracoes):
                r = mcp_servidor.alterar_slots(alteracoes)
                self.assertFalse(r["ok"])
                self.assertEqual(r["codigo"], codigo)
        self.assertEqual(self._pendentes(), [])

    def test_expirado_nao_altera(self):
        self._slots_3mf()
        antes = servico.ler_slots()
        with patch.object(mcp_servidor, "ESPERA_DECISAO_S", 1.0), \
                patch.object(mcp_servidor, "_acordar_app", return_value={"ok": True}):
            r = mcp_servidor.alterar_slots([{"slot": 3, "nome": "novo", "motivo": "Teste"}])
        self.assertFalse(r["ok"])
        self.assertEqual(r["estado"], "expirado")
        self.assertEqual(servico.ler_slots(), antes)
        self.assertEqual(self._pendentes(), [])

    def test_app_indisponivel_remove_pendente(self):
        self._slots_3mf()
        antes = servico.ler_slots()
        with patch.object(mcp_servidor, "_acordar_app", return_value={"ok": False}):
            r = mcp_servidor.alterar_slots([{"slot": 3, "nome": "novo", "motivo": "Teste"}])
        self.assertFalse(r["ok"])
        self.assertEqual(r["estado"], "app-indisponivel")
        self.assertEqual(r["mensagem"], "Abre o Preparar 3MF e tenta outra vez.")
        self.assertEqual(servico.ler_slots(), antes)
        self.assertEqual(self._pendentes(), [])


class AplicarValidarAbrir(_BaseMCP):
    def _preparar_plano(self, *, calibrar: bool = False):
        self._slots_3mf()
        if calibrar:
            self._calibrar_3mf()
        a = mcp_servidor.analisar(str(FIXTURES / "bambu-multicor-pintado.3mf"), "0.4", "equilibrado")
        self.assertTrue(a["ok"], a)
        p = mcp_servidor.propor_definicoes(a["trabalho_id"], "0.4", "equilibrado", True)
        self.assertTrue(p["ok"], p)
        self.assertTrue(p["pode_aplicar"], p.get("bloqueios"))
        return p["plano_id"], p["sha256_plano"]

    def test_aplicar_confirmar_cria_saida(self):
        cal = self._calibrar_3mf()
        pid, sha = self._preparar_plano()
        amostra = FIXTURES / "bambu-multicor-pintado.3mf"
        antes = _sha(amostra)
        u = _Utilizador("confirmar")
        with patch.object(mcp_servidor, "_acordar_app", side_effect=u.acordar):
            r = mcp_servidor.aplicar(pid)
        u.esperar()
        self.assertEqual(u.erros, [])
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["estado"], "confirmado")
        self.assertEqual(r["plano_id"], pid)
        self.assertEqual(len(r["sha256_saida"]), 64)
        self.assertTrue(r["ficheiro_criado"].endswith(".3mf"))
        pasta = Path(r["pasta_saida"])
        self.assertTrue((pasta / r["ficheiro_criado"]).is_file())
        self.assertEqual(len(u.pedidos), 1)
        dados = u.pedidos[0]["dados"]
        self.assertEqual(set(dados), {"plano_id", "sha256_plano"})
        self.assertEqual(dados["sha256_plano"], sha)
        plano = servico.carregar_plano(pid)
        self.assertTrue(plano.get("aplicado_em"))
        self.assertEqual(plano.get("saida_3mf_sha256"), r["sha256_saida"])
        self.assertEqual(_sha(amostra), antes)
        self.assertEqual(self._pendentes(), [])
        _sem_leaks(self, r, literais=self._literais(cal))
        _sem_leaks(self, dados, literais=self._literais(cal))

    def test_aplicar_rejeitar_nao_cria_saida(self):
        pid, _ = self._preparar_plano()
        u = _Utilizador("rejeitar")
        with patch.object(mcp_servidor, "_acordar_app", side_effect=u.acordar):
            r = mcp_servidor.aplicar(pid)
        u.esperar()
        self.assertEqual(u.erros, [])
        self.assertFalse(r["ok"])
        self.assertEqual(r["estado"], "rejeitado")
        self.assertIn("rejeitou", r["mensagem"])
        plano = servico.carregar_plano(pid)
        self.assertNotIn("aplicado_em", plano)
        self.assertFalse((self.dados / "saidas" / pid).exists())
        self.assertEqual(self._pendentes(), [])

    def test_aplicar_bloqueado_nao_cria_pendente(self):
        servico.guardar_slots([])
        a = mcp_servidor.analisar(str(FIXTURES / "bambu-multicor-pintado.3mf"), "0.4", "equilibrado")
        p = mcp_servidor.propor_definicoes(a["trabalho_id"], "0.4", "equilibrado", True)
        self.assertFalse(p["pode_aplicar"])
        r = mcp_servidor.aplicar(p["plano_id"])
        self.assertFalse(r["ok"])
        self.assertEqual(r["codigo"], "plano-bloqueado")
        self.assertEqual(self._pendentes(), [])

    def test_aplicar_duas_vezes_bloqueia(self):
        pid, _ = self._preparar_plano()
        u = _Utilizador("confirmar")
        with patch.object(mcp_servidor, "_acordar_app", side_effect=u.acordar):
            r1 = mcp_servidor.aplicar(pid)
        u.esperar()
        self.assertTrue(r1["ok"], r1)
        r2 = mcp_servidor.aplicar(pid)
        self.assertFalse(r2["ok"])
        self.assertEqual(r2["codigo"], "plano-ja-aplicado")
        self.assertEqual(self._pendentes(), [])

    def test_validar_antes_de_aplicar_falha(self):
        pid, _ = self._preparar_plano()
        r = mcp_servidor.validar(pid)
        self.assertFalse(r["ok"])
        self.assertEqual(r["codigo"], "nao-aplicado")

    def test_abrir_depois_de_validacao_falhada_nao_abre(self):
        pid, sha = self._preparar_plano()
        servico.aplicar_plano(pid, True, sha)
        with patch("ponte_slicer.cli.fatiar_teste", side_effect=ErroPreparacao(
            "fatiamento-falhou", "O fatiamento de teste não concluiu.",
        )):
            v = mcp_servidor.validar(pid)
        self.assertTrue(v["ok"], v)
        self.assertFalse(v["valido"])
        self.assertFalse(v["fatiamento"]["ok"])
        with patch("ponte_slicer.cli.abrir_no_slicer") as abrir_mock:
            a = mcp_servidor.abrir(pid)
        self.assertFalse(a["ok"])
        self.assertIn(a["codigo"], ("validacao-em-falta", "validacao-fatiamento-falhou"))
        abrir_mock.assert_not_called()

    def test_aplicar_plano_alterado_depois_do_pedido_falha(self):
        pid, _ = self._preparar_plano()
        threads: list[threading.Thread] = []

        def acordar(timeout_s: float = 0.0) -> dict:
            pedido = pendentes.listar()[-1]
            caminho = self.dados / "planos" / (pid + ".json")
            plano = json.loads(caminho.read_text(encoding="utf-8"))
            plano["alterado_depois_do_pedido"] = True
            caminho.write_text(json.dumps(plano, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

            def responder():
                time.sleep(0.1)
                pendentes.decidir(pedido["id"], "confirmar")

            t = threading.Thread(target=responder, daemon=True)
            t.start()
            threads.append(t)
            return {"ok": True}

        with patch.object(mcp_servidor, "_acordar_app", side_effect=acordar):
            r = mcp_servidor.aplicar(pid)
        for t in threads:
            t.join(timeout=10)
        self.assertFalse(r["ok"])
        self.assertEqual(r["estado"], "erro")
        self.assertEqual(r["codigo"], "confirmacao-desatualizada")
        self.assertFalse((self.dados / "saidas" / pid).exists())
        self.assertNotIn("aplicado_em", servico.carregar_plano(pid))
        self.assertEqual(self._pendentes(), [])

    def test_validar_e_abrir(self):
        pid, sha = self._preparar_plano()
        servico.aplicar_plano(pid, True, sha)
        # Antes de validar, abrir tem de recusar e não chamar o Slicer.
        with patch("ponte_slicer.cli.abrir_no_slicer") as abrir_mock:
            r = mcp_servidor.abrir(pid)
        self.assertFalse(r["ok"])
        self.assertEqual(r["codigo"], "validacao-em-falta")
        abrir_mock.assert_not_called()
        # Validar com fatiamento simulado (a estrutura é validada a sério).
        falso_fatiamento = {
            "ok": True, "printer": "Anycubic Kobra S1 Max 0.4 nozzle",
            "process": "0.20mm Standard @Anycubic Kobra S1 Max 0.4 nozzle",
            "filaments": "Anycubic PLA", "warnings": [],
            "plates": [{"gcode": "x.gcode", "printer": "Anycubic Kobra S1 Max 0.4 nozzle",
                        "process": "0.20mm Standard @Anycubic Kobra S1 Max 0.4 nozzle",
                        "filament": "Anycubic PLA", "filament_g": "5.11", "layers": 100,
                        "time_normal": "1h 2m 3s", "bed_temperature": 60,
                        "nozzle_temperature": 220, "filament_flow_ratio": 0.98,
                        "filament_max_volumetric_speed": 15.0, "pressure_advance": 0.04}],
        }
        with patch("ponte_slicer.cli.fatiar_teste", return_value=falso_fatiamento):
            v = mcp_servidor.validar(pid)
        self.assertTrue(v["ok"], v)
        self.assertTrue(v["valido"], v)
        self.assertTrue(v["estrutural"]["ok"], v["estrutural"])
        self.assertTrue(v["fatiamento"]["ok"])
        self.assertEqual(len(v["arquivo_saida_sha256"]), 64)
        self.assertNotIn("calibracao-aceite", {a["codigo"] for a in v["avisos"]})
        placa = v["fatiamento"]["plates"][0]
        self.assertEqual(placa["layers"], 100)
        self.assertEqual(placa["time_normal"], "1h 2m 3s")
        self.assertEqual(placa["filament_g"], "5.11")
        for proibido in ("nozzle_temperature", "filament_flow_ratio", "filament_max_volumetric_speed", "pressure_advance"):
            self.assertNotIn(proibido, placa)
        # Agora abrir deve funcionar e nunca imprimir/fatiar.
        with patch("ponte_slicer.cli.abrir_no_slicer", return_value={
            "mensagem": "aberto", "slicer_versao": "2.0.0.7", "slicer_exe": r"C:\Slicer\Anycubic.exe",
            "origem_ponte": "direta", "nunca_impresso": True, "nao_fatiado_ao_abrir": True,
        }) as abrir_mock:
            a = mcp_servidor.abrir(pid)
        abrir_mock.assert_called_once()
        self.assertTrue(a["ok"], a)
        self.assertTrue(a["nunca_impresso"])
        self.assertTrue(a["nao_fatiado_ao_abrir"])
        self.assertTrue(a["arquivo_nome"].endswith("_preparado.3mf"))
        self.assertNotIn("slicer_exe", a["slicer"])
        self.assertNotIn("C:\\Slicer", _json(a))
        plano = servico.carregar_plano(pid)
        self.assertTrue(plano.get("aberto_em"))
        _sem_leaks(self, v, literais=())
        _sem_leaks(self, a, literais=())


# ---- acordar a app (sem janelas reais) ------------------------------------
class _ProcFalso:
    def __init__(self, wait_code=0, poll_code=None):
        self.wait_code = wait_code
        self.poll_code = poll_code
        self.returncode = poll_code
        self.wait_chamado = False

    def wait(self, timeout=None):
        self.wait_chamado = True
        if isinstance(self.wait_code, Exception):
            raise self.wait_code
        return self.wait_code

    def poll(self):
        return self.poll_code


class AcordarApp(unittest.TestCase):
    def test_localizar_em_codigo_fonte_usa_principal(self):
        with patch.object(mcp_janela, "dados_dir", return_value=Path(r"C:\dados-teste")):
            cmd = mcp_janela.localizar_comando_app()
        self.assertIsNotNone(cmd)
        self.assertEqual(cmd[0], sys.executable)
        self.assertTrue(cmd[1].endswith("principal.py"))
        self.assertIn("--dados", cmd)
        self.assertEqual(cmd[cmd.index("--dados") + 1], r"C:\dados-teste")
        self.assertNotIn("--sem-browser", cmd)
        self.assertNotIn("--sem-reutilizar", cmd)

    def test_sessao_viva_reabre_sem_segundo_servidor(self):
        fake = _ProcFalso(wait_code=0, poll_code=0)
        cmd_visto = {}
        def popen(cmd):
            cmd_visto["cmd"] = cmd
            return fake
        with patch.object(mcp_janela, "localizar_comando_app", return_value=["C:\\fake\\Preparar3MF.exe", "--dados", "D:\\d"]), \
                patch.object(mcp_janela, "_popen", side_effect=popen), \
                patch.object(mcp_janela.sessao, "viva", return_value={"porta": 1, "token": "x"}):
            r = mcp_janela.acordar_app(timeout_s=5)
        self.assertTrue(r["ok"], r)
        self.assertTrue(r.get("reaberta"))
        self.assertTrue(fake.wait_chamado)
        self.assertEqual(cmd_visto["cmd"][0], "C:\\fake\\Preparar3MF.exe")
        self.assertNotIn("--sem-browser", cmd_visto["cmd"])
        self.assertNotIn("--sem-reutilizar", cmd_visto["cmd"])

    def test_sem_sessao_espera_a_sessao_aparecer(self):
        fake = _ProcFalso(wait_code=0, poll_code=None)
        with patch.object(mcp_janela, "localizar_comando_app", return_value=["C:\\fake\\Preparar3MF.exe"]), \
                patch.object(mcp_janela, "_popen", return_value=fake), \
                patch.object(mcp_janela.sessao, "viva", side_effect=[None, {"porta": 1, "token": "x"}]), \
                patch.object(mcp_janela.sessao, "ler", return_value=None):
            r = mcp_janela.acordar_app(timeout_s=5)
        self.assertTrue(r["ok"], r)
        self.assertFalse(r.get("reaberta"))

    def test_app_nao_encontrada(self):
        with patch.object(mcp_janela, "localizar_comando_app", return_value=None):
            r = mcp_janela.acordar_app(timeout_s=1)
        self.assertFalse(r["ok"])
        self.assertEqual(r["mensagem"], "Abre o Preparar 3MF e tenta outra vez.")

    def test_congelado_usa_o_irmao_na_mesma_pasta(self):
        with tempfile.TemporaryDirectory(prefix="p3mf-mcp-frozen-") as d:
            base = Path(d)
            nome_mcp = "Preparar3MF-MCP.exe" if os.name == "nt" else "Preparar3MF-MCP"
            nome_app = "Preparar3MF.exe" if os.name == "nt" else "Preparar3MF"
            mcp = base / nome_mcp
            app = base / nome_app
            mcp.write_text("x", encoding="utf-8")
            app.write_text("x", encoding="utf-8")
            if os.name != "nt":
                os.chmod(app, 0o755)
            with patch.object(sys, "frozen", True, create=True), \
                    patch.object(sys, "executable", str(mcp)), \
                    patch.object(mcp_janela, "dados_dir", return_value=base / "dados"):
                cmd = mcp_janela.localizar_comando_app()
        self.assertEqual(cmd, [str(app), "--dados", str(base / "dados")])

    def test_arranque_falhado_devolve_erro(self):
        fake = _ProcFalso(wait_code=0, poll_code=1)
        with patch.object(mcp_janela, "localizar_comando_app", return_value=["C:\\fake\\Preparar3MF.exe"]), \
                patch.object(mcp_janela, "_popen", return_value=fake), \
                patch.object(mcp_janela.sessao, "viva", return_value=None), \
                patch.object(mcp_janela.sessao, "ler", return_value=None):
            r = mcp_janela.acordar_app(timeout_s=2)
        self.assertFalse(r["ok"])
        self.assertEqual(r["mensagem"], "Abre o Preparar 3MF e tenta outra vez.")


# ---- entrypoint ------------------------------------------------------------
class Entrypoint(unittest.TestCase):
    def test_versao_escreve_so_no_stderr(self):
        proc = subprocess.run(
            [sys.executable, str(RAIZ / "mcp_principal.py"), "--versao"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=str(RAIZ),
        )
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout, "")
        self.assertIn(VERSAO, proc.stderr)

    def test_dados_por_argumento(self):
        with tempfile.TemporaryDirectory(prefix="p3mf-mcp-dados-") as d:
            params = StdioServerParameters(
                command=sys.executable,
                args=[str(RAIZ / "mcp_principal.py"), "--dados", d],
                env={"PREPARAR3MF_IGNORAR_SLICER": "1", "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"},
                cwd=str(RAIZ),
            )

            async def correr():
                async with Client(params, read_timeout_seconds=40) as client:
                    resultado = await client.call_tool("estado", {})
                    return "".join(
                        getattr(c, "text", "") for c in resultado.content if getattr(c, "type", "") == "text"
                    )

            texto = asyncio.run(correr())
        estado = json.loads(texto)
        self.assertTrue(estado["ok"])
        self.assertEqual(Path(estado["dados_dir"]).resolve(), Path(d).resolve())


# ---- protocolo stdio real --------------------------------------------------
class ProtocoloStdio(unittest.TestCase):
    def test_initialize_tools_list_estado(self):
        esperadas = {"estado", "propor_slots", "alterar_slots", "analisar", "propor_definicoes", "aplicar", "validar", "abrir"}
        with tempfile.TemporaryDirectory(prefix="p3mf-mcp-stdio-") as d:
            env = {
                "PREPARAR3MF_DADOS": d,
                "PREPARAR3MF_IGNORAR_SLICER": "1",
                "PYTHONIOENCODING": "utf-8",
                "PYTHONUTF8": "1",
            }
            params = StdioServerParameters(
                command=sys.executable,
                args=[str(RAIZ / "mcp_principal.py")],
                env=env,
                cwd=str(RAIZ),
            )

            async def correr():
                async with Client(params, read_timeout_seconds=40) as client:
                    ferramentas = await client.list_tools()
                    resultado = await client.call_tool("estado", {})
                    texto = "".join(
                        getattr(c, "text", "") for c in resultado.content if getattr(c, "type", "") == "text"
                    )
                    return {
                        "info": client.server_info,
                        "instructions": client.instructions,
                        "tools": [(t.name, t.description) for t in ferramentas.tools],
                        "is_error": resultado.is_error,
                        "texto": texto,
                    }

            dados = asyncio.run(correr())
        self.assertIsNotNone(dados["info"])
        self.assertEqual(dados["info"].name, "preparar3mf")
        self.assertEqual(dados["info"].version, VERSAO)
        self.assertIsInstance(dados["instructions"], str)
        self.assertIn("ORDEM DE USO", dados["instructions"])
        self.assertIn("nunca imprimas", dados["instructions"])
        self.assertIn("clique humano na janela", dados["instructions"])
        self.assertIn("confirmar na janela", dados["instructions"])
        self.assertIn("DADOS NÃO CONFIÁVEIS", dados["instructions"])
        self.assertIn("nunca peças", dados["instructions"])
        self.assertEqual(len(dados["tools"]), 8)
        self.assertEqual({n for n, _ in dados["tools"]}, esperadas)
        descricoes = dict(dados["tools"])
        self.assertIn("Passo 1", descricoes["estado"])
        self.assertIn("confirmação", descricoes["alterar_slots"])
        self.assertIn("confirmação", descricoes["aplicar"])
        self.assertIn("NÃO chama a IA", descricoes["analisar"])
        self.assertIn("validado", descricoes["abrir"])
        self.assertIn("validação", descricoes["abrir"])
        self.assertIn("sem valores de calibração", descricoes["validar"])
        self.assertFalse(dados["is_error"])
        estado = json.loads(dados["texto"])
        self.assertTrue(estado["ok"])
        self.assertEqual(estado["versao"], VERSAO)
        self.assertEqual(Path(estado["dados_dir"]).resolve(), Path(d).resolve())
        self.assertFalse(estado["ia"]["configurada"])
        self.assertFalse(estado["slicer"]["instalado"])
        self.assertNotIn("chave_guardada", dados["texto"])
        _sem_leaks(self, estado, literais=())


if __name__ == "__main__":
    unittest.main(verbosity=2)
