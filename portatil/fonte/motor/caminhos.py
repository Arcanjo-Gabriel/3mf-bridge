"""Caminhos da aplicação portátil PrintPilot.

Regras desta versão 0.9.0:

- Por omissão (0.9.0 Fase 2): os dados ficam sempre na pasta do utilizador —
  ``%LOCALAPPDATA%\\PrintPilot\\dados`` no Windows e
  ``$XDG_DATA_HOME/PrintPilot/dados`` (ou ``~/.local/share/PrintPilot/dados``)
  no Linux. Substituir a pasta do programa numa atualização nunca apaga
  definições, bobinas nem histórico. O perfil isolado do browser fica em
  ``%LOCALAPPDATA%\\PrintPilot\\navegador`` (Windows) ou
  ``dados/navegador`` (Linux).
- Modo portátil explícito: só quando existe um ficheiro ``portatil.txt`` ao
  lado do executável (``app_dir()/portatil.txt``) — os dados ficam em
  ``<pasta do executável>/dados`` — ou quando ``PREPARAR3MF_DADOS`` /
  ``DSH_3MF_DADOS`` é indicada (por exemplo ``--dados``). Nesse modo
  ``dados/navegador`` também fica dentro dessa pasta.
- Linux: quando existe a variável ``APPIMAGE``, ``app_dir()`` devolve a pasta
  do ficheiro ``.AppImage`` (nunca a montagem temporária).
- Cache e temporários ficam dentro de ``dados``. A função
  ``configurar_temporarios`` redireciona ``TMP``/``TEMP``/``TMPDIR`` e o
  ``tempfile`` do processo para ``dados/tmp``.
- Migração de rebrand (0.9.0): ao arrancar, se a pasta nova
  (``%LOCALAPPDATA%\\PrintPilot`` no Windows ou ``~/.local/share/PrintPilot`` no
  Linux) ainda não existir e existir a pasta antiga ``Preparar3MF``, as
  definições, bobinas, impressoras e histórico são copiados de forma segura
  para a pasta nova. A pasta antiga nunca é apagada nem alterada. Se o
  programa tiver sido usado em modo portátil (dados ao lado do antigo
  ``Preparar3MF*.exe``), essa pasta de dados também é migrada para a pasta de
  dados nova ao lado do novo executável.

Os testes e usos avançados podem indicar outra pasta com
``PREPARAR3MF_DADOS`` (ou a variável histórica ``DSH_3MF_DADOS``), como antes.
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
from datetime import datetime
from pathlib import Path

PROGRAMA = Path(__file__).resolve().parent.parent
_EMPACOTADO = bool(getattr(sys, "frozen", False))

NOME_APP = "PrintPilot"
NOME_ANTIGO = "Preparar3MF"

# Ficheiros de configuração que fazem parte de "definições, bobinas e
# impressoras" (assistente.json guarda a impressora e o bico escolhidos).
_CONFIG_REBRAND = (
    "slots.json", "regras.yaml", "calibracoes.json", "assistente.json",
    "ia_config.json", "presets_trabalho.json", "ligacoes.json",
)
# Histórico e trabalhos do utilizador.
_HISTORICO_REBRAND = ("planos", "saidas", "validacoes", "relatorios", "trabalhos", "divisoes")
_SEGREDOS_REBRAND = ("segredos",)
# Nunca são migrados: são temporários, logs ou o perfil do browser.
_NAO_MIGRAR = {
    "navegador", "cache", "tmp", "logs", "pendentes", "sessao.json", "migracao.json",
    "backups", "__pycache__",
}

_MIGRACAO_REBRAND: dict | None = None
_MIGRACAO_REBRAND_TENTADA = False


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


def _base_local(sistema: str | None = None) -> Path | None:
    """Raiz local do utilizador: LOCALAPPDATA (Windows) ou XDG/home (Linux)."""
    sis = str(sistema or os.name).strip().lower()
    if sis in ("nt", "win", "windows"):
        base = (os.environ.get("LOCALAPPDATA") or "").strip()
        if not base:
            base = str(Path.home() / "AppData" / "Local")
    else:
        base = (os.environ.get("XDG_DATA_HOME") or "").strip()
        if not base:
            base = str(Path.home() / ".local" / "share")
    return Path(base) if base else None


def _dados_localappdata() -> Path | None:
    """Pasta de dados alternativa com escrita garantida para utilizador normal."""
    base = _base_local()
    if base is None:
        return None
    return base / NOME_APP / "dados"


_RESOLVIDO: dict = {}


def modo_portatil_explicito() -> bool:
    """True só quando o utilizador pediu explicitamente o modo portátil.

    Modo portátil explícito = ficheiro ``portatil.txt`` ao lado do executável
    (ou da raiz da fonte). Nunca é ativado por omissão, para que substituir a
    pasta do programa numa atualização não perca dados do utilizador.
    """
    try:
        return (app_dir() / "portatil.txt").is_file()
    except OSError:
        return False


def dados_dir() -> Path:
    """Dados do utilizador.

    Ordem:
    1. ``PREPARAR3MF_DADOS``/``DSH_3MF_DADOS`` (escolha explícita, ``--dados``
       ou testes) — dentro dessa pasta;
    2. modo portátil explícito (``portatil.txt`` ao lado do executável) —
       ``<pasta do executável>/dados``, se gravável;
    3. por omissão, a pasta do utilizador:
       ``%LOCALAPPDATA%\\PrintPilot\\dados`` (Windows) ou
       ``XDG_DATA_HOME/PrintPilot/dados`` / ``~/.local/share/PrintPilot/dados``
       (Linux). É aqui que definições, bobinas e histórico ficam preservados
       quando a pasta do programa é substituída numa atualização.

    A decisão fica em cache por processo.
    """
    personalizado = (os.environ.get("PREPARAR3MF_DADOS") or os.environ.get("DSH_3MF_DADOS") or "").strip()
    if personalizado:
        return Path(personalizado).expanduser().resolve()
    chave = "dados"
    if chave in _RESOLVIDO:
        return _RESOLVIDO[chave]
    if modo_portatil_explicito():
        portatil = app_dir() / "dados"
        if _pasta_gravavel(portatil):
            _RESOLVIDO[chave] = portatil
            return portatil
    padrao = _dados_localappdata()
    if padrao is not None:
        _RESOLVIDO[chave] = padrao
        return padrao
    portatil = app_dir() / "dados"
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


def saidas_dir() -> Path:
    """Pasta visível das saídas 3MF geradas por Aplicar/corte.

    Regra 0.9.0 (ronda): os 3MF novos ficam numa pasta ``saidas`` logo ao lado
    do executável (ou do AppImage), não enterrados em ``dados``. As definições,
    bobinas, impressoras e histórico interno continuam em ``dados_dir()``.

    - Com ``PREPARAR3MF_DADOS``/``DSH_3MF_DADOS`` definida (testes ou escolha
      explícita/``--dados``), as saídas ficam em ``<essa pasta>/saidas`` para
      manter tudo isolado no mesmo sítio que o utilizador escolheu.
    - Se a pasta do executável não for gravável (ex.: Program Files ou AppImage
      só de leitura), usa uma pasta visível do utilizador:
      ``Documents/PrintPilot-saidas`` (quando existe e é gravável) ou
      ``~/PrintPilot-saidas``; em último caso ``<dados>/saidas``.
    - A pasta só é criada quando é realmente precisa (Aplicar/corte); esta
      função apenas resolve o caminho e verifica a escrita sem criar ``saidas``.
    """
    personalizado = (os.environ.get("PREPARAR3MF_DADOS") or os.environ.get("DSH_3MF_DADOS") or "").strip()
    if personalizado:
        return Path(personalizado).expanduser().resolve() / "saidas"
    chave = "saidas"
    if chave in _RESOLVIDO:
        return _RESOLVIDO[chave]
    # Em modo fonte (desenvolvimento/testes) não se cria ``saidas`` ao lado do
    # código: mantém-se dentro de dados. O comportamento "ao lado do
    # executável" aplica-se apenas ao programa empacotado.
    if not _EMPACOTADO:
        alvo = dados_dir() / "saidas"
        _RESOLVIDO[chave] = alvo
        return alvo
    app = app_dir()
    if _pode_escrever_dir(app):
        alvo = app / "saidas"
        _RESOLVIDO[chave] = alvo
        return alvo
    casa = Path.home()
    candidatos = []
    if os.name == "nt":
        docs = Path(os.environ.get("USERPROFILE") or casa) / "Documents"
        candidatos.append(docs / "PrintPilot-saidas")
        candidatos.append(casa / "Documents" / "PrintPilot-saidas")
        candidatos.append(casa / "OneDrive" / "Documents" / "PrintPilot-saidas")
    else:
        candidatos.append(casa / "Documents" / "PrintPilot-saidas")
    candidatos.append(casa / "PrintPilot-saidas")
    for cand in candidatos:
        if cand.is_dir():
            if _pode_escrever_dir(cand):
                _RESOLVIDO[chave] = cand
                return cand
        elif cand.parent.is_dir() and _pode_escrever_dir(cand.parent):
            _RESOLVIDO[chave] = cand
            return cand
    alvo = dados_dir() / "saidas"
    _RESOLVIDO[chave] = alvo
    return alvo


def saidas_legado_dir() -> Path:
    """Pasta histórica ``dados/saidas`` (planos antigos/migrados)."""
    return dados_dir() / "saidas"


def raizes_saidas() -> tuple[Path, ...]:
    """Raízes aceites pelos validadores: a nova e a histórica (compatibilidade)."""
    nova = saidas_dir().resolve()
    antiga = saidas_legado_dir().resolve()
    return (nova,) if nova == antiga else (nova, antiga)


def dentro_das_saidas(caminho) -> bool:
    """True se ``caminho`` está dentro de uma das raízes de saídas conhecidas."""
    try:
        p = Path(caminho).expanduser().resolve()
    except (OSError, TypeError, ValueError):
        return False
    for raiz in raizes_saidas():
        try:
            p.relative_to(raiz)
            return True
        except ValueError:
            continue
    return False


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

    Em Windows usa ``%LOCALAPPDATA%\\PrintPilot\\navegador`` mesmo quando a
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
        return Path(base) / NOME_APP / "navegador"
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


# ---------------------------------------------------------------------------
# Migração segura de rebrand: Preparar3MF -> PrintPilot (0.9.0)
# ---------------------------------------------------------------------------
def _tem_dados_utilizador(d: Path) -> bool:
    """True se ``d`` contém configuração, bobinas/impressoras ou histórico."""
    try:
        if any((d / n).is_file() for n in _CONFIG_REBRAND):
            return True
        if any((d / n).is_dir() for n in _HISTORICO_REBRAND):
            return True
        if any((d / n).is_dir() for n in _SEGREDOS_REBRAND):
            return True
    except OSError:
        return False
    return False


def _copiar_arvore_segura(origem: Path, destino: Path) -> int:
    """Copia só ficheiros regulares e pastas, sem seguir symlinks nem falhar em acessos.

    Devolve o número de ficheiros copiados. Nunca altera a origem.
    """
    total = 0
    try:
        if origem.is_symlink() or not origem.exists():
            return 0
        if origem.is_dir():
            destino.mkdir(parents=True, exist_ok=True)
            for filho in sorted(origem.iterdir()):
                total += _copiar_arvore_segura(filho, destino / filho.name)
        elif origem.is_file():
            destino.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(origem, destino)
            # Segredos e ficheiros de configuração sensível mantêm 0600 em POSIX.
            if os.name != "nt" and (destino.name in ("ia_config.json", "ia_chave.dpapi", "ia_chave.posix")
                                    or "segredos" in destino.parts):
                try:
                    os.chmod(destino, 0o600)
                except OSError:
                    pass
            total += 1
    except OSError:
        return total
    return total


def _copiar_dados_rebrand(origem: Path, destino_dados: Path) -> tuple[int, list[str]]:
    """Copia definições, bobinas/impressoras, segredos e histórico para ``destino_dados``."""
    destino_dados.mkdir(parents=True, exist_ok=True)
    copiados: list[str] = []
    total = 0
    for nome in _CONFIG_REBRAND:
        p = origem / nome
        if p.is_file() and not p.is_symlink():
            total += _copiar_arvore_segura(p, destino_dados / nome)
            copiados.append(nome)
    for nome in _SEGREDOS_REBRAND:
        p = origem / nome
        if p.is_dir() and not p.is_symlink():
            total += _copiar_arvore_segura(p, destino_dados / nome)
            copiados.append(nome)
    for nome in _HISTORICO_REBRAND:
        p = origem / nome
        if p.is_dir() and not p.is_symlink():
            total += _copiar_arvore_segura(p, destino_dados / nome)
            copiados.append(nome)
    return total, copiados


def _escrever_log_migracao(destino_dados: Path, origem: Path, total: int, copiados: list[str], modo: str) -> None:
    try:
        pasta = destino_dados / "logs"
        pasta.mkdir(parents=True, exist_ok=True)
        agora = datetime.now().astimezone().isoformat(timespec="seconds")
        linha = (f"{agora} migracao-rebrand: modo={modo} origem={origem} destino={destino_dados} "
                 f"ficheiros={total} copiados={','.join(copiados)}\n")
        with (pasta / "migracao-rebrand.log").open("a", encoding="utf-8") as f:
            f.write(linha)
    except OSError:
        pass


def _migrar_para_nova_pasta(base_local: Path, origem_app: Path | None = None,
                            destino_dados: Path | None = None) -> dict:
    """Migra ``Preparar3MF`` global (LOCALAPPDATA/XDG) para ``PrintPilot``.

    ``destino_dados`` permite escolher a pasta ``dados`` de destino (por exemplo
    a pasta portátil ao lado do novo executável, que é a que ``dados_dir()``
    vai realmente usar). Sem essa indicação fica em
    ``base_local/PrintPilot/dados``.
    """
    nova_raiz = base_local / NOME_APP
    antiga_raiz = base_local / NOME_ANTIGO
    destino_dados = Path(destino_dados) if destino_dados is not None else (nova_raiz / "dados")
    if destino_dados.exists():
        return {"migrada": False, "motivo": "nova-pasta-existe", "destino": str(destino_dados)}
    if not antiga_raiz.is_dir():
        return {"migrada": False, "motivo": "sem-pasta-antiga", "destino": str(destino_dados)}
    origem_dados = antiga_raiz / "dados" if (antiga_raiz / "dados").is_dir() else antiga_raiz
    if not _tem_dados_utilizador(origem_dados):
        return {"migrada": False, "motivo": "sem-dados-utilizador", "destino": str(destino_dados)}
    criou_pai = not destino_dados.parent.exists()
    try:
        destino_dados.parent.mkdir(parents=True, exist_ok=True)
        staging = Path(tempfile.mkdtemp(prefix=NOME_APP + "-migracao-", dir=str(destino_dados.parent)))
    except OSError as e:
        if criou_pai:
            shutil.rmtree(destino_dados.parent, ignore_errors=True)
        return {"migrada": False, "motivo": "erro", "erro": f"{type(e).__name__}: {e}", "destino": str(destino_dados)}
    try:
        total, copiados = _copiar_dados_rebrand(origem_dados, staging)
        _escrever_log_migracao(staging, origem_dados, total, copiados, "local")
        if destino_dados.exists():
            return {"migrada": False, "motivo": "nova-pasta-existe", "destino": str(destino_dados)}
        os.rename(staging, destino_dados)
        return {
            "migrada": True, "modo": "local", "origem": str(origem_dados),
            "destino": str(destino_dados), "ficheiros": total, "copiados": copiados,
        }
    except OSError as e:
        return {"migrada": False, "motivo": "erro", "erro": f"{type(e).__name__}: {e}", "destino": str(destino_dados)}
    finally:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)
        # Se a pasta pai foi criada só para esta migração e ficou vazia (erro),
        # não deixa uma pasta vazia para trás.
        if criou_pai:
            try:
                if destino_dados.parent.is_dir() and not any(destino_dados.parent.iterdir()):
                    destino_dados.parent.rmdir()
            except OSError:
                pass


def _migrar_portatil(origem_app: Path) -> dict:
    """Migra dados de um pacote antigo portátil (Preparar3MF*/dados) para o novo.

    Só atua se a pasta de dados do novo programa ainda não existir e se houver
    uma pasta antiga irmã com dados de utilizador. A pasta antiga fica intacta.
    """
    nova_dados = origem_app / "dados"
    if nova_dados.exists():
        return {"migrada": False, "motivo": "nova-pasta-existe", "destino": str(nova_dados)}
    pai = origem_app.parent
    candidatos: list[Path] = []
    try:
        for filho in pai.iterdir():
            if not filho.is_dir() or filho == origem_app:
                continue
            nome = filho.name.casefold()
            if nome == NOME_ANTIGO.casefold() or nome.startswith(NOME_ANTIGO.casefold() + "-"):
                cand = filho / "dados"
                if cand.is_dir() and _tem_dados_utilizador(cand):
                    candidatos.append(cand)
    except OSError:
        candidatos = []
    if not candidatos:
        return {"migrada": False, "motivo": "sem-pasta-antiga-portatil", "destino": str(nova_dados)}
    origem = max(candidatos, key=lambda p: p.stat().st_mtime)
    try:
        if not _pasta_gravavel(pai):
            return {"migrada": False, "motivo": "pasta-nao-gravavel", "destino": str(nova_dados)}
        staging = Path(tempfile.mkdtemp(prefix=NOME_APP + "-migracao-", dir=str(pai)))
    except OSError as e:
        return {"migrada": False, "motivo": "erro", "erro": f"{type(e).__name__}: {e}", "destino": str(nova_dados)}
    try:
        total, copiados = _copiar_dados_rebrand(origem, staging)
        _escrever_log_migracao(staging, origem, total, copiados, "portatil")
        if nova_dados.exists():
            return {"migrada": False, "motivo": "nova-pasta-existe", "destino": str(nova_dados)}
        os.rename(staging, nova_dados)
        return {
            "migrada": True, "modo": "portatil", "origem": str(origem),
            "destino": str(nova_dados), "ficheiros": total, "copiados": copiados,
        }
    except OSError as e:
        return {"migrada": False, "motivo": "erro", "erro": f"{type(e).__name__}: {e}", "destino": str(nova_dados)}
    finally:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)


def _pode_escrever_dir(p: Path) -> bool:
    """True se ``p`` já existe e aceita um ficheiro temporário (sem criar pastas)."""
    try:
        if not p.is_dir():
            return False
        with tempfile.NamedTemporaryFile(prefix=".escrita-", dir=str(p)) as f:
            f.write(b"ok")
            f.flush()
        return True
    except OSError:
        return False


def migrar_dados_legados(*, base: Path | None = None, sistema: str | None = None,
                         origem_app: Path | None = None) -> dict:
    """Migra dados Preparar3MF -> PrintPilot uma vez por arranque.

    - ``base``/``sistema`` permitem testar Windows e Linux sem alterar o SO.
    - Se ``PREPARAR3MF_DADOS``/``DSH_3MF_DADOS`` estiver definido (escolha
      explícita ou testes), não migra nada automaticamente.
    - Nunca altera nem apaga a pasta antiga; a publicação da pasta nova é
      atómica (staging + rename).
    - Destinos: a pasta global nova (``base/PrintPilot/dados``) e, quando o
      programa corre em modo portátil gravável, também ``<app>/dados`` — que é
      a pasta que ``dados_dir()`` vai realmente usar.
    - O resultado fica em cache por processo e é registado em
      ``dados/logs/migracao-rebrand.log``.
    """
    global _MIGRACAO_REBRAND, _MIGRACAO_REBRAND_TENTADA
    if _MIGRACAO_REBRAND_TENTADA and base is None and sistema is None and origem_app is None:
        return dict(_MIGRACAO_REBRAND or {"migrada": False, "motivo": "ja-tentada"})

    if base is not None:
        # Teste/chamada dirigida: só a pasta global indicada.
        res = _migrar_para_nova_pasta(Path(base).expanduser(), origem_app)
        return res

    if (os.environ.get("PREPARAR3MF_DADOS") or os.environ.get("DSH_3MF_DADOS") or "").strip():
        return {"migrada": False, "motivo": "dados-explicitos"}

    app = Path(origem_app).expanduser() if origem_app is not None else app_dir()
    b = _base_local(sistema)
    # Com origem_app explícita e sem sistema não se toca na pasta global real
    # do utilizador (chamadas dirigidas e testes).
    tocar_global = not (origem_app is not None and sistema is None)

    # 1) destino por omissão: pasta do utilizador (LOCALAPPDATA/PrintPilot/dados
    #    ou XDG/home ~/.local/share/PrintPilot/dados).
    res_global = {"migrada": False, "motivo": "sem-pasta-antiga",
                  "destino": str((b / NOME_APP / "dados") if b else (app / "dados"))}
    if tocar_global and b is not None:
        if not (b / NOME_APP / "dados").exists():
            res_global = _migrar_para_nova_pasta(b, app)
            if res_global.get("migrada"):
                res_global["modo"] = "local"

    # 2) modo portátil explícito (portatil.txt ao lado do executável): os dados
    #    portáteis antigos vão para <app>/dados. Nesse modo, se não houver
    #    dados portáteis antigos, os dados globais antigos também podem ser
    #    recuperados para <app>/dados.
    res_portatil = {"migrada": False, "motivo": "sem-pasta-antiga-portatil", "destino": str(app / "dados")}
    if app.is_dir() and (app / "portatil.txt").is_file():
        res_portatil = _migrar_portatil(app)
        if not res_portatil.get("migrada") and tocar_global and b is not None and not (app / "dados").exists():
            if (b / NOME_APP / "dados").exists() or (b / NOME_ANTIGO).is_dir():
                r = _migrar_para_nova_pasta(b, app, destino_dados=app / "dados")
                if r.get("migrada"):
                    r["modo"] = "portatil"
                    res_portatil = r

    if res_portatil.get("migrada"):
        res = res_portatil
    elif res_global.get("migrada"):
        res = res_global
    else:
        res = res_global if res_global.get("motivo") not in ("sem-pasta-antiga", None) else res_portatil
        if res.get("motivo") in ("sem-pasta-antiga", "sem-pasta-antiga-portatil", None):
            res = {"migrada": False, "motivo": "sem-pasta-antiga", "destino": str(app / "dados")}

    if base is None and sistema is None and origem_app is None:
        _MIGRACAO_REBRAND = dict(res)
        _MIGRACAO_REBRAND_TENTADA = True
    return res


def registar_migracao_rebrand(resultado: dict | None = None) -> dict:
    """Garante a migração uma vez e devolve o resultado (para o arranque)."""
    return migrar_dados_legados() if resultado is None else resultado
