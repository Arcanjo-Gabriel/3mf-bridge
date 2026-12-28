"""Ligações de um clique aos harnesses e deteção de mudança de pasta.

Harnesses suportados: DeepSeek Harness (perfil cad3d), Claude Code (âmbito user)
e Antigravity (configuração global). Tudo o que é escrito fora de ``dados`` é
mostrado antes, copiado para ``dados/backups/ligacoes`` e registado em
``dados/logs/ligacoes.log``.

O plugin DSH é um bundle só de configuração: aponta para o executável MCP
separado. O mesmo vale para as entradas MCP dos outros harnesses. O motor e os
dados continuam apenas na pasta portátil; a chave da API nunca entra aqui.

A "ligação" é testada a sério: além de conferir os ficheiros/configuração,
arranca o executável MCP em stdio, faz o handshake, lista as ferramentas e
chama ``estado``. O teste não abre o Slicer nem imprime.
"""

from __future__ import annotations

import hashlib
import json
import os
import queue
import re
import shutil
import subprocess
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from ia.cliente import AUSENTE, ler_json_ficheiro
from motor import VERSAO
from motor.caminhos import app_dir, backups_dir, dados_dir, logs_dir
from motor.erros import ErroPreparacao
from motor.ficheiro import escrever_bytes_atomico, escrever_texto_atomico
from motor.tempo import agora_iso

IS_WIN = os.name == "nt"
DSH_PACOTE = "dsh-3mf-portable"
DSH_ANTIGO = "dsh-3mf-prep"
DSH_BUNDLE_ANTIGO = "dsh-3mf-prep"
DSH_PROFILE = "cad3d"
DSH_SERVER_NAME = "preparar3mf"
MCP_PROTOCOLO = "2026-07-28"
_FERRAMENTAS_ESPERADAS = {"estado", "propor_slots", "alterar_slots", "analisar", "propor_definicoes", "aplicar", "validar", "abrir"}
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _agora() -> str:
    return agora_iso()


def _home() -> Path:
    override = (os.environ.get("PREPARAR3MF_HOME") or "").strip()
    return Path(override).expanduser().resolve() if override else Path.home()


def _dsh_home() -> Path:
    return Path(os.environ.get("DSH_HOME") or (_home() / ".dsh")).expanduser().resolve()


def _perfil_dsh() -> Path:
    return _dsh_home() / "profiles" / DSH_PROFILE


def _caminho_claude() -> Path:
    return _home() / ".claude.json"


def _caminho_antigravity() -> Path:
    return _home() / ".gemini" / "config" / "mcp_config.json"


def _mcp_exe() -> Path | None:
    override = (os.environ.get("PREPARAR3MF_MCP_EXE") or "").strip()
    if override:
        p = Path(override).expanduser()
        return p.resolve() if p.is_file() else None
    nome = "Preparar3MF-MCP.exe" if IS_WIN else "Preparar3MF-MCP"
    p = app_dir() / nome
    return p.resolve() if p.is_file() else None


def _mcp_exe_obrigatorio() -> Path:
    p = _mcp_exe()
    if p is None:
        raise ErroPreparacao("mcp-ausente", "Não encontrei o executável Preparar3MF-MCP ao lado do programa. Extrai o pacote completo e tenta outra vez.")
    return p


def _achar_dsh() -> Path | None:
    override = (os.environ.get("PREPARAR3MF_DSH_CMD") or "").strip()
    if override:
        p = Path(override).expanduser()
        if p.is_file():
            return p.resolve()
    achado = shutil.which("dsh")
    if achado:
        return Path(achado)
    if IS_WIN:
        p = Path(os.environ.get("LOCALAPPDATA") or "") / "Programs" / "DeepSeek Harness" / "resources" / "runtime" / "cli" / "bin" / "dsh.cmd"
        if p.is_file():
            return p
    else:
        for p in (Path.home() / ".local" / "bin" / "dsh", Path("/usr/local/bin/dsh"), Path("/usr/bin/dsh")):
            if p.is_file():
                return p
    return None


def _achar_plugin_dir() -> Path | None:
    interno = _estado_interno()
    candidatos: list[Path] = []
    env = (os.environ.get("PREPARAR3MF_PLUGIN_DIR") or "").strip()
    if env:
        candidatos.append(Path(env).expanduser())
    base = app_dir()
    pais = [base, *base.parents[:5]]
    # O plugin canónico da entrega (..\plugin) tem prioridade sobre a cópia
    # plugin-dsh incluída no pacote. A cópia só é usada se o canónico não
    # estiver ao lado (por exemplo, pacote extraído noutro PC).
    for pai in pais:
        candidatos.append(pai / "plugin")
    if interno.get("plugin_dir"):
        candidatos.append(Path(str(interno["plugin_dir"])))
    for pai in pais:
        candidatos.append(pai / "plugin-dsh")
        candidatos.append(pai / "dsh-3mf-portable")
    for c in candidatos:
        try:
            r = c.resolve()
        except OSError:
            continue
        pj = r / "package.json"
        try:
            nome = json.loads(pj.read_text(encoding="utf-8-sig")).get("name")
        except (OSError, ValueError):
            continue
        if nome == DSH_PACOTE and (r / "cordis.patch.yml").is_file():
            return r
    return None


def _plugin_config_path() -> Path | None:
    p = _achar_plugin_dir()
    return p / "cordis.patch.yml" if p else None


def _texto_plugin_config(mcp: Path) -> str:
    q = json.dumps(mcp.as_posix())
    cwd = json.dumps(mcp.parent.as_posix())
    return (
        "# Ligação MCP do Preparar 3MF portátil.\n"
        "# Gerado/atualizado pela aplicação em Avançado > Ligações.\n"
        "# O caminho do executável MCP e o cwd são atualizados ao religar.\n"
        "- insert:\n"
        "    - id: preparar3mf-mcp\n"
        "      name: '@deepseek-ai/dsh-mcp-client'\n"
        "      config:\n"
        f"        serverName: {DSH_SERVER_NAME}\n"
        "        transport: stdio\n"
        f"        command: {q}\n"
        "        args: []\n"
        f"        cwd: {cwd}\n"
        "        failOnStartupError: false\n"
        "        startupTimeoutMs: 15000\n"
        "        toolCallTimeoutMs: 900000\n"
        "        closeTimeoutMs: 5000\n"
    )


def _ler_plugin_config(caminho: Path) -> dict:
    try:
        texto = caminho.read_text(encoding="utf-8-sig")
    except OSError:
        return {}
    def campo(nome: str) -> str:
        m = re.search(rf"^\s*{re.escape(nome)}:\s*(.+?)\s*$", texto, re.MULTILINE)
        if not m:
            return ""
        v = m.group(1).strip()
        try:
            if v.startswith(('"', "'")):
                return json.loads(v) if v.startswith('"') else v[1:-1].replace("''", "'")
        except ValueError:
            pass
        return v
    return {"command": campo("command"), "cwd": campo("cwd"), "serverName": campo("serverName"),
            "id": campo("id"), "texto": texto}


def _ler_json(p: Path, padrao=None):
    return ler_json_ficheiro(p, padrao, codigo="ligacoes-config-invalida",
                             descricao=f"ficheiro de configuração ({Path(p).name})")


def _campos_seguros_json(p: Path):
    """Lê JSON para edição; se existir e estiver inválido, falha sem escrever."""
    if not p.is_file():
        return {}
    try:
        obj = json.loads(p.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as e:
        raise ErroPreparacao("config-invalida", f"O ficheiro de configuração existe mas não é JSON válido: {p.name}. Não alterei nada.") from e
    if not isinstance(obj, dict):
        raise ErroPreparacao("config-invalida", f"O ficheiro de configuração não tem a forma esperada: {p.name}. Não alterei nada.")
    return obj


def _escrever_atomico(p: Path, texto: str) -> None:
    escrever_texto_atomico(p, texto, modo=0o600)


def _escrever_bytes_atomico(p: Path, dados: bytes) -> None:
    escrever_bytes_atomico(p, dados, modo=0o600)


def _estado_interno_path() -> Path:
    return dados_dir() / "ligacoes.json"


def _estado_interno() -> dict:
    obj = _ler_json(_estado_interno_path(), AUSENTE)
    if obj is AUSENTE:
        obj = {}
    elif not isinstance(obj, dict):
        raise ErroPreparacao(
            "ligacoes-config-invalida",
            "O ficheiro ligacoes.json existe mas não contém um objeto JSON; "
            "não foi substituído por valores por omissão.",
        )
    obj.setdefault("schema", 1)
    obj.setdefault("ultimo_programa", "")
    obj.setdefault("plugin_dir", "")
    obj.setdefault("backups", {})
    obj.setdefault("ultimo_teste", {})
    return obj


def _guardar_interno(obj: dict) -> None:
    _escrever_atomico(_estado_interno_path(), json.dumps(obj, ensure_ascii=False, indent=2) + "\n")


def _programa_atual() -> Path:
    return app_dir().resolve()


def _sync_programa(interno: dict) -> None:
    """Atualiza o último caminho conhecido quando não há ligações ativas em atraso."""
    atual = str(_programa_atual())
    anterior = str(interno.get("ultimo_programa") or "")
    if not anterior:
        interno["ultimo_programa"] = atual
        _guardar_interno(interno)
        return
    if anterior == atual:
        return
    # Só atualiza se nenhuma ligação ativa apontar para outro executável.
    mcp = str(_mcp_exe() or "")
    atraso = False
    for h in ("claude", "antigravity"):
        alvo = _caminho_claude() if h == "claude" else _caminho_antigravity()
        obj = _ler_json(alvo, {}) or {}
        ent = ((obj.get("mcpServers") or {}) if isinstance(obj, dict) else {}).get(DSH_SERVER_NAME)
        if isinstance(ent, dict) and str(ent.get("command") or "") != mcp:
            atraso = True
    if _dsh_ligado():
        pc = _plugin_config_path()
        cfg = _ler_plugin_config(pc) if pc else {}
        if str(cfg.get("command") or "") != mcp:
            atraso = True
    if not atraso:
        interno["ultimo_programa"] = atual
        _guardar_interno(interno)


# ---- deteção dos harnesses ------------------------------------------------
def _claude_cli() -> Path | None:
    achado = shutil.which("claude")
    if achado:
        return Path(achado)
    for p in (_home() / ".local" / "bin" / ("claude.exe" if IS_WIN else "claude"),
              _home() / "AppData" / "Roaming" / "npm" / ("claude.cmd" if IS_WIN else "claude")):
        if p.is_file():
            return p
    return None


def _claude_instalado() -> bool:
    return _claude_cli() is not None or _caminho_claude().is_file()


def _antigravity_instalado() -> bool:
    if _caminho_antigravity().is_file():
        return True
    if IS_WIN:
        for p in (Path(os.environ.get("LOCALAPPDATA") or "") / "Programs" / "antigravity" / "Antigravity.exe",
                  Path(os.environ.get("LOCALAPPDATA") or "") / "Programs" / "Antigravity" / "Antigravity.exe"):
            if p.is_file():
                return True
    return False


def _dsh_instalado() -> bool:
    return _achar_dsh() is not None and _perfil_dsh().is_dir()


def _dsh_deps_bundles() -> tuple[dict, list, dict]:
    p = _perfil_dsh() / "package.json"
    obj = _ler_json(p, {}) or {}
    if not isinstance(obj, dict):
        obj = {}
    deps = obj.get("dependencies") if isinstance(obj.get("dependencies"), dict) else {}
    bundles_obj = (obj.get("dsh") or {}).get("profile") if isinstance(obj.get("dsh"), dict) else None
    bundles = bundles_obj.get("bundles") if isinstance(bundles_obj, dict) and isinstance(bundles_obj.get("bundles"), list) else []
    return deps, bundles, obj


def _dsh_ligado() -> bool:
    deps, bundles, _ = _dsh_deps_bundles()
    return DSH_PACOTE in deps and DSH_PACOTE in bundles


def _dsh_antigo_presente() -> bool:
    deps, bundles, _ = _dsh_deps_bundles()
    return DSH_ANTIGO in deps or DSH_BUNDLE_ANTIGO in bundles


# ---- configuração dos harnesses -------------------------------------------
def _entrada_claude(mcp: Path) -> dict:
    # timeout em milissegundos: tem de cobrir a espera pela confirmação humana
    # na janela do Preparar 3MF (até 15 minutos).
    return {"type": "stdio", "command": str(mcp), "args": [], "timeout": 900000}


def _entrada_antigravity(mcp: Path) -> dict:
    return {"command": str(mcp), "args": [], "timeoutSeconds": 900}


def _claude_ligado() -> bool:
    obj = _ler_json(_caminho_claude(), {}) or {}
    ent = (obj.get("mcpServers") or {}).get(DSH_SERVER_NAME) if isinstance(obj, dict) else None
    return isinstance(ent, dict) and bool(ent.get("command"))


def _antigravity_ligado() -> bool:
    obj = _ler_json(_caminho_antigravity(), {}) or {}
    ent = (obj.get("mcpServers") or {}).get(DSH_SERVER_NAME) if isinstance(obj, dict) else None
    return isinstance(ent, dict) and bool(ent.get("command"))


# ---- backup / rollback ----------------------------------------------------
def _novo_backup(harness: str, ficheiros: list[tuple[str, Path]], notas: str = "") -> dict:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:5]
    base = (backups_dir() / "ligacoes" / stamp / harness).resolve()
    base.mkdir(parents=True, exist_ok=True)
    if os.name != "nt":
        try:
            os.chmod(base, 0o700)
        except OSError:
            pass
    entradas = []
    for rotulo, origem in ficheiros:
        p = Path(origem)
        item = {"rotulo": rotulo, "caminho": str(p), "existia": p.is_file(), "copia": ""}
        if p.is_file():
            destino = base / rotulo
            shutil.copy2(p, destino)
            item["sha256"] = hashlib.sha256(p.read_bytes()).hexdigest()
            try:
                os.chmod(destino, 0o600)
            except OSError:
                pass
            item["copia"] = destino.name
        entradas.append(item)
    meta = {"schema": 1, "harness": harness, "criado_em": _agora(), "ficheiros": entradas, "notas": notas}
    _escrever_atomico(base / "backup.json", json.dumps(meta, ensure_ascii=False, indent=2) + "\n")
    return {"pasta": str(base), "ficheiros": entradas, "meta": meta}


def _restaurar_backup(backup: dict) -> None:
    base = Path(backup["pasta"])
    meta = backup.get("meta") or {}
    ficheiros = meta.get("ficheiros")
    if not isinstance(ficheiros, list):
        raise ErroPreparacao("restauro-falhou", f"O backup de ligações não tem metadados de ficheiros: {base}.")
    for item in ficheiros:
        if not isinstance(item, dict) or not item.get("caminho"):
            raise ErroPreparacao("restauro-falhou", f"O backup de ligações contém uma entrada inválida: {base}.")
        alvo = Path(item["caminho"])
        if item.get("existia"):
            copia = base / str(item.get("copia") or "")
            if not item.get("copia") or not copia.is_file():
                raise ErroPreparacao(
                    "restauro-falhou",
                    f"Falta a cópia de segurança de {alvo} em {base}; não é possível confirmar o restauro.",
                )
            try:
                raw = copia.read_bytes()
                esperado = str(item.get("sha256") or "")
                if esperado and hashlib.sha256(raw).hexdigest() != esperado:
                    raise ErroPreparacao(
                        "restauro-falhou",
                        f"A cópia de segurança de {alvo} em {copia} está corrompida; o restauro foi cancelado.",
                    )
                _escrever_bytes_atomico(alvo, raw)
                if alvo.read_bytes() != raw:
                    raise OSError("o conteúdo restaurado não coincide com a cópia")
            except ErroPreparacao:
                raise
            except OSError as e:
                raise ErroPreparacao(
                    "restauro-falhou",
                    f"Não foi possível restaurar {alvo} a partir de {copia}: {e}.",
                ) from e
        else:
            try:
                alvo.unlink()
            except FileNotFoundError:
                pass
            except OSError as e:
                raise ErroPreparacao(
                    "restauro-falhou",
                    f"Não foi possível remover {alvo} durante o restauro: {e}.",
                ) from e
            if alvo.exists():
                raise ErroPreparacao(
                    "restauro-falhou",
                    f"O ficheiro {alvo}, que não existia antes, continua presente após o restauro.",
                )
    # O bundle DSH precisa de voltar ao estado do ficheiro de lockfile restaurado.
    if meta.get("harness") == "dsh":
        dsh = _achar_dsh()
        if dsh is None:
            raise ErroPreparacao(
                "restauro-falhou",
                f"Os ficheiros de configuração foram repostos a partir de {base}, mas o CLI do DeepSeek Harness não foi encontrado para validar o bundle.",
            )
        try:
            r = _dsh_exec(dsh, ["install", "--offline"], timeout=180)
        except Exception as e:
            raise ErroPreparacao(
                "restauro-falhou",
                f"Os ficheiros de configuração foram repostos a partir de {base}, mas `dsh plugin install --offline` falhou ({type(e).__name__}: {e}).",
            ) from e
        if r.get("rc") != 0:
            saida = ((r.get("stderr") or "") + "\n" + (r.get("stdout") or "")).strip()[-600:]
            raise ErroPreparacao(
                "restauro-falhou",
                f"Os ficheiros de configuração foram repostos a partir de {base}, mas `dsh plugin install --offline` terminou com código {r.get('rc')}: {saida}",
            )


def _falha_com_restauro(backup: dict, erro: Exception, codigo: str, mensagem_original: str,
                         harness: str, acao: str) -> None:
    """Repõe o backup e levanta um erro verdadeiro (composto se o restauro falhar)."""
    _registar_log(harness, acao, False, backup, str(erro))
    try:
        _restaurar_backup(backup)
    except Exception as e_restauro:
        detalhes = {
            "backup": backup.get("pasta"),
            "erro_original": str(erro),
            "erro_restauro": str(e_restauro),
        }
        if isinstance(erro, ErroPreparacao):
            detalhes["codigo_original"] = erro.codigo
            raise ErroPreparacao(
                erro.codigo,
                f"{erro.mensagem} O restauro do backup também falhou ({type(e_restauro).__name__}: {e_restauro}); "
                f"o estado anterior NÃO foi confirmado. Backup em {backup.get('pasta')}.",
                {**erro.detalhes, **detalhes},
            ) from erro
        raise ErroPreparacao(
            codigo,
            f"{mensagem_original} O restauro do backup também falhou ({type(e_restauro).__name__}: {e_restauro}); "
            f"o estado anterior NÃO foi confirmado. Backup em {backup.get('pasta')}.",
            detalhes,
        ) from erro
    if isinstance(erro, ErroPreparacao):
        erro.detalhes = {**erro.detalhes, "backup": backup["pasta"], "restauro": "verificado"}
        raise erro
    raise ErroPreparacao(
        codigo,
        f"{mensagem_original} O estado anterior foi reposto e verificado (backup {backup['pasta']}).",
    ) from erro


@contextmanager
def _com_backup_e_rollback(backup: dict, harness: str, acao: str, codigo: str, prefixo_falha: str):
    """Repõe e verifica o backup se o bloco falhar (contrato A7 via _falha_com_restauro).

    Mantém o erro original quando é ``ErroPreparacao`` e o erro composto com o
    caminho do backup quando o restauro também falha. ``prefixo_falha`` só é
    usado em erros inesperados, reproduzindo ``"<prefixo> (<Tipo>);"``.
    """
    try:
        yield backup
    except Exception as e:
        _falha_com_restauro(backup, e, codigo, f"{prefixo_falha} ({type(e).__name__});", harness, acao)


def _registar_log(harness: str, acao: str, ok: bool, backup: dict | None, mensagem: str) -> None:
    try:
        p = logs_dir()
        p.mkdir(parents=True, exist_ok=True)
        with (p / "ligacoes.log").open("a", encoding="utf-8") as f:
            f.write(f"{_agora()} harness={harness} acao={acao} ok={ok} backup={(backup or {}).get('pasta', '')} :: {str(mensagem)[:800]}\n")
    except OSError:
        pass


# ---- DSH CLI --------------------------------------------------------------
def _dsh_exec(dsh: Path, args: list[str], timeout: int = 180) -> dict:
    env = os.environ.copy()
    env["DSH_HOME"] = str(_dsh_home())
    cmd = [str(dsh), "plugin", "--profile", DSH_PROFILE, *args]
    kwargs = {"capture_output": True, "text": True, "encoding": "utf-8", "errors": "replace", "timeout": timeout, "env": env, "cwd": str(_home())}
    if IS_WIN:
        kwargs["creationflags"] = _NO_WINDOW
    try:
        r = subprocess.run(cmd, **kwargs)
    except subprocess.TimeoutExpired as e:
        raise ErroPreparacao("dsh-tempo", "O DeepSeek Harness demorou demasiado a instalar/remover o plugin. Tenta outra vez.") from e
    return {"rc": r.returncode, "stdout": (r.stdout or ""), "stderr": (r.stderr or "")}


def _dsh_dump_config(dsh: Path, timeout: int = 90) -> dict:
    env = os.environ.copy()
    env["DSH_HOME"] = str(_dsh_home())
    kwargs = {"capture_output": True, "text": True, "encoding": "utf-8", "errors": "replace", "timeout": timeout, "env": env, "cwd": str(_home())}
    if IS_WIN:
        kwargs["creationflags"] = _NO_WINDOW
    try:
        r = subprocess.run([str(dsh), "--profile", DSH_PROFILE, "--dump-config"], **kwargs)
        return {"rc": r.returncode, "stdout": r.stdout or "", "stderr": r.stderr or ""}
    except Exception as e:
        return {"rc": -1, "stdout": "", "stderr": f"{type(e).__name__}: {e}"}


# ---- sonda MCP (stdio, sem dependências) ----------------------------------
class _SondaMCP:
    def __init__(self, comando: str, cwd: str | None, timeout: float = 25.0):
        self.timeout = timeout
        self.fila: queue.Queue = queue.Queue()
        self.erros: list[str] = []
        kwargs = {"stdin": subprocess.PIPE, "stdout": subprocess.PIPE, "stderr": subprocess.PIPE,
                  "text": True, "encoding": "utf-8", "errors": "replace", "bufsize": 1, "cwd": cwd or None}
        if IS_WIN:
            kwargs["creationflags"] = _NO_WINDOW
        self.proc = subprocess.Popen([comando], **kwargs)
        self._t_out = threading.Thread(target=self._ler_out, daemon=True)
        self._t_err = threading.Thread(target=self._ler_err, daemon=True)
        self._t_out.start(); self._t_err.start()

    def _ler_out(self):
        try:
            for linha in self.proc.stdout:  # type: ignore[union-attr]
                self.fila.put(linha.rstrip("\r\n"))
        except Exception:
            pass

    def _ler_err(self):
        try:
            for linha in self.proc.stderr:  # type: ignore[union-attr]
                if len(self.erros) < 40:
                    self.erros.append(linha.rstrip("\r\n")[:500])
        except Exception:
            pass

    def _enviar(self, obj: dict):
        data = json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\n"
        self.proc.stdin.write(data)  # type: ignore[union-attr]
        self.proc.stdin.flush()  # type: ignore[union-attr]

    def _pedido(self, ident: int, metodo: str, params: dict, timeout: float) -> dict:
        self._enviar({"jsonrpc": "2.0", "id": ident, "method": metodo, "params": params})
        limite = time.monotonic() + timeout
        while time.monotonic() < limite:
            try:
                linha = self.fila.get(timeout=max(0.05, min(0.5, limite - time.monotonic())))
            except queue.Empty:
                if self.proc.poll() is not None:
                    break
                continue
            if not linha.strip():
                continue
            try:
                obj = json.loads(linha)
            except ValueError:
                continue
            if obj.get("id") == ident:
                return obj
        raise RuntimeError("O servidor MCP não respondeu a tempo.")

    def fechar(self):
        try:
            self.proc.stdin.close()  # type: ignore[union-attr]
        except Exception:
            pass
        try:
            self.proc.wait(timeout=3)
        except Exception:
            try:
                self.proc.terminate()
                self.proc.wait(timeout=2)
            except Exception:
                try:
                    self.proc.kill()
                except Exception:
                    pass


def _sondar_mcp(comando: str, cwd: str | None = None, timeout: float = 25.0) -> dict:
    if not Path(comando).is_file():
        return {"ok": False, "mensagem": "O executável MCP não existe no caminho indicado.", "detalhes": {}}
    sonda = None
    try:
        sonda = _SondaMCP(comando, cwd, timeout=timeout)
        init = sonda._pedido(1, "initialize", {
            "protocolVersion": MCP_PROTOCOLO, "capabilities": {},
            "clientInfo": {"name": "preparar3mf-link-test", "version": VERSAO},
        }, timeout)
        if "error" in init:
            return {"ok": False, "mensagem": "O servidor MCP recusou o handshake.", "detalhes": {"erro": init.get("error")}}
        sonda._enviar({"jsonrpc": "2.0", "method": "notifications/initialized"})
        ferramentas = sonda._pedido(2, "tools/list", {}, timeout)
        if "error" in ferramentas:
            return {"ok": False, "mensagem": "O servidor MCP não listou as ferramentas.", "detalhes": {"erro": ferramentas.get("error")}}
        nomes = {str(t.get("name")) for t in ((ferramentas.get("result") or {}).get("tools") or []) if isinstance(t, dict)}
        faltam = sorted(_FERRAMENTAS_ESPERADAS - nomes)
        if faltam:
            return {"ok": False, "mensagem": "O servidor MCP não tem todas as ferramentas esperadas.", "detalhes": {"faltam": faltam, "encontradas": sorted(nomes)}}
        estado = sonda._pedido(3, "tools/call", {"name": "estado", "arguments": {}}, timeout)
        if "error" in estado:
            return {"ok": False, "mensagem": "O servidor MCP respondeu, mas a ferramenta estado falhou.", "detalhes": {"erro": estado.get("error")}}
        res = estado.get("result") or {}
        if res.get("isError"):
            return {"ok": False, "mensagem": "A ferramenta estado devolveu erro.", "detalhes": {}}
        return {"ok": True, "mensagem": "O servidor MCP respondeu e tem as 8 ferramentas.", "detalhes": {
            "ferramentas": sorted(nomes), "protocolo": (init.get("result") or {}).get("protocolVersion", ""),
            "servidor": ((init.get("result") or {}).get("serverInfo") or {}).get("name", ""),
        }}
    except Exception as e:
        detalhe = ""
        if sonda is not None and sonda.erros:
            detalhe = " | ".join(sonda.erros[-3:])[:500]
        return {"ok": False, "mensagem": f"Não consegui falar com o servidor MCP ({type(e).__name__}). {detalhe}".strip(), "detalhes": {}}
    finally:
        if sonda is not None:
            sonda.fechar()


# ---- ações ----------------------------------------------------------------
def _teste_dsh(mcp: Path) -> dict:
    if _achar_dsh() is None or not _perfil_dsh().is_dir():
        return {"ok": False, "mensagem": "O DeepSeek Harness ou o perfil cad3d não foram encontrados.", "detalhes": {}}
    if not _dsh_ligado():
        return {"ok": False, "mensagem": "O plugin Preparar 3MF ainda não está ligado ao perfil cad3d.", "detalhes": {}}
    plugin = _achar_plugin_dir()
    deps, _, _ = _dsh_deps_bundles()
    if plugin is not None:
        desejado = f"link:{plugin.as_posix()}"
        atual = str(deps.get(DSH_PACOTE) or "")
        if atual.casefold() != desejado.casefold():
            return {"ok": False, "mensagem": "O perfil cad3d ainda aponta para outra cópia do plugin. Usa Religar para apontar para a pasta correta.", "detalhes": {}}
    pc = _plugin_config_path()
    cfg = _ler_plugin_config(pc) if pc else {}
    if not pc or not pc.is_file():
        return {"ok": False, "mensagem": "O ficheiro de configuração do plugin não existe.", "detalhes": {}}
    if Path(cfg.get("command", "")).resolve() != mcp.resolve():
        return {"ok": False, "mensagem": "A ligação ainda aponta para outra pasta/executável. Usa Religar.", "detalhes": {}}
    sonda = _sondar_mcp(cfg["command"], cfg.get("cwd") or str(mcp.parent))
    if not sonda.get("ok"):
        return sonda
    # Verificação extra: o DSH consegue compor o perfil com o nosso bundle.
    dsh = _achar_dsh()
    extra = {}
    if dsh is not None:
        dump = _dsh_dump_config(dsh)
        texto = (dump.get("stdout") or "") + (dump.get("stderr") or "")
        if dump.get("rc") == 0 and "preparar3mf" in texto:
            extra["dump_config"] = True
        else:
            extra["dump_config"] = False
            extra["dump_aviso"] = (dump.get("stderr") or "")[-300:]
    return {"ok": True, "mensagem": "Ligação ao DeepSeek Harness verificada: perfil cad3d, plugin e servidor MCP responderam.", "detalhes": {**sonda.get("detalhes", {}), **extra}}


def _teste_json(harness: str, mcp: Path) -> dict:
    """Testa a entrada MCP de Claude Code ou Antigravity (mensagens canónicas)."""
    if harness == "claude":
        if not _claude_instalado():
            return {"ok": False, "mensagem": "O Claude Code não está instalado nesta máquina.", "detalhes": {}}
        caminho, nome, onde = _caminho_claude(), "Claude Code", "em ~/.claude.json"
    else:
        if not _antigravity_instalado():
            return {"ok": False, "mensagem": "O Antigravity não foi encontrado nesta máquina.", "detalhes": {}}
        caminho, nome, onde = _caminho_antigravity(), "Antigravity", "na configuração do Antigravity"
    obj = _ler_json(caminho, {}) or {}
    ent = (obj.get("mcpServers") or {}).get(DSH_SERVER_NAME) if isinstance(obj, dict) else None
    if not isinstance(ent, dict):
        return {"ok": False, "mensagem": f"A entrada MCP do Preparar 3MF não existe {onde}.", "detalhes": {}}
    if str(ent.get("command") or "") != str(mcp):
        return {"ok": False, "mensagem": f"A ligação ao {nome} aponta para outra pasta/executável. Usa Religar.", "detalhes": {}}
    sonda = _sondar_mcp(str(ent.get("command")), None)
    if not sonda.get("ok"):
        return sonda
    return {"ok": True, "mensagem": f"Ligação ao {nome} verificada: configuração e servidor MCP responderam.",
            "detalhes": sonda.get("detalhes", {})}


def _teste_claude(mcp: Path) -> dict:
    return _teste_json("claude", mcp)


def _teste_antigravity(mcp: Path) -> dict:
    return _teste_json("antigravity", mcp)


def _guardar_teste(interno: dict, harness: str, teste: dict) -> None:
    interno.setdefault("ultimo_teste", {})[harness] = {
        "ok": bool(teste.get("ok")), "mensagem": str(teste.get("mensagem") or "")[:500], "em": _agora(),
    }
    interno.setdefault("backups", {})
    _guardar_interno(interno)


def _fs_ficheiros_dsh() -> list[tuple[str, Path]]:
    perfil = _perfil_dsh()
    itens = [("perfil-package.json", perfil / "package.json"), ("perfil-pnpm-lock.yaml", perfil / "pnpm-lock.yaml")]
    pc = _plugin_config_path()
    if pc:
        itens.append(("plugin-cordis.patch.yml", pc))
    return itens


def _ligar_dsh(mcp: Path, interno: dict) -> dict:
    if _achar_dsh() is None or not _perfil_dsh().is_dir():
        raise ErroPreparacao("dsh-nao-instalado", "O DeepSeek Harness (perfil cad3d) não foi encontrado nesta máquina.")
    plugin = _achar_plugin_dir()
    if plugin is None:
        raise ErroPreparacao("plugin-ausente", "Não encontrei a pasta do plugin do DeepSeek Harness (plugin/package.json). Extrai o pacote completo ou indica a pasta.")
    pc = plugin / "cordis.patch.yml"
    backup = _novo_backup("dsh", _fs_ficheiros_dsh(), notas="Ligar ao DeepSeek Harness: instala dsh-3mf-portable e retira dsh-3mf-prep da lista de bundles; o plugin antigo fica na pasta original.")
    dsh = _achar_dsh()
    assert dsh is not None
    with _com_backup_e_rollback(backup, "dsh", "ligar", "dsh-ligar-falhou", "Não consegui ligar ao DeepSeek Harness"):
        texto = _texto_plugin_config(mcp)
        if not pc.is_file() or pc.read_text(encoding="utf-8-sig") != texto:
            _escrever_atomico(pc, texto)
        deps, bundles, _ = _dsh_deps_bundles()
        desejado = f"link:{plugin.as_posix()}"
        if DSH_PACOTE in deps and (
            str(deps.get(DSH_PACOTE) or "").casefold() != desejado.casefold() or DSH_PACOTE not in bundles
        ):
            # Está ligado a outra cópia (por exemplo, a cópia plugin-dsh de
            # um build anterior) ou fora da lista de bundles: recarrega.
            r = _dsh_exec(dsh, ["remove", DSH_PACOTE], timeout=240)
            if r["rc"] != 0:
                raise ErroPreparacao("dsh-instalar-falhou", "O DeepSeek Harness não conseguiu substituir a ligação antiga do plugin. " + (r["stderr"] or r["stdout"])[-600:])
            deps, bundles, _ = _dsh_deps_bundles()
        if DSH_PACOTE not in deps:
            r = _dsh_exec(dsh, ["add", f"link:{plugin.as_posix()}"], timeout=240)
            if r["rc"] != 0:
                raise ErroPreparacao("dsh-instalar-falhou", "O DeepSeek Harness não conseguiu instalar o plugin. " + (r["stderr"] or r["stdout"])[-600:])
        deps, bundles, _ = _dsh_deps_bundles()
        if DSH_PACOTE not in bundles:
            # Pode estar instalado mas fora da lista de bundles: remove e volta a adicionar.
            r = _dsh_exec(dsh, ["remove", DSH_PACOTE], timeout=240)
            r = _dsh_exec(dsh, ["add", f"link:{plugin.as_posix()}"], timeout=240)
            if r["rc"] != 0:
                raise ErroPreparacao("dsh-instalar-falhou", "O DeepSeek Harness não conseguiu ativar o plugin. " + (r["stderr"] or r["stdout"])[-600:])
        if _dsh_antigo_presente():
            r = _dsh_exec(dsh, ["remove", DSH_ANTIGO], timeout=240)
            if r["rc"] != 0:
                raise ErroPreparacao("dsh-remover-antigo-falhou", "O DeepSeek Harness não conseguiu retirar o plugin 0.3.0 do perfil. A pasta antiga não foi apagada. " + (r["stderr"] or r["stdout"])[-600:])
        if not _dsh_ligado() or _dsh_antigo_presente():
            raise ErroPreparacao("dsh-verificacao-falhou", "O perfil cad3d não ficou com o plugin novo ativo. A cópia de segurança foi guardada.")
        teste = _teste_dsh(mcp)
        if not teste.get("ok"):
            raise ErroPreparacao("teste-ligacao-falhou", "O plugin foi instalado, mas o teste da ligação falhou; repus o perfil. " + str(teste.get("mensagem") or ""))
        interno["plugin_dir"] = str(plugin)
        interno.setdefault("backups", {})["dsh"] = backup["pasta"]
        _guardar_teste(interno, "dsh", teste)
        _sync_programa(interno)
        _registar_log("dsh", "ligar", True, backup, teste.get("mensagem", ""))
        return {"ok": True, "harness": "dsh", "acao": "ligar", "mensagem": "Ligado ao DeepSeek Harness no perfil cad3d. O plugin 0.3.0 foi retirado do perfil, sem apagar a pasta antiga.",
                "ficheiros_alterados": [str(_perfil_dsh() / "package.json"), str(_perfil_dsh() / "pnpm-lock.yaml"), str(pc), str(_perfil_dsh() / "node_modules")],
                "backup": backup["pasta"], "teste": teste}


def _desligar_dsh(interno: dict) -> dict:
    if _achar_dsh() is None or not _perfil_dsh().is_dir():
        raise ErroPreparacao("dsh-nao-instalado", "O DeepSeek Harness (perfil cad3d) não foi encontrado.")
    deps, bundles, _ = _dsh_deps_bundles()
    if DSH_PACOTE not in deps and DSH_PACOTE not in bundles:
        teste = {"ok": True, "mensagem": "O plugin já não estava ligado ao DeepSeek Harness."}
        _guardar_teste(interno, "dsh", teste)
        return {"ok": True, "harness": "dsh", "acao": "desligar", "mensagem": "O plugin já não estava ligado.", "ficheiros_alterados": [], "backup": "", "teste": teste}
    backup = _novo_backup("dsh", _fs_ficheiros_dsh(), notas="Desligar do DeepSeek Harness: remove dsh-3mf-portable do perfil; o plugin 0.3.0 não é reposto.")
    dsh = _achar_dsh(); assert dsh is not None
    with _com_backup_e_rollback(backup, "dsh", "desligar", "dsh-desligar-falhou", "Não consegui desligar do DeepSeek Harness"):
        r = _dsh_exec(dsh, ["remove", DSH_PACOTE], timeout=240)
        if r["rc"] != 0:
            raise ErroPreparacao("dsh-remover-falhou", "O DeepSeek Harness não conseguiu remover o plugin. " + (r["stderr"] or r["stdout"])[-600:])
        if _dsh_ligado():
            raise ErroPreparacao("dsh-verificacao-falhou", "O plugin ainda aparece como ativo no perfil cad3d.")
        teste = {"ok": True, "mensagem": "Plugin removido do perfil cad3d; a pasta do plugin e os dados ficam guardados."}
        interno.setdefault("backups", {})["dsh"] = backup["pasta"]
        _guardar_teste(interno, "dsh", teste)
        _registar_log("dsh", "desligar", True, backup, teste["mensagem"])
        return {"ok": True, "harness": "dsh", "acao": "desligar", "mensagem": teste["mensagem"],
                "ficheiros_alterados": [str(_perfil_dsh() / "package.json"), str(_perfil_dsh() / "pnpm-lock.yaml"), str(_perfil_dsh() / "node_modules")],
                "backup": backup["pasta"], "teste": teste}


def _religar_dsh(mcp: Path, interno: dict) -> dict:
    if _achar_dsh() is None or not _perfil_dsh().is_dir():
        raise ErroPreparacao("dsh-nao-instalado", "O DeepSeek Harness (perfil cad3d) não foi encontrado.")
    plugin = _achar_plugin_dir()
    if plugin is None:
        raise ErroPreparacao("plugin-ausente", "Não encontrei a pasta do plugin do DeepSeek Harness. Extrai o pacote completo.")
    pc = plugin / "cordis.patch.yml"
    backup = _novo_backup("dsh", _fs_ficheiros_dsh(), notas="Religar ao DeepSeek Harness: atualiza o caminho do MCP e recarrega o bundle no perfil cad3d.")
    dsh = _achar_dsh(); assert dsh is not None
    with _com_backup_e_rollback(backup, "dsh", "religar", "dsh-religar-falhou", "Não consegui religar ao DeepSeek Harness"):
        texto = _texto_plugin_config(mcp)
        if not pc.is_file() or pc.read_text(encoding="utf-8-sig") != texto:
            _escrever_atomico(pc, texto)
        # Reinstala para forçar o DSH a reler o bundle/caminho novo.
        if _dsh_ligado() or DSH_PACOTE in _dsh_deps_bundles()[0]:
            r = _dsh_exec(dsh, ["remove", DSH_PACOTE], timeout=240)
            if r["rc"] != 0:
                raise ErroPreparacao("dsh-religar-falhou", "O DeepSeek Harness não conseguiu recarregar o plugin. " + (r["stderr"] or r["stdout"])[-600:])
        r = _dsh_exec(dsh, ["add", f"link:{plugin.as_posix()}"], timeout=240)
        if r["rc"] != 0:
            raise ErroPreparacao("dsh-religar-falhou", "O DeepSeek Harness não conseguiu reinstalar o plugin. " + (r["stderr"] or r["stdout"])[-600:])
        if not _dsh_ligado():
            raise ErroPreparacao("dsh-verificacao-falhou", "O perfil cad3d não ficou com o plugin ativo.")
        teste = _teste_dsh(mcp)
        if not teste.get("ok"):
            raise ErroPreparacao("teste-ligacao-falhou", "A religação foi gravada, mas o teste falhou; repus o perfil. " + str(teste.get("mensagem") or ""))
        interno["plugin_dir"] = str(plugin)
        interno.setdefault("backups", {})["dsh"] = backup["pasta"]
        _guardar_teste(interno, "dsh", teste)
        _sync_programa(interno)
        _registar_log("dsh", "religar", True, backup, teste.get("mensagem", ""))
        return {"ok": True, "harness": "dsh", "acao": "religar", "mensagem": "Ligação ao DeepSeek Harness religada para a pasta atual.",
                "ficheiros_alterados": [str(_perfil_dsh() / "package.json"), str(_perfil_dsh() / "pnpm-lock.yaml"), str(pc), str(_perfil_dsh() / "node_modules")],
                "backup": backup["pasta"], "teste": teste}


def _ligar_json(harness: str, mcp: Path, interno: dict) -> dict:
    if harness == "claude":
        if not _claude_instalado():
            raise ErroPreparacao("harness-nao-instalado", "O Claude Code não está instalado nesta máquina. Instala-o e tenta outra vez.")
        alvo = _caminho_claude()
        ficheiro, nome = "claude.json", "Claude Code"
        notas = "Ligar ao Claude Code: acrescenta mcpServers.preparar3mf (âmbito user)."
        entrada, testar = _entrada_claude, _teste_claude
        mensagem_ok = "Ligado ao Claude Code (âmbito user)."
        prefixo = "Não consegui ligar ao Claude Code"
    elif harness == "antigravity":
        if not _antigravity_instalado():
            raise ErroPreparacao("harness-nao-instalado", "O Antigravity não foi encontrado nesta máquina.")
        alvo = _caminho_antigravity()
        ficheiro, nome = "mcp_config.json", "Antigravity"
        notas = "Ligar ao Antigravity: acrescenta mcpServers.preparar3mf, preservando as restantes entradas."
        entrada, testar = _entrada_antigravity, _teste_antigravity
        mensagem_ok = "Ligado ao Antigravity."
        prefixo = "Não consegui ligar ao Antigravity"
    else:
        raise ErroPreparacao("harness-invalido", "Harness desconhecido.")
    backup = _novo_backup(harness, [(ficheiro, alvo)], notas=notas)
    with _com_backup_e_rollback(backup, harness, "ligar", f"{harness}-ligar-falhou", prefixo):
        obj = _campos_seguros_json(alvo)
        servers = obj.get("mcpServers")
        if servers is None:
            servers = {}
        if not isinstance(servers, dict):
            raise ErroPreparacao("config-invalida", f"O campo mcpServers do {nome} não é um objeto. Não alterei nada.")
        servers[DSH_SERVER_NAME] = entrada(mcp)
        obj["mcpServers"] = servers
        _escrever_atomico(alvo, json.dumps(obj, ensure_ascii=False, indent=2) + "\n")
        teste = testar(mcp)
        if not teste.get("ok"):
            raise ErroPreparacao("teste-ligacao-falhou", "A configuração foi gravada, mas o teste falhou; repus o ficheiro. " + str(teste.get("mensagem") or ""))
        interno.setdefault("backups", {})[harness] = backup["pasta"]
        _guardar_teste(interno, harness, teste)
        _sync_programa(interno)
        _registar_log(harness, "ligar", True, backup, teste.get("mensagem", ""))
        return {"ok": True, "harness": harness, "acao": "ligar", "mensagem": mensagem_ok,
                "ficheiros_alterados": [str(alvo)], "backup": backup["pasta"], "teste": teste}


def _desligar_json(harness: str, interno: dict) -> dict:
    alvo = _caminho_claude() if harness == "claude" else _caminho_antigravity()
    nome = "Claude Code" if harness == "claude" else "Antigravity"
    obj = _ler_json(alvo, {}) or {}
    ent = (obj.get("mcpServers") or {}).get(DSH_SERVER_NAME) if isinstance(obj, dict) else None
    if not isinstance(ent, dict):
        teste = {"ok": True, "mensagem": f"A entrada do Preparar 3MF já não estava em {nome}."}
        _guardar_teste(interno, harness, teste)
        return {"ok": True, "harness": harness, "acao": "desligar", "mensagem": teste["mensagem"], "ficheiros_alterados": [], "backup": "", "teste": teste}
    backup = _novo_backup(harness, [("claude.json" if harness == "claude" else "mcp_config.json", alvo)], notas=f"Desligar de {nome}: remove apenas mcpServers.preparar3mf.")
    with _com_backup_e_rollback(backup, harness, "desligar", "desligar-falhou", f"Não consegui desligar de {nome}"):
        obj = _campos_seguros_json(alvo)
        servers = obj.get("mcpServers")
        if not isinstance(servers, dict):
            raise ErroPreparacao("config-invalida", f"O campo mcpServers de {nome} não é um objeto. Não alterei nada.")
        servers.pop(DSH_SERVER_NAME, None)
        obj["mcpServers"] = servers
        _escrever_atomico(alvo, json.dumps(obj, ensure_ascii=False, indent=2) + "\n")
        teste = {"ok": True, "mensagem": f"Entrada do Preparar 3MF removida de {nome}; as restantes entradas ficaram intactas."}
        interno.setdefault("backups", {})[harness] = backup["pasta"]
        _guardar_teste(interno, harness, teste)
        _registar_log(harness, "desligar", True, backup, teste["mensagem"])
        return {"ok": True, "harness": harness, "acao": "desligar", "mensagem": teste["mensagem"],
                "ficheiros_alterados": [str(alvo)], "backup": backup["pasta"], "teste": teste}


def _religar_json(harness: str, mcp: Path, interno: dict) -> dict:
    alvo = _caminho_claude() if harness == "claude" else _caminho_antigravity()
    nome = "Claude Code" if harness == "claude" else "Antigravity"
    if not (_claude_ligado() if harness == "claude" else _antigravity_ligado()):
        raise ErroPreparacao("nao-ligado", f"{nome} não está ligado. Usa Ligar.")
    backup = _novo_backup(harness, [("claude.json" if harness == "claude" else "mcp_config.json", alvo)], notas=f"Religar {nome}: atualiza apenas o comando do servidor preparar3mf.")
    with _com_backup_e_rollback(backup, harness, "religar", "religar-falhou", f"Não consegui religar {nome}"):
        obj = _campos_seguros_json(alvo)
        servers = obj.get("mcpServers")
        if not isinstance(servers, dict) or not isinstance(servers.get(DSH_SERVER_NAME), dict):
            raise ErroPreparacao("config-invalida", f"A entrada MCP do Preparar 3MF não existe em {nome}.")
        servers[DSH_SERVER_NAME] = _entrada_claude(mcp) if harness == "claude" else _entrada_antigravity(mcp)
        obj["mcpServers"] = servers
        _escrever_atomico(alvo, json.dumps(obj, ensure_ascii=False, indent=2) + "\n")
        teste = _teste_claude(mcp) if harness == "claude" else _teste_antigravity(mcp)
        if not teste.get("ok"):
            raise ErroPreparacao("teste-ligacao-falhou", "A religação foi gravada, mas o teste falhou; repus o ficheiro. " + str(teste.get("mensagem") or ""))
        interno.setdefault("backups", {})[harness] = backup["pasta"]
        _guardar_teste(interno, harness, teste)
        _sync_programa(interno)
        _registar_log(harness, "religar", True, backup, teste.get("mensagem", ""))
        return {"ok": True, "harness": harness, "acao": "religar", "mensagem": f"Ligação ao {nome} religada para a pasta atual.",
                "ficheiros_alterados": [str(alvo)], "backup": backup["pasta"], "teste": teste}


def _testar(harness: str, mcp: Path, interno: dict) -> dict:
    if harness == "dsh":
        teste = _teste_dsh(mcp)
    elif harness == "claude":
        teste = _teste_claude(mcp)
    elif harness == "antigravity":
        teste = _teste_antigravity(mcp)
    else:
        raise ErroPreparacao("harness-invalido", "Harness desconhecido.")
    _guardar_teste(interno, harness, teste)
    return {"ok": bool(teste.get("ok")), "harness": harness, "acao": "testar",
            "mensagem": teste.get("mensagem", ""), "ficheiros_alterados": [], "backup": "", "teste": teste}


# ---- API pública ----------------------------------------------------------
def estado() -> dict:
    interno = _estado_interno()
    atual = str(_programa_atual())
    anterior = str(interno.get("ultimo_programa") or "")
    mudou = bool(anterior and anterior != atual)
    mcp = _mcp_exe()
    plugin = _achar_plugin_dir()
    dsh_inst = _dsh_instalado()
    deps, bundles, _ = _dsh_deps_bundles() if dsh_inst else ({}, [], {})
    dsh_ligado = DSH_PACOTE in deps and DSH_PACOTE in bundles
    dsh_old = DSH_ANTIGO in deps or DSH_BUNDLE_ANTIGO in bundles
    pc = _plugin_config_path()
    dsh_cfg = _ler_plugin_config(pc) if pc else {}
    dsh_atraso = bool(dsh_ligado and mcp and Path(str(dsh_cfg.get("command") or "")).resolve() != mcp)
    claude_inst = _claude_instalado()
    claude_ligado = _claude_ligado()
    claude_obj = _ler_json(_caminho_claude(), {}) or {}
    claude_ent = ((claude_obj.get("mcpServers") or {}) if isinstance(claude_obj, dict) else {}).get(DSH_SERVER_NAME) if claude_ligado else None
    claude_atraso = bool(claude_ligado and mcp and str((claude_ent or {}).get("command") or "") != str(mcp))
    anti_inst = _antigravity_instalado()
    anti_ligado = _antigravity_ligado()
    anti_obj = _ler_json(_caminho_antigravity(), {}) or {}
    anti_ent = ((anti_obj.get("mcpServers") or {}) if isinstance(anti_obj, dict) else {}).get(DSH_SERVER_NAME) if anti_ligado else None
    anti_atraso = bool(anti_ligado and mcp and str((anti_ent or {}).get("command") or "") != str(mcp))
    mcp_ok = mcp is not None

    def _base(hid: str, nome: str) -> dict:
        return {"id": hid, "nome": nome, "ultimo_teste": (interno.get("ultimo_teste") or {}).get(hid),
                "backup": (interno.get("backups") or {}).get(hid, ""), "avisos": []}

    ligacoes = []
    d = _base("dsh", "DeepSeek Harness")
    d.update({"instalado": dsh_inst, "ligado": dsh_ligado,
              "estado": ("nao-instalado" if not dsh_inst else ("precisa-religar" if dsh_atraso else ("ligado" if dsh_ligado else "desligado"))),
              "detalhe": f"Perfil cad3d · plugin {DSH_PACOTE}",
              "ficheiros": [str(_perfil_dsh() / "package.json"), str(_perfil_dsh() / "pnpm-lock.yaml")] + ([str(pc)] if pc else []) + [str(_perfil_dsh() / "node_modules")],
              "pode_ligar": bool(dsh_inst and plugin and mcp_ok), "pode_desligar": dsh_ligado, "pode_testar": dsh_ligado})
    if not plugin:
        d["avisos"].append("A pasta do plugin do DeepSeek Harness não foi encontrada.")
    if not mcp_ok:
        d["avisos"].append("O executável MCP não está ao lado do programa.")
    if dsh_old:
        d["avisos"].append("O plugin 0.3.0 ainda está ativo no perfil cad3d; Ligar substitui-o e retira-o da lista de bundles, sem apagar a pasta antiga.")
    if dsh_atraso:
        d["avisos"].append("A ligação aponta para outra pasta do programa. Usa Religar.")
    ligacoes.append(d)

    c = _base("claude", "Claude Code")
    c.update({"instalado": claude_inst, "ligado": claude_ligado,
              "estado": ("nao-instalado" if not claude_inst else ("precisa-religar" if claude_atraso else ("ligado" if claude_ligado else "desligado"))),
              "detalhe": "Configuração do utilizador (~/.claude.json)",
              "ficheiros": [str(_caminho_claude())],
              "pode_ligar": bool(claude_inst and mcp_ok), "pode_desligar": claude_ligado, "pode_testar": claude_ligado})
    if not claude_inst:
        c["avisos"].append("O Claude Code não está instalado nesta máquina; a ligação fica disponível quando estiver.")
    if claude_atraso:
        c["avisos"].append("A ligação aponta para outra pasta do programa. Usa Religar.")
    ligacoes.append(c)

    a = _base("antigravity", "Antigravity")
    a.update({"instalado": anti_inst, "ligado": anti_ligado,
              "estado": ("nao-instalado" if not anti_inst else ("precisa-religar" if anti_atraso else ("ligado" if anti_ligado else "desligado"))),
              "detalhe": "Configuração global (~/.gemini/config/mcp_config.json)",
              "ficheiros": [str(_caminho_antigravity())],
              "pode_ligar": bool(anti_inst and mcp_ok), "pode_desligar": anti_ligado, "pode_testar": anti_ligado})
    if anti_atraso:
        a["avisos"].append("A ligação aponta para outra pasta do programa. Usa Religar.")
    ligacoes.append(a)

    precisa = any(x["estado"] == "precisa-religar" for x in ligacoes)
    _sync_programa(interno)
    return {"pasta_atual": atual, "pasta_anterior": anterior, "mudou": mudou, "precisa_religar": precisa,
            "ligacoes": ligacoes,
            "avisos": ([] if mcp_ok else ["O executável Preparar3MF-MCP não foi encontrado ao lado do programa; as ligações não podem ser testadas."])}


def executar(harness: str, acao: str, confirmar: bool = False) -> tuple[dict, dict]:
    """Executa Ligar/Desligar/Testar/Religar. Devolve (resultado, estado)."""
    if harness not in ("dsh", "claude", "antigravity", "todos"):
        raise ErroPreparacao("harness-invalido", "Harness desconhecido. Usa dsh, claude ou antigravity.")
    if acao not in ("ligar", "desligar", "testar", "religar"):
        raise ErroPreparacao("acao-invalida", "Ação inválida. Usa ligar, desligar, testar ou religar.")
    if acao in ("ligar", "desligar", "religar") and confirmar is not True:
        raise ErroPreparacao("confirmacao-em-falta", "A alteração dos ficheiros de ligação exige confirmação. Nada foi alterado.")
    interno = _estado_interno()
    if acao == "testar":
        if harness == "todos":
            raise ErroPreparacao("harness-invalido", "O teste faz-se de cada vez para um harness.")
        mcp = _mcp_exe_obrigatorio()
        res = _testar(harness, mcp, interno)
        return res, estado()
    # Ações que alteram ficheiros fora da pasta.
    mcp = _mcp_exe_obrigatorio()
    alvos = ["dsh", "claude", "antigravity"] if harness == "todos" else [harness]
    resultados = []
    for h in alvos:
        try:
            if h == "dsh":
                if acao == "ligar":
                    # Substitui o 0.3.0 quando aplicável.
                    res = _ligar_dsh(mcp, interno)
                elif acao == "desligar":
                    res = _desligar_dsh(interno)
                else:
                    if not _dsh_ligado():
                        res = {"ok": True, "harness": h, "acao": "religar", "mensagem": "DeepSeek Harness não estava ligado; não alterei nada.", "ficheiros_alterados": [], "backup": "", "teste": {"ok": True, "mensagem": "Nada a religar."}}
                    else:
                        res = _religar_dsh(mcp, interno)
            else:
                if acao == "ligar":
                    res = _ligar_json(h, mcp, interno)
                elif acao == "desligar":
                    res = _desligar_json(h, interno)
                else:
                    # Se não estiver ligado, religar é um no-op explicado.
                    ligado = _claude_ligado() if h == "claude" else _antigravity_ligado()
                    if not ligado:
                        res = {"ok": True, "harness": h, "acao": "religar", "mensagem": ("Claude Code" if h == "claude" else "Antigravity") + " não estava ligado; não alterei nada.", "ficheiros_alterados": [], "backup": "", "teste": {"ok": True, "mensagem": "Nada a religar."}}
                    else:
                        res = _religar_json(h, mcp, interno)
        except ErroPreparacao as e:
            if harness != "todos":
                raise
            res = {"ok": False, "harness": h, "acao": acao, "mensagem": e.mensagem,
                   "erro": e.como_dict(), "ficheiros_alterados": [],
                   "backup": str((e.detalhes or {}).get("backup") or ""),
                   "teste": {"ok": False, "mensagem": e.mensagem}}
        resultados.append(res)
    if harness == "todos":
        # Atualiza o último caminho conhecido só se todas as ligações ativas ficaram atuais.
        _sync_programa(interno)
        ok_todos = all(x.get("ok") for x in resultados)
        res_final = {"ok": ok_todos, "harness": "todos", "acao": acao,
                     "mensagem": "Ligações atualizadas." if ok_todos else "Algumas ligações falharam.",
                     "resultados": resultados,
                     "ficheiros_alterados": [f for x in resultados for f in x.get("ficheiros_alterados", [])],
                     "backup": resultados[-1].get("backup", "") if resultados else ""}
        return res_final, estado()
    return resultados[0], estado()
