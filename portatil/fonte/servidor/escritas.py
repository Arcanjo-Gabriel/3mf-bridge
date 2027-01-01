"""Manifesto de escritas e utilitários para abrir pastas.

A aplicação escreve dados do utilizador apenas dentro de ``dados`` (ao lado do
programa/AppImage). Fora dessa pasta só escreve quando o utilizador manda
ligar/desligar um harness, e nesse caso mostra primeiro o ficheiro exato,
faz cópia de segurança e regista o que mudou.

Este módulo é a fonte única dessa lista. É mostrado em Avançado > Dados e
reproduzido no estado.md/LEIA-ME da entrega.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from motor.caminhos import dados_dir, dentro_das_saidas, saidas_dir, saidas_legado_dir
from motor.erros import ErroPreparacao

IS_WIN = os.name == "nt"


def _home() -> Path:
    override = (os.environ.get("PREPARAR3MF_HOME") or "").strip()
    return Path(override).expanduser().resolve() if override else Path.home()


def paths_harnesses() -> dict:
    """Caminhos conhecidos dos ficheiros de ligação, por harness."""
    perfil = os.environ.get("DSH_PROFILE") or "cad3d"
    # A ligação DSH é sempre pedida para o perfil cad3d, mesmo quando a app é
    # aberta a partir de outro perfil/sessão.
    if perfil != "cad3d" and (Path.home() / ".dsh" / "profiles" / "cad3d").is_dir():
        perfil = "cad3d"
    return {
        "dsh": {
            "perfil": perfil,
            "pasta": str(_home() / ".dsh" / "profiles" / perfil),
            "package.json": str(_home() / ".dsh" / "profiles" / perfil / "package.json"),
            "pnpm-lock.yaml": str(_home() / ".dsh" / "profiles" / perfil / "pnpm-lock.yaml"),
            "cordis.patch.yml": str(_home() / ".dsh" / "profiles" / perfil / "cordis.patch.yml"),
        },
        "claude": {
            "config": str(_home() / ".claude.json"),
            "pasta": str(_home() / ".claude"),
        },
        "antigravity": {
            "config": str(_home() / ".gemini" / "config" / "mcp_config.json"),
            "pasta": str(_home() / ".gemini" / "config"),
        },
    }


def manifesto() -> dict:
    p = paths_harnesses()
    dentro = [
        {"pasta": "dados/", "conteudo": "slots, regras, calibrações, configuração de IA e cofre cifrado da chave"},
        {"pasta": "dados/planos/", "conteudo": "planos propostos e respetivo estado de validação/abertura"},
        {"pasta": "saidas/ (ao lado do executável; fallback do utilizador)", "conteudo": "cada ficheiro 3MF preparado por Aplicar, com perfis e relatório"},
        {"pasta": "dados/validacoes/", "conteudo": "resultados do fatiamento local de teste"},
        {"pasta": "dados/trabalhos/", "conteudo": "cópias de trabalho carregadas pelo utilizador"},
        {"pasta": "dados/relatorios/", "conteudo": "relatórios de análise"},
        {"pasta": "dados/cache/", "conteudo": "caches e cópias temporárias de comparação/fatiamento"},
        {"pasta": "dados/tmp/", "conteudo": "temporários do processo (também TMP/TEMP/TMPDIR)"},
        {"pasta": "dados/logs/", "conteudo": "logs sem chaves nem token de sessão"},
        {"pasta": "dados/backups/", "conteudo": "cópias de segurança de ligações e de dados antes de alterações"},
        {"pasta": "dados/pendentes/", "conteudo": "pedidos de confirmação do MCP enquanto aguardam resposta"},
        {"pasta": "dados/navegador/", "conteudo": "perfil isolado do browser usado como janela da aplicação"},
        {"pasta": "dados/assistente.json", "conteudo": "estado do assistente inicial (Slicer, impressora, bico)"},
        {"pasta": "dados/migracao.json", "conteudo": "relatório da migração dos dados antigos"},
    ]
    fora = [
        {
            "quem": "PrintPilot · ligação DeepSeek Harness",
            "caminho": f"{p['dsh']['package.json']} (e pnpm-lock.yaml, node_modules do perfil)",
            "quando": "só quando clicas Ligar/Desligar/Religar em Avançado > Ligações",
            "motivo": "instalar/remover o bundle do nosso plugin MCP no perfil cad3d, com backup prévio em dados/backups",
        },
        {
            "quem": "PrintPilot · ligação Claude Code",
            "caminho": p["claude"]["config"],
            "quando": "só quando clicas Ligar/Desligar/Religar em Avançado > Ligações",
            "motivo": "acrescentar/remover a entrada MCP preparar3mf (âmbito user), com backup prévio",
        },
        {
            "quem": "PrintPilot · ligação Antigravity",
            "caminho": p["antigravity"]["config"],
            "quando": "só quando clicas Ligar/Desligar/Religar em Avançado > Ligações",
            "motivo": "acrescentar/remover a entrada MCP preparar3mf, preservando as restantes entradas, com backup prévio",
        },
        {
            "quem": "PrintPilot · configuração do plugin DeepSeek Harness",
            "caminho": "..\\plugin\\cordis.patch.yml ou plugin-dsh\\cordis.patch.yml (na pasta do programa)",
            "quando": "ao Ligar/Religar ao DeepSeek Harness",
            "motivo": "atualizar o caminho do executável MCP e o cwd; cópia de segurança em dados/backups",
        },
        {
            "quem": "Anycubic Slicer Next",
            "caminho": "%APPDATA%\\AnycubicSlicerNext (Windows) ou ~/.config/AnycubicSlicerNext (Linux)",
            "quando": "quando abres o Slicer Next ou o CLI fatia uma cópia de teste",
            "motivo": "o próprio Slicer escreve os seus perfis de utilizador, cache e logs; o PrintPilot só lê perfis e nunca escreve nesta pasta",
        },
        {
            "quem": "Bambu Studio",
            "caminho": "%APPDATA%\\BambuStudio (Windows) ou ~/.config/BambuStudio (Linux)",
            "quando": "quando abres o Bambu Studio ou o CLI fatia uma cópia de teste",
            "motivo": "o próprio Bambu Studio escreve os seus perfis de utilizador, cache e logs; o PrintPilot só lê perfis oficiais e nunca escreve nesta pasta",
        },
        {
            "quem": "Browser do sistema (janela da aplicação)",
            "caminho": "perfil em dados/navegador; o browser pode ainda escrever os seus próprios registos de atualização/crash fora do perfil",
            "quando": "enquanto a janela da aplicação está aberta",
            "motivo": "a aplicação é servida em 127.0.0.1 e aberta numa janela do browser; o perfil de dados é isolado dentro de dados",
        },
        {
            "quem": "Runtime do AppImage (Linux)",
            "caminho": "/tmp/.mount_* ou pasta de extração do AppImage",
            "quando": "enquanto o AppImage está aberto",
            "motivo": "montagem temporária do próprio formato AppImage; a aplicação não usa essa pasta para dados",
        },
    ]
    return {
        "dados_dir": str(dados_dir()),
        "dentro": dentro,
        "fora": fora,
        "nota": "O programa nunca escreve em pastas de versões antigas nem nos perfis do Slicer Next, do Bambu Studio ou do OrcaSlicer. O browser, o Slicer Next, o Bambu Studio e o OrcaSlicer são programas externos: os registos próprios deles podem ficar fora desta lista. As cópias de segurança dos ficheiros de ligação (por exemplo ~/.claude.json) podem conter credenciais desses harnesses; ficam só em dados/backups, com permissões do utilizador, e não entram nos pacotes.",
    }


def abrir_no_explorador(path: Path) -> dict:
    p = Path(path).expanduser().resolve()
    if not p.exists():
        raise ErroPreparacao("pasta-inexistente", "Não encontrei a pasta. Abre Avançado > Dados para ver o caminho atual.")
    try:
        if IS_WIN:
            os.startfile(str(p))  # noqa: S606 - caminho local validado
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(p)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            subprocess.Popen(["xdg-open", str(p)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception as e:
        raise ErroPreparacao("nao-consegui-abrir-pasta", f"Não consegui abrir a pasta ({type(e).__name__}). O caminho é: {p}") from e
    return {"ok": True, "caminho": str(p), "aberta": True}


def abrir_pasta_dados() -> dict:
    return abrir_no_explorador(dados_dir())


def abrir_pasta_saida(plano_id: str) -> dict:
    import re
    if not isinstance(plano_id, str) or not re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", plano_id):
        raise ErroPreparacao("id-invalido", "Identificador de plano inválido.")
    # 1) A pasta real onde o plano foi aplicado (pode já ser a pasta nova ao lado
    #    do executável ou uma pasta de saídas antiga migrada).
    try:
        from . import servico
        plano = servico.carregar_plano(plano_id)
    except Exception:
        plano = {}
    for chave in ("pasta_saida", "saida_3mf"):
        valor = plano.get(chave) if isinstance(plano, dict) else None
        if not valor:
            continue
        p = Path(str(valor)).expanduser().resolve()
        alvo = p if p.is_dir() else p.parent
        if dentro_das_saidas(alvo) and alvo.is_dir():
            return abrir_no_explorador(alvo)
    # 2) Compatibilidade: plano ainda sem pasta_saida registada.
    for raiz in (saidas_dir(), saidas_legado_dir()):
        base = (raiz / plano_id).resolve()
        if not base.is_dir():
            continue
        runs = sorted((p for p in base.iterdir() if p.is_dir()), key=lambda x: x.stat().st_mtime, reverse=True)
        return abrir_no_explorador(runs[0] if runs else base)
    raise ErroPreparacao("pasta-inexistente", "Ainda não há uma pasta de saída para este plano.")


def abrir_pasta_saidas() -> dict:
    """Abre diretamente a pasta de saídas (ao lado do executável ou fallback)."""
    p = saidas_dir()
    if not p.is_dir():
        try:
            p.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
    return abrir_no_explorador(p.parent if not p.is_dir() else p)
