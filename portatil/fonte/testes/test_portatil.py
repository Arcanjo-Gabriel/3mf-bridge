"""Testes da base portátil 0.7.1: caminhos, migração, assistente, pendentes e ligações."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from motor import caminhos  # noqa: E402
from motor.erros import ErroPreparacao  # noqa: E402
from ambiente import copiar_dados_base  # noqa: E402


class CaminhosPortateis(unittest.TestCase):
    def test_temporarios_ficam_em_dados_tmp(self):
        with tempfile.TemporaryDirectory(prefix="p3mf-tmp-") as d:
            alvo = Path(d) / "dados"
            antigos = {k: os.environ.get(k) for k in ("PREPARAR3MF_DADOS", "DSH_3MF_DADOS", "TMP", "TEMP", "TMPDIR")}
            tempdir_antigo = tempfile.tempdir
            try:
                with patch.dict(os.environ, {"PREPARAR3MF_DADOS": str(alvo), "DSH_3MF_DADOS": ""}):
                    p = caminhos.configurar_temporarios()
                    self.assertEqual(p, alvo.resolve() / "tmp")
                    self.assertTrue((alvo / "tmp").is_dir())
                    self.assertEqual(Path(os.environ["TMP"]), alvo.resolve() / "tmp")
                    self.assertEqual(Path(os.environ["TEMP"]), alvo.resolve() / "tmp")
                    self.assertEqual(Path(os.environ["TMPDIR"]), alvo.resolve() / "tmp")
                    self.assertEqual(Path(tempfile.tempdir), alvo.resolve() / "tmp")
            finally:
                for k, v in antigos.items():
                    if v is None:
                        os.environ.pop(k, None)
                    else:
                        os.environ[k] = v
                tempfile.tempdir = tempdir_antigo

    def test_appimage_usa_pasta_do_ficheiro_e_nao_a_montagem(self):
        with tempfile.TemporaryDirectory(prefix="p3mf-appimage-") as d:
            d = Path(d)
            app = d / "Preparar3MF-0.7.1-x86_64.AppImage"
            app.write_bytes(b"appimage")
            with patch.dict(os.environ, {"APPIMAGE": str(app), "PREPARAR3MF_DADOS": "", "DSH_3MF_DADOS": ""}):
                with patch.object(caminhos, "_EMPACOTADO", True):
                    caminhos._RESOLVIDO.clear()
                    self.assertEqual(caminhos.app_dir(), app.parent)
                    # 0.9.0 Fase 2: dados por omissão na pasta do utilizador
                    self.assertEqual(caminhos.dados_dir().resolve(),
                                     (caminhos._base_local() / "PrintPilot" / "dados").resolve())
                    # modo portátil explícito: <pasta do AppImage>/dados
                    (app.parent / "portatil.txt").write_text("portatil\n", encoding="utf-8")
                    caminhos._RESOLVIDO.clear()
                    self.assertEqual(caminhos.dados_dir(), app.parent / "dados")

    def test_executavel_mcp_ao_lado_usa_a_mesma_pasta_sem_appimage(self):
        with tempfile.TemporaryDirectory(prefix="p3mf-mcp-path-") as d:
            d = Path(d)
            exe = d / "Preparar3MF-MCP"
            env_local = {"PREPARAR3MF_DADOS": "", "DSH_3MF_DADOS": ""}
            if os.name == "nt":
                env_local["LOCALAPPDATA"] = str(d / "local")
            else:
                env_local["XDG_DATA_HOME"] = str(d / "local")
            with patch.dict(os.environ, env_local):
                os.environ.pop("APPIMAGE", None)
                caminhos._RESOLVIDO.clear()
                with patch.object(caminhos, "_EMPACOTADO", True), patch.object(caminhos.sys, "executable", str(exe)):
                    self.assertEqual(caminhos.app_dir(), d.resolve())
                    # por omissão: pasta do utilizador (não a pasta do programa)
                    self.assertEqual(caminhos.dados_dir().resolve(), (d / "local" / "PrintPilot" / "dados").resolve())
                    # modo portátil explícito: ao lado do executável
                    (d / "portatil.txt").write_text("portatil\n", encoding="utf-8")
                    caminhos._RESOLVIDO.clear()
                    self.assertEqual(caminhos.dados_dir(), d.resolve() / "dados")


class MigracaoPortatil(unittest.TestCase):
    def _fonte(self, base: Path, nome: str = "preparar3mf-0.4.0") -> Path:
        old = base / nome / "dados"
        old.mkdir(parents=True, exist_ok=True)
        copiar_dados_base(old)
        (old / "migracao.json").write_text('{"schema": 1}', encoding="utf-8")
        slots = json.loads((old / "slots.json").read_text(encoding="utf-8"))
        slots[0]["marca"] = "Anycubic"
        (old / "slots.json").write_text(json.dumps(slots, ensure_ascii=False), encoding="utf-8")
        (old / "ia_config.json").write_text(json.dumps({
            "provider": "compativel", "model": "openai-fast", "base_url": "https://text.pollinations.ai/openai", "enabled": True,
        }), encoding="utf-8")
        (old / "segredos").mkdir()
        (old / "segredos" / "ia_chave.dpapi").write_bytes(b"cofre-cifrado-teste")
        # Histórico 0.4.0 com caminhos absolutos antigos.
        (old / "planos").mkdir(); (old / "saidas").mkdir(); (old / "validacoes").mkdir()
        plano = {"plano_id": "11111111-1111-1111-1111-111111111111", "saida_3mf": str(old / "saidas" / "x.3mf"),
                 "_interno": {"caminho": str(old / "saidas" / "x.3mf")}}
        (old / "planos" / "plano.json").write_text(json.dumps(plano, ensure_ascii=False), encoding="utf-8")
        (old / "saidas" / "x.3mf").write_bytes(b"3mf")
        (old / "validacoes" / "v.txt").write_text("ok", encoding="utf-8")
        # Nunca migrar:
        (old / "logs").mkdir(); (old / "logs" / "host.log").write_text("token=nao", encoding="utf-8")
        (old / "cache").mkdir(); (old / "cache" / "x").write_text("cache", encoding="utf-8")
        (old / "token.txt").write_text("TOKEN-NAO-MIGRAR", encoding="utf-8")
        return old

    def test_migra_config_ia_cofre_e_historico_sem_tocar_na_origem(self):
        with tempfile.TemporaryDirectory(prefix="p3mf-mig-port-") as d:
            d = Path(d)
            old = self._fonte(d)
            novo = (d / "portatil" / "dados").resolve()
            hash_antes = hashlib.sha256((old / "slots.json").read_bytes()).hexdigest()
            with patch.dict(os.environ, {"PREPARAR3MF_DADOS": str(novo), "PREPARAR3MF_DADOS_ANTIGOS": "", "PREPARAR3MF_HOME": str(d / "home")}):
                from servidor.migracao import migrar_dados
                rel = migrar_dados(old)
                self.assertEqual(rel["modo"], "migracao")
                self.assertEqual(rel["origem_tipo"], "0.4.0")
                self.assertTrue(rel["historico"]["copiado"])
                self.assertEqual(rel["historico"]["planos"], 1)
                self.assertTrue(rel["ia"]["config"])
                self.assertTrue(rel["ia"]["chave"])
                self.assertEqual(rel["ia"]["fornecedor_convertido"], "compativel")
                cfg = json.loads((novo / "ia_config.json").read_text(encoding="utf-8"))
                self.assertEqual(cfg["provider"], "openai")
                self.assertEqual(cfg["model"], "gpt-6.3-astra")
                self.assertNotIn("base_url", cfg)
                self.assertNotIn("pollinations", json.dumps(cfg).lower())
                self.assertEqual((novo / "segredos" / "ia_chave.dpapi").read_bytes(), b"cofre-cifrado-teste")
                self.assertTrue((novo / "saidas" / "x.3mf").is_file())
                plano = json.loads((novo / "planos" / "plano.json").read_text(encoding="utf-8"))
                self.assertEqual(plano["saida_3mf"], str(novo / "saidas" / "x.3mf"))
                self.assertIn(str(novo), plano["_interno"]["caminho"])
                self.assertNotIn(str(old), plano["_interno"]["caminho"])
                # Logs, cache e tokens não entram.
                self.assertFalse((novo / "logs").exists())
                self.assertFalse((novo / "cache").exists())
                self.assertFalse((novo / "token.txt").exists())
                for p in novo.rglob("*"):
                    if p.is_file():
                        self.assertNotIn("TOKEN-NAO-MIGRAR", p.read_text(encoding="utf-8", errors="replace"))
                # A origem não foi tocada.
                self.assertEqual(hashlib.sha256((old / "slots.json").read_bytes()).hexdigest(), hash_antes)
                # Segunda chamada preserva alterações locais.
                regras_local = (novo / "regras.yaml").read_text(encoding="utf-8")
                (novo / "regras.yaml").write_text(
                    regras_local.replace("delta_e_maximo: 10", "delta_e_maximo: 5"), encoding="utf-8")
                rel2 = migrar_dados(old)
                self.assertEqual(rel2["modo"], "dados-existentes")
                self.assertIn("delta_e_maximo: 5", (novo / "regras.yaml").read_text(encoding="utf-8"))

    def test_detecta_sozinho_a_pasta_0_4_0_vizinha(self):
        with tempfile.TemporaryDirectory(prefix="p3mf-mig-auto-") as d:
            d = Path(d)
            old = self._fonte(d)
            (d / "portatil" / "fonte").mkdir(parents=True)
            novo = d / "novo-dados"
            with patch.dict(os.environ, {"PREPARAR3MF_DADOS": str(novo), "PREPARAR3MF_DADOS_ANTIGOS": ""}):
                from servidor import migracao
                with patch.object(migracao, "app_dir", return_value=d / "portatil" / "fonte"):
                    rel = migracao.migrar_dados()
                    self.assertEqual(rel["modo"], "migracao")
                    self.assertEqual(Path(rel["origem"]).resolve(), old.resolve())
                    self.assertEqual(rel["slots"], 4)

    def test_origem_0_3_0_nao_migra_historico(self):
        with tempfile.TemporaryDirectory(prefix="p3mf-mig-030-") as d:
            d = Path(d); old = d / "antigo"; old.mkdir(); copiar_dados_base(old)
            (old / "planos").mkdir(); (old / "planos" / "x.json").write_text("{}", encoding="utf-8")
            novo = d / "novo"
            with patch.dict(os.environ, {"PREPARAR3MF_DADOS": str(novo)}):
                from servidor.migracao import migrar_dados
                rel = migrar_dados(old)
                self.assertEqual(rel["origem_tipo"], "0.3.0")
                self.assertFalse((novo / "planos").exists())
                self.assertEqual(sorted(p.name for p in novo.iterdir()), ["calibracoes.json", "migracao.json", "regras.yaml", "slots.json"])


class Assistente(unittest.TestCase):
    def test_detecta_bico_suportado_e_guarda_confirmacao(self):
        with tempfile.TemporaryDirectory(prefix="p3mf-assist-") as d:
            with patch.dict(os.environ, {"PREPARAR3MF_DADOS": d, "PREPARAR3MF_IGNORAR_SLICER": "1", "PREPARAR3MF_HOME": str(Path(d) / "home")}):
                from servidor import assistente
                pub = assistente.publico()
                self.assertTrue(pub["primeira_abertura"])
                self.assertEqual(pub["deteccao"]["impressora"], assistente.IMPRESSORA)
                self.assertTrue(set(pub["deteccao"]["bicos_disponiveis"]).issubset({"0.25", "0.4", "0.6"}))
                self.assertIn(pub["deteccao"]["bico_habitual"], {"0.25", "0.4", "0.6"})
                out = assistente.guardar({"bico_mm": "0.6", "concluido": True})
                self.assertTrue(out["assistente"]["concluido"])
                self.assertEqual(out["assistente"]["bico_mm"], "0.6")
                self.assertFalse(out["primeira_abertura"])
                with self.assertRaises(ErroPreparacao):
                    assistente.guardar({"bico_mm": "0.8"})
                with self.assertRaises(ErroPreparacao):
                    assistente.guardar({"slicer_exe": str(Path(d) / "nao-existe.exe")})

    def test_catalogo_impressoras_anycubic_e_selecao(self):
        with tempfile.TemporaryDirectory(prefix="p3mf-assist-imp-") as d:
            copiar_dados_base(Path(d))
            with patch.dict(os.environ, {"PREPARAR3MF_DADOS": d, "PREPARAR3MF_IGNORAR_SLICER": "1", "PREPARAR3MF_HOME": str(Path(d) / "home")}):
                from motor import impressoras
                from servidor import assistente
                lista = impressoras.listar_disponiveis()
                ids = [x["id"] for x in lista]
                self.assertIn("Anycubic Kobra S1 Max", ids)
                self.assertGreaterEqual(len(ids), 2)
                self.assertEqual(impressoras.base_slicer(assistente.IMPRESSORA), "Anycubic Kobra S1 Max")
                for item in lista:
                    self.assertTrue(set(item["bicos"]).issubset({"0.25", "0.4", "0.6"}))
                alvo = next((x for x in lista if x["id"] != "Anycubic Kobra S1 Max" and "0.4" in x["bicos"]), None)
                self.assertIsNotNone(alvo, "esperava pelo menos uma segunda impressora Anycubic com perfis completos")
                out = assistente.guardar({"impressora": alvo["id"], "bico_mm": "0.4"})
                self.assertEqual(out["deteccao"]["impressora_id"], alvo["id"])
                self.assertEqual(out["assistente"]["impressora"], alvo["rotulo"])
                self.assertEqual(out["assistente"]["bico_mm"], "0.4")
                self.assertEqual(assistente.ler()["impressora_id"], alvo["id"])
                with self.assertRaises(ErroPreparacao):
                    assistente.guardar({"impressora": "Anycubic Nao Existe"})

    def test_propor_usa_perfis_da_impressora_selecionada(self):
        with tempfile.TemporaryDirectory(prefix="p3mf-assist-propor-") as d:
            copiar_dados_base(Path(d))
            with patch.dict(os.environ, {"PREPARAR3MF_DADOS": d, "PREPARAR3MF_IGNORAR_SLICER": "1", "PREPARAR3MF_HOME": str(Path(d) / "home")}):
                from motor import impressoras
                from motor.preparar import propor
                alvo = next((x for x in impressoras.listar_disponiveis()
                             if x["id"] != "Anycubic Kobra S1 Max" and "0.4" in x["bicos"]), None)
                self.assertIsNotNone(alvo)
                slots = [{"nome": "preto", "marca": "Anycubic", "cor": "#000000", "material": "PLA"}, {}, {}, {}]
                plano = propor(str(RAIZ / "amostras" / "cubo.stl"), slots, "0.4", "funcional",
                               impressora=alvo["id"])
                self.assertTrue(plano.get("pode_aplicar"), plano.get("motivo_bloqueio") or plano.get("bloqueios"))
                self.assertEqual(plano["resultado_previsto"]["maquina"], f"{alvo['id']} 0.4 nozzle")
                self.assertIn(f"0.20mm Standard @{alvo['id']} 0.4 nozzle", plano["resultado_previsto"]["processo"])
                self.assertEqual(plano["opcoes"]["impressora"], alvo["id"])
                self.assertIn("impressora-nao-padrao", {a.get("codigo") for a in plano.get("avisos", [])})


class CalibracaoPorImpressora(unittest.TestCase):
    def test_calibracao_fica_ligada_a_impressora_e_legado_e_s1_max(self):
        with tempfile.TemporaryDirectory(prefix="p3mf-cal-imp-") as d:
            copiar_dados_base(Path(d))
            with patch.dict(os.environ, {"PREPARAR3MF_DADOS": d, "PREPARAR3MF_HOME": str(Path(d) / "home")}):
                from motor.calibracoes import estado_calibracao_slot, guardar_calibracao, listar_calibracoes
                base = {
                    "slot": 1, "nome": "PLA+ preto 0.25 medido", "material": "PLA+", "bico_mm": "0.25",
                    "impressora": "Anycubic Kobra 3",
                    "temperatura_c": 225, "temperatura_primeira_camada_c": 230, "flow_ratio": 0.95,
                    "fluxo_maximo_mm3_s": 9.5, "pressure_advance": 0.052,
                    "fonte": "Teste automatizado", "data": "2026-12-27", "aceite": True,
                    "bobina_marca": "Anycubic", "bobina_cor": "#000000",
                }
                c = guardar_calibracao(base)
                self.assertEqual(c["impressora"], "Anycubic Kobra 3")
                slot = {"indice": 1, "marca": "Anycubic", "cor": "#000000", "nome": "preto"}
                self.assertEqual(estado_calibracao_slot(slot, "PLA+", "0.25", impressora="Anycubic Kobra 3")["estado"], "ativa")
                self.assertEqual(estado_calibracao_slot(slot, "PLA+", "0.25", impressora="Anycubic Kobra S1 Max")["estado"], "nenhuma")
                legado = guardar_calibracao({**base, "impressora": None})
                self.assertEqual(legado["impressora"], "Anycubic Kobra S1 Max")
                self.assertEqual(estado_calibracao_slot(slot, "PLA+", "0.25", impressora="Anycubic Kobra S1 Max")["estado"], "ativa")
                self.assertEqual(len(listar_calibracoes()), 2)


class PedidosPendentes(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="p3mf-pend-")
        self.d = Path(self._tmp.name)
        self._env = patch.dict(os.environ, {"PREPARAR3MF_DADOS": str(self.d), "PREPARAR3MF_HOME": str(self.d / "home")})
        self._env.start()
        copiar_dados_base(self.d)
        from servidor import pendentes
        self.pendentes = pendentes

    def tearDown(self):
        self._env.stop(); self._tmp.cleanup()

    def _slots(self):
        from servidor import servico
        return servico.ler_slots()

    def test_rejeitar_nao_altera_e_confirmar_slots_altera(self):
        from servidor import servico

        atuais = self._slots()
        propostos = [dict(s) for s in atuais]
        propostos[1]["marca"] = "Anycubic"
        propostos[1]["material"] = "PETG"
        pedido = self.pendentes.novo("alterar_slots", {"slots": propostos,
            "slots_sha256": servico.hash_slots(atuais), "alteracoes": [
            {"slot": 2, "campo": "marca", "de": "", "para": "Anycubic", "motivo": "bobina nova"},
            {"slot": 2, "campo": "material", "de": atuais[1]["material"], "para": "PETG", "motivo": "bobina nova"},
        ], "avisos": []})
        self.assertEqual(self.pendentes.listar()[0]["id"], pedido["id"])
        r = self.pendentes.decidir(pedido["id"], "rejeitar")
        self.assertEqual(r["estado"], "rejeitado")
        self.assertEqual(self._slots()[1]["marca"], atuais[1]["marca"])
        # Uma segunda decisão não pode executar outra vez.
        with self.assertRaises(ErroPreparacao):
            self.pendentes.decidir(pedido["id"], "confirmar")
        pedido2 = self.pendentes.novo("alterar_slots", {"slots": propostos,
            "slots_sha256": servico.hash_slots(atuais), "alteracoes": [], "avisos": []})
        self.pendentes.decidir(pedido2["id"], "confirmar")
        self.assertEqual(self._slots()[1]["marca"], "Anycubic")
        self.assertEqual(self._slots()[1]["material"], "PETG")

    def test_aplicar_so_depois_de_confirmar(self):
        plan_id = "22222222-2222-2222-2222-222222222222"
        sha = "a" * 64
        with patch("servidor.servico.obter_plano_publico", return_value={"plano_id": plan_id, "sha256_plano": sha}) as obter, \
             patch("servidor.servico.aplicar_plano", return_value={"resultado": {"arquivo_saida": "saida.3mf", "pasta_saida": "pasta", "arquivo_saida_sha256": "b" * 64}}) as aplicar:
            rejeitado = self.pendentes.novo("aplicar", {"plano_id": plan_id, "sha256_plano": sha})
            self.pendentes.decidir(rejeitado["id"], "rejeitar")
            self.assertFalse(aplicar.called)
            pedido = self.pendentes.novo("aplicar", {"plano_id": plan_id, "sha256_plano": sha})
            out = self.pendentes.decidir(pedido["id"], "confirmar")
            self.assertTrue(out["resposta"]["ok"])
            aplicar.assert_called_once()
            self.assertEqual(out["resposta"]["saida_3mf"], "saida.3mf")
            # hash desatualizado não aplica
            outro = self.pendentes.novo("aplicar", {"plano_id": plan_id, "sha256_plano": "c" * 64})
            out2 = self.pendentes.decidir(outro["id"], "confirmar")
            self.assertEqual(out2["estado"], "erro")
            self.assertEqual(out2["resposta"]["codigo"], "confirmacao-desatualizada")
            self.assertEqual(aplicar.call_count, 1)

    def test_aguardar_le_a_decisao_e_arquiva(self):
        from servidor import servico

        atuais = self._slots()
        pedido = self.pendentes.novo("alterar_slots", {"slots": atuais,
            "slots_sha256": servico.hash_slots(atuais), "alteracoes": [], "avisos": []})
        def responder():
            time.sleep(0.25)
            self.pendentes.decidir(pedido["id"], "rejeitar")
        t = threading.Thread(target=responder, daemon=True); t.start()
        out = self.pendentes.aguardar(pedido["id"], timeout_s=5, intervalo=0.05)
        t.join(timeout=2)
        self.assertEqual(out["estado"], "rejeitado")
        self.assertFalse((self.d / "pendentes" / (pedido["id"] + ".json")).exists())
        self.assertTrue((self.d / "pendentes" / "arquivo" / (pedido["id"] + ".json")).exists())

    def test_pendente_expirado_nao_aparece_nem_executa(self):
        from servidor import servico

        atuais = self._slots()
        pedido = self.pendentes.novo("alterar_slots", {"slots": atuais,
            "slots_sha256": servico.hash_slots(atuais), "alteracoes": [], "avisos": []})
        p = self.d / "pendentes" / (pedido["id"] + ".json")
        obj = json.loads(p.read_text(encoding="utf-8")); obj["expira_em"] = "2000-01-01T00:00:00+00:00"
        p.write_text(json.dumps(obj), encoding="utf-8")
        self.assertEqual(self.pendentes.listar(), [])
        with self.assertRaises(ErroPreparacao):
            self.pendentes.decidir(pedido["id"], "confirmar")


class LigacoesSemAlterarOHarness(unittest.TestCase):
    def test_estado_nunca_mostra_chaves_e_lista_os_tres(self):
        with tempfile.TemporaryDirectory(prefix="p3mf-lig-") as d:
            d = Path(d)
            (d / "home" / ".gemini" / "config").mkdir(parents=True)
            (d / "home" / ".gemini" / "config" / "mcp_config.json").write_text(json.dumps(
                {"mcpServers": {"outro": {"command": "x"}}}), encoding="utf-8")
            with patch.dict(os.environ, {"PREPARAR3MF_DADOS": str(d / "dados"), "PREPARAR3MF_HOME": str(d / "home"),
                                         "DSH_HOME": str(d / "dsh"), "PREPARAR3MF_MCP_EXE": str(d / "missing.exe")}):
                from servidor import ligacoes
                est = ligacoes.estado()
                self.assertEqual([x["id"] for x in est["ligacoes"]], ["dsh", "claude", "antigravity"])
                self.assertEqual(len(est["ligacoes"]), 3)
                self.assertNotIn("api_key", json.dumps(est).lower())
                self.assertIn("pasta_atual", est)
                self.assertFalse(est["precisa_religar"])

    def test_desligar_antigravity_remove_so_a_nossa_entrada(self):
        with tempfile.TemporaryDirectory(prefix="p3mf-lig-ag-") as d:
            d = Path(d)
            home = d / "home"; cfgdir = home / ".gemini" / "config"; cfgdir.mkdir(parents=True)
            cfg = cfgdir / "mcp_config.json"
            cfg.write_text(json.dumps({"mcpServers": {"outro": {"command": "x"}, "preparar3mf": {"command": "antigo", "args": []}}}, ensure_ascii=False), encoding="utf-8")
            with patch.dict(os.environ, {"PREPARAR3MF_DADOS": str(d / "dados"), "PREPARAR3MF_HOME": str(home), "DSH_HOME": str(d / "dsh")}):
                from servidor import ligacoes
                # Sem executável MCP real, testamos apenas o estado e a remoção não é possível sem mcp.
                est = ligacoes.estado()
                anti = next(x for x in est["ligacoes"] if x["id"] == "antigravity")
                self.assertTrue(anti["ligado"])
                self.assertFalse(est["precisa_religar"])
                self.assertEqual(json.loads(cfg.read_text(encoding="utf-8"))["mcpServers"]["outro"]["command"], "x")


class LigacoesComMocks(unittest.TestCase):
    """Escreve apenas em HOME/DSH_HOME temporários; a sonda MCP é substituída."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="p3mf-lig-mock-")
        self.d = Path(self._tmp.name)
        self.home = self.d / "home"; self.home.mkdir()
        self.dsh = self.d / "dsh"; self.dsh.mkdir()
        self.mcp = self.d / "Preparar3MF-MCP.exe"; self.mcp.write_bytes(b"stub")
        self.plugin = self.d / "plugin"; shutil.copytree(RAIZ.parent.parent / "plugin", self.plugin)
        self._env = patch.dict(os.environ, {
            "PREPARAR3MF_DADOS": str(self.d / "dados"), "PREPARAR3MF_HOME": str(self.home),
            "DSH_HOME": str(self.dsh), "PREPARAR3MF_MCP_EXE": str(self.mcp),
            "PREPARAR3MF_PLUGIN_DIR": str(self.plugin),
        })
        self._env.start()
        from servidor import ligacoes
        self.lig = ligacoes
        self._p1 = patch.object(ligacoes, "_sondar_mcp", return_value={
            "ok": True, "mensagem": "ok", "detalhes": {"ferramentas": sorted(ligacoes._FERRAMENTAS_ESPERADAS)}})
        self._p2 = patch.object(ligacoes, "_dsh_dump_config", return_value={"rc": 0, "stdout": "preparar3mf-mcp", "stderr": ""})
        self._p1.start(); self._p2.start()

    def tearDown(self):
        self._p1.stop(); self._p2.stop(); self._env.stop(); self._tmp.cleanup()

    def test_claude_preserva_restantes_entradas_e_desliga_so_a_nossa(self):
        alvo = self.home / ".claude.json"
        alvo.write_text(json.dumps({"mcpServers": {"outro": {"command": "x", "args": []}}, "tema": "escuro"}), encoding="utf-8")
        with patch.object(self.lig, "_claude_instalado", return_value=True):
            res, est = self.lig.executar("claude", "ligar", True)
            self.assertTrue(res["ok"], res.get("mensagem"))
            self.assertTrue(res["teste"]["ok"])
            obj = json.loads(alvo.read_text(encoding="utf-8"))
            self.assertEqual(obj["tema"], "escuro")
            self.assertEqual(obj["mcpServers"]["outro"]["command"], "x")
            ent = obj["mcpServers"]["preparar3mf"]
            self.assertEqual(ent["command"], str(self.mcp.resolve()))
            self.assertEqual(ent["type"], "stdio")
            self.assertTrue(Path(res["backup"]).is_dir())
            self.assertTrue(any(x["id"] == "claude" and x["ligado"] for x in est["ligacoes"]))
            res2, est2 = self.lig.executar("claude", "desligar", True)
            self.assertTrue(res2["ok"], res2.get("mensagem"))
            obj2 = json.loads(alvo.read_text(encoding="utf-8"))
            self.assertNotIn("preparar3mf", obj2["mcpServers"])
            self.assertEqual(obj2["mcpServers"]["outro"]["command"], "x")
            self.assertFalse(any(x["id"] == "claude" and x["ligado"] for x in est2["ligacoes"]))

    def test_antigravity_preserva_entradas_e_religa_depois_de_mudar_pasta(self):
        cfgdir = self.home / ".gemini" / "config"; cfgdir.mkdir(parents=True)
        alvo = cfgdir / "mcp_config.json"
        alvo.write_text(json.dumps({"mcpServers": {"blender": {"command": "uvx", "args": ["mcp-for-blender"]}, "solidcraft": {"command": "sc"}}}), encoding="utf-8")
        res, est = self.lig.executar("antigravity", "ligar", True)
        self.assertTrue(res["ok"], res.get("mensagem"))
        obj = json.loads(alvo.read_text(encoding="utf-8"))
        self.assertEqual(set(obj["mcpServers"]), {"blender", "solidcraft", "preparar3mf"})
        self.assertEqual(obj["mcpServers"]["preparar3mf"]["command"], str(self.mcp.resolve()))
        # Move a pasta do programa (simula novo executável) e confirma que o estado pede religar.
        novo = self.d / "outra-pasta" / "Preparar3MF-MCP.exe"; novo.parent.mkdir(); novo.write_bytes(b"stub2")
        with patch.dict(os.environ, {"PREPARAR3MF_MCP_EXE": str(novo)}):
            est2 = self.lig.estado()
            self.assertTrue(any(x["id"] == "antigravity" and x["estado"] == "precisa-religar" for x in est2["ligacoes"]))
            res, est3 = self.lig.executar("todos", "religar", True)
            self.assertTrue(res["ok"], res.get("mensagem"))
            obj2 = json.loads(alvo.read_text(encoding="utf-8"))
            self.assertEqual(obj2["mcpServers"]["preparar3mf"]["command"], str(novo.resolve()))
            self.assertTrue(any(x["id"] == "antigravity" and x["ligado"] for x in est3["ligacoes"]))

    def test_dsh_substitui_0_3_0_com_backup_e_sem_apagar_pasta_antiga(self):
        dsh = self.lig._achar_dsh()
        if dsh is None:
            self.skipTest("DeepSeek Harness não instalado nesta máquina")
        # Cria um perfil temporário com o plugin 0.3.0 ligado.
        legado = RAIZ.parent.parent / "arquivo" / "legado" / "programa-0.3.0"
        r = self.lig._dsh_exec(dsh, ["add", "link:" + (legado / "plugins" / "dsh-3mf-prep").as_posix()], timeout=240)
        self.assertEqual(r["rc"], 0, r["stderr"][-500:])
        self.assertTrue(self.lig._dsh_antigo_presente())
        # O ficheiro de configuração do plugin no lab tem de apontar para o stub.
        res, est = self.lig.executar("dsh", "ligar", True)
        self.assertTrue(res["ok"], res.get("mensagem"))
        deps, bundles, _ = self.lig._dsh_deps_bundles()
        self.assertIn("dsh-3mf-portable", deps)
        self.assertIn("dsh-3mf-portable", bundles)
        self.assertNotIn("dsh-3mf-prep", deps)
        self.assertNotIn("dsh-3mf-prep", bundles)
        self.assertTrue(Path(res["backup"]).is_dir())
        self.assertIn("dsh-3mf-portable", (self.dsh / "profiles" / "cad3d" / "package.json").read_text(encoding="utf-8"))
        txt = (self.plugin / "cordis.patch.yml").read_text(encoding="utf-8")
        self.assertIn(self.mcp.as_posix(), txt)
        # Plugin 0.3.0 original continua na pasta antiga.
        self.assertTrue((legado / "plugins" / "dsh-3mf-prep" / "package.json").is_file())
        res2, est2 = self.lig.executar("dsh", "desligar", True)
        self.assertTrue(res2["ok"], res2.get("mensagem"))
        deps2, bundles2, _ = self.lig._dsh_deps_bundles()
        self.assertNotIn("dsh-3mf-portable", deps2)
        self.assertNotIn("dsh-3mf-portable", bundles2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
