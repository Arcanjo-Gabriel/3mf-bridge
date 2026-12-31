"""Cabimento na mesa, provável escala em polegadas e assento na mesa.

Diagnóstico só de leitura e duas correções opcionais (sempre desligadas por
omissão), aplicadas apenas a uma cópia nova:

- converter escala de polegadas para milímetros (x25,4);
- assentar a peça na mesa (Z mínimo em 0).

A mesa é lida do perfil oficial da impressora (``volume_impressao``). Se o
perfil não declarar as dimensões úteis, não se inventam valores: fica um aviso
claro e o cabimento fica por confirmar.

As correções geométricas só são oferecidas para STL e para 3MF simples seguros
(um único modelo, uma malha direta, sem pintura/cores/materiais, sem
componentes, sem G-code personalizado e sem modificadores). Qualquer 3MF fora
desse subconjunto fica como aviso, sem alterar geometria.
"""

from __future__ import annotations

import math
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

from . import leitura
from .erros import ErroPreparacao
from .malha import fator_unidade_3mf

FATOR_POLEGADAS_MM = 25.4
LIMIAR_POLEGADAS_MM = 10.0
TOLERANCIA_ASSENTO_MM = 0.05
TOLERANCIA_CABIMENTO_MM = 0.001
_CORRECOES_VALIDAS = ("escala_polegadas", "assentar_mesa")


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _num(v) -> float | None:
    try:
        valor = float(v)
    except (TypeError, ValueError):
        return None
    return valor if math.isfinite(valor) else None


def _unidade_nao_e_milimetro(unidade) -> bool:
    """True só para unidades realmente diferentes de milímetro.

    Aceita o nome da unidade ("millimeter", "inch", ...) e também valores
    equivalentes a milímetro (1.0 ou "1.0", que não são um nome de unidade).
    Um valor numerico igual a 1.0 é o fator de milímetro e NÃO deve gerar o
    aviso; outros nomes desconhecidos (por exemplo "unit-xyz") continuam a
    gerar o aviso, para o utilizador confirmar a escala no slicer.
    """
    if unidade is None:
        return False
    u = str(unidade).strip().lower()
    if not u:
        return False
    if u in ("millimeter", "millimetre", "mm"):
        return False
    try:
        return abs(float(u) - 1.0) > 1e-9
    except ValueError:
        pass
    return True


def _dims_e_caixa(rep: dict | None) -> tuple[list[float] | None, float | None, int | None, str | None]:
    """Extrai dimensões (mm), Z mínimo (mm), triângulos e unidade do relatório de análise."""
    if not isinstance(rep, dict):
        return None, None, None, None
    geo = rep.get("geometria") if isinstance(rep.get("geometria"), dict) else {}
    med = rep.get("medicoes") if isinstance(rep.get("medicoes"), dict) else {}
    dims = geo.get("dimensoes_mm")
    if not isinstance(dims, list) or len(dims) < 3:
        dims = (med.get("dimensoes_mm") or {}).get("lista") if isinstance(med.get("dimensoes_mm"), dict) else None
    dims_out = [_num(d) for d in (dims or [])[:3]] if isinstance(dims, list) else None
    if dims_out and len(dims_out) == 3 and all(d is not None for d in dims_out):
        dims_out = [float(d) for d in dims_out]  # type: ignore[arg-type]
    else:
        dims_out = None
    zmin = None
    caixa = geo.get("caixa_mm")
    if isinstance(caixa, list) and len(caixa) >= 6:
        zmin = _num(caixa[2])
    elif isinstance(caixa, dict):
        mn = caixa.get("min")
        if isinstance(mn, list) and len(mn) >= 3:
            zmin = _num(mn[2])
    if zmin is None:
        med_caixa = med.get("caixa_mm")
        if isinstance(med_caixa, dict):
            mn = med_caixa.get("min")
            if isinstance(mn, list) and len(mn) >= 3:
                zmin = _num(mn[2])
    tris = geo.get("triangulos")
    if tris is None and isinstance(med.get("triangulos"), (int, float)):
        tris = int(med["triangulos"])
    unidade = geo.get("unidade_3mf")
    return dims_out, zmin, (int(tris) if isinstance(tris, (int, float)) else None), (str(unidade) if unidade else None)


def _modelo_principal(z: zipfile.ZipFile, nomes: set[str]) -> str | None:
    principal = None
    if "_rels/.rels" in nomes:
        try:
            rels = leitura.ler_xml_membro(z, "_rels/.rels")
            for rel in rels:
                if _local(rel.tag) == "Relationship" and str(rel.attrib.get("Type", "")).endswith("/3dmodel"):
                    alvo = str(rel.attrib.get("Target", "")).lstrip("/")
                    if alvo in nomes:
                        principal = alvo
                        break
        except ErroPreparacao:
            principal = None
    if principal is None:
        for cand in ("3D/3dmodel.model", "3d/3dmodel.model"):
            if cand in nomes:
                principal = cand
                break
    return principal


def _validar_model_settings(z: zipfile.ZipFile, nomes: set[str], obj_id: str) -> str | None:
    """Devolve motivo (string) se model_settings.config não for simples; None se OK."""
    nome = "Metadata/model_settings.config"
    if nome not in nomes:
        return None
    try:
        raiz = leitura.ler_xml_membro(z, nome)
    except ErroPreparacao:
        return "não foi possível ler model_settings.config"
    objetos = [f for f in raiz if _local(f.tag) == "object"]
    if len(objetos) != 1:
        return "model_settings.config com vários objetos ou modificadores"
    if str(objetos[0].attrib.get("id") or "") != str(obj_id):
        return "model_settings.config não corresponde ao objeto do modelo"
    partes = [f for f in objetos[0] if _local(f.tag) == "part"]
    if len(partes) > 1:
        return "model_settings.config com várias peças (volumes/modificadores)"
    for parte in partes:
        subtipo = str(parte.attrib.get("subtype") or "normal_part").strip().lower()
        if subtipo not in ("normal_part", "normalpart", "normal", ""):
            return f"model_settings.config contém uma peça {subtipo!r} (modificador/negativa/suporte)"
    placas = [f for f in raiz if _local(f.tag) == "plate"]
    if placas:
        if len(placas) != 1:
            return "model_settings.config com várias placas"
        instancias = [f for p in placas for f in p if _local(f.tag) == "model_instance"]
        if len(instancias) > 1:
            return "model_settings.config com várias instâncias do modelo"
    return None


def eh_3mf_simples_seguro(caminho: str | Path) -> dict:
    """O 3MF pode receber escala/assento sem risco de quebrar dados protegidos?

    Subconjunto conservador: um único ficheiro ``.model``, um único objeto com
    malha direta (sem componentes), sem materiais/cores/pintura, sem atributos
    por triângulo, um único item de build sem transformação (ou identidade),
    unidade milímetro, sem G-code personalizado e sem modificadores em
    ``model_settings.config``.
    """
    path = Path(caminho)
    try:
        z, membros = leitura.ler_zip(path)
    except ErroPreparacao as e:
        return {"ok": False, "motivo": e.mensagem}
    with z:
        nomes = set(membros)
        modelos = [n for n in nomes if n.lower().endswith(".model")]
        if len(modelos) != 1:
            return {"ok": False, "motivo": "o 3MF tem vários ficheiros de modelo (objetos compostos)"}
        principal = _modelo_principal(z, nomes)
        if principal is None:
            principal = modelos[0]
        if len(modelos) != 1 or principal != modelos[0]:
            return {"ok": False, "motivo": "o 3MF usa submodelos externos"}
        if "Metadata/custom_gcode_per_layer.xml" in nomes:
            return {"ok": False, "motivo": "o 3MF tem G-code personalizado por camada"}
        if any(n.lower().endswith((".gcode", ".bgcode")) for n in nomes):
            return {"ok": False, "motivo": "o 3MF contém G-code"}
        try:
            raiz = leitura.ler_xml_membro(z, principal)
        except ErroPreparacao as e:
            return {"ok": False, "motivo": e.mensagem}
        if _local(raiz.tag) != "model":
            return {"ok": False, "motivo": "o modelo principal 3MF não tem <model>"}
        try:
            unidade, _fator = fator_unidade_3mf(raiz)
        except ErroPreparacao as e:
            return {"ok": False, "motivo": e.mensagem}
        if unidade != "millimeter":
            return {"ok": False, "motivo": f"o 3MF usa a unidade {unidade!r}, não milímetro"}
        recursos = next((f for f in raiz if _local(f.tag) == "resources"), None)
        build = next((f for f in raiz if _local(f.tag) == "build"), None)
        if recursos is None or build is None:
            return {"ok": False, "motivo": "o 3MF não tem recursos ou build"}
        for filho in recursos:
            if _local(filho.tag) in ("basematerials", "colorgroup", "texture2d", "texture3d", "multiproperties", "composite"):
                return {"ok": False, "motivo": "o 3MF declara materiais/cores/texturas"}
        objetos = [f for f in recursos if _local(f.tag) == "object"]
        if len(objetos) != 1:
            return {"ok": False, "motivo": "o 3MF tem vários objetos (peças ou modificadores)"}
        obj = objetos[0]
        for chave in obj.attrib:
            if _local(chave) not in ("id", "type", "name", "partnumber"):
                return {"ok": False, "motivo": f"o objeto 3MF tem atributos de cor/material/pintura ({_local(chave)})"}
        malha = next((f for f in obj if _local(f.tag) == "mesh"), None)
        if malha is None or any(_local(f.tag) == "components" for f in obj):
            return {"ok": False, "motivo": "o objeto 3MF não é uma malha direta (usa componentes)"}
        for elem in malha.iter():
            for k in elem.attrib:
                kl = _local(k).lower()
                if "paint" in kl or "mmu_segmentation" in kl:
                    return {"ok": False, "motivo": "o 3MF tem pintura/cor por triângulo"}
            if _local(elem.tag) == "triangle":
                extras = {_local(k) for k in elem.attrib} - {"v1", "v2", "v3"}
                if extras:
                    return {"ok": False, "motivo": f"o 3MF tem atributos por triângulo ({', '.join(sorted(extras))})"}
        itens = [f for f in build if _local(f.tag) == "item"]
        if len(itens) != 1:
            return {"ok": False, "motivo": "o 3MF tem vários itens de impressão"}
        transform = str(itens[0].attrib.get("transform") or "").replace(",", " ").split()
        if transform:
            try:
                vals = [float(x) for x in transform]
            except ValueError:
                return {"ok": False, "motivo": "o 3MF tem uma transformação inválida"}
            ident = (1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0)
            if len(vals) != 12 or any(abs(a - b) > 1e-9 for a, b in zip(vals, ident)):
                return {"ok": False, "motivo": "o 3MF aplica uma transformação ao item de impressão"}
        motivo = _validar_model_settings(z, nomes, str(obj.attrib.get("id") or ""))
        if motivo:
            return {"ok": False, "motivo": motivo}
        verts = [f for f in malha.iter() if _local(f.tag) == "vertex"]
        tris = [f for f in malha.iter() if _local(f.tag) == "triangle"]
        if not verts or not tris:
            return {"ok": False, "motivo": "o 3MF não tem uma malha com vértices e triângulos"}
        return {"ok": True, "motivo": None, "modelo": principal, "objeto": str(obj.attrib.get("id") or "")}


def _estimativa_3mf_complexo(motivo: str | None) -> str:
    if motivo:
        return ("As correções opcionais de escala/assento não são aplicadas a este 3MF "
                f"porque {motivo}. A geometria fica como está; resolve a escala ou a posição no slicer.")
    return "As correções opcionais de escala/assento não são aplicadas a este 3MF; a geometria fica como está."


def diagnosticar(caminho: str | Path, rep: dict | None, impressora: str | None = None,
                 bico: str = "0.4", marca=None) -> dict:
    """Diagnóstico de cabimento, provável escala em polegadas e assento na mesa."""
    from .suportes import volume_impressao

    path = Path(caminho)
    tipo = path.suffix.lower().lstrip(".")
    dims, zmin, tris, unidade = _dims_e_caixa(rep)
    volume = volume_impressao(impressora, str(bico or "0.4"), marca)
    mesa = {"disponivel": False, "motivo": volume.get("motivo") or "dimensões da mesa indisponíveis"}
    if volume.get("disponivel"):
        mesa = {
            "disponivel": True, "x_mm": volume.get("x_mm"), "y_mm": volume.get("y_mm"), "z_mm": volume.get("z_mm"),
            "impressora": volume.get("impressora"), "rotulo": volume.get("rotulo"),
            "perfil": volume.get("perfil"), "slicer": volume.get("slicer"),
            "fonte": volume.get("fonte"), "motivo": None,
        }
    excede: list[str] = []
    cabe = None
    motivo_cabimento = None
    if dims is None:
        motivo_cabimento = "não foi possível medir as dimensões da peça"
    elif not mesa.get("disponivel"):
        motivo_cabimento = mesa.get("motivo") or "dimensões da mesa indisponíveis"
    else:
        for eixo, i, chave in (("X", 0, "x_mm"), ("Y", 1, "y_mm"), ("Z", 2, "z_mm")):
            limite = _num(mesa.get(chave))
            if limite is None:
                motivo_cabimento = f"o perfil da impressora não declara a dimensão útil {eixo}"
                break
            if dims[i] > limite + TOLERANCIA_CABIMENTO_MM:
                excede.append(eixo)
        cabe = (motivo_cabimento is None) and not excede
    maior = max(dims) if dims else None
    escala_detectada = bool(dims and maior is not None and maior < LIMIAR_POLEGADAS_MM)
    escala = {
        "detectada": escala_detectada, "limiar_mm": LIMIAR_POLEGADAS_MM,
        "maior_dimensao_mm": round(maior, 3) if maior is not None else None,
        "unidade_3mf": unidade, "fator": FATOR_POLEGADAS_MM,
        "dimensoes_convertidas_mm": None, "cabe_apos_conversao": None,
        "motivo": ("a maior dimensão é inferior a 10 mm; costuma indicar unidades em polegadas" if escala_detectada else None),
    }
    if escala_detectada and dims is not None:
        convertidas = [round(d * FATOR_POLEGADAS_MM, 3) for d in dims]
        escala["dimensoes_convertidas_mm"] = convertidas
        if mesa.get("disponivel"):
            limites = [_num(mesa.get(k)) for k in ("x_mm", "y_mm", "z_mm")]
            if all(v is not None for v in limites):
                escala["cabe_apos_conversao"] = all(c <= float(lim) + TOLERANCIA_CABIMENTO_MM for c, lim in zip(convertidas, limites))  # type: ignore[arg-type]
    fora_da_mesa = bool(zmin is not None and abs(zmin) > TOLERANCIA_ASSENTO_MM)
    assento = {
        "min_z_mm": round(zmin, 3) if zmin is not None else None,
        "tolerancia_mm": TOLERANCIA_ASSENTO_MM, "fora_da_mesa": fora_da_mesa,
        "ajuste_z_mm": round(-zmin, 3) if fora_da_mesa else 0.0,
        "motivo": ("a base não está a tocar em Z=0" if fora_da_mesa else None),
    }
    correcoes = {"escala_polegadas": False, "assentar_mesa": False, "motivo": None}
    if tipo == "stl":
        correcoes["escala_polegadas"] = escala_detectada
        correcoes["assentar_mesa"] = fora_da_mesa
    elif tipo == "3mf":
        seguro = eh_3mf_simples_seguro(path)
        if seguro.get("ok"):
            correcoes["escala_polegadas"] = escala_detectada
            correcoes["assentar_mesa"] = fora_da_mesa
        elif escala_detectada or fora_da_mesa:
            correcoes["motivo"] = _estimativa_3mf_complexo(seguro.get("motivo"))
    previstos = {}
    if correcoes["escala_polegadas"] and escala.get("dimensoes_convertidas_mm"):
        previstos["escala_polegadas"] = {
            "dimensoes_mm": list(escala["dimensoes_convertidas_mm"]),
            "cabe": escala.get("cabe_apos_conversao"),
            "min_z_mm": round(zmin * FATOR_POLEGADAS_MM, 3) if zmin is not None else None,
        }
    if correcoes["assentar_mesa"] and dims is not None:
        previstos["assentar_mesa"] = {
            "dimensoes_mm": [round(d, 3) for d in dims],
            "min_z_mm": 0.0, "cabe": cabe,
        }
    if correcoes["escala_polegadas"] and correcoes["assentar_mesa"] and escala.get("dimensoes_convertidas_mm"):
        previstos["ambas"] = {
            "dimensoes_mm": list(escala["dimensoes_convertidas_mm"]),
            "min_z_mm": 0.0, "cabe": escala.get("cabe_apos_conversao"),
        }
    grupos = None
    grupo_maior = None
    global_mm = None
    if isinstance(rep, dict):
        gro = rep.get("geometria", {}).get("grupos") if isinstance(rep.get("geometria"), dict) else None
        med_g = rep.get("medicoes", {}).get("grupos") if isinstance(rep.get("medicoes"), dict) else None
        grupos = gro if isinstance(gro, dict) else (med_g if isinstance(med_g, dict) else None)
    multi_grupo = bool(grupos and isinstance(grupos.get("quantidade"), int) and grupos["quantidade"] > 1)
    if multi_grupo:
        grupo_maior = grupos.get("maior") if isinstance(grupos.get("maior"), dict) else None
        global_mm = grupos.get("global_dimensoes_mm")
        # Reavaliar com as dimensões do maior grupo e os mesmos critérios.
        dims_g = (grupo_maior or {}).get("dimensoes_mm") if isinstance(grupo_maior, dict) else None
        if isinstance(dims_g, list) and len(dims_g) >= 3:
            dims = [float(x) for x in dims_g[:3]]
        excede = []
        if dims is not None and mesa.get("disponivel"):
            for eixo, i, chave in (("X", 0, "x_mm"), ("Y", 1, "y_mm"), ("Z", 2, "z_mm")):
                limite = _num(mesa.get(chave))
                if limite is None:
                    motivo_cabimento = f"o perfil da impressora não declara a dimensão útil {eixo}"
                    break
                if dims[i] > limite + TOLERANCIA_CABIMENTO_MM:
                    excede.append(eixo)
            cabe = (motivo_cabimento is None) and not excede
        maior = max(dims) if dims else None
        escala_detectada = bool(dims and maior is not None and maior < LIMIAR_POLEGADAS_MM)
        escala["detectada"] = escala_detectada
        escala["maior_dimensao_mm"] = round(maior, 3) if maior is not None else None
        escala["dimensoes_convertidas_mm"] = None
        escala["cabe_apos_conversao"] = None
        escala["motivo"] = ("a maior dimensão do maior tabuleiro/objeto é inferior a 10 mm; costuma indicar unidades em polegadas" if escala_detectada else None)
        if escala_detectada and dims is not None:
            convertidas = [round(d * FATOR_POLEGADAS_MM, 3) for d in dims]
            escala["dimensoes_convertidas_mm"] = convertidas
            if mesa.get("disponivel"):
                limites = [_num(mesa.get(k)) for k in ("x_mm", "y_mm", "z_mm")]
                if all(v is not None for v in limites):
                    escala["cabe_apos_conversao"] = all(c <= float(lim) + TOLERANCIA_CABIMENTO_MM for c, lim in zip(convertidas, limites))  # type: ignore[arg-type]
        previstos = {}
        if correcoes["escala_polegadas"] and escala.get("dimensoes_convertidas_mm"):
            previstos["escala_polegadas"] = {
                "dimensoes_mm": list(escala["dimensoes_convertidas_mm"]),
                "cabe": escala.get("cabe_apos_conversao"),
                "min_z_mm": round(zmin * FATOR_POLEGADAS_MM, 3) if zmin is not None else None,
            }
        if correcoes["assentar_mesa"] and dims is not None:
            previstos["assentar_mesa"] = {
                "dimensoes_mm": [round(d, 3) for d in dims],
                "min_z_mm": 0.0, "cabe": cabe,
            }
        if correcoes["escala_polegadas"] and correcoes["assentar_mesa"] and escala.get("dimensoes_convertidas_mm"):
            previstos["ambas"] = {
                "dimensoes_mm": list(escala["dimensoes_convertidas_mm"]),
                "min_z_mm": 0.0, "cabe": escala.get("cabe_apos_conversao"),
            }
    return {
        "schema": 1, "tipo": tipo,
        "dimensoes_mm": [round(d, 3) for d in dims] if dims else None,
        "dimensoes_cm": [round(d / 10.0, 2) for d in dims] if dims else None,
        "multi_grupo": multi_grupo,
        "grupos": grupos,
        "grupo_maior": grupo_maior,
        "dimensoes_globais_mm": global_mm,
        "caixa_min_z_mm": round(zmin, 3) if zmin is not None else None,
        "triangulos": tris, "mesa": mesa, "cabe": cabe, "excede": excede,
        "motivo_cabimento": motivo_cabimento,
        "escala_polegadas": escala, "assento": assento,
        "correcoes_disponiveis": correcoes, "correcoes_previstas": previstos,
    }


def _aviso(codigo: str, mensagem: str, nivel: str = "aviso") -> dict:
    return {"codigo": codigo, "nivel": nivel, "mensagem": mensagem}


def avisos_do_diagnostico(diag: dict) -> list[dict]:
    avisos: list[dict] = []
    if diag.get("cabe") is None:
        motivo = diag.get("mesa", {}).get("motivo") or diag.get("motivo_cabimento") or "dados insuficientes"
        avisos.append(_aviso(
            "cabimento-nao-confirmado",
            "Não foi possível confirmar se a peça cabe na mesa: " + str(motivo) + ". Não inventei valores; confirma a mesa real no slicer antes de imprimir.",
        ))
    if diag.get("excede"):
        dims = diag.get("dimensoes_mm") or []
        mesa = diag.get("mesa") or {}
        eixos = ", ".join(diag["excede"])
        imp = mesa.get("rotulo") or mesa.get("impressora") or "impressora escolhida"
        dim_txt = " × ".join(f"{d:.1f}" for d in dims) if len(dims) == 3 else "?"
        cm_txt = " × ".join(f"{d/10.0:.2f}" for d in dims) if len(dims) == 3 else "?"
        mesa_txt = " × ".join(f"{float(mesa.get(k, 0)):.1f}" for k in ("x_mm", "y_mm", "z_mm"))
        avisos.append(_aviso(
            "peca-nao-cabe",
            f"A peça mede {dim_txt} mm ({cm_txt} cm) e excede a mesa de {imp} em {eixos} "
            f"(mesa {mesa_txt} mm). Usa «Suportes e divisão do modelo» na revisão para a dividir ou escolhe outra orientação/impressora.",
        ))
    esc = diag.get("escala_polegadas") or {}
    if esc.get("detectada"):
        dims = diag.get("dimensoes_mm") or []
        conv = esc.get("dimensoes_convertidas_mm") or []
        dim_txt = " × ".join(f"{d:.1f}" for d in dims) if len(dims) == 3 else "?"
        conv_txt = " × ".join(f"{d:.1f}" for d in conv) if len(conv) == 3 else "?"
        extra = ""
        if esc.get("cabe_apos_conversao") is False:
            extra = " Depois da conversão a peça continua a exceder a mesa; usa a divisão ou outra orientação."
        elif esc.get("cabe_apos_conversao") is True:
            extra = " Depois da conversão a peça cabe na mesa."
        avisos.append(_aviso(
            "escala-polegadas-provavel",
            f"A maior dimensão da peça é de apenas {float(esc.get('maior_dimensao_mm') or 0):.1f} mm (menos de 10 mm). "
            f"Isto costuma indicar que o ficheiro está em polegadas em vez de milímetros. Se for esse o caso, "
            f"converter para milímetros (×25,4) daria {conv_txt} mm (dimensões atuais: {dim_txt} mm). "
            f"Confirma as unidades no slicer; podes marcar a correção opcional na revisão para criar uma cópia nova convertida.{extra}",
        ))
    ass = diag.get("assento") or {}
    if ass.get("fora_da_mesa"):
        z = float(ass.get("min_z_mm") or 0)
        lado = "abaixo" if z < 0 else "acima"
        avisos.append(_aviso(
            "base-fora-da-mesa",
            f"A base da peça não está em Z=0: o ponto mais baixo está em {z:.2f} mm ({lado} da mesa), "
            f"fora da tolerância de {ass.get('tolerancia_mm')} mm. Confirma a posição no slicer; podes marcar na revisão "
            f"a correção opcional «Assentar na mesa» para criar uma cópia nova com a base em Z=0.",
        ))
    _u = str(esc.get("unidade_3mf") or "").strip() if esc.get("unidade_3mf") is not None else ""
    if _unidade_nao_e_milimetro(_u):
        _conhecidas = {"inch", "centimeter", "meter", "foot", "micron"}
        if _u.lower() in _conhecidas:
            _txt = (f"O 3MF declara a unidade {_u!r}; as dimensões mostradas já foram convertidas para milímetros. "
                    "Confirma a escala no slicer: uma unidade declarada de forma incorreta pode duplicar ou reduzir a peça.")
        else:
            _txt = (f"O 3MF declara a unidade {_u!r}, que não é milímetro (nem 1.0 mm). "
                    "Não converti nem inventei escala: as dimensões mostradas usam os valores do ficheiro tal como estão. "
                    "Confirma a unidade no slicer antes de imprimir.")
        avisos.append(_aviso("unidade-3mf-nao-milimetro", _txt))
    if diag.get("multi_grupo") is True:
        grupos = diag.get("grupos") or {}
        qtd = int(grupos.get("quantidade") or 0)
        tipo = str(grupos.get("tipo") or "objetos")
        if tipo == "tabuleiros":
            rotulo = f"{qtd} tabuleiros"
        elif tipo == "objetos":
            rotulo = f"{qtd} objetos/peças"
        else:
            rotulo = f"{qtd} grupos"
        maior = diag.get("grupo_maior") or {}
        dims = maior.get("dimensoes_mm") if isinstance(maior, dict) else diag.get("dimensoes_mm")
        dim_txt = " × ".join(f"{float(d):.1f}" for d in dims[:3]) if isinstance(dims, list) and len(dims) >= 3 else "?"
        avisos.append(_aviso(
            "3mf-varios-grupos",
            f"O 3MF tem {rotulo}; o cabimento foi avaliado pelo maior grupo ({dim_txt} mm), "
            "não pela caixa de todos juntos. Uma peça isolada não precisa de divisão só porque "
            "o conjunto ocupa mais do que a mesa; confirma cada grupo no slicer.",
            "info",
        ))
    corr = diag.get("correcoes_disponiveis") or {}
    if corr.get("motivo"):
        avisos.append(_aviso("correcao-3mf-nao-disponivel", str(corr["motivo"]), "info"))
    return avisos


def anexar_diagnostico(plano: dict, caminho: str | Path, impressora: str | None, bico: str,
                       marca=None) -> dict:
    """Calcula o diagnóstico e anexa-o ao plano (não altera a geometria nem o original)."""
    if not isinstance(plano, dict):
        return plano
    diag = diagnosticar(caminho, plano.get("analise"), impressora, bico, marca)
    plano["cabimento"] = diag
    existentes = plano.setdefault("avisos", [])
    codigos = {a.get("codigo") for a in existentes if isinstance(a, dict)}
    for a in avisos_do_diagnostico(diag):
        if a.get("codigo") not in codigos:
            existentes.append(a)
    return plano


def normalizar_correcoes(correcoes, diag: dict | None) -> dict:
    """Valida as correções pedidas contra o diagnóstico; falha fechado."""
    entrada = correcoes if isinstance(correcoes, dict) else {}
    pedido = {}
    for chave in _CORRECOES_VALIDAS:
        valor = entrada.get(chave)
        if valor not in (None, False, True):
            raise ErroPreparacao("correcao-invalida", "A opção de correção geométrica tem de ser verdadeira ou falsa.")
        pedido[chave] = valor is True
    if not any(pedido.values()):
        return {chave: False for chave in _CORRECOES_VALIDAS}
    disponiveis = (diag or {}).get("correcoes_disponiveis") or {}
    for chave, ativa in pedido.items():
        if ativa and not disponiveis.get(chave):
            motivo = disponiveis.get("motivo")
            raise ErroPreparacao(
                "correcao-nao-disponivel",
                "A correção geométrica pedida não está disponível para este plano"
                + (": " + str(motivo) if motivo else ".") + " Nada foi alterado.",
            )
    return pedido


def transformar_malha_stl(entrada: str | Path, destino: str | Path, escala: bool, assentar: bool) -> dict:
    """Copia um STL aplicando escala x25,4 e/ou assento Z=0 (nunca toca no original)."""
    from .leitura import detectar_formato_stl, iterar_triangulos_stl
    from .malha import Malha, escrever_stl

    origem = Path(entrada)
    formato = detectar_formato_stl(origem)
    fator = FATOR_POLEGADAS_MM if escala else 1.0
    tris = []
    zmin = math.inf
    for tri in iterar_triangulos_stl(origem, formato):
        t = tuple((p[0] * fator, p[1] * fator, p[2] * fator) for p in tri)
        tris.append(t)
        for p in t:
            zmin = min(zmin, p[2])
    if not tris:
        raise ErroPreparacao("stl-vazio", "O STL não contém triângulos utilizáveis.")
    dz = -zmin if assentar else 0.0
    verts = []
    faces = []
    for i, tri in enumerate(tris):
        for p in tri:
            verts.append((p[0], p[1], p[2] + dz))
        faces.append((3 * i, 3 * i + 1, 3 * i + 2))
    escrever_stl(Malha(vertices=verts, triangulos=faces), Path(destino), nome="Preparar3MF-correcao")
    return {
        "triangulos": len(tris), "z_min_antes_mm": round(zmin, 3), "z_min_depois_mm": round(zmin + dz, 3),
        "fator": fator, "escala": bool(escala), "assentar": bool(assentar),
        "dimensoes_transformadas_mm": _dims_transformadas(tris, dz),
    }


def _dims_transformadas(tris, dz: float) -> list[float]:
    xs, ys, zs = [], [], []
    for a, b, c in tris:
        for p in (a, b, c):
            xs.append(p[0]); ys.append(p[1]); zs.append(p[2] + dz)
    if not xs:
        return [0.0, 0.0, 0.0]
    return [round(max(xs) - min(xs), 3), round(max(ys) - min(ys), 3), round(max(zs) - min(zs), 3)]


def transformar_membros_3mf(membros, escala: bool, assentar: bool, membro_modelo: str) -> tuple[list, dict]:
    """Reescreve só o membro .model (um objeto, malha direta), preservando o resto."""
    indice = next((i for i, (info, _d) in enumerate(membros) if info.filename == membro_modelo), None)
    if indice is None:
        raise ErroPreparacao("3mf-sem-modelo", "O 3MF não contém o modelo principal para transformar.")
    info, dados = membros[indice]
    raiz = leitura.validar_xml(dados, membro_modelo)
    if _local(raiz.tag) != "model":
        raise ErroPreparacao("3mf-invalido", "O modelo principal 3MF não tem <model>.")
    fator = FATOR_POLEGADAS_MM if escala else 1.0
    verts = [e for e in raiz.iter() if _local(e.tag) == "vertex"]
    tris = [e for e in raiz.iter() if _local(e.tag) == "triangle"]
    if not verts or not tris:
        raise ErroPreparacao("3mf-sem-malha", "O 3MF não tem malha com vértices e triângulos.")
    try:
        zs = [float(v.attrib["z"]) * fator for v in verts]
    except (KeyError, ValueError) as e:
        raise ErroPreparacao("3mf-invalido", "O 3MF contém vértices inválidos.") from e
    zmin = min(zs)
    dz = -zmin if assentar else 0.0
    xs_t, ys_t, zs_t = [], [], []
    for v, z in zip(verts, zs):
        try:
            x = float(v.attrib["x"]) * fator
            y = float(v.attrib["y"]) * fator
        except (KeyError, ValueError) as e:
            raise ErroPreparacao("3mf-invalido", "O 3MF contém vértices inválidos.") from e
        v.set("x", f"{x:.9g}"); v.set("y", f"{y:.9g}"); v.set("z", f"{z + dz:.9g}")
        xs_t.append(x); ys_t.append(y); zs_t.append(z + dz)
    ns = raiz.tag.split("}", 1)[0].lstrip("{") if "}" in raiz.tag else ""
    if ns:
        ET.register_namespace("", ns)
    xml = ET.tostring(raiz, encoding="utf-8", xml_declaration=True)
    novos = list(membros)
    novos[indice] = (info, xml)
    return novos, {
        "triangulos": len(tris), "z_min_antes_mm": round(zmin, 3), "z_min_depois_mm": round(zmin + dz, 3),
        "fator": fator, "escala": bool(escala), "assentar": bool(assentar),
        "dimensoes_transformadas_mm": [round(max(xs_t) - min(xs_t), 3), round(max(ys_t) - min(ys_t), 3), round(max(zs_t) - min(zs_t), 3)] if xs_t else [0.0, 0.0, 0.0],
    }


def verificar_transformacao(rep_antes: dict, rep_depois: dict, correcoes: dict,
                             tolerancia_mm: float = 0.01, z_min_final: float | None = None,
                             permitir_rotacao_xy: bool = False,
                             z_min_alternativo: float | None = None) -> dict:
    """Confere que o resultado corresponde exatamente à transformação pedida.

    ``z_min_final``: quando indicado (ex.: projeto gerado pelo slicer, que
    assenta sempre a peça em Z=0), é esse o Z mínimo esperado. Caso contrário,
    espera o Z original multiplicado pela escala (ou 0 se foi pedido assento).
    ``permitir_rotacao_xy``: sobre STL gerado pelo slicer o arrange pode rodar
    90° em X/Y; as dimensões são comparadas em conjunto ordenado.
    """
    d0, z0, t0, _u0 = _dims_e_caixa(rep_antes)
    d1, z1, t1, _u1 = _dims_e_caixa(rep_depois)
    fator = FATOR_POLEGADAS_MM if correcoes.get("escala_polegadas") else 1.0
    erros: list[str] = []
    if d0 is None or d1 is None or t0 is None or t1 is None:
        return {"ok": False, "erros": ["não foi possível medir a geometria antes/depois da correção"], "esperado": None, "encontrado": None}
    if t0 != t1:
        erros.append(f"O número de triângulos mudou ({t0} → {t1}).")
    dims_esp = [round(d * fator, 3) for d in d0]
    if permitir_rotacao_xy:
        if sorted(round(x, 3) for x in d1) != sorted(dims_esp):
            if any(abs(a - b) > tolerancia_mm for a, b in zip(sorted(d1), sorted(dims_esp))) and not (
                abs(d1[0] - dims_esp[1]) <= tolerancia_mm and abs(d1[1] - dims_esp[0]) <= tolerancia_mm
                and abs(d1[2] - dims_esp[2]) <= tolerancia_mm
            ):
                erros.append("As dimensões depois da correção não correspondem à escala pedida: "
                             f"{d1[0]:.3f} × {d1[1]:.3f} × {d1[2]:.3f} mm, esperadas {dims_esp[0]:.3f} × {dims_esp[1]:.3f} × {dims_esp[2]:.3f} mm.")
    else:
        for i, eixo in enumerate(("X", "Y", "Z")):
            if abs(d1[i] - dims_esp[i]) > tolerancia_mm:
                erros.append(f"Dimensão {eixo} inesperada: {d1[i]:.3f} mm, esperada {dims_esp[i]:.3f} mm.")
    if z_min_final is not None:
        z_esp = float(z_min_final)
    elif correcoes.get("assentar_mesa"):
        z_esp = 0.0
    else:
        z_esp = round(z0 * fator, 3) if z0 is not None else None
    if z1 is None or z_esp is None:
        erros.append("não foi possível confirmar o Z final da base.")
    elif abs(z1 - z_esp) > tolerancia_mm and not (
        z_min_alternativo is not None and abs(z1 - float(z_min_alternativo)) <= tolerancia_mm
    ):
        erros.append(f"Z mínimo inesperado: {z1:.3f} mm, esperado {z_esp:.3f} mm.")
    return {
        "ok": not erros, "erros": erros,
        "esperado": {"dimensoes_mm": dims_esp, "z_min_mm": z_esp, "triangulos": t0},
        "encontrado": {"dimensoes_mm": [round(x, 3) for x in d1], "z_min_mm": round(z1, 3) if z1 is not None else None,
                       "triangulos": t1},
    }
