"""Abertura controlada do 3MF preparado no Slicer Next (Fase 3).

Só abre um ficheiro que:
1. tenha sido criado por Aplicar, dentro de ``dados/saidas``;
2. tenha uma validação válida do mesmo plano e do mesmo ficheiro (SHA-256);
3. continue a ter exactamente os bytes que foram validados.

v0.9.1 Fase 2: quando o fatiamento de teste em segundo plano foi evitado pela
guarda anti-crash (``slicer-crash-prevenido``), o ficheiro pode ser aberto
desde que a validação **estrutural** tenha passado (SHA-256 do novo ficheiro
conferido, original intacto e membros protegidos verificados) e a validação
seja do mesmo plano e do mesmo ficheiro. Nunca abre sem validação estrutural
nem com o 3MF alterado; nunca imprime nem envia para a impressora.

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


def _autoriza_abertura_estrutural(plano: dict, validacao: dict, plano_id: str,
                                   saida: Path, slicer_vis: str) -> dict:
    """Caso especial v0.9.1: validação estrutural OK + fatiamento evitado.

    Devolve o bloco de fatiamento (prevenido) quando tudo confere; levanta
    ErroPreparacao se algo não coincide (mesmo rigor do caminho normal).
    """
    if not isinstance(validacao.get("estrutural"), dict) or validacao["estrutural"].get("ok") is not True:
        raise ErroPreparacao("validacao-estrutural-falhou", f"A validação estrutural não passou; o {slicer_vis} não será aberto.")
    est = validacao["estrutural"]
    # O original tem de continuar intacto (se o plano registou o hash).
    sha_original = plano.get("sha256_original")
    if isinstance(sha_original, str) and len(sha_original) == 64:
        if est.get("original_intacto") is not True:
            raise ErroPreparacao("validacao-estrutural-falhou",
                                 f"A validação estrutural não confirmou que o original ficou intacto; o {slicer_vis} não será aberto.")
        original = plano.get("caminho_entrada")
        if original:
            try:
                if _sha_file(Path(str(original)).expanduser().resolve()) != sha_original:
                    raise ErroPreparacao("original-alterado",
                                         f"O ficheiro original mudou depois de validar; o {slicer_vis} não será aberto.")
            except OSError as e:
                raise ErroPreparacao("original-alterado",
                                     f"Não foi possível confirmar o original; o {slicer_vis} não será aberto.") from e
    # Membros protegidos: quando a validação os verificou, têm de estar iguais.
    if est.get("membros_protegidos_verificados") is True and est.get("membros_protegidos_iguais") is not True:
        raise ErroPreparacao("validacao-estrutural-falhou",
                             f"Os membros protegidos do 3MF preparado mudaram; o {slicer_vis} não será aberto.")
    fat = validacao.get("fatiamento")
    if not isinstance(fat, dict):
        raise ErroPreparacao("validacao-fatiamento-falhou", f"O fatiamento local de teste não passou; o {slicer_vis} não será aberto.")
    prevenido = fat.get("prevenido") is True or fat.get("codigo") == "slicer-crash-prevenido"
    if not prevenido:
        # Sem o caso exato da guarda anti-crash mantém-se o contrato antigo:
        # a validação completa é obrigatória.
        raise ErroPreparacao("validacao-em-falta", f"Abre primeiro a validação e só depois o {slicer_vis}. A validação ainda não passou.")
    if fat.get("ok") is True:
        raise ErroPreparacao("validacao-em-falta", f"Abre primeiro a validação e só depois o {slicer_vis}. A validação ainda não passou.")
    return {"prevenido": True, "codigo": "slicer-crash-prevenido", "sem_slicer": False}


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
    if not isinstance(validacao, dict):
        raise ErroPreparacao("validacao-em-falta", f"Abre primeiro a validação e só depois o {slicer_vis}. A validação ainda não passou.")
    if validacao.get("plano_id") != plano_id:
        raise ErroPreparacao("validacao-de-outro-plano", "A validação guardada não pertence a este plano. Volta a Validar.")
    if validacao.get("arquivo_saida") and not _mesmo_caminho(validacao["arquivo_saida"], saida):
        raise ErroPreparacao("validacao-de-outro-ficheiro", "A validação guardada refere outro ficheiro. Volta a Validar.")
    # Caminho normal (validação completa) ou, só se for exatamente o caso
    # previsto, validação estrutural + fatiamento evitado por segurança.
    exportacao = None
    if validacao.get("valido") is True:
        if not isinstance(validacao.get("estrutural"), dict) or validacao["estrutural"].get("ok") is not True:
            raise ErroPreparacao("validacao-estrutural-falhou", f"A validação estrutural não passou; o {slicer_vis} não será aberto.")
        if not isinstance(validacao.get("fatiamento"), dict) or validacao["fatiamento"].get("ok") is not True:
            raise ErroPreparacao("validacao-fatiamento-falhou", f"O fatiamento local de teste não passou; o {slicer_vis} não será aberto.")
    else:
        exportacao = _autoriza_abertura_estrutural(plano, validacao, plano_id, saida, slicer_vis)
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
        **({"abertura_estrutural": exportacao} if exportacao else {}),
    }
