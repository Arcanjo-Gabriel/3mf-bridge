"""Abertura controlada do 3MF preparado no Slicer Next (Fase 3).

Só abre um ficheiro que:
1. tenha sido criado por Aplicar, dentro de ``dados/saidas``;
2. tenha uma validação válida do mesmo plano e do mesmo ficheiro (SHA-256);
3. continue a ter exactamente os bytes que foram validados.

Não fatia, não imprime e não envia nada. A janela é aberta pela ponte já
verificada; a ação equivalente a ``prep3mf_open`` só é exposta depois disto.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from .caminhos import dados_dir, raizes_saidas
from .erros import ErroPreparacao
from .preparar import _sha_file
from .tempo import agora_iso

def _agora() -> str:
    return agora_iso()


def _mesmo_caminho(a: str | Path, b: str | Path) -> bool:
    return os.path.normcase(str(Path(a).expanduser().resolve())) == os.path.normcase(str(Path(b).expanduser().resolve()))


def _dentro(caminho: Path, raiz: Path) -> bool:
    try:
        caminho.resolve().relative_to(raiz.resolve())
        return True
    except (OSError, ValueError):
        return False


def abrir_plano(plano_path: str, perfil_dir: str | None = None, raiz_saidas: str | Path | None = None) -> dict:
    from ponte_slicer import cli as slicer_cli
    from ponte_slicer.marcas import marca_de_impressora

    try:
        plano = json.loads(Path(plano_path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise ErroPreparacao("plano-ilegivel", "Não foi possível ler o plano. Volta a clicar em Validar.") from e
    if not isinstance(plano, dict) or plano.get("schema") != 1 or not plano.get("plano_id"):
        raise ErroPreparacao("plano-invalido", "O ficheiro de plano não é válido.")
    plano_id = plano["plano_id"]
    opcoes = plano.get("opcoes") or {}
    marca_obj = marca_de_impressora(opcoes.get("impressora"), opcoes.get("marca_id"))
    marca_id = marca_obj.id
    slicer_vis = "Slicer Next" if marca_id == "anycubic" else marca_obj.slicer_nome
    saida_bruta = plano.get("saida_3mf")
    if not saida_bruta or not plano.get("aplicado_em"):
        raise ErroPreparacao("nao-aplicado", "Aplica primeiro o plano; ainda não há um 3MF preparado para abrir.")
    saida = Path(saida_bruta).expanduser().resolve()
    if raiz_saidas is not None:
        raizes = (Path(raiz_saidas).expanduser().resolve(),)
    else:
        raizes = raizes_saidas()
    if not any(_dentro(saida, r) for r in raizes):
        raise ErroPreparacao("abertura-fora-das-saidas", "Por segurança, só abro ficheiros preparados dentro da pasta de saídas do projeto.")
    if not saida.is_file() or saida.suffix.lower() != ".3mf":
        raise ErroPreparacao("saida-inexistente", "O 3MF preparado já não existe ou não é um ficheiro .3mf.")
    validacao = plano.get("validacao")
    if not isinstance(validacao, dict) or validacao.get("valido") is not True:
        raise ErroPreparacao("validacao-em-falta", f"Abre primeiro a validação e só depois o {slicer_vis}. A validação ainda não passou.")
    if validacao.get("plano_id") != plano_id:
        raise ErroPreparacao("validacao-de-outro-plano", "A validação guardada não pertence a este plano. Volta a Validar.")
    if validacao.get("arquivo_saida") and not _mesmo_caminho(validacao["arquivo_saida"], saida):
        raise ErroPreparacao("validacao-de-outro-ficheiro", "A validação guardada refere outro ficheiro. Volta a Validar.")
    if not isinstance(validacao.get("estrutural"), dict) or validacao["estrutural"].get("ok") is not True:
        raise ErroPreparacao("validacao-estrutural-falhou", f"A validação estrutural não passou; o {slicer_vis} não será aberto.")
    if not isinstance(validacao.get("fatiamento"), dict) or validacao["fatiamento"].get("ok") is not True:
        raise ErroPreparacao("validacao-fatiamento-falhou", f"O fatiamento local de teste não passou; o {slicer_vis} não será aberto.")
    sha_esperado = validacao.get("arquivo_saida_sha256")
    if not isinstance(sha_esperado, str) or len(sha_esperado) != 64:
        raise ErroPreparacao("validacao-sem-hash", "A validação não guardou o hash do 3MF preparado. Volta a Validar antes de abrir.")
    sha_atual = _sha_file(saida)
    if sha_atual != sha_esperado:
        raise ErroPreparacao("saida-alterada-desde-validar", f"O 3MF preparado mudou depois de Validar. Volta a Validar antes de o abrir no {slicer_vis}.")
    if marca_id == "anycubic":
        res = slicer_cli.abrir_no_slicer(saida, perfil_dir=perfil_dir)
    else:
        res = slicer_cli.abrir_no_slicer(saida, perfil_dir=perfil_dir, marca=marca_id)
    return {
        "ok": True, "plano_id": plano_id, "arquivo": str(saida), "arquivo_sha256": sha_atual,
        "validacao_em": plano.get("validado_em"), "aberto_em": _agora(), "slicer": res,
        "nunca_impresso": True, "nao_fatiado_ao_abrir": True,
        "marca_id": marca_id,
    }
