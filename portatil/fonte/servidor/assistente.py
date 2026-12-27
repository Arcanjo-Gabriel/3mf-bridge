"""Estado do assistente inicial e deteção de Slicer/impressora/bico.

O assistente é curto de propósito: a aplicação deteta o que consegue, mostra
três linhas e pede apenas confirmação. Tudo o que aqui fica guardado pode ser
alterado depois em Avançado > Máquina. O estado vive em ``dados/assistente.json``
e não contém chaves nem dados de impressão.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from motor.caminhos import dados_dir
from motor.erros import ErroPreparacao
from motor.impressoras import (
    BICOS_SUPORTADOS, IMPRESSORA_PADRAO, IMPRESSORA_PADRAO_ROTULO, base_slicer,
    bicos_para, listar_disponiveis, rotulo,
)

BICOS = BICOS_SUPORTADOS
IMPRESSORA = IMPRESSORA_PADRAO_ROTULO
_EXE_APLICADO = ""


def _agora() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def caminho() -> Path:
    return dados_dir() / "assistente.json"


def _padrao() -> dict:
    return {
        "schema": 1,
        "concluido": False,
        "impressora": IMPRESSORA,
        "impressora_id": IMPRESSORA_PADRAO,
        "bico_mm": "0.4",
        "slicer_exe": "",
        "criado_em": None,
        "atualizado_em": None,
    }


def _ler_json(p: Path):
    try:
        return json.loads(p.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None


def _escrever_atomico(p: Path, texto: str) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=p.name + ".", suffix=".tmp", dir=str(p.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(texto)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, p)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def ler() -> dict:
    cfg = _padrao()
    obj = _ler_json(caminho())
    if isinstance(obj, dict):
        for k in ("concluido", "impressora", "impressora_id", "bico_mm", "slicer_exe", "criado_em", "atualizado_em"):
            if k in obj:
                cfg[k] = obj[k]
    base = base_slicer(cfg.get("impressora")) or base_slicer(cfg.get("impressora_id")) or IMPRESSORA_PADRAO
    cfg["impressora_id"] = base
    cfg["impressora"] = rotulo(base)
    if str(cfg.get("bico_mm")) not in BICOS:
        cfg["bico_mm"] = "0.4"
    cfg["concluido"] = bool(cfg.get("concluido"))
    cfg["slicer_exe"] = str(cfg.get("slicer_exe") or "")
    return cfg


def _aplicar_exe_salvo(cfg: dict) -> None:
    global _EXE_APLICADO
    exe = str(cfg.get("slicer_exe") or "").strip()
    if exe:
        os.environ["PREPARAR3MF_SLICER_EXE"] = exe
        _EXE_APLICADO = exe
    elif _EXE_APLICADO and os.environ.get("PREPARAR3MF_SLICER_EXE") == _EXE_APLICADO:
        os.environ.pop("PREPARAR3MF_SLICER_EXE", None)
        _EXE_APLICADO = ""


def aplicar_ambiente() -> dict:
    """Aplica a pasta do Slicer escolhida, antes de detetar/guardar perfis."""
    cfg = ler()
    _aplicar_exe_salvo(cfg)
    return cfg


def _detetar_bicos(impressora_id: str | None = None, disponiveis: list[dict] | None = None) -> list[str]:
    # A 0.5.0 mantém os bicos suportados pela 0.4.0 (0,25/0,4/0,6 mm). O perfil
    # 0,8 mm pode existir no Slicer, mas não é oferecido como opção da app.
    return bicos_para(impressora_id, disponiveis) or list(BICOS)


def detetar() -> dict:
    """Deteção só de leitura; nunca modifica perfis do Slicer."""
    from ponte_slicer import cli

    cfg = ler()
    _aplicar_exe_salvo(cfg)
    try:
        st = cli.slicker_status()
    except Exception as e:
        st = {"exe": "", "exe_existe": False, "versao": "", "perfis": {}, "slicer_instalado": False,
              "slicer_pode_fatiar": False, "fonte_perfis": "indisponível", "erro": type(e).__name__}
    disponiveis = listar_disponiveis()
    base = cfg["impressora_id"]
    bicos = _detetar_bicos(base, disponiveis)
    detectada = any(item.get("id") == base and item.get("bicos") for item in disponiveis)
    bico = str(cfg.get("bico_mm") or "0.4")
    if bico not in bicos:
        bico = "0.4" if "0.4" in bicos else bicos[0]
    return {
        "slicer": st,
        "impressora": rotulo(base),
        "impressora_id": base,
        "impressora_detectada": bool(detectada),
        "impressoras": disponiveis,
        "bico_habitual": bico,
        "bicos_disponiveis": bicos,
        "slicer_exe": str(cfg.get("slicer_exe") or ""),
        "nota": "A impressão só é iniciada por ti no Slicer Next. O Preparar 3MF só abre a janela com o ficheiro validado.",
    }


def publico() -> dict:
    cfg = ler()
    return {"assistente": cfg, "deteccao": detetar(), "primeira_abertura": not cfg.get("concluido")}


def guardar(dados: dict) -> dict:
    """Guarda escolhas do assistente. Não mexe em slots, chaves ou calibrações."""
    if not isinstance(dados, dict):
        raise ErroPreparacao("assistente-invalido", "Dados do assistente inválidos.")
    cfg = ler()
    lista = listar_disponiveis()
    if "impressora" in dados:
        imp = str(dados.get("impressora") or "").strip()
        base = base_slicer(imp)
        if not base or not any(item.get("id") == base for item in lista):
            nomes = ", ".join(item.get("id", "") for item in lista)
            raise ErroPreparacao("impressora-nao-suportada",
                                  "Impressora não suportada nesta versão. Escolhe uma destas: " + (nomes or IMPRESSORA_PADRAO) + ".")
        cfg["impressora_id"] = base
        cfg["impressora"] = rotulo(base)
    if "bico_mm" in dados:
        bico = str(dados.get("bico_mm") or "").strip()
        if bico not in BICOS:
            raise ErroPreparacao("bico-invalido", "O bico tem de ser 0,25, 0,4 ou 0,6 mm.")
        bicos = bicos_para(cfg["impressora_id"], lista)
        if bicos and bico not in bicos:
            raise ErroPreparacao("bico-invalido",
                                 f"O bico {bico} mm não tem perfis para a impressora {cfg['impressora']}. Bicos disponíveis: {', '.join(bicos)} mm.")
        cfg["bico_mm"] = bico
    if "slicer_exe" in dados:
        exe = str(dados.get("slicer_exe") or "").strip()
        if exe:
            p = Path(exe).expanduser()
            if not p.is_file():
                raise ErroPreparacao("slicer-nao-encontrado", "Não encontrei o Slicer Next nesse caminho. Confirma a pasta e tenta outra vez.")
            cfg["slicer_exe"] = str(p.resolve())
        else:
            cfg["slicer_exe"] = ""
    bicos_atuais = bicos_para(cfg["impressora_id"], lista)
    if bicos_atuais and str(cfg.get("bico_mm")) not in bicos_atuais:
        cfg["bico_mm"] = "0.4" if "0.4" in bicos_atuais else bicos_atuais[0]
    if "concluido" in dados:
        cfg["concluido"] = bool(dados.get("concluido"))
    agora = _agora()
    cfg["atualizado_em"] = agora
    cfg["criado_em"] = cfg.get("criado_em") or agora
    _escrever_atomico(caminho(), json.dumps(cfg, ensure_ascii=False, indent=2) + "\n")
    _aplicar_exe_salvo(cfg)
    return publico()
