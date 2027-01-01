"""Serviço de diagnóstico de suportes e divisão de modelos.

Mantém planos de divisão em ``dados/divisoes`` e saídas em ``dados/saidas``.
Aplicar exige confirmação explícita (com o hash do plano mostrado); depois
cada parte é preparada, validada e fatiada no slicer da marca. Só se permite
abrir uma parte cuja validação (estrutural + fatiamento real) tenha passado e
cujo ficheiro não tenha mudado. Nunca imprime nem envia para a impressora.
"""

from __future__ import annotations

import copy
import json
import os
import shutil
import uuid
from datetime import datetime
from pathlib import Path

from motor import impressoras
from motor import VERSAO
from motor.bloqueio import bloquear
from motor.caminhos import dados_dir, dentro_das_saidas, saidas_dir
from motor.divisao import (
    analisar_corte, normalizar_conectores, normalizar_corte, normalizar_cortes, presets_conectores,
)
from motor.erros import ErroPreparacao
from motor.ficheiro import escrever_texto_atomico
from motor.malha import Malha, caixa, escrever_3mf, escrever_stl, validar_malha
from motor.pintura3mf import escrever_fragmento_3mf, ler_3mf_divisivel
from motor.relatorio_prep import (
    agora_iso, preview_dados, renderizar_relatorio, svg_de_preview,
)
from motor.preparar import _sha_file, _escrever_json, aplicar, propor, validar
from motor.suportes import (
    ANGULO_PADRAO, comparar_suportes, diagnosticar_suportes, variantes_suporte,
)
from ponte_slicer import cli as slicer_cli
from . import servico
from .listagem import listar_recentes

_AGORA = servico._agora
_ID = servico._id
_ID_RE = servico._ID


def _dir_divisoes() -> Path:
    d = dados_dir() / "divisoes"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _caminho_divisao(did: str) -> Path:
    did = servico._validar_id(did, "divisão")
    return _dir_divisoes() / f"{did}.json"


def _ler_divisao(did: str) -> dict:
    did_pedido = str(did or "").strip()
    p = _caminho_divisao(did_pedido)
    try:
        obj = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise ErroPreparacao("divisao-inexistente", "O plano de divisão não existe ou já não é legível.") from e
    if not isinstance(obj, dict) or obj.get("tipo") != "divisao" or not obj.get("divisao_id"):
        raise ErroPreparacao("divisao-invalida", "O ficheiro do plano de divisão não é válido.")
    if obj.get("divisao_id") != did_pedido:
        raise ErroPreparacao(
            "divisao-invalida",
            "O ficheiro do plano de divisão não corresponde ao identificador pedido; nada foi lido nem alterado.",
        )
    return obj


def _publico(plano: dict) -> dict:
    return {k: v for k, v in plano.items() if k != "_interno"}


def _caminho_dentro_das_saidas(valor, descricao: str) -> Path:
    """Resolve um caminho do plano e exige que fique dentro da pasta de saídas."""
    try:
        caminho = Path(str(valor or "")).expanduser().resolve()
        if not dentro_das_saidas(caminho):
            raise ValueError("fora das saídas")
    except (OSError, ValueError) as e:
        raise ErroPreparacao(
            "caminho-fora-das-saidas",
            f"Por segurança, só aceito {descricao} dentro da pasta de saídas do projeto.",
        ) from e
    return caminho


def _guardar_divisao(plano: dict) -> tuple[Path, str]:
    plano["atualizado_em"] = _AGORA()
    p = _caminho_divisao(plano["divisao_id"])
    texto = json.dumps(plano, ensure_ascii=False, indent=2) + "\n"
    escrever_texto_atomico(p, texto)
    return p, _sha_file(p)


def _anexar_sha(plano: dict) -> dict:
    p = _caminho_divisao(plano["divisao_id"])
    pub = _publico(plano)
    pub["sha256_plano"] = _sha_file(p)
    return pub


def _assinatura_geometria(corte: dict | None) -> list[tuple]:
    out = []
    for p in (corte or {}).get("partes") or []:
        dims = p.get("dimensoes_mm") or {}
        out.append((round(float(p.get("volume_mm3") or 0), 2),
                    tuple(round(float(dims.get(k) or 0), 2) for k in ("x", "y", "z"))))
    return out


def _mesma_geometria(novo: dict, planeado: dict | None) -> bool:
    """Compara a geometria reexecutada com a do plano (nº de cortes, partes, volumes e caixas)."""
    sa, sb = _assinatura_geometria(novo), _assinatura_geometria(planeado)
    if len(sa) != len(sb):
        return False
    if len(novo.get("cortes") or []) != len((planeado or {}).get("cortes") or []):
        return False
    if len(sa) < 2:
        return False
    for x, y in zip(sa, sb):
        if abs(x[0] - y[0]) > 0.05:
            return False
        if any(abs(i - j) > 0.02 for i, j in zip(x[1], y[1])):
            return False
    return True


def _variante_por_id(vid: str) -> dict:
    for v in variantes_suporte():
        if v["id"] == vid:
            return v
    raise ErroPreparacao("variante-invalida", f"Variante de suporte desconhecida: {vid!r}.")


# ---- diagnóstico / comparação ---------------------------------------------

def diagnosticar_trabalho(tid: str, bico: str, objetivo: str, angulo_suporte_graus: float = ANGULO_PADRAO,
                          impressora: str | None = None) -> dict:
    t = servico.obter_trabalho(tid)
    impressora = impressoras.base_slicer(impressora) or servico._impressora_atual()
    res = diagnosticar_suportes(t["caminho"], str(bico or "0.4"), str(objetivo or "funcional"),
                                impressora=impressora, angulo_suporte_graus=angulo_suporte_graus)
    res["trabalho"] = {"trabalho_id": t["trabalho_id"], "nome": t["nome"]}
    res["variantes_suporte"] = variantes_suporte()
    return res


def comparar_trabalho(tid: str, bico: str, objetivo: str, orientacoes=None, variantes=None,
                      max_orientacoes: int = 2, angulo_suporte_graus: float = ANGULO_PADRAO,
                      timeout_s: int = 240, impressora: str | None = None) -> dict:
    t = servico.obter_trabalho(tid)
    slots = servico.ler_slots()
    impressora = impressoras.base_slicer(impressora) or servico._impressora_atual()
    return comparar_suportes(
        t["caminho"], slots, str(bico or "0.4"), str(objetivo or "funcional"),
        impressora=impressora, orientacoes=orientacoes if isinstance(orientacoes, list) else None,
        variantes=variantes if isinstance(variantes, list) else None,
        max_orientacoes=max(1, min(4, int(max_orientacoes or 2))),
        angulo_suporte_graus=angulo_suporte_graus, timeout_s=timeout_s,
    )


# ---- planear divisão -------------------------------------------------------

def planear(dados: dict) -> dict:
    if not isinstance(dados, dict):
        raise ErroPreparacao("pedido-invalido", "Pedido inválido.")
    t = servico.obter_trabalho(str(dados.get("trabalho_id") or ""))
    caminho = Path(t["caminho"])
    sha_antes = _sha_file(caminho)
    bico = str(dados.get("bico_mm") or "0.4")
    objetivo = str(dados.get("objetivo") or "funcional")
    eixo = str(dados.get("eixo") or "z").strip().lower()
    conectores = dados.get("conectores")
    if conectores is None:
        conectores = {"ativo": False}
    con_norm = normalizar_conectores(conectores)
    try:
        angulo = float(dados.get("angulo_suporte_graus", ANGULO_PADRAO))
    except (TypeError, ValueError) as e:
        raise ErroPreparacao("angulo-invalido", "O ângulo limite tem de ser numérico.") from e
    suporte_variante = str(dados.get("suporte_variante") or "auto").strip()
    if suporte_variante not in ("auto", "perfil"):
        _variante_por_id(suporte_variante)  # valida; lança se desconhecida
    cortes_dados = dados.get("cortes")
    if cortes_dados is not None:
        # Vários planos (alinhados ou oblíquos) e/ou mais de dois fragmentos.
        cortes_norm = normalizar_cortes(cortes_dados, conectores_padrao=con_norm)
        res = analisar_corte(str(caminho), None, None, None, bico, cortes=cortes_norm)
    else:
        try:
            posicao = float(str(dados.get("posicao_mm")).replace(",", "."))
        except (TypeError, ValueError) as e:
            raise ErroPreparacao("corte-invalido", "Indica a posição do plano de corte em mm.") from e
        con_in = con_norm if con_norm.get("ativo") else {"ativo": False}
        res = analisar_corte(str(caminho), eixo, posicao, con_in, bico)
        cortes_norm = [normalizar_corte({"eixo": eixo, "posicao_mm": posicao, "conectores": con_in})]
    if _sha_file(caminho) != sha_antes:
        raise ErroPreparacao("original-alterado", "O ficheiro original mudou durante o planeamento do corte; nada foi guardado.")
    resultado = res["resultado"]
    impressora = impressoras.base_slicer(dados.get("impressora")) or servico._impressora_atual()
    diag = diagnosticar_suportes(str(caminho), bico, objetivo, impressora, angulo_suporte_graus=angulo)
    marca_id = diag.get("marca_id") or impressoras.marca_id(impressora)
    mi = impressoras.marca_info(marca_id)
    base_imp = impressoras.base_slicer(impressora) or impressoras.IMPRESSORA_PADRAO
    slots = servico.ler_slots()
    material_slot = next((str(s.get("material") or "").strip() for s in slots
                          if isinstance(s, dict) and str(s.get("material") or "").strip()), "")
    did = _ID()
    plano = {
        "schema": 2, "divisao_id": did, "tipo": "divisao", "criado_em": _AGORA(), "atualizado_em": _AGORA(),
        "pode_aplicar": True, "requer_confirmacao": True,
        "estado": "planeado",
        "trabalho": {"trabalho_id": t["trabalho_id"], "nome": t["nome"]},
        "caminho_entrada": str(caminho), "sha256_original": sha_antes,
        "opcoes": {
            "eixo": resultado["eixo"], "posicao_mm": resultado["posicao_relativa_mm"],
            "posicao_absoluta_mm": resultado["posicao_absoluta_mm"],
            "conectores": con_norm, "bico_mm": bico, "objetivo": objetivo,
            "cortes": cortes_norm, "multiplo": bool(resultado.get("multiplo")),
            "presets_conectores": presets_conectores(material_slot),
            "pintura": resultado.get("pintura"),
            "impressora": base_imp, "impressora_rotulo": impressoras.rotulo(base_imp),
            "marca_id": marca_id, "marca": mi["nome"], "backend": mi["backend"], "slicer": mi["slicer"],
            "suporte_variante": suporte_variante, "angulo_suporte_graus": angulo,
            "slots": slots,
        },
        "corte": resultado,
        "diagnostico": diag,
        "suportes_variantes": variantes_suporte(),
        "avisos": list(resultado.get("avisos", [])) + list(diag.get("avisos", [])),
        "garantia": False,
        "nota": "Sugestão de corte. Confirmar o plano exige uma ação explícita; só depois é criada uma pasta de saída nova. O original nunca é alterado.",
    }
    p, sha = _guardar_divisao(plano)
    pub = _anexar_sha(plano)
    return pub


def obter(did: str) -> dict:
    plano = _ler_divisao(did)
    return _anexar_sha(plano)


# ---- aplicar (confirmado) --------------------------------------------------

def _variante_para_parte(pedida: str, diag_parte: dict) -> tuple[str, str, dict]:
    if pedida == "auto":
        pct = diag_parte.get("medicoes_atuais", {}).get("percentagem_saliencia", 0.0)
        if diag_parte.get("suporte_excessivo") or pct >= 5.0:
            return "tree_30", f"saliência {pct:.1f}% ≥ 5% ou excessiva: tree/organic 30° (candidata a testar)", _variante_por_id("tree_30")["overrides"]
        return "sem_suportes", f"saliência {pct:.1f}% < 5%: sem suportes (candidata a testar)", _variante_por_id("sem_suportes")["overrides"]
    if pedida == "perfil":
        return "perfil", "definições oficiais do perfil, sem alterações de suporte", {}
    v = _variante_por_id(pedida)
    return v["id"], f"escolha do utilizador: {v['rotulo']}", v["overrides"]


def _relatorio_publico(plano: dict) -> dict:
    """Resumo agregado (sem caminhos sensíveis além da pasta de saída)."""
    partes = plano.get("partes") or []
    total_tempo = 0.0
    total_material = 0.0
    total_suporte = 0.0
    tem_tempo = tem_mat = tem_sup = False
    for p in partes:
        val = p.get("validacao") or {}
        fat = val.get("fatiamento") or {}
        plates = fat.get("plates") or []
        pl = plates[0] if plates else {}
        from motor.comparacao import _segundos, _gramas
        t = _segundos(pl.get("time_normal"))
        g = _gramas(pl.get("filament_g"))
        sup = (pl.get("suporte") or {}).get("suporte_g") if isinstance(pl.get("suporte"), dict) else None
        if t is not None:
            total_tempo += t; tem_tempo = True
        if g is not None:
            total_material += g; tem_mat = True
        if sup is not None:
            total_suporte += float(sup); tem_sup = True
    return {
        "partes": len(partes), "todas_validadas": bool(partes) and all(
            ((p.get("validacao") or {}).get("valido") is True) for p in partes
        ),
        "tempo_total_s": round(total_tempo, 1) if tem_tempo else None,
        "material_total_g": round(total_material, 3) if tem_mat else None,
        "suporte_total_estimado_g": round(total_suporte, 3) if tem_sup else None,
        "soma_volumes_partes_mm3": round(sum(float(p.get("volume_mm3") or 0) for p in partes), 3),
        "volume_original_mm3": plano.get("corte", {}).get("volume_original_mm3"),
        "fonte_estimativas": "G-code gerado pelo slicer (fatiamento real local); o suporte é estimado a partir das extrusões marcadas como suporte.",
        "garantia": False,
    }


def aplicar_divisao(dados: dict) -> dict:
    if not isinstance(dados, dict):
        return _aplicar_divisao_sem_lock(dados)
    did = str(dados.get("divisao_id") or "")
    with bloquear(f"divisao:{_caminho_divisao(did).resolve()}", timeout=300.0, descricao="aplicação da divisão"):
        return _aplicar_divisao_sem_lock(dados)


def _aplicar_divisao_sem_lock(dados: dict) -> dict:
    if not isinstance(dados, dict):
        raise ErroPreparacao("pedido-invalido", "Pedido inválido.")
    did = str(dados.get("divisao_id") or "")
    plano = _ler_divisao(did)
    p_plano = _caminho_divisao(did)
    sha_atual = _sha_file(p_plano)
    if dados.get("confirmado") is not True:
        raise ErroPreparacao("confirmacao-em-falta", "Aplicar a divisão exige confirmação explícita depois de reveres o plano. Nada foi alterado.")
    if str(dados.get("sha256_plano") or "") != sha_atual:
        raise ErroPreparacao("confirmacao-desatualizada", "O plano de divisão mudou depois de ter sido mostrado. Atualiza e revê antes de aplicar; nada foi alterado.")
    caminho = Path(plano.get("caminho_entrada") or "")
    if not caminho.is_file():
        raise ErroPreparacao("original-desapareceu", "O ficheiro original já não está disponível.")
    if _sha_file(caminho) != plano.get("sha256_original"):
        raise ErroPreparacao("original-alterado", "O ficheiro original mudou desde o planeamento. Volta a planear o corte.")
    op = plano.get("opcoes") or {}
    bico = str(op.get("bico_mm") or "0.4")
    objetivo = str(op.get("objetivo") or "funcional")
    impressora = op.get("impressora") or servico._impressora_atual()
    marca_id = op.get("marca_id") or impressoras.marca_id(impressora)
    slots = op.get("slots") or servico.ler_slots()
    con = op.get("conectores") or {"ativo": False}
    # Reexecuta o corte em memória (determinístico) e confirma que não houve deriva.
    cortes_op = op.get("cortes")
    if cortes_op:
        res = analisar_corte(str(caminho), None, None, None, bico, cortes=cortes_op)
    else:
        res = analisar_corte(str(caminho), op.get("eixo") or "z", float(op.get("posicao_mm")), con, bico)
    resultado = res["resultado"]
    if not _mesma_geometria(resultado, plano.get("corte")):
        raise ErroPreparacao("corte-instavel", "O corte não é reprodutível com os mesmos parâmetros; nada foi guardado.")
    origem_meta = resultado.get("origem") or {}
    pintura_origem = bool(origem_meta.get("pintura"))
    gcode_origem = bool(origem_meta.get("gcode_personalizado_preservado"))
    run = datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
    final_dir = (saidas_dir() / did / run).resolve()
    final_dir.parent.mkdir(parents=True, exist_ok=True)
    stage = final_dir.with_name(final_dir.name + ".tmp-" + uuid.uuid4().hex[:8])
    stage.mkdir(parents=True, exist_ok=False)
    planos_dir = stage / "_planos"
    planos_dir.mkdir(exist_ok=True)
    publicado = False
    estado_guardado = False
    try:
        # Peças geométricas: STL + 3MF simples (geometria), sempre preservando escala/orientação do corte.
        for i, malha in enumerate(res["malhas"], 1):
            nome = f"parte_{i}"
            escrever_stl(malha, stage / f"{nome}.stl", f"PrintPilot {did[:8]} parte {i}")
            escrever_3mf(malha, stage / f"{nome}_geometria.3mf", f"{nome}")
        partes_info: list[dict] = []
        for i, malha in enumerate(res["malhas"], 1):
            nome = f"parte_{i}"
            stl = stage / f"{nome}.stl"
            info_parte = resultado["partes"][i - 1]
            entrada_parte = stl
            pintado_path = None
            gcode_path = None
            deslocamento_mesa = None
            if pintura_origem:
                pintado_path = stage / f"{nome}_pintado.3mf"
                # O Bambu Studio recusa fatiar objetos 3MF fora da mesa: baixar
                # o fragmento para Z=0 mantendo XY e orientação. O deslocamento
                # fica registado na parte e o STL mantém as coordenadas do corte.
                (_, _, z0), _ = caixa(malha)
                if abs(z0) > 1e-9:
                    malha_pint = Malha([(p[0], p[1], p[2] - z0) for p in malha.vertices],
                                       list(malha.triangulos), malha.atributos)
                    deslocamento_mesa = [0.0, 0.0, round(-z0, 4)]
                else:
                    malha_pint = malha
                escrever_fragmento_3mf(caminho, malha_pint, pintado_path)
                volta, _meta_volta = ler_3mf_divisivel(pintado_path)
                val_volta = validar_malha(volta)
                if (not val_volta["valida"]
                        or abs(float(val_volta["volume_mm3"]) - float(info_parte.get("volume_mm3") or 0)) > 0.05):
                    raise ErroPreparacao(
                        "fragmento-3mf-inconsistente",
                        f"O fragmento 3MF pintado da {nome} não reproduz a geometria cortada válida; nada foi aplicado.",
                    )
                entrada_parte = pintado_path
            elif gcode_origem:
                # Sem pintura, mas com G-code personalizado: gerar o fragmento
                # a partir do 3MF original preserva de facto esse G-code e os
                # restantes membros (o STL perderia-os no fatiamento).
                gcode_path = stage / f"{nome}_gcode.3mf"
                escrever_fragmento_3mf(caminho, malha, gcode_path)
                volta, _meta_volta = ler_3mf_divisivel(gcode_path)
                val_volta = validar_malha(volta)
                if (not val_volta["valida"]
                        or abs(float(val_volta["volume_mm3"]) - float(info_parte.get("volume_mm3") or 0)) > 0.05):
                    raise ErroPreparacao(
                        "fragmento-3mf-inconsistente",
                        f"O fragmento 3MF com G-code da {nome} não reproduz a geometria cortada válida; nada foi aplicado.",
                    )
                entrada_parte = gcode_path
            diag = diagnosticar_suportes(str(stl), bico, objetivo, impressora, angulo_suporte_graus=float(op.get("angulo_suporte_graus", ANGULO_PADRAO)))
            var_id, var_motivo, var_overrides = _variante_para_parte(str(op.get("suporte_variante") or "auto"), diag)
            plano_parte = propor(str(entrada_parte), slots, bico, objetivo, impressora=impressora)
            if not plano_parte.get("pode_aplicar"):
                bloco = (plano_parte.get("bloqueios") or [{}])[0]
                raise ErroPreparacao("parte-bloqueada", f"A {nome} não pôde ser preparada: {bloco.get('mensagem') or 'o plano tem bloqueios'}. Nada foi aplicado.")
            if var_overrides:
                ov = plano_parte.setdefault("_interno", {}).setdefault("overrides", {})
                ov.update(var_overrides)
            plano_parte["diagnostico_suportes"] = diag
            plano_parte["variante_suportes_escolhida"] = var_id
            plano_parte["variante_suportes_motivo"] = var_motivo
            plano_parte["divisao"] = {"divisao_id": did, "parte": i, "eixo": resultado["eixo"],
                                      "posicao_relativa_mm": resultado["posicao_relativa_mm"],
                                      "papel_conectores": info_parte.get("papel_conectores"),
                                      "papeis_conectores": info_parte.get("papeis_conectores"),
                                      "pintura_preservada": pintura_origem,
                                      "cortes": resultado.get("cortes"), "multiplo": resultado.get("multiplo")}
            pp = planos_dir / f"{nome}.json"
            pp.write_text(json.dumps(plano_parte, ensure_ascii=False, indent=2), encoding="utf-8")
            saida_parte = stage / nome
            app = aplicar(str(pp), str(saida_parte), confirmacao={
                "aplicar": True, "plano_id": plano_parte.get("plano_id"), "sha256_plano": _sha_file(pp),
            })
            # Guardar o plano da parte dentro da pasta respetiva (para revalidar/abrir).
            plano_guardado = saida_parte / "plano_parte.json"
            shutil.copy2(pp, plano_guardado)
            validacao: dict
            try:
                validacao = validar(str(pp), app["arquivo_saida"], str(stage / f"validacao_{nome}"))
            except ErroPreparacao as e:
                validacao = {"ok": True, "valido": False, "estrutural": {"ok": False, "erros": [e.mensagem]},
                             "fatiamento": {"ok": False, "executado": False, "mensagem": e.mensagem}}
            except Exception as e:  # nunca deixar uma falha de validação impedir o relatório
                validacao = {"ok": True, "valido": False, "estrutural": {"ok": False, "erros": [f"Falha inesperada na validação: {type(e).__name__}"]},
                             "fatiamento": {"ok": False, "executado": False, "mensagem": "Falha inesperada na validação."}}
            # Guardar a validação no plano da parte (para auditoria/reabertura).
            try:
                pj = json.loads(plano_guardado.read_text(encoding="utf-8"))
                pj["validacao"] = validacao
                pj["validado_em"] = _AGORA()
                plano_guardado.write_text(json.dumps(pj, ensure_ascii=False, indent=2), encoding="utf-8")
            except (OSError, ValueError):
                pass
            fat = validacao.get("fatiamento") or {}
            plates = fat.get("plates") or []
            placa = plates[0] if plates else {}
            partes_info.append({
                "indice": i, "rotulo": nome, "lado": info_parte.get("lado"), "lado_eixo": info_parte.get("lado_eixo"),
                "dimensoes_mm": info_parte.get("dimensoes_mm"), "caixa_mm": info_parte.get("caixa_mm"),
                "volume_mm3": info_parte.get("volume_mm3"),
                "papel_conectores": info_parte.get("papel_conectores"),
                "papeis_conectores": info_parte.get("papeis_conectores"),
                "pintura_preservada": bool(pintura_origem),
                "pintura_subdividida": bool((resultado.get("pintura") or {}).get("subdividida")),
                "atributos_pintura": sum(1 for a in (malha.atributos or []) if a),
                "gcode_personalizado_preservado": bool(gcode_origem),
                **({"arquivo_3mf_pintado": f"{nome}_pintado.3mf"} if pintura_origem else {}),
                **({"arquivo_3mf_gcode": f"{nome}_gcode.3mf"} if gcode_path is not None else {}),
                **({"deslocamento_para_mesa_mm": deslocamento_mesa} if deslocamento_mesa else {}),
                "validacao_geometrica": info_parte.get("validacao"),
                "stl": f"{nome}.stl", "geometria_3mf": f"{nome}_geometria.3mf",
                "plano_parte": f"{nome}/plano_parte.json",
                "arquivo_3mf": f"{nome}/{Path(app['arquivo_saida']).name}",
                "arquivo_3mf_sha256": app.get("arquivo_saida_sha256"),
                "relatorio_preparacao": f"{nome}/relatorio_preparacao.json",
                "diagnostico": diag,
                "variante_suportes_escolhida": var_id, "variante_suportes_motivo": var_motivo,
                "validacao": validacao,
                "tempo_s": (placa.get("time_normal") if placa else None),
                "material_g": (placa.get("filament_g") if placa else None),
                "camadas": (placa.get("layers") if placa else None),
                "suporte_estimado_gcode": (placa.get("suporte") if placa else None),
                "aberto_em": None,
            })
        relatorio = {
            "schema": 1, "tipo": "divisao", "divisao_id": did, "aplicado_em": _AGORA(),
            "arquivo_original": str(caminho), "hash_original_confirmado": plano.get("sha256_original"),
            "original_nao_alterado": True, "slicer_profiles_nao_escritos": True,
            "nunca_imprimiu_nem_enviou": True,
            "opcoes": op, "corte": {
                k: resultado.get(k) for k in (
                    "eixo", "posicao_relativa_mm", "posicao_absoluta_mm", "caixa_original_mm",
                    "dimensoes_originais_mm", "partes", "conectores", "volume_original_mm3",
                    "soma_volumes_partes_mm3", "avisos", "nota", "garantia", "cortes", "multiplo",
                    "origem", "pintura",
                )
            },
            "partes": partes_info,
            "resumo": {},
            "avisos": list(dict.fromkeys(
                [a.get("mensagem") for a in resultado.get("avisos", []) if isinstance(a, dict)] +
                (["Pintura/multicor preservada nos triângulos originais e copiada para os sub-triângulos; se havia pintura subdividida, a subdivisão não foi recalculada e a área pintada pode ficar distorcida — revê no slicer. As novas faces de corte (tampas e conectores) usam o material/extrusor base do objeto e devem ser revistas/pintadas no slicer."] if pintura_origem else []) +
                (["O G-code personalizado por camada do 3MF original foi preservado; confirma no slicer que continua adequado a cada parte."] if gcode_origem else []) +
                (["Os fragmentos de 3MF pintado são baixados para a mesa (Z=0) mantendo XY e a orientação, para o slicer os conseguir fatiar; o deslocamento em Z está registado em cada parte."] if pintura_origem else []) +
                ["Encaixe dos conectores, remoção de suportes e resistência da união exigem teste físico; os valores são sugestões do slicer."]
            )),
            "verificacoes_humanas": [
                "Confirmar no slicer a orientação, os suportes e a primeira camada de cada parte.",
                "Imprimir uma amostra pequena para testar a folga real dos conectores com este bico/filamento/calibração.",
                "Confirmar que a união suporta o esforço pretendido antes de usar a peça final.",
            ],
        }
        # Resumo agregado a partir de cópias temporárias do plano (como se já estivesse final).
        tmp_plano = copy.deepcopy(plano)
        tmp_plano["partes"] = partes_info
        tmp_plano["corte"] = resultado
        relatorio["resumo"] = _relatorio_publico({**tmp_plano, "partes": partes_info})
        _escrever_json(stage / "relatorio_divisao.json", relatorio)
        _escrever_json(stage / "plano_divisao_confirmado.json", {**_publico(plano), "sha256_confirmado": sha_atual})
        if _sha_file(p_plano) != sha_atual:
            raise ErroPreparacao("confirmacao-desatualizada",
                                 "O plano de divisão mudou durante a aplicação. A saída nova foi removida; nada foi confirmado.")
        os.replace(stage, final_dir)
        publicado = True
        # Os planos das partes guardam o caminho do STL; atualizar do "stage"
        # para a pasta final, para que uma revalidação continue a funcionar.
        for p in partes_info:
            pp_final = final_dir / p.get("plano_parte", f"parte_{p['indice']}/plano_parte.json")
            try:
                pj = json.loads(pp_final.read_text(encoding="utf-8"))
                pj["caminho_entrada"] = str(final_dir / Path(str(pj.get("caminho_entrada") or f"parte_{p['indice']}.stl")).name)
                pj["pasta_saida"] = str(final_dir / f"parte_{p['indice']}")
                pp_final.write_text(json.dumps(pj, ensure_ascii=False, indent=2), encoding="utf-8")
            except (OSError, ValueError):
                pass
        # Atualizar caminhos absolutos na memória e guardar o estado.
        for p in partes_info:
            for chave in ("stl", "geometria_3mf", "arquivo_3mf_pintado", "arquivo_3mf_gcode",
                          "plano_parte", "arquivo_3mf", "relatorio_preparacao"):
                if p.get(chave):
                    p[f"{chave}_relativo"] = p[chave]
                    p[chave] = str(final_dir / p[chave])
        plano["estado"] = "aplicado"
        plano["aplicado_em"] = _AGORA()
        plano["pasta_saida"] = str(final_dir)
        plano["relatorio"] = str(final_dir / "relatorio_divisao.json")
        plano["partes"] = partes_info
        plano["resultado_confirmado"] = {
            "corte": resultado, "relatorio": relatorio,
            "resumo": relatorio["resumo"],
            "arquivo_original_sha256": plano["sha256_original"],
        }
        plano["resumo"] = relatorio["resumo"]
        plano["validado_em"] = _AGORA()
        p, sha = _guardar_divisao(plano)
        estado_guardado = True
        return {"divisao": _anexar_sha(plano), "relatorio": relatorio}
    except Exception:
        if not estado_guardado:
            if publicado:
                shutil.rmtree(final_dir, ignore_errors=True)
            else:
                shutil.rmtree(stage, ignore_errors=True)
        raise


# ---- revalidar / abrir -----------------------------------------------------

def validar_divisao(dados: dict) -> dict:
    if not isinstance(dados, dict):
        return _validar_divisao_sem_lock(dados)
    did = str(dados.get("divisao_id") or "")
    with bloquear(f"divisao:{_caminho_divisao(did).resolve()}", timeout=600.0, descricao="validação da divisão"):
        return _validar_divisao_sem_lock(dados)


def _validar_divisao_sem_lock(dados: dict) -> dict:
    if not isinstance(dados, dict):
        raise ErroPreparacao("pedido-invalido", "Pedido inválido.")
    did = str(dados.get("divisao_id") or "")
    plano = _ler_divisao(did)
    p_plano = _caminho_divisao(did)
    sha_inicial = _sha_file(p_plano)
    vdirs: list[Path] = []
    if plano.get("estado") != "aplicado" or not plano.get("partes"):
        raise ErroPreparacao("nao-aplicado", "Aplica primeiro a divisão; ainda não há peças preparadas para validar.")
    rel_path = _caminho_dentro_das_saidas(plano.get("relatorio"), "o relatório da divisão")
    for p in plano["partes"]:
        pp = _caminho_dentro_das_saidas(p.get("plano_parte"), "o plano da parte")
        saida = _caminho_dentro_das_saidas(p.get("arquivo_3mf"), "o 3MF preparado da parte")
        if not pp.is_file() or not saida.is_file():
            p["validacao"] = {"ok": True, "valido": False, "estrutural": {"ok": False, "erros": ["O ficheiro preparado da parte já não existe."]},
                              "fatiamento": {"ok": False, "executado": False, "mensagem": "Ficheiro em falta."}}
            continue
        sha_antes = _sha_file(saida)
        sha_esperado = p.get("arquivo_3mf_sha256")
        if not sha_esperado or sha_antes != sha_esperado:
            raise ErroPreparacao(
                "saida-alterada-desde-aplicar",
                f"O 3MF preparado da parte {p.get('indice')} mudou depois de Aplicar e já não corresponde ao SHA-256 registado no plano. Volta a Aplicar.",
            )
        vdir = saida.parent.parent / "validacoes" / f"parte_{p['indice']}-{uuid.uuid4().hex[:8]}"
        vdir.mkdir(parents=True, exist_ok=True)
        vdirs.append(vdir)
        try:
            val = validar(str(pp), str(saida), str(vdir))
        except ErroPreparacao as e:
            val = {"ok": True, "valido": False, "estrutural": {"ok": False, "erros": [e.mensagem]},
                   "fatiamento": {"ok": False, "executado": False, "mensagem": e.mensagem}}
        except Exception as e:
            val = {"ok": True, "valido": False, "estrutural": {"ok": False, "erros": [f"Falha inesperada na validação: {type(e).__name__}"]},
                   "fatiamento": {"ok": False, "executado": False, "mensagem": "Falha inesperada na validação."}}
        if _sha_file(saida) != sha_antes or val.get("arquivo_saida_sha256") != sha_antes:
            for vdir in vdirs:
                shutil.rmtree(vdir, ignore_errors=True)
            raise ErroPreparacao(
                "saida-alterada-durante-validar",
                f"O 3MF preparado da parte {p.get('indice')} mudou durante a validação; o resultado novo foi removido e o hash do plano mantido.",
            )
        p["validacao"] = val
        p["arquivo_3mf_sha256"] = sha_esperado
        fat = val.get("fatiamento") or {}
        plates = fat.get("plates") or []
        placa = plates[0] if plates else {}
        p["suporte_estimado_gcode"] = placa.get("suporte") if placa else None
        try:
            pj = json.loads(pp.read_text(encoding="utf-8"))
            pj["validacao"] = val
            pj["validado_em"] = _AGORA()
            pp.write_text(json.dumps(pj, ensure_ascii=False, indent=2), encoding="utf-8")
        except (OSError, ValueError):
            pass
    plano["validado_em"] = _AGORA()
    plano["resumo"] = _relatorio_publico(plano)
    plano["resultado_confirmado"]["resumo"] = plano["resumo"]
    # Atualizar relatório em disco.
    if rel_path.is_file():
        try:
            rel = json.loads(rel_path.read_text(encoding="utf-8"))
            rel["partes"] = plano["partes"]
            rel["resumo"] = plano["resumo"]
            rel["revalidado_em"] = _AGORA()
            _escrever_json(rel_path, rel)
        except (OSError, ValueError):
            pass
    try:
        if _sha_file(p_plano) != sha_inicial:
            raise ErroPreparacao(
                "confirmacao-desatualizada",
                "O plano de divisão mudou durante a validação. Os resultados novos foram removidos; volta a validar o plano atual.",
            )
        p, sha = _guardar_divisao(plano)
    except Exception:
        for vdir in vdirs:
            shutil.rmtree(vdir, ignore_errors=True)
        raise
    return {"divisao": _anexar_sha(plano)}


def abrir_parte(dados: dict) -> dict:
    if not isinstance(dados, dict):
        return _abrir_parte_sem_lock(dados)
    did = str(dados.get("divisao_id") or "")
    with bloquear(f"divisao:{_caminho_divisao(did).resolve()}", timeout=180.0, descricao="abertura de parte"):
        return _abrir_parte_sem_lock(dados)


def _abrir_parte_sem_lock(dados: dict) -> dict:
    if not isinstance(dados, dict):
        raise ErroPreparacao("pedido-invalido", "Pedido inválido.")
    did = str(dados.get("divisao_id") or "")
    try:
        indice = int(dados.get("parte") or 0)
    except (TypeError, ValueError) as e:
        raise ErroPreparacao("parte-invalida", "Indica a parte a abrir (1, 2, …).") from e
    plano = _ler_divisao(did)
    p_plano = _caminho_divisao(did)
    sha_inicial = _sha_file(p_plano)
    if plano.get("estado") != "aplicado":
        raise ErroPreparacao("nao-aplicado", "Aplica primeiro a divisão; ainda não há peças para abrir.")
    parte = next((p for p in plano.get("partes", []) if int(p.get("indice", 0)) == indice), None)
    if parte is None:
        raise ErroPreparacao("parte-invalida", "Essa parte não existe neste plano de divisão.")
    val = parte.get("validacao") or {}
    if val.get("valido") is not True:
        raise ErroPreparacao("validacao-em-falta", "Abre primeiro a validação: esta parte ainda não foi validada e fatiada com sucesso.")
    _caminho_dentro_das_saidas(plano.get("relatorio"), "o relatório da divisão")
    _caminho_dentro_das_saidas(parte.get("plano_parte"), "o plano da parte")
    saida = _caminho_dentro_das_saidas(parte.get("arquivo_3mf"), "o 3MF preparado da parte")
    if not saida.is_file():
        raise ErroPreparacao("saida-inexistente", "O 3MF preparado desta parte já não existe.")
    if _sha_file(saida) != parte.get("arquivo_3mf_sha256"):
        raise ErroPreparacao("saida-alterada-desde-validar", "O 3MF preparado mudou depois de Validar. Volta a Validar antes de abrir.")
    if (val.get("arquivo_saida_sha256") and val.get("arquivo_saida_sha256") != _sha_file(saida)):
        raise ErroPreparacao("saida-alterada-desde-validar", "O ficheiro validado não corresponde ao ficheiro atual. Volta a Validar.")
    op = plano.get("opcoes") or {}
    res = slicer_cli.abrir_no_slicer(saida, marca=op.get("marca_id"))
    if _sha_file(p_plano) != sha_inicial:
        raise ErroPreparacao(
            "confirmacao-desatualizada",
            "O plano de divisão mudou durante a abertura. O ficheiro foi aberto no slicer, mas o estado do plano não foi sobrescrito; revê o plano atual.",
        )
    parte["aberto_em"] = _AGORA()
    plano["atualizado_em"] = _AGORA()
    p, sha = _guardar_divisao(plano)
    return {"abertura": res, "divisao": _anexar_sha(plano)}


_CAMPOS_PESQUISA_DIVISOES = (
    "nome_ficheiro", "divisao_id", "eixo", "marca", "estado",
    "suporte_variante", "criado_em", "posicao_mm",
)


def _item_listagem_divisao(p: Path) -> dict | None:
    try:
        pl = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(pl, dict) or pl.get("tipo") != "divisao":
        return None
    return {
        "divisao_id": pl.get("divisao_id"), "criado_em": pl.get("criado_em"),
        "atualizado_em": pl.get("atualizado_em"), "estado": pl.get("estado"),
        "nome_ficheiro": (pl.get("trabalho") or {}).get("nome", ""),
        "eixo": (pl.get("opcoes") or {}).get("eixo"), "posicao_mm": (pl.get("opcoes") or {}).get("posicao_mm"),
        "marca": (pl.get("opcoes") or {}).get("marca"),
        "suporte_variante": (pl.get("opcoes") or {}).get("suporte_variante"),
        "validado": bool((pl.get("resumo") or {}).get("todas_validadas")),
        "partes": len(pl.get("partes") or []), "multiplo": bool((pl.get("opcoes") or {}).get("multiplo")),
    }


def listar(limite: int = 30, q: str | None = None) -> list[dict]:
    return listar_recentes(_dir_divisoes(), limite, q, _CAMPOS_PESQUISA_DIVISOES, _item_listagem_divisao)


# ---- preview 3D local e relatório de preparação ----------------------------

def _reexecutar_corte_plano(plano: dict):
    caminho = Path(plano.get("caminho_entrada") or "")
    if not caminho.is_file():
        raise ErroPreparacao("original-desapareceu", "O ficheiro original já não está disponível para o preview/relatório.")
    if _sha_file(caminho) != plano.get("sha256_original"):
        raise ErroPreparacao("original-alterado", "O ficheiro original mudou desde o planeamento; o preview/relatório não é gerado.")
    op = plano.get("opcoes") or {}
    bico = str(op.get("bico_mm") or "0.4")
    con = op.get("conectores") or {"ativo": False}
    cortes_op = op.get("cortes")
    if cortes_op:
        res = analisar_corte(str(caminho), None, None, None, bico, cortes=cortes_op)
    else:
        res = analisar_corte(str(caminho), op.get("eixo") or "z", float(op.get("posicao_mm")), con, bico)
    return res["resultado"], res["malhas"]


def preview(did: str) -> dict:
    """Preview 3D local (SVG + dados) das partes/encaixes do plano de divisão."""
    plano = _ler_divisao(did)
    resultado, malhas = _reexecutar_corte_plano(plano)
    dados = preview_dados(resultado, malhas)
    return {
        "svg": svg_de_preview(dados), "largura": dados["largura"], "altura": dados["altura"],
        "partes": dados["partes"], "marcadores": dados["marcadores"],
        "pintura": resultado.get("pintura"),
    }


def _contexto_relatorio(plano: dict, sha_plano: str, resultado: dict, preview=None) -> dict:
    op = plano.get("opcoes") or {}
    fonte = plano.get("fonte") or {}
    partes_aplicadas = plano.get("partes") or []
    rel_div = None
    if plano.get("relatorio") and Path(plano["relatorio"]).is_file():
        try:
            rel_div = json.loads(Path(plano["relatorio"]).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            rel_div = None
    partes = []
    if partes_aplicadas:
        for p in partes_aplicadas:
            val = p.get("validacao") or {}
            partes.append({
                "indice": p.get("indice"), "papel": p.get("papel_conectores"),
                "dimensoes_mm": p.get("dimensoes_mm"), "volume_mm3": p.get("volume_mm3"),
                "validado": val.get("valido") is True, "tempo_s": p.get("tempo_s"),
                "material_g": p.get("material_g"),
                "arquivo_3mf": p.get("arquivo_3mf_relativo") or p.get("arquivo_3mf"),
            })
    else:
        for p in resultado.get("partes") or []:
            partes.append({
                "indice": p.get("indice"), "papel": p.get("papel_conectores"),
                "dimensoes_mm": p.get("dimensoes_mm"), "volume_mm3": p.get("volume_mm3"),
                "validado": bool((p.get("validacao") or {}).get("valida")),
                "tempo_s": None, "material_g": None,
            })
    cortes_ctx = []
    for c in resultado.get("cortes") or []:
        ci = c.get("conectores") or {}
        cortes_ctx.append({
            "indice": c.get("indice"), "eixo": c.get("eixo"),
            "posicao_absoluta_mm": c.get("posicao_absoluta_mm"), "normal": c.get("normal"),
            "tipo_conector": (ci.get("opcoes") or {}).get("tipo") if ci.get("aplicados") else None,
            "aplicados": bool(ci.get("aplicados")),
        })
    hashes = [
        ("SHA-256 do ficheiro original", plano.get("sha256_original")),
        ("SHA-256 do plano de divisão", sha_plano),
    ]
    for p in partes_aplicadas:
        if p.get("arquivo_3mf_sha256"):
            hashes.append((f"SHA-256 3MF preparado — parte {p.get('indice')}", p["arquivo_3mf_sha256"]))
        for chave, rot in (("arquivo_3mf_pintado", "3MF pintado do fragmento"),
                           ("arquivo_3mf_gcode", "3MF com G-code do fragmento"),
                           ("stl", "STL do fragmento")):
            cam = p.get(chave)
            if cam and Path(cam).is_file():
                try:
                    hashes.append((f"SHA-256 {rot} — parte {p.get('indice')}", _sha_file(Path(cam))))
                except OSError:
                    pass
    identificacao = [
        ("Divisão", plano.get("divisao_id")),
        ("Trabalho / ficheiro", (plano.get("trabalho") or {}).get("nome") or Path(str(plano.get("caminho_entrada") or "")).name),
        ("Estado", plano.get("estado")),
        ("Criado em", plano.get("criado_em")),
        ("Aplicado em", plano.get("aplicado_em") or "—"),
        ("Pasta de saída", plano.get("pasta_saida") or "—"),
    ]
    parametros = [
        ("Marca", op.get("marca")), ("Impressora", op.get("impressora_rotulo") or op.get("impressora")),
        ("Bico", f"{op.get('bico_mm')} mm"), ("Objetivo", op.get("objetivo")),
        ("Suporte candidato", op.get("suporte_variante")),
        ("Ângulo de saliência", f"{op.get('angulo_suporte_graus')}°"),
        ("Planos de corte", len(op.get("cortes") or []) or 1),
        ("Fragmentos", len(partes)),
        ("Pintura/multicor", (
            "sim — cópia dos atributos; pintura subdividida pode ficar distorcida"
            if (resultado.get("pintura") or {}).get("subdividida")
            else "sim — preservada onde seguro"
        ) if (resultado.get("pintura") or {}).get("presente") else "não"),
        ("Ligação à impressora", "nenhuma — nunca imprime nem envia para a impressora"),
    ]
    perfis = [
        ("Tipo de perfis", fonte.get("tipo")), ("Slicer", fonte.get("slicer") or op.get("slicer")),
        ("Origem dos perfis", fonte.get("fonte_perfis") or "—"),
        ("Máquina", fonte.get("maquina") or op.get("impressora")),
        ("Processo", fonte.get("processo") or "—"),
        ("Filamentos", ", ".join(fonte.get("filamentos") or []) or "—"),
    ]
    for p in partes_aplicadas:
        fat = ((p.get("validacao") or {}).get("fatiamento") or {})
        if fat.get("printer"):
            perfis.append((f"Perfis fatiados — parte {p.get('indice')}",
                           f"{fat.get('printer')} · {fat.get('process')} · {fat.get('filaments')}"))
    avisos = []
    for a in list(plano.get("avisos") or []) + list(resultado.get("avisos") or []):
        if isinstance(a, dict) and a.get("mensagem") and a["mensagem"] not in avisos:
            avisos.append(a["mensagem"])
    if rel_div and isinstance(rel_div.get("avisos"), list):
        for a in rel_div["avisos"]:
            if isinstance(a, str) and a not in avisos:
                avisos.append(a)
    checklist = [
        "Confirmar que o ficheiro original não foi alterado (SHA-256 acima).",
        "Abrir cada parte validada no slicer da marca e confirmar a orientação, a primeira camada e os suportes.",
        "Imprimir uma amostra pequena e testar fisicamente a folga/encaixe dos conectores com este bico, filamento e calibração.",
        "Confirmar a resistência da união antes de usar a peça final.",
        "Em 3MF pintado/multicor, confirmar que a pintura original foi preservada e rever/pintar as novas faces de corte.",
        "Em 3MF com G-code personalizado, confirmar que as pausas/trocas de cor continuam corretas em cada parte.",
        "Confirmar que nada foi impresso nem enviado para a impressora por esta aplicação.",
    ]
    return {
        "titulo": "Relatório de preparação — divisão",
        "subtitulo": f"{(plano.get('trabalho') or {}).get('nome') or Path(str(plano.get('caminho_entrada') or '')).name} · {len(partes)} parte(s)",
        "gerado_em": agora_iso(), "versao_app": VERSAO,
        "identificacao": identificacao, "parametros": parametros, "perfis": perfis,
        "cortes": cortes_ctx, "partes": partes, "hashes": hashes,
        "avisos": avisos, "checklist": checklist, "preview": preview,
    }


def relatorio_preparacao(did: str, formato: str = "html"):
    """Relatório HTML/PDF imprimível da preparação (parâmetros, perfis, hashes, checklist)."""
    plano = _ler_divisao(did)
    sha_plano = _sha_file(_caminho_divisao(did))
    resultado, malhas = _reexecutar_corte_plano(plano)
    preview_d = preview_dados(resultado, malhas, largura=720, altura=480) if malhas else None
    ctx = _contexto_relatorio(plano, sha_plano, resultado, preview_d)
    return renderizar_relatorio(ctx, preview_d, formato, f"relatorio_divisao_{did[:8]}")
