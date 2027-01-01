"""Verificador de atualizações do PrintPilot (0.9.0 Fase 2).

100% só de leitura e sem telemetria:
- consulta apenas a API oficial de Releases do GitHub do repositório;
- não envia dados do utilizador, nem cabeçalhos de identificação, nem cookies;
- se estiver offline ou o GitHub não responder, devolve um estado calmo
  (nunca lança exceção para o arranque nem bloqueia o programa);
- o download é opt-in (botão manual ou barra de atualização), grava numa pasta
  escolhida pelo utilizador (ou Transferências) e valida o SHA-256 contra o
  ficheiro SHA256SUMS.txt da própria Release antes de dar o ficheiro como bom.

O repositório configura-se num único ponto: ``REPOSITORIO``.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

from motor import VERSAO

REPOSITORIO = "Arcanjo-Gabriel/PrintPilot"
API_RELEASES = f"https://api.github.com/repos/{REPOSITORIO}/releases"
URL_PAGINA = f"https://github.com/{REPOSITORIO}/releases"
USER_AGENT = "PrintPilot-UpdateChecker"
TIMEOUT_S = 15

# Nomes dos ficheiros publicados por release (padrão histórico do projeto).
_PADRAO_WIN_ZIP = re.compile(r"^PrintPilot-(\d+(?:\.\d+)*)-Windows-x64\.zip$")
_PADRAO_LINUX_APPIMAGE = re.compile(r"^PrintPilot-(\d+(?:\.\d+)*)-x86_64\.AppImage$")
_PADRAO_LINUX_TAR = re.compile(r"^PrintPilot-(\d+(?:\.\d+)*)-Linux-x64\.tar\.gz$")
_PADRAO_SOMAS = "SHA256SUMS.txt"


def _versao_tupla(v: str) -> tuple[int, ...]:
    nums = re.findall(r"\d+", str(v or ""))
    return tuple(int(n) for n in nums[:6]) if nums else (0,)


def versao_mais_recente(remota: str, atual: str = VERSAO) -> bool:
    """True se ``remota`` for estritamente mais recente do que ``atual``."""
    return _versao_tupla(remota) > _versao_tupla(atual)


def _obter_json(url: str, timeout: int = TIMEOUT_S) -> dict | list | None:
    """GET JSON sem dados do utilizador. Devolve None em qualquer falha de rede."""
    req = urllib.request.Request(url, method="GET")
    req.add_header("Accept", "application/vnd.github+json")
    req.add_header("User-Agent", USER_AGENT)
    req.add_header("X-GitHub-Api-Version", "2022-11-28")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            corpo = resp.read(2 * 1024 * 1024)
        return json.loads(corpo.decode("utf-8", "replace"))
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError, ValueError, Exception):
        return None


def _sistema_atual() -> str:
    return "windows" if os.name == "nt" else "linux"


def _asset_para_sistema(assets: list[dict], sistema: str | None = None) -> dict | None:
    """Escolhe o pacote certo para o sistema atual numa lista de assets da Release."""
    sis = (sistema or _sistema_atual()).lower()
    nomes = [str(a.get("name") or "") for a in assets if isinstance(a, dict)]
    ordem: list[re.Pattern] = []
    if sis == "windows":
        ordem = [_PADRAO_WIN_ZIP]
    else:
        ordem = [_PADRAO_LINUX_APPIMAGE, _PADRAO_LINUX_TAR]
    for padrao in ordem:
        for a in assets:
            if isinstance(a, dict) and padrao.match(str(a.get("name") or "")):
                return a
    return None


def _resumo_notas(corpo: str, limite: int = 420) -> str:
    """Resumo curto e legível das novidades (primeiras linhas de texto)."""
    texto = str(corpo or "").replace("\r\n", "\n").replace("\r", "\n")
    # Prefere a secção em português (antes da primeira linha '---').
    parte_pt = texto.split("\n---\n", 1)[0] if "\n---\n" in texto else texto
    linhas = []
    for linha in parte_pt.split("\n"):
        t = linha.strip()
        if not t or t.startswith("#"):
            continue
        t = re.sub(r"^[-*]\s+", "", t)
        t = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", t)
        linhas.append(t)
    resumo = " ".join(linhas)
    if len(resumo) > limite:
        resumo = resumo[:limite].rsplit(" ", 1)[0] + "…"
    return resumo


def verificar_atualizacoes(*, incluir_pre_lancamentos: bool = False, sistema: str | None = None,
                           timeout: int = TIMEOUT_S) -> dict:
    """Consulta a API de Releases do GitHub e devolve um estado calmo.

    Devolve sempre um ditado com ``ok`` (True se a consulta foi feita, mesmo
    sem atualização), ``versao_atual``, ``ha_atualizacao``, ``mais_recente``,
    ``resumo``, ``asset`` (nome/url/tamanho) e ``url_release``. Nunca levanta.
    """
    dados = _obter_json(f"{API_RELEASES}?per_page=10", timeout=timeout)
    if dados is None:
        return {"ok": False, "offline": True, "versao_atual": VERSAO,
                "ha_atualizacao": False, "mais_recente": None,
                "mensagem": "Sem ligação ao GitHub. Sem problema: o programa continua a funcionar offline.",
                "url_release": URL_PAGINA}
    if isinstance(dados, dict):
        dados = [dados]
    releases = [r for r in (dados or []) if isinstance(r, dict) and not r.get("draft")
                and (incluir_pre_lancamentos or not r.get("prerelease"))]
    releases.sort(key=lambda r: _versao_tupla(r.get("tag_name") or r.get("name") or ""), reverse=True)
    if not releases:
        return {"ok": True, "versao_atual": VERSAO, "ha_atualizacao": False,
                "mais_recente": None, "mensagem": "Ainda não há releases publicadas.",
                "url_release": URL_PAGINA}
    rel = releases[0]
    tag = str(rel.get("tag_name") or rel.get("name") or "").strip()
    mais_recente = tag.lstrip("vV")
    ha = versao_mais_recente(mais_recente, VERSAO)
    assets = [a for a in (rel.get("assets") or []) if isinstance(a, dict)]
    asset = _asset_para_sistema(assets, sistema) if ha else None
    return {
        "ok": True, "offline": False, "versao_atual": VERSAO,
        "ha_atualizacao": ha, "mais_recente": mais_recente,
        "tag": tag, "titulo": str(rel.get("name") or f"PrintPilot {mais_recente}"),
        "resumo": _resumo_notas(rel.get("body") or ""),
        "url_release": str(rel.get("html_url") or URL_PAGINA),
        "asset": ({"name": str(asset.get("name") or ""),
                   "url": str(asset.get("browser_download_url") or ""),
                   "tamanho": int(asset.get("size") or 0)} if asset else None),
        "assets": [str(a.get("name") or "") for a in assets],
        "mensagem": ("Há uma versão nova disponível." if ha else "Já tens a versão mais recente."),
    }


def _pasta_transferencias() -> Path:
    """Pasta de Transferências do utilizador (ou Documentos, ou a pasta atual)."""
    casa = Path.home()
    for cand in (casa / "Downloads", casa / "Transferências" / "Transferências", casa / "Documents"):
        if cand.is_dir():
            return cand
    return Path.cwd()


def pasta_descargas_por_omissao() -> Path:
    return _pasta_transferencias()


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_ficheiro(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for b in iter(lambda: f.read(1024 * 1024), b""):
            h.update(b)
    return h.hexdigest()


def _oleo_somas(texto: str) -> dict[str, str]:
    """Interpreta um SHA256SUMS.txt (``<sha256>  <nome>`` por linha)."""
    mapa: dict[str, str] = {}
    for linha in str(texto or "").replace("\r\n", "\n").split("\n"):
        t = linha.strip()
        if not t or t.startswith("#"):
            continue
        m = re.match(r"^([0-9a-fA-F]{64})\s+\*?(.+)$", t)
        if m:
            mapa[m.group(2).strip()] = m.group(1).lower()
    return mapa


def _bytes_asset(url: str, timeout: int = 120) -> bytes:
    """Descarrega um asset da Release (só leitura, sem dados do utilizador)."""
    req = urllib.request.Request(url, method="GET")
    req.add_header("User-Agent", USER_AGENT)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        chunks = []
        total = 0
        limite = 512 * 1024 * 1024
        while True:
            b = resp.read(1024 * 1024)
            if not b:
                break
            total += len(b)
            if total > limite:
                raise ValueError("O ficheiro é demasiado grande.")
            chunks.append(b)
    return b"".join(chunks)


def _somas_da_release(assets: list[dict], timeout: int = TIMEOUT_S) -> dict[str, str]:
    for a in assets:
        if isinstance(a, dict) and str(a.get("name") or "") == _PADRAO_SOMAS:
            url = str(a.get("browser_download_url") or "")
            if url:
                return _oleo_somas(_bytes_asset(url, timeout=timeout).decode("utf-8", "replace"))
    return {}


def descarregar_atualizacao(*, destino: str | Path | None = None, sistema: str | None = None,
                            timeout: int = TIMEOUT_S, verificar: bool = True) -> dict:
    """Descarrega o pacote certo para o sistema e valida o SHA-256 contra SHA256SUMS.txt.

    - Nunca sobrescreve um ficheiro existente com o mesmo nome: usa um sufixo
      ``-2``, ``-3``, …
    - Valida antes de publicar no destino: o ficheiro é escrito num temporário
      e só é movido se o SHA-256 conferir (quando ``verificar=True``).
    - Se estiver offline, devolve ``ok=False`` com uma mensagem calma.
    """
    est = verificar_atualizacoes(sistema=sistema, timeout=timeout)
    if not est.get("ok"):
        return {"ok": False, "offline": True, "mensagem": est.get("mensagem", "Sem ligação ao GitHub.")}
    if not est.get("ha_atualizacao"):
        return {"ok": False, "mensagem": "Já tens a versão mais recente.", "versao_atual": VERSAO}
    asset = est.get("asset") or {}
    nome = str(asset.get("name") or "")
    url = str(asset.get("url") or "")
    if not nome or not url:
        return {"ok": False, "mensagem": "A Release não tem um pacote para este sistema."}
    # Confirma também que o ficheiro consta no SHA256SUMS.txt da Release.
    rel = _obter_json(f"{API_RELEASES}/tags/{urllib.parse.quote(str(est.get('tag') or ''))}", timeout=timeout)
    assets_rel = (rel.get("assets") if isinstance(rel, dict) else None) or []
    somas: dict[str, str] = {}
    esperado = ""
    if verificar:
        try:
            somas = _somas_da_release(assets_rel, timeout=timeout)
        except Exception:
            somas = {}
        esperado = str(somas.get(nome) or "").lower()
        if not esperado:
            return {"ok": False, "mensagem": "O ficheiro SHA256SUMS.txt da Release não inclui o pacote para este sistema; não descarreguei nada."}
    try:
        dados = _bytes_asset(url, timeout=max(timeout, 120))
    except Exception as e:
        return {"ok": False, "offline": True, "mensagem": f"Não consegui descarregar o pacote ({type(e).__name__}). Tenta novamente mais tarde."}
    sha = _sha256_bytes(dados)
    valido = (not verificar) or (sha == esperado)
    if verificar and not valido:
        return {"ok": False, "sha256": sha, "sha256_esperado": esperado,
                "mensagem": "O SHA-256 do pacote não corresponde ao SHA256SUMS.txt da Release. O ficheiro não foi guardado."}
    pasta = Path(destino).expanduser() if destino else _pasta_transferencias()
    try:
        pasta.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        return {"ok": False, "mensagem": f"Não consegui usar a pasta escolhida ({e}).", "sha256": sha}
    alvo = pasta / nome
    n = 2
    while alvo.exists():
        stem = Path(nome).stem
        sufixo = "".join(Path(nome).suffixes)
        alvo = pasta / f"{stem}-{n}{sufixo}"
        n += 1
    fd, tmp = tempfile.mkstemp(prefix=nome + ".", suffix=".tmp", dir=str(pasta))
    tmp_path = Path(tmp)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(dados)
            f.flush()
            os.fsync(f.fileno())
        if verificar and _sha256_ficheiro(tmp_path) != esperado:
            return {"ok": False, "mensagem": "O SHA-256 do ficheiro guardado não confere. Nada foi publicado."}
        os.replace(tmp_path, alvo)
    except OSError as e:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        return {"ok": False, "mensagem": f"Não consegui guardar o pacote ({e})."}
    return {
        "ok": True, "ficheiro": str(alvo), "nome": alvo.name, "pasta": str(pasta),
        "bytes": len(dados), "sha256": sha, "sha256_esperado": esperado,
        "verificado": bool(verificar), "versao": est.get("mais_recente"),
        "url_release": est.get("url_release"),
        "mensagem": "Pacote descarregado e SHA-256 confirmado. Substitui a pasta antiga do programa pela nova; as tuas definições, bobinas e histórico ficam preservados na pasta do utilizador.",
    }
