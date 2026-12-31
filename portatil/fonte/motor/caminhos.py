"""Caminhos da aplicação portátil.

Regras desta versão 0.8.1:

- Windows: dados ao lado do ``Preparar3MF.exe`` (ou do MCP, que fica na mesma
  pasta) quando essa pasta é gravável; se não for (por exemplo um pacote
  copiado só de leitura), usa ``%LOCALAPPDATA%\\Preparar3MF\\dados``. O perfil
  isolado do browser usado como janela fica em
  ``%LOCALAPPDATA%\\Preparar3MF\\navegador``, mesmo quando ``dados`` é gravável.
  Quando ``PREPARAR3MF_DADOS`` está definida, ambos ficam dentro dessa pasta.
  Nada é escrito em ``%APPDATA%`` nem em ``%TEMP%`` pela aplicação.
- Linux: quando existe a variável ``APPIMAGE``, os dados ficam ao lado do
  ficheiro ``.AppImage`` que o utilizador abriu, nunca dentro da montagem
  temporária (``APPDIR``/``_MEIPASS``). O executável de consola MCP, quando
  lançado ao lado do AppImage, resolve a mesma pasta.
- Cache e temporários ficam dentro de ``dados``. A função
  ``configurar_temporarios`` redireciona ``TMP``/``TEMP``/``TMPDIR`` e o
  ``tempfile`` do processo para ``dados/tmp``.

Os testes e usos avançados podem indicar outra pasta com
``PREPARAR3MF_DADOS`` (ou a variável histórica ``DSH_3MF_DADOS``), como antes.
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

PROGRAMA = Path(__file__).resolve().parent.parent
_EMPACOTADO = bool(getattr(sys, "frozen", False))


def _appimage_ficheiro() -> Path | None:
    valor = (os.environ.get("APPIMAGE") or "").strip()
    if not valor:
        return None
    try:
        return Path(valor).expanduser().absolute()
    except OSError:
        return None


def app_dir() -> Path:
    """Pasta onde está o programa (ou a raiz do código-fonte).

    No Linux empacotado como AppImage, devolve a pasta do ficheiro .AppImage,
    não a pasta temporária de montagem. No executável MCP separado, devolve a
    pasta desse executável (que deve ser a mesma do AppImage).
    """
    if _EMPACOTADO:
        # A variável APPIMAGE só existe quando o executável corre dentro de um
        # AppImage; nesse caso os dados ficam ao lado do ficheiro .AppImage e
        # nunca dentro da pasta temporária de montagem (sys._MEIPASS/APPDIR).
        alvo = _appimage_ficheiro()
        if alvo is not None:
            return alvo.parent
        return Path(sys.executable).resolve().parent
    return PROGRAMA


def recursos_dir() -> Path:
    """Recursos empacotados (perfis, referências, UI)."""
    if _EMPACOTADO:
        base = getattr(sys, "_MEIPASS", None)
        return Path(base).resolve() / "recursos" if base else app_dir() / "recursos"
    return PROGRAMA / "recursos"


def _pasta_gravavel(p: Path) -> bool:
    """True se ``p`` existe (ou pode ser criada) e é escrita pelo utilizador atual."""
    try:
        p.mkdir(parents=True, exist_ok=True)
        alvo = p / f".escrita-{os.getpid()}.tmp"
        with alvo.open("w", encoding="utf-8") as f:
            f.write("ok")
        alvo.unlink()
        return True
    except OSError:
        return False


def _dados_localappdata() -> Path | None:
    """Pasta de dados alternativa com escrita garantida para utilizador normal."""
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or ""
    else:
        base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    if not base:
        return None
    return Path(base) / "Preparar3MF" / "dados"


_RESOLVIDO: dict = {}


def dados_dir() -> Path:
    """Dados do utilizador.

    Ordem: ``PREPARAR3MF_DADOS``/``DSH_3MF_DADOS`` (testes e escolha explícita);
    depois a pasta ``dados`` ao lado do programa, se o utilizador a pode
    escrever; se o programa estiver numa pasta só de leitura (por exemplo
    ``Program Files`` ou um pacote copiado com ACL ``Users:(RX)``), usa
    ``%LOCALAPPDATA%\\Preparar3MF\\dados`` em Windows (ou ``XDG_DATA_HOME``),
    para que o arranque sem administrador nunca fique sem escrita no perfil do
    browser, temporários ou registos. A decisão fica em cache por processo.
    """
    personalizado = (os.environ.get("PREPARAR3MF_DADOS") or os.environ.get("DSH_3MF_DADOS") or "").strip()
    if personalizado:
        return Path(personalizado).expanduser().resolve()
    chave = str(app_dir() / "dados")
    if chave in _RESOLVIDO:
        return _RESOLVIDO[chave]
    portatil = app_dir() / "dados"
    if _pasta_gravavel(portatil):
        _RESOLVIDO[chave] = portatil
        return portatil
    alternativo = _dados_localappdata()
    if alternativo is not None and _pasta_gravavel(alternativo):
        _RESOLVIDO[chave] = alternativo
        return alternativo
    _RESOLVIDO[chave] = portatil
    return portatil


def dados_base_dir() -> Path:
    base = os.environ.get("PREPARAR3MF_DADOS_BASE", "").strip()
    if base:
        return Path(base).expanduser().resolve()
    if _EMPACOTADO:
        m = getattr(sys, "_MEIPASS", None)
        if m and (Path(m) / "dados-base").is_dir():
            return Path(m) / "dados-base"
    return PROGRAMA / "dados-base"


def subpasta(nome: str) -> Path:
    return dados_dir() / nome


def cache_dir() -> Path:
    return subpasta("cache")


def temp_dir() -> Path:
    return subpasta("tmp")


def logs_dir() -> Path:
    return subpasta("logs")


def backups_dir() -> Path:
    return subpasta("backups")


def pendentes_dir() -> Path:
    return subpasta("pendentes")


def navegador_dir() -> Path:
    """Perfil isolado do browser de sistema usado como janela da app.

    Em Windows usa ``%LOCALAPPDATA%\\Preparar3MF\\navegador`` mesmo quando a
    pasta ``dados`` ao lado do programa é gravável: o Edge/Chromium fecha sem
    abrir janela (janela cinzenta) quando o perfil fica numa pasta com a ACL
    restrita do pacote. Quando ``PREPARAR3MF_DADOS`` está definida (testes e
    escolha explícita) mantém-se dentro dessa pasta.
    """
    personalizado = (os.environ.get("PREPARAR3MF_DADOS") or os.environ.get("DSH_3MF_DADOS") or "").strip()
    if personalizado:
        return Path(personalizado).expanduser().resolve() / "navegador"
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / "Preparar3MF" / "navegador"
    return subpasta("navegador")


def garantir_dados() -> Path:
    d = dados_dir()
    # Só a raiz. As subpastas nascem quando são usadas, para que uma pasta de
    # dados acabada de migrar contenha apenas os ficheiros de configuração.
    d.mkdir(parents=True, exist_ok=True)
    return d


def configurar_temporarios() -> Path:
    """Redireciona os temporários do processo para ``dados/tmp``.

    Chamar o mais cedo possível (antes de importar módulos que usem
    ``tempfile``). As bibliotecas que já tenham fixado ``tempfile.tempdir``
    são cobertas ao definir também a variável global.
    """
    d = temp_dir()
    d.mkdir(parents=True, exist_ok=True)
    valor = str(d)
    for nome in ("TMP", "TEMP", "TMPDIR"):
        os.environ[nome] = valor
    tempfile.tempdir = valor
    return d
