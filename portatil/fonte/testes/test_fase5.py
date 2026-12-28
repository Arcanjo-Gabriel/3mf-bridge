"""Testes das melhorias pós-0.6.0: presets, pesquisa, lote, comparação, IA e migração."""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))
sys.path.insert(0, str(Path(__file__).resolve().parent))

SLOTS_PLA = [
    {"indice": 1, "nome": "preto", "marca": "Anycubic", "cor": "#000000", "material": "PLA"},
    {"indice": 2, "nome": "", "marca": "", "cor": "", "material": ""},
    {"indice": 3, "nome": "", "marca": "", "cor": "", "material": ""},
    {"indice": 4, "nome": "", "marca": "", "cor": "", "material": ""},
]


class Fase5(unittest.TestCase):
    def _ambiente(self, prefixo: str = "p3mf-fase5-"):
        tmp = tempfile.TemporaryDirectory(prefix=prefixo)
        self.addCleanup(tmp.cleanup)
        dados = Path(tmp.name)
        for n in ("slots.json", "regras.yaml", "calibracoes.json"):
            shutil.copy2(RAIZ / "dados-base" / n, dados / n)
        env = patch.dict(os.environ, {
            "PREPARAR3MF_DADOS": str(dados), "PREPARAR3MF_IGNORAR_SLICER": "1",
            "PREPARAR3MF_HOME": str(dados / "home"),
        })
        env.start()
        self.addCleanup(env.stop)
        from servidor import servico
        servico.guardar_slots(SLOTS_PLA)
        return dados

    def _novo_trabalho(self, nome: str = "cubo.stl") -> tuple[str, Path]:
        from servidor import servico
        tid, pasta = servico.novo_trabalho_dir()
        alvo = pasta / nome
        shutil.copy2(RAIZ / "amostras" / "cubo.stl", alvo)
        return tid, alvo

    # ---- presets de trabalho ------------------------------------------------
    def test_presets_trabalho_validacao_e_persistencia(self):
        from servidor import servico
        from motor.erros import ErroPreparacao

        dados = self._ambiente()
        r = servico.guardar_preset_trabalho({
            "nome": "Rápido PLA",
            "opcoes": {"bico_mm": "0.4", "objetivo": "equilibrado", "impressora": "Anycubic Kobra S1 Max",
                       "usar_ia": False, "suporte_variante": "sem_suportes", "campo_ignorado": "x"},
        })
        preset = r["preset"]
        self.assertEqual(preset["nome"], "Rápido PLA")
        self.assertNotIn("campo_ignorado", preset["opcoes"])
        self.assertEqual(preset["opcoes"]["bico_mm"], "0.4")
        self.assertTrue((dados / "presets_trabalho.json").is_file())
        self.assertEqual([p["id"] for p in servico.listar_presets_trabalho()], [preset["id"]])
        # atualizar o mesmo preset
        r2 = servico.guardar_preset_trabalho({"id": preset["id"], "nome": "Rápido PLA 2",
                                              "opcoes": {"bico_mm": "0.6", "objetivo": "funcional"}})
        self.assertEqual(r2["preset"]["id"], preset["id"])
        self.assertEqual(r2["preset"]["nome"], "Rápido PLA 2")
        self.assertEqual(r2["preset"]["opcoes"]["bico_mm"], "0.6")
        self.assertEqual(r2["preset"]["criado_em"], preset["criado_em"])
        # duplicado, bico inválido, nome vazio e opções vazias
        with self.assertRaises(ErroPreparacao) as ctx:
            servico.guardar_preset_trabalho({"nome": "rápido pla 2", "opcoes": {"bico_mm": "0.4"}})
        self.assertEqual(ctx.exception.codigo, "preset-duplicado")
        with self.assertRaises(ErroPreparacao) as ctx:
            servico.guardar_preset_trabalho({"nome": "Outro", "opcoes": {"bico_mm": "0.9"}})
        self.assertEqual(ctx.exception.codigo, "preset-invalido")
        with self.assertRaises(ErroPreparacao) as ctx:
            servico.guardar_preset_trabalho({"nome": "", "opcoes": {"bico_mm": "0.4"}})
        self.assertEqual(ctx.exception.codigo, "preset-invalido")
        with self.assertRaises(ErroPreparacao) as ctx:
            servico.guardar_preset_trabalho({"nome": "Vazio", "opcoes": {"outro": 1}})
        self.assertEqual(ctx.exception.codigo, "preset-invalido")
        # remover
        rem = servico.remover_preset_trabalho(preset["id"])
        self.assertEqual(rem["removidos"], 1)
        self.assertEqual(servico.listar_presets_trabalho(), [])
        with self.assertRaises(ErroPreparacao) as ctx:
            servico.remover_preset_trabalho(preset["id"])
        self.assertEqual(ctx.exception.codigo, "preset-inexistente")

    # ---- histórico pesquisável ---------------------------------------------
    def test_historico_pesquisavel_planos_e_divisoes(self):
        from servidor import servico, divisao as svc_div

        dados = self._ambiente()
        (dados / "planos").mkdir()
        (dados / "planos" / "p1.json").write_text(json.dumps({
            "plano_id": "11111111-1111-1111-1111-111111111111", "tipo": "stl", "criado_em": "2026-12-28T10:00:00+00:00",
            "opcoes": {"objetivo": "equilibrado", "bico_mm": "0.4", "marca": "Anycubic", "marca_id": "anycubic"},
            "analise": {"ficheiro": {"nome": "cubo-estrela.stl"}}, "pode_aplicar": True,
        }), encoding="utf-8")
        (dados / "planos" / "p2.json").write_text(json.dumps({
            "plano_id": "22222222-2222-2222-2222-222222222222", "tipo": "3mf", "criado_em": "2026-12-28T11:00:00+00:00",
            "opcoes": {"objetivo": "funcional", "bico_mm": "0.6", "marca": "Bambu Lab", "marca_id": "bambu"},
            "analise": {"ficheiro": {"nome": "caixa-azul.3mf"}}, "pode_aplicar": False,
        }), encoding="utf-8")
        self.assertEqual(len(servico.listar_planos()), 2)
        self.assertEqual([p["plano_id"] for p in servico.listar_planos(q="estrela")],
                         ["11111111-1111-1111-1111-111111111111"])
        self.assertEqual([p["plano_id"] for p in servico.listar_planos(q="CAIXA")],
                         ["22222222-2222-2222-2222-222222222222"])
        self.assertEqual([p["plano_id"] for p in servico.listar_planos(q="funcional")],
                         ["22222222-2222-2222-2222-222222222222"])
        self.assertEqual(servico.listar_planos(q="nao-existe"), [])
        self.assertEqual(len(servico.listar_planos(limite=1)), 1)
        # divisões
        (dados / "divisoes").mkdir()
        (dados / "divisoes" / "d1.json").write_text(json.dumps({
            "divisao_id": "d1", "tipo": "divisao", "estado": "aplicado", "criado_em": "2026-12-28T10:00:00+00:00",
            "trabalho": {"nome": "caixa-azul.stl"},
            "opcoes": {"eixo": "X", "marca": "Creality", "suporte_variante": "auto", "multiplo": True, "posicao_mm": 10},
            "resumo": {"todas_validadas": True}, "partes": [{}, {}, {}],
        }), encoding="utf-8")
        (dados / "divisoes" / "d2.json").write_text(json.dumps({
            "divisao_id": "d2", "tipo": "divisao", "estado": "planeado", "criado_em": "2026-12-28T11:00:00+00:00",
            "trabalho": {"nome": "peca-verde.stl"},
            "opcoes": {"eixo": "Z", "marca": "Anycubic", "suporte_variante": "sem_suportes", "multiplo": False, "posicao_mm": 5},
            "resumo": {}, "partes": [],
        }), encoding="utf-8")
        self.assertEqual([x["divisao_id"] for x in svc_div.listar(q="azul")], ["d1"])
        self.assertEqual([x["divisao_id"] for x in svc_div.listar(q="ANYCUBIC")], ["d2"])
        self.assertEqual([x["divisao_id"] for x in svc_div.listar(q="planeado")], ["d2"])
        self.assertEqual(svc_div.listar(q="inexistente"), [])
        self.assertEqual(len(svc_div.listar(limite=1)), 1)

    # ---- modo lote ----------------------------------------------------------
    def test_modo_lote_propoe_sem_aplicar_nem_alterar_originais(self):
        from servidor import servico
        from motor.erros import ErroPreparacao

        dados = self._ambiente()
        t1, f1 = self._novo_trabalho("cubo1.stl")
        t2, f2 = self._novo_trabalho("cubo2.stl")
        h1, h2 = f1.read_bytes(), f2.read_bytes()
        lote = servico.propor_lote([t1, t2, "00000000-0000-0000-0000-000000000000"], "0.4", "equilibrado", False)
        self.assertEqual(lote["total"], 3)
        self.assertEqual(lote["ok"], 2)
        self.assertEqual(lote["falhas"], 1)
        self.assertTrue(lote["nunca_aplicou"])
        for item in lote["itens"][:2]:
            self.assertTrue(item["ok"], item)
            self.assertTrue(item.get("plano_id"))
            self.assertTrue((dados / "planos" / f"{item['plano_id']}.json").is_file())
        falha = lote["itens"][2]
        self.assertFalse(falha["ok"])
        self.assertEqual(falha["erro"]["codigo"], "trabalho-inexistente")
        self.assertFalse((dados / "saidas").exists())
        self.assertEqual(f1.read_bytes(), h1)
        self.assertEqual(f2.read_bytes(), h2)
        with self.assertRaises(ErroPreparacao) as ctx:
            servico.propor_lote([], "0.4", "equilibrado", False)
        self.assertEqual(ctx.exception.codigo, "lote-invalido")
        with self.assertRaises(ErroPreparacao) as ctx:
            servico.propor_lote([f"id-{i}" for i in range(21)], "0.4", "equilibrado", False)
        self.assertEqual(ctx.exception.codigo, "lote-invalido")

    # ---- comparação lado a lado --------------------------------------------
    def test_comparacao_lado_a_lado(self):
        from servidor import servico

        self._ambiente()
        t1, _f1 = self._novo_trabalho("cubo.stl")
        a = servico.propor_trabalho(t1, "0.4", "equilibrado", False)
        b = servico.propor_trabalho(t1, "0.4", "funcional", False)
        comp = servico.comparar_planos_lado_a_lado(a["plano_id"], b["plano_id"])
        self.assertEqual(comp["a"]["objetivo"], "equilibrado")
        self.assertEqual(comp["b"]["objetivo"], "funcional")
        self.assertTrue(comp["iguais"]["original_sha256"])
        self.assertFalse(comp["iguais"]["objetivo"])
        self.assertIn("config_diferencas_total", comp)
        self.assertIsInstance(comp["config_diferencas"], list)
        igual = servico.comparar_planos_lado_a_lado(a["plano_id"], a["plano_id"])
        self.assertTrue(all(igual["iguais"].values()))
        self.assertEqual(igual["config_diferencas_total"], 0)

    # ---- IA controlada: rejeitar sugestões ---------------------------------
    def test_rejeitar_sugestoes_ia_recalcula_o_plano(self):
        from ia.aplicacao import aplicar_ia_ao_plano
        from servidor import servico
        from motor.erros import ErroPreparacao

        self._ambiente()
        t1, _f1 = self._novo_trabalho("cubo.stl")
        base_pub = servico.propor_trabalho(t1, "0.4", "equilibrado", False)
        pid = base_pub["plano_id"]
        base = servico.carregar_plano(pid)
        overrides_base = dict((base.get("_interno") or {}).get("overrides") or {})
        fake_ia = {
            "estado": "ok", "ajustes": {"paredes": 4, "enchimento_pct": 25, "temperatura_bico": [225]},
            "motivos": {"paredes": "mais resistente", "temperatura_bico": "PLA mais quente"},
            "avisos": [], "consumo": None,
        }
        com_ia = aplicar_ia_ao_plano(base, fake_ia)
        self.assertEqual(com_ia["ia_sugestoes"], fake_ia["ajustes"])
        servico.salvar_plano(com_ia)
        # plano sem IA para o caso "sem sugestões"
        sem_ia_pub = servico.propor_trabalho(t1, "0.4", "equilibrado", False)
        with self.assertRaises(ErroPreparacao) as ctx:
            servico.rejeitar_sugestoes_ia(sem_ia_pub["plano_id"], ["paredes"])
        self.assertEqual(ctx.exception.codigo, "ia-sem-sugestoes")
        # rejeitar só "paredes"
        r = servico.rejeitar_sugestoes_ia(pid, ["paredes"])
        self.assertEqual(r["rejeicao_ia"]["rejeitadas"], ["paredes"])
        self.assertEqual(sorted(r["plano"]["ia_sugestoes"]), ["enchimento_pct", "temperatura_bico"])
        self.assertEqual(r["plano"]["plano_id"], pid)
        self.assertEqual(r["plano"]["ia"]["estado"], "ok")
        plano_r = servico.carregar_plano(pid)
        self.assertNotEqual((plano_r.get("_interno") or {}).get("overrides", {}).get("wall_loops"), "4")
        # rejeitar tudo (chaves=None)
        r2 = servico.rejeitar_sugestoes_ia(pid, None)
        self.assertEqual(r2["plano"]["ia_sugestoes"], {})
        self.assertEqual(r2["plano"]["ia"]["estado"], "rejeitada")
        self.assertEqual(sorted(r2["rejeicao_ia"]["rejeitadas"]), ["enchimento_pct", "temperatura_bico"])
        plano_final = servico.carregar_plano(pid)
        self.assertEqual((plano_final.get("_interno") or {}).get("overrides") or {}, overrides_base)
        with self.assertRaises(ErroPreparacao) as ctx:
            servico.rejeitar_sugestoes_ia(pid, ["paredes"])
        self.assertEqual(ctx.exception.codigo, "ia-sem-sugestoes")

    # ---- migração versionada com backup/rollback ---------------------------
    def test_migracao_versionada_backup_idempotente_e_rollback(self):
        from servidor.migracao import (
            criar_backup_migracao, migrar_dados, rollback_migracao, SCHEMA_MIGRACAO,
        )
        from motor.erros import ErroPreparacao

        dados = self._ambiente()
        (dados / "migracao.json").write_text('{"schema": 2, "modo": "migracao"}\n', encoding="utf-8")
        regras_orig = (dados / "regras.yaml").read_bytes()
        rel = migrar_dados()
        self.assertEqual(rel["schema"], SCHEMA_MIGRACAO)
        self.assertEqual(rel["versao"], SCHEMA_MIGRACAO)
        self.assertEqual(rel["modo"], "dados-existentes")
        self.assertTrue(Path(rel["backup"]).is_dir())
        self.assertTrue((Path(rel["backup"]) / "manifesto.json").is_file())
        self.assertIn("regras.yaml", rel["backup_ficheiros"])
        self.assertEqual(rel["migracao_original"]["schema"], 2)
        backups = sorted((dados / "backups" / "migracao").iterdir())
        self.assertEqual(len(backups), 1)
        # segunda chamada é idempotente (não cria novo backup nem reescreve)
        rel2 = migrar_dados()
        self.assertEqual(rel2["backup"], rel["backup"])
        self.assertEqual(len(sorted((dados / "backups" / "migracao").iterdir())), 1)
        # rollback exige confirmação
        (dados / "regras.yaml").write_bytes(b"# alterado depois\n")
        with self.assertRaises(ErroPreparacao) as ctx:
            rollback_migracao(confirmar=False)
        self.assertEqual(ctx.exception.codigo, "confirmacao-em-falta")
        self.assertEqual((dados / "regras.yaml").read_bytes(), b"# alterado depois\n")
        # rollback confirmado restaura o backup e guarda o estado anterior
        res = rollback_migracao(confirmar=True)
        self.assertIn("regras.yaml", res["restaurados"])
        self.assertEqual((dados / "regras.yaml").read_bytes(), regras_orig)
        self.assertTrue(res.get("backup_antes_rollback"))
        mig = json.loads((dados / "migracao.json").read_text(encoding="utf-8"))
        self.assertIn("rollback_em", mig)
        self.assertEqual(mig["rollback_backup"], rel["backup"])
        # backup corrompido -> recusa antes de tocar em nada
        backup = Path(rel["backup"])
        (backup / "slots.json").write_bytes(b"corrompido")
        (dados / "regras.yaml").write_bytes(b"# sentinela\n")
        with self.assertRaises(ErroPreparacao) as ctx:
            rollback_migracao(confirmar=True, backup=str(backup))
        self.assertEqual(ctx.exception.codigo, "backup-migracao-corrompido")
        self.assertEqual((dados / "regras.yaml").read_bytes(), b"# sentinela\n")
        # backup fora da pasta permitida -> inválido
        outro = Path(tempfile.mkdtemp(prefix="p3mf-backup-fora-"))
        self.addCleanup(shutil.rmtree, outro, True)
        with self.assertRaises(ErroPreparacao) as ctx:
            rollback_migracao(confirmar=True, backup=str(outro))
        self.assertEqual(ctx.exception.codigo, "backup-migracao-invalido")

    def test_migracao_fresca_nao_cria_backup_vazio_e_rollback_sem_backup_falha(self):
        from servidor.migracao import migrar_dados, rollback_migracao, SCHEMA_MIGRACAO
        from motor.erros import ErroPreparacao

        tmp = tempfile.TemporaryDirectory(prefix="p3mf-mig-fresca-")
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        novo = base / "novo"
        antigo = base / "antigo"
        antigo.mkdir()
        for n in ("slots.json", "regras.yaml", "calibracoes.json"):
            shutil.copy2(RAIZ / "dados-base" / n, antigo / n)
        with patch.dict(os.environ, {"PREPARAR3MF_DADOS": str(novo), "PREPARAR3MF_IGNORAR_SLICER": "1"}):
            rel = migrar_dados(antigo)
            self.assertEqual(rel["schema"], SCHEMA_MIGRACAO)
            self.assertEqual(rel["modo"], "migracao")
            self.assertNotIn("backup", rel)
            self.assertFalse((novo / "backups").exists())
            with self.assertRaises(ErroPreparacao) as ctx:
                rollback_migracao(confirmar=True)
            self.assertEqual(ctx.exception.codigo, "backup-migracao-inexistente")
            # criar backup explícito e restaurar
            from servidor.migracao import criar_backup_migracao
            b = criar_backup_migracao(novo, "manual")
            self.assertTrue(Path(b["pasta"]).is_dir())
            self.assertIn("slots.json", b["ficheiros"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
