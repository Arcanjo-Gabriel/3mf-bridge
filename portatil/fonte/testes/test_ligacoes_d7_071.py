"""Caracterização dos testes e rollbacks de ligações (D7).

Fixa mensagens, códigos e o contrato A7 — restauro verificado por hash/conteúdo,
`rc` do `dsh install --offline`, erro composto com o caminho do backup — para
os handlers JSON (Claude Code/Antigravity) e DSH. Tudo em pastas temporárias.
"""

from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from motor.erros import ErroPreparacao  # noqa: E402

MENSAGENS = {
    "claude": {
        "nome": "Claude Code",
        "nao_instalado": "O Claude Code não está instalado nesta máquina.",
        "sem_entrada": "A entrada MCP do Preparar 3MF não existe em ~/.claude.json.",
        "outro_caminho": "A ligação ao Claude Code aponta para outra pasta/executável. Usa Religar.",
        "ok": "Ligação ao Claude Code verificada: configuração e servidor MCP responderam.",
        "ligado": "Ligado ao Claude Code (âmbito user).",
    },
    "antigravity": {
        "nome": "Antigravity",
        "nao_instalado": "O Antigravity não foi encontrado nesta máquina.",
        "sem_entrada": "A entrada MCP do Preparar 3MF não existe na configuração do Antigravity.",
        "outro_caminho": "A ligação ao Antigravity aponta para outra pasta/executável. Usa Religar.",
        "ok": "Ligação ao Antigravity verificada: configuração e servidor MCP responderam.",
        "ligado": "Ligado ao Antigravity.",
    },
}


class _BaseLigacoes(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="p3mf-d7-")
        self.addCleanup(self.tmp.cleanup)
        # Caminho canónico: no Windows CI o TEMP pode chegar como alias 8.3.
        self.d = Path(self.tmp.name).resolve()
        self.home = self.d / "home"
        self.home.mkdir()
        self.dsh = self.d / "dsh"
        self.dsh.mkdir()
        self.mcp = self.d / "Preparar3MF-MCP.exe"
        self.mcp.write_bytes(b"stub")
        self.env = patch.dict(os.environ, {
            "PREPARAR3MF_DADOS": str(self.d / "dados"),
            "PREPARAR3MF_HOME": str(self.home),
            "DSH_HOME": str(self.dsh),
            "PREPARAR3MF_MCP_EXE": str(self.mcp),
        })
        self.env.start()
        self.addCleanup(self.env.stop)
        from servidor import ligacoes
        self.lig = ligacoes
        self.alvo_claude = self.home / ".claude.json"
        self.alvo_antigravity = self.home / ".gemini" / "config" / "mcp_config.json"
        self.alvo_antigravity.parent.mkdir(parents=True)

    def _alvo(self, harness: str) -> Path:
        return self.alvo_claude if harness == "claude" else self.alvo_antigravity

    def _patch_bool(self, nome: str, valor: bool):
        p = patch.object(self.lig, nome, return_value=valor)
        p.start()
        self.addCleanup(p.stop)
        return p

    def _patch_obj(self, nome: str, valor):
        p = patch.object(self.lig, nome, valor)
        p.start()
        self.addCleanup(p.stop)
        return p


class TestesJSON(_BaseLigacoes):
    """Mensagens exatas de _teste_claude/_teste_antigravity em cada ramo."""

    def _escrever(self, harness: str, entrada: dict | None) -> None:
        dados = {"mcpServers": {"outro": {"command": "x", "args": []}}}
        if entrada is not None:
            dados["mcpServers"]["preparar3mf"] = entrada
        self._alvo(harness).write_text(json.dumps(dados), encoding="utf-8")

    def _testar(self, harness: str) -> dict:
        fn = self.lig._teste_claude if harness == "claude" else self.lig._teste_antigravity
        return fn(self.mcp)

    def test_nao_instalado(self):
        self._patch_bool("_claude_instalado", False)
        self._patch_bool("_antigravity_instalado", False)
        for h, esperado in MENSAGENS.items():
            with self.subTest(harness=h):
                self.assertEqual(self._testar(h), {"ok": False, "mensagem": esperado["nao_instalado"], "detalhes": {}})

    def test_sem_entrada_ou_ficheiro_ausente(self):
        self._patch_bool("_claude_instalado", True)
        self._patch_bool("_antigravity_instalado", True)
        for h, esperado in MENSAGENS.items():
            with self.subTest(harness=h):
                if self._alvo(h).is_file():
                    self._alvo(h).unlink()
                self.assertEqual(self._testar(h), {"ok": False, "mensagem": esperado["sem_entrada"], "detalhes": {}})
                self._escrever(h, None)
                self.assertEqual(self._testar(h), {"ok": False, "mensagem": esperado["sem_entrada"], "detalhes": {}})

    def test_entrada_com_outro_caminho(self):
        self._patch_bool("_claude_instalado", True)
        self._patch_bool("_antigravity_instalado", True)
        for h, esperado in MENSAGENS.items():
            with self.subTest(harness=h):
                self._escrever(h, {"command": "outro-exe", "args": []})
                self.assertEqual(self._testar(h), {"ok": False, "mensagem": esperado["outro_caminho"], "detalhes": {}})

    def test_sonda_falhada_devolve_a_sonda(self):
        self._patch_bool("_claude_instalado", True)
        self._patch_bool("_antigravity_instalado", True)
        sonda_falha = {"ok": False, "mensagem": "servidor não respondeu", "detalhes": {"motivo": "x"}}
        self._patch_obj("_sondar_mcp", lambda *a, **k: sonda_falha)
        for h in MENSAGENS:
            with self.subTest(harness=h):
                self._escrever(h, {"command": str(self.mcp), "args": []})
                self.assertEqual(self._testar(h), sonda_falha)

    def test_sucesso_mensagem_e_detalhes_da_sonda(self):
        self._patch_bool("_claude_instalado", True)
        self._patch_bool("_antigravity_instalado", True)
        self._patch_obj("_sondar_mcp", lambda *a, **k: {"ok": True, "mensagem": "sonda ok", "detalhes": {"ferramentas": [1]}})
        for h, esperado in MENSAGENS.items():
            with self.subTest(harness=h):
                self._escrever(h, {"command": str(self.mcp), "args": []})
                self.assertEqual(self._testar(h), {"ok": True, "mensagem": esperado["ok"], "detalhes": {"ferramentas": [1]}})


class FluxosJSON(_BaseLigacoes):
    """Fluxos claude/antigravity: sucesso, mensagens e falhas (A7)."""

    def setUp(self):
        super().setUp()
        self._patch_bool("_claude_instalado", True)
        self._patch_bool("_antigravity_instalado", True)
        self._patch_obj("_sondar_mcp", lambda *a, **k: {"ok": True, "mensagem": "ok", "detalhes": {"ferramentas": []}})

    def test_ligar_religar_desligar_mensagens_e_preservacao(self):
        for h, esperado in MENSAGENS.items():
            with self.subTest(harness=h):
                alvo = self._alvo(h)
                alvo.write_text(json.dumps({
                    "mcpServers": {"outro": {"command": "x", "args": []}}, "tema": "escuro",
                }), encoding="utf-8")
                interno: dict = {}
                res = self.lig._ligar_json(h, self.mcp, interno)
                self.assertTrue(res["ok"])
                self.assertEqual(res["harness"], h)
                self.assertEqual(res["acao"], "ligar")
                self.assertEqual(res["mensagem"], esperado["ligado"])
                self.assertEqual(res["ficheiros_alterados"], [str(alvo)])
                self.assertEqual(res["teste"]["mensagem"], esperado["ok"])
                self.assertTrue(Path(res["backup"]).is_dir())
                self.assertEqual(interno["backups"][h], res["backup"])
                obj = json.loads(alvo.read_text(encoding="utf-8"))
                self.assertEqual(obj["tema"], "escuro")
                self.assertEqual(obj["mcpServers"]["outro"], {"command": "x", "args": []})
                self.assertEqual(obj["mcpServers"]["preparar3mf"]["command"], str(self.mcp))
                # Religar para outra pasta do programa.
                novo = self.d / "outro" / "Preparar3MF-MCP.exe"
                novo.parent.mkdir(parents=True, exist_ok=True)
                novo.write_bytes(b"stub2")
                res2 = self.lig._religar_json(h, novo, interno)
                self.assertTrue(res2["ok"])
                self.assertEqual(res2["acao"], "religar")
                self.assertEqual(res2["mensagem"], f"Ligação ao {esperado['nome']} religada para a pasta atual.")
                self.assertEqual(res2["teste"]["mensagem"], esperado["ok"])
                self.assertTrue(Path(res2["backup"]).is_dir())
                obj2 = json.loads(alvo.read_text(encoding="utf-8"))
                self.assertEqual(obj2["mcpServers"]["preparar3mf"]["command"], str(novo))
                self.assertEqual(obj2["mcpServers"]["outro"], {"command": "x", "args": []})
                self.assertEqual(obj2["tema"], "escuro")
                # Desligar remove só a nossa entrada.
                res3 = self.lig._desligar_json(h, interno)
                self.assertTrue(res3["ok"])
                self.assertEqual(res3["acao"], "desligar")
                self.assertEqual(
                    res3["mensagem"],
                    f"Entrada do Preparar 3MF removida de {esperado['nome']}; as restantes entradas ficaram intactas.",
                )
                self.assertEqual(res3["teste"]["mensagem"], res3["mensagem"])
                self.assertEqual(res3["ficheiros_alterados"], [str(alvo)])
                obj3 = json.loads(alvo.read_text(encoding="utf-8"))
                self.assertNotIn("preparar3mf", obj3["mcpServers"])
                self.assertEqual(obj3["mcpServers"]["outro"], {"command": "x", "args": []})
                # Desligar outra vez é um no-op explicado.
                res4 = self.lig._desligar_json(h, interno)
                self.assertTrue(res4["ok"])
                self.assertEqual(res4["mensagem"], f"A entrada do Preparar 3MF já não estava em {esperado['nome']}.")
                self.assertEqual(res4["ficheiros_alterados"], [])
                self.assertEqual(res4["backup"], "")

    def test_falha_inesperada_a_ligar_repõe_e_verifica(self):
        for h, esperado in MENSAGENS.items():
            with self.subTest(harness=h):
                alvo = self._alvo(h)
                original = json.dumps({"mcpServers": {"outro": {"command": "x"}}, "tema": "claro"}).encode("utf-8")
                alvo.write_bytes(original)
                with patch.object(self.lig, "_campos_seguros_json", side_effect=RuntimeError("boom")):
                    with self.assertRaises(ErroPreparacao) as ctx:
                        self.lig._ligar_json(h, self.mcp, {})
                erro = ctx.exception
                self.assertEqual(erro.codigo, f"{h}-ligar-falhou")
                m = re.fullmatch(
                    rf"Não consegui ligar ao {esperado['nome']} \(RuntimeError\); "
                    r"O estado anterior foi reposto e verificado \(backup (.+)\)\.",
                    erro.mensagem,
                )
                self.assertIsNotNone(m, erro.mensagem)
                self.assertTrue(Path(m.group(1)).is_dir())
                # Erros inesperados (não ErroPreparacao) mantêm o contrato atual:
                # a mensagem leva o backup; os detalhes ficam vazios.
                self.assertEqual(erro.detalhes, {})
                self.assertEqual(alvo.read_bytes(), original)

    def test_falha_inesperada_com_restauro_falhado_compõe_erro_com_backup(self):
        for h, esperado in MENSAGENS.items():
            with self.subTest(harness=h):
                alvo = self._alvo(h)
                original = json.dumps({"mcpServers": {"outro": {"command": "x"}}}).encode("utf-8")
                alvo.write_bytes(original)
                with patch.object(self.lig, "_campos_seguros_json", side_effect=RuntimeError("boom")), \
                        patch.object(self.lig, "_restaurar_backup", side_effect=OSError("disco cheio")):
                    with self.assertRaises(ErroPreparacao) as ctx:
                        self.lig._ligar_json(h, self.mcp, {})
                erro = ctx.exception
                self.assertEqual(erro.codigo, f"{h}-ligar-falhou")
                self.assertEqual(
                    erro.mensagem,
                    f"Não consegui ligar ao {esperado['nome']} (RuntimeError); "
                    "O restauro do backup também falhou (OSError: disco cheio); "
                    f"o estado anterior NÃO foi confirmado. Backup em {erro.detalhes['backup']}.",
                )
                self.assertEqual(erro.detalhes.get("erro_original"), "boom")
                self.assertEqual(erro.detalhes.get("erro_restauro"), "disco cheio")
                self.assertTrue(Path(erro.detalhes["backup"]).is_dir())
                self.assertEqual(alvo.read_bytes(), original)

    def test_desligar_e_religar_falha_inesperada_repõe_com_codigos_e_prefixos(self):
        for h, esperado in MENSAGENS.items():
            with self.subTest(harness=h):
                alvo = self._alvo(h)
                original = json.dumps({
                    "mcpServers": {"outro": {"command": "x"},
                                   "preparar3mf": {"command": str(self.mcp), "args": [], "type": "stdio"}},
                }).encode("utf-8")
                alvo.write_bytes(original)
                original_escrever = self.lig._escrever_atomico

                def falhar_no_alvo(p, texto, _alvo=alvo, _orig=original_escrever):
                    if Path(p) == _alvo:
                        raise OSError("disco cheio")
                    return _orig(p, texto)

                with patch.object(self.lig, "_escrever_atomico", side_effect=falhar_no_alvo):
                    with self.assertRaises(ErroPreparacao) as ctx:
                        self.lig._desligar_json(h, {})
                    with self.assertRaises(ErroPreparacao) as ctx2:
                        self.lig._religar_json(h, self.mcp, {})
                self.assertEqual(ctx.exception.codigo, "desligar-falhou")
                self.assertTrue(ctx.exception.mensagem.startswith(
                    f"Não consegui desligar de {esperado['nome']} (OSError); O estado anterior foi reposto e verificado (backup "))
                m = re.search(r"\(backup (.+)\)\.$", ctx.exception.mensagem)
                self.assertIsNotNone(m)
                self.assertTrue(Path(m.group(1)).is_dir())
                self.assertEqual(ctx2.exception.codigo, "religar-falhou")
                self.assertTrue(ctx2.exception.mensagem.startswith(
                    f"Não consegui religar {esperado['nome']} (OSError); O estado anterior foi reposto e verificado (backup "))
                m2 = re.search(r"\(backup (.+)\)\.$", ctx2.exception.mensagem)
                self.assertIsNotNone(m2)
                self.assertTrue(Path(m2.group(1)).is_dir())
                self.assertEqual(alvo.read_bytes(), original)


class FluxosDSH(_BaseLigacoes):
    """Handlers DSH: o restauro DSH valida `rc` do `install --offline`."""

    def setUp(self):
        super().setUp()
        self.plugin = self.d / "plugin"
        self.plugin.mkdir()
        (self.plugin / "package.json").write_text(json.dumps({"name": "dsh-3mf-portable"}), encoding="utf-8")
        (self.plugin / "cordis.patch.yml").write_text("# original\n", encoding="utf-8")
        self.perfil = self.dsh / "profiles" / "cad3d"
        self.perfil.mkdir(parents=True)
        self.pkg = self.perfil / "package.json"
        self.pkg.write_text('{"name": "perfil-original"}\n', encoding="utf-8")
        self.lock = self.perfil / "pnpm-lock.yaml"
        self.lock.write_text("lockfileVersion: '9.0'\n", encoding="utf-8")
        self._patch_obj("_achar_dsh", lambda: Path("dsh-falso"))
        self._patch_obj("_achar_plugin_dir", lambda: self.plugin)

    def _exec_falso(self, falhar_em: str, rc: int = 7, restore_rc: int = 0):
        chamadas: list[list[str]] = []

        def exec_(dsh, args, timeout=180):
            chamadas.append(list(args))
            if args == ["install", "--offline"]:
                return {"rc": restore_rc, "stdout": "", "stderr": "stderr-restauro"}
            if args and args[0] == falhar_em:
                return {"rc": rc, "stdout": "", "stderr": "falhou"}
            return {"rc": 0, "stdout": "", "stderr": ""}

        return exec_, chamadas

    def test_ligar_dsh_falha_repõe_plugin_e_perfil_verificado(self):
        self._patch_obj("_dsh_deps_bundles", lambda: ({}, [], {}))
        exec_, chamadas = self._exec_falso("add", rc=5)
        self._patch_obj("_dsh_exec", exec_)
        original_plugin = (self.plugin / "cordis.patch.yml").read_bytes()
        original_pkg = self.pkg.read_bytes()
        with self.assertRaises(ErroPreparacao) as ctx:
            self.lig._ligar_dsh(self.mcp, {})
        erro = ctx.exception
        self.assertEqual(erro.codigo, "dsh-instalar-falhou")
        self.assertEqual(erro.mensagem, "O DeepSeek Harness não conseguiu instalar o plugin. falhou")
        self.assertEqual(erro.detalhes.get("restauro"), "verificado")
        self.assertTrue(Path(erro.detalhes["backup"]).is_dir())
        self.assertIn(["install", "--offline"], chamadas)
        self.assertEqual((self.plugin / "cordis.patch.yml").read_bytes(), original_plugin)
        self.assertEqual(self.pkg.read_bytes(), original_pkg)

    def test_desligar_dsh_rc_falhado_rc_do_restauro_falhado_compõe(self):
        self._patch_obj("_dsh_deps_bundles", lambda: ({"dsh-3mf-portable": "link:x"}, ["dsh-3mf-portable"], {}))
        exec_, _ = self._exec_falso("remove", rc=7, restore_rc=9)
        self._patch_obj("_dsh_exec", exec_)
        with self.assertRaises(ErroPreparacao) as ctx:
            self.lig._desligar_dsh({})
        erro = ctx.exception
        self.assertEqual(erro.codigo, "dsh-remover-falhou")
        self.assertIn("O DeepSeek Harness não conseguiu remover o plugin. falhou", erro.mensagem)
        self.assertIn("O restauro do backup também falhou (ErroPreparacao:", erro.mensagem)
        self.assertIn("código 9", erro.mensagem)
        self.assertIn("o estado anterior NÃO foi confirmado. Backup em", erro.mensagem)
        self.assertTrue(erro.mensagem.endswith(f"Backup em {erro.detalhes['backup']}."))
        self.assertEqual(erro.detalhes.get("codigo_original"), "dsh-remover-falhou")
        self.assertNotIn("restauro", erro.detalhes)
        self.assertTrue(Path(erro.detalhes["backup"]).is_dir())

    def test_desligar_dsh_falha_repõe_verificado(self):
        self._patch_obj("_dsh_deps_bundles", lambda: ({"dsh-3mf-portable": "link:x"}, ["dsh-3mf-portable"], {}))
        exec_, _ = self._exec_falso("remove", rc=7, restore_rc=0)
        self._patch_obj("_dsh_exec", exec_)
        original_pkg = self.pkg.read_bytes()
        original_lock = self.lock.read_bytes()
        with self.assertRaises(ErroPreparacao) as ctx:
            self.lig._desligar_dsh({})
        erro = ctx.exception
        self.assertEqual(erro.codigo, "dsh-remover-falhou")
        self.assertEqual(erro.mensagem, "O DeepSeek Harness não conseguiu remover o plugin. falhou")
        self.assertEqual(erro.detalhes.get("restauro"), "verificado")
        self.assertTrue(Path(erro.detalhes["backup"]).is_dir())
        self.assertEqual(self.pkg.read_bytes(), original_pkg)
        self.assertEqual(self.lock.read_bytes(), original_lock)

    def test_religar_dsh_falha_repõe_verificado(self):
        self._patch_obj("_dsh_deps_bundles", lambda: ({"dsh-3mf-portable": "link:x"}, ["dsh-3mf-portable"], {}))
        exec_, chamadas = self._exec_falso("add", rc=6, restore_rc=0)
        self._patch_obj("_dsh_exec", exec_)
        original_plugin = (self.plugin / "cordis.patch.yml").read_bytes()
        with self.assertRaises(ErroPreparacao) as ctx:
            self.lig._religar_dsh(self.mcp, {})
        erro = ctx.exception
        self.assertEqual(erro.codigo, "dsh-religar-falhou")
        self.assertEqual(erro.mensagem, "O DeepSeek Harness não conseguiu reinstalar o plugin. falhou")
        self.assertEqual(erro.detalhes.get("restauro"), "verificado")
        self.assertTrue(Path(erro.detalhes["backup"]).is_dir())
        self.assertIn(["remove", "dsh-3mf-portable"], chamadas)
        self.assertIn(["install", "--offline"], chamadas)
        self.assertEqual((self.plugin / "cordis.patch.yml").read_bytes(), original_plugin)


if __name__ == "__main__":
    unittest.main(verbosity=2)
