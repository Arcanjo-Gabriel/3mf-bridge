"""Análise somente de leitura de 3MF e STL.

O 3MF nunca é extraído para o sistema de ficheiros e nunca é reescrito aqui.
Lemos o arquivo ZIP em memória, com limites de tamanho, e devolvemos um
relatório estruturado. O STL é lido apenas para contar geometria.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import struct
import zipfile
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from xml.etree import ElementTree as ET

from . import VERSAO, leitura
from . import limites as _limites
from .ciede2000 import ciede2000, hex_para_lab
from .cores import cor_por_nome_aproximada, normalizar_cor
from .erros import ErroPreparacao
from .geometria import analisar_malha
from .hashing import sha256_ficheiro
from .limites import MAX_FICHEIRO, MAX_MEMBRO_XML
from .malha import fator_unidade_3mf
from .regras import obter_regras


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _hash_ficheiro(path: Path) -> str:
    return sha256_ficheiro(path)


def _aviso(codigo: str, mensagem: str, nivel: str = "aviso") -> dict:
    return {"codigo": codigo, "nivel": nivel, "mensagem": mensagem}


def _ler_zip(path: Path) -> tuple[zipfile.ZipFile, dict[str, zipfile.ZipInfo]]:
    return leitura.ler_zip(path)


def _ler_xml(z: zipfile.ZipFile, info: zipfile.ZipInfo) -> ET.Element:
    return leitura.ler_xml_membro(z, info)


def _resumir_valor(v, limite=400):
    if isinstance(v, str):
        return v if len(v) <= limite else v[:limite] + f"… (+{len(v)-limite} caracteres)"
    if isinstance(v, list):
        if len(v) <= 16:
            return [_resumir_valor(x, limite) for x in v]
        return [_resumir_valor(x, limite) for x in v[:16]] + [f"… (+{len(v)-16} itens)"]
    if isinstance(v, dict):
        return {str(k): _resumir_valor(x, limite) for k, x in list(v.items())[:24]}
    return v


def _normalizar_slots(slots: list | None) -> list[dict]:
    saida = []
    for i, s in enumerate((slots or [])[:4], 1):
        s = s if isinstance(s, dict) else {}
        bruta = str(s.get("cor", "")).strip()[:32]
        canonica = normalizar_cor(bruta)
        if not bruta and not canonica:
            # Recupera configurações antigas em que um nome de cor foi rejeitado.
            canonica = cor_por_nome_aproximada(s.get("nome", ""))
        if canonica:
            cor = canonica
        else:
            cor = bruta
        saida.append({
            "indice": i,
            "nome": str(s.get("nome", ""))[:80],
            "marca": str(s.get("marca", ""))[:80],
            "cor": cor,
            "cor_valida": bool(canonica),
            "material": str(s.get("material", ""))[:40],
        })
    return saida


def _analisar_cores(cores, tipos, slots) -> tuple[list[dict], list[dict]]:
    avisos: list[dict] = []
    resultados: list[dict] = []
    regras = obter_regras()
    limite_delta = regras["cor"]["delta_e_maximo"]
    compatibilidade = regras["materiais"]["compatibilidade"]
    validos = []
    for s in slots:
        if s["cor"]:
            canonica = normalizar_cor(s["cor"])
            if canonica:
                validos.append({**s, "cor": canonica})
            else:
                avisos.append(_aviso("slot-cor-invalida", f"A cor do slot {s['indice']} não foi reconhecida. Usa um nome simples (preto, azul, dourado…) ou #RRGGBB; este slot não foi usado para comparar."))
    if not cores:
        return resultados, avisos
    if len(cores) > 4:
        avisos.append(_aviso(
            "mais-de-4-cores",
            f"O ficheiro declara {len(cores)} cores/filamentos, mais do que os 4 slots físicos da ACE 2 Pro. "
            "A proposta vai reutilizar slots; as cores repetidas ficam assinaladas no mapeamento.",
            "info",
        ))
    if not validos:
        avisos.append(_aviso("sem-cores-nos-slots", "O 3MF declara cores de filamento, mas ainda não há cores preenchidas nos slots da ACE para comparar."))
        for i, cor in enumerate(cores, 1):
            resultados.append({"indice_filamento": i, "cor": cor, "slot": None, "delta_e": None, "material_declarado": tipos[i - 1] if i - 1 < len(tipos) else "", "correspondencia_suficiente": None})
        return resultados, avisos
    for i, cor in enumerate(cores, 1):
        material = tipos[i - 1] if i - 1 < len(tipos) else ""
        try:
            lab = hex_para_lab(cor)
        except ValueError:
            avisos.append(_aviso("cor-filamento-invalida", f"O filamento {i} declara uma cor inválida: {cor!r}. Não foi comparada."))
            resultados.append({"indice_filamento": i, "cor": cor, "slot": None, "delta_e": None, "material_declarado": material, "correspondencia_suficiente": None})
            continue
        melhor, melhor_delta = None, math.inf
        for slot in validos:
            d = ciede2000(lab, hex_para_lab(slot["cor"]))
            if d < melhor_delta:
                melhor, melhor_delta = slot, d
        suficiente = melhor_delta <= limite_delta
        item = {
            "indice_filamento": i, "cor": cor, "material_declarado": material,
            "slot": melhor["indice"], "slot_nome": melhor["nome"], "slot_material": melhor["material"],
            "slot_cor": melhor["cor"], "delta_e": round(melhor_delta, 2), "correspondencia_suficiente": suficiente,
        }
        resultados.append(item)
        if not suficiente:
            avisos.append(_aviso("cor-pouco-proxima", f"A cor {cor} do filamento {i} não tem uma cor suficientemente próxima nos slots (ΔE00 {melhor_delta:.2f}; limite configurado {limite_delta:g}). Confirma visualmente."))
        if material and melhor["material"]:
            a, b = material.strip().upper(), melhor["material"].strip().upper()
            if b not in compatibilidade.get(a, [a]):
                avisos.append(_aviso("material-diferente", f"O filamento {i} declara {material}, mas o slot {melhor['indice']} está marcado como {melhor['material']}. Pode ser incompatível; não foi feita substituição."))
    por_slot: dict[int, list[dict]] = {}
    for item in resultados:
        if item.get("slot") is not None:
            por_slot.setdefault(int(item["slot"]), []).append(item)
    for slot_i, itens in sorted(por_slot.items()):
        if len(itens) > 1:
            cores_src = ", ".join(str(x["cor"]) for x in itens)
            avisos.append(_aviso(
                "slot-com-varias-cores",
                f"As cores {cores_src} do ficheiro foram associadas ao mesmo slot físico configurado {slot_i}. "
                "O slicer vai usar a cor do slot nesse slot; duas cores de origem no mesmo slot saem com a mesma cor. Confirma se é intencional.",
                "aviso",
            ))
    familia_pla = {str(x).strip().upper() for x in tipos if str(x).strip().upper() in ("PLA", "PLA+")}
    familia_petg = {str(x).strip().upper() for x in tipos if str(x).strip().upper() == "PETG"}
    if familia_pla and familia_petg:
        avisos.append(_aviso(
            "mistura-pla-petg",
            "Esta impressão mistura PLA/PLA+ com PETG. Confirma no slicer que os dois materiais têm perfis, temperaturas e ventoinhas próprios, e que a torre de purga está ativa para evitar contaminação.",
            "aviso",
        ))
    if avisos:
        from .preparar import _dedupe_avisos as _dedupe

        avisos = _dedupe(avisos)
    return resultados, avisos


# ---- geometria 3MF (leitura em memória, sem extrair nem reexportar) ----
_MAT_ID = (1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0)
_MAX_TRIANGULOS_MEDICAO = 450_000
# Caixa envolvente (dimensões, cabimento, escala e assento): só precisa das
# coordenadas, por isso aguenta muito mais triângulos do que a análise pesada
# de saliências/paredes finas. Mantém-se um teto explícito de segurança.
_MAX_TRIANGULOS_CAIXA = 2_000_000


def _matriz_3mf(texto: str | None) -> tuple[float, ...]:
    if not texto:
        return _MAT_ID
    vals = [float(x) for x in str(texto).replace(",", " ").split()]
    if len(vals) != 12 or not all(map(math.isfinite, vals)):
        raise ValueError("matriz de transformação 3MF inválida")
    return (vals[0], vals[1], vals[2], 0.0, vals[3], vals[4], vals[5], 0.0,
            vals[6], vals[7], vals[8], 0.0, vals[9], vals[10], vals[11], 1.0)


def _mat_mul(a: tuple[float, ...], b: tuple[float, ...]) -> tuple[float, ...]:
    return tuple(sum(a[i * 4 + k] * b[k * 4 + j] for k in range(4)) for i in range(4) for j in range(4))


def _ponto_mat(p, m: tuple[float, ...]):
    x, y, z = p
    return (x * m[0] + y * m[4] + z * m[8] + m[12],
            x * m[1] + y * m[5] + z * m[9] + m[13],
            x * m[2] + y * m[6] + z * m[10] + m[14])


def _det3(m: tuple[float, ...]) -> float:
    return (m[0] * (m[5] * m[10] - m[6] * m[9])
            - m[1] * (m[4] * m[10] - m[6] * m[8])
            + m[2] * (m[4] * m[9] - m[5] * m[8]))


def _placas_de_model_settings(z: zipfile.ZipFile, membros: dict) -> tuple[list[dict], dict[str, list[str]]]:
    """Lê tabuleiros/placas e o mapeamento objeto->placas de model_settings.config.

    Devolve (lista de placas, mapa object_id -> lista de ids de placa por
    ordem de ``model_instance``). Um mesmo objeto pode ser reutilizado em
    várias placas (kit com peças repetidas); a atribuição aos itens de build
    faz-se por ordem de aparição. Tolerante a ficheiros sem metadados; nunca
    inventa placas.
    """
    placa_por_obj: dict[str, list[str]] = {}
    placas: list[dict] = []
    info = membros.get("Metadata/model_settings.config")
    if info is None:
        return placas, placa_por_obj
    try:
        raiz = leitura.ler_xml_membro(z, info)
    except ErroPreparacao:
        return placas, placa_por_obj
    for i, elem in enumerate(raiz.iter()):
        if _local(elem.tag) != "plate":
            continue
        pid = ""
        nome = ""
        objetos: list[str] = []
        for meta in elem:
            if _local(meta.tag) == "metadata":
                if str(meta.attrib.get("key") or "").lower() == "plater_id":
                    pid = str(meta.attrib.get("value") or "").strip()
                elif str(meta.attrib.get("key") or "").lower() == "plater_name":
                    nome = str(meta.attrib.get("value") or "").strip()
            elif _local(meta.tag) == "model_instance":
                for m2 in meta:
                    if _local(m2.tag) == "metadata" and str(m2.attrib.get("key") or "").lower() == "object_id":
                        objetos.append(str(m2.attrib.get("value") or "").strip())
        if not pid:
            pid = str(elem.attrib.get("id") or elem.attrib.get("plater_id") or (i + 1))
        placas.append({"id": pid, "nome": nome, "objetos": objetos})
        for oid in objetos:
            if oid:
                placa_por_obj.setdefault(oid, []).append(pid)
    return placas, placa_por_obj


def _medicao_rapida_sem_pesada(n: int, dim, caixa_mm, motivo: str) -> dict:
    """Medição disponível (dimensões/caixa) sem saliências/paredes finas."""
    return {
        "disponivel": True,
        "metodo": "caixa envolvente rápida; saliências e paredes finas limitadas por número de triângulos",
        "dimensoes_mm": ({"x": dim[0], "y": dim[1], "z": dim[2], "lista": list(dim)} if dim else None),
        "caixa_mm": caixa_mm,
        "triangulos": int(n),
        "saliencias": {"disponivel": False, "percentagem_superficie": None, "nota": motivo},
        "paredes_finas": {"disponivel": False, "motivo": motivo},
        "malha": {"triangulos": int(n), "aberta_ou_orientacao_invertida": None},
        "volume_mm3": None, "area_superficie_mm2": None,
        "percentagem_contacto_mesa": None, "area_contacto_mesa_mm2": None,
        "area_saliencia_mm2": None,
        "avisos": [motivo],
        "analise_pesada": {"disponivel": False, "limite_triangulos": _MAX_TRIANGULOS_MEDICAO,
                           "triangulos": int(n), "motivo": motivo},
    }


def _geometria_3mf(z: zipfile.ZipFile, membros: dict[str, zipfile.ZipInfo], bico_mm: str) -> dict:
    """Lê malhas, componentes e transformações do(s) modelo(s) de um 3MF.

    O 3MF é lido em memória; não é extraído, reescrito nem reexportado.

    A caixa envolvente (dimensões, cabimento, escala e assento) é medida por
    placa/objeto com o limite alto ``_MAX_TRIANGULOS_CAIXA``; a análise pesada
    (saliências e paredes finas) continua limitada a ``_MAX_TRIANGULOS_MEDICAO``
    triângulos e indica claramente o que ficou limitado.
    """
    avisos: list[dict] = []
    modelos = [n for n in sorted(membros) if n.lower().endswith(".model") and not n.startswith("_rels/")]
    objetos: dict[tuple[str, str], dict] = {}
    builds: dict[str, list[tuple[str, tuple[float, ...]]]] = {}
    fatores: dict[str, float] = {}
    unidades: dict[str, str] = {}
    for membro in modelos:
        try:
            raiz = _ler_xml(z, membros[membro])
        except ErroPreparacao as e:
            avisos.append(_aviso("geometria-ilegivel", f"Não foi possível ler {membro} para medir a geometria: {e.mensagem}", "info"))
            continue
        unidades[membro], fatores[membro] = fator_unidade_3mf(raiz, tolerar_desconhecida=True)
        for obj in (e for e in raiz.iter() if _local(e.tag) == "object"):
            oid = obj.get("id", "")
            rec = {"tipo": obj.get("type") or "model", "vertices": [], "triangulos": [], "componentes": []}
            for filho in obj:
                ln = _local(filho.tag)
                if ln == "mesh":
                    for parte in filho:
                        pl = _local(parte.tag)
                        if pl == "vertices":
                            for v in parte:
                                if _local(v.tag) != "vertex":
                                    continue
                                try:
                                    rec["vertices"].append((float(v.get("x")), float(v.get("y")), float(v.get("z"))))
                                except (TypeError, ValueError):
                                    rec["vertices"].append((math.nan, math.nan, math.nan))
                        elif pl == "triangles":
                            for t in parte:
                                if _local(t.tag) != "triangle":
                                    continue
                                try:
                                    rec["triangulos"].append((int(t.get("v1")), int(t.get("v2")), int(t.get("v3"))))
                                except (TypeError, ValueError):
                                    pass
                elif ln == "components":
                    for comp in filho:
                        if _local(comp.tag) != "component":
                            continue
                        path = ""
                        for k, v in comp.attrib.items():
                            if _local(k).lower() == "path":
                                path = (v or "").strip()
                        try:
                            mt = _matriz_3mf(comp.get("transform"))
                        except ValueError:
                            mt = _MAT_ID
                        rec["componentes"].append((comp.get("objectid", ""), path, mt))
            objetos[(membro, oid)] = rec
        for b in (e for e in raiz.iter() if _local(e.tag) == "build"):
            itens = builds.setdefault(membro, [])
            for item in b:
                if _local(item.tag) != "item":
                    continue
                try:
                    mt = _matriz_3mf(item.get("transform"))
                except ValueError:
                    mt = _MAT_ID
                itens.append((item.get("objectid", ""), mt))
    raiz_modelo = next((m for m in modelos if builds.get(m) and m.lower() in ("3d/3dmodel.model", "/3d/3dmodel.model")), None)
    if raiz_modelo is None:
        raiz_modelo = next((m for m in modelos if builds.get(m)), None)
    if raiz_modelo is None:
        return {"ok": False, "motivo": "O 3MF não tem itens de build para medir a geometria."}
    fator_raiz = fatores[raiz_modelo]
    placas, placa_por_obj = _placas_de_model_settings(z, membros)
    # Placa por item de build: pelo object_id; se não houver metadados de
    # placas, cada item de build é tratado como uma peça/objeto individual
    # quando há mais do que um.
    itens_build = builds[raiz_modelo]
    grupos: dict[str, dict] = {}
    item_gid: list[str] = []
    usados_por_obj: dict[str, int] = {}
    for indice, (oid, _mt) in enumerate(itens_build):
        chave_oid = str(oid)
        placas_do_obj = placa_por_obj.get(chave_oid) or []
        usados = usados_por_obj.get(chave_oid, 0)
        if placas_do_obj:
            # Ordem de model_instance: o mesmo objeto repetido em placas
            # diferentes fica atribuído à placa correspondente a cada item.
            placa_id = placas_do_obj[min(usados, len(placas_do_obj) - 1)]
            usados_por_obj[chave_oid] = usados + 1
            gid = "placa:" + str(placa_id)
        elif len(itens_build) > 1:
            gid = "peca:" + chave_oid + ":" + str(indice)
        else:
            gid = "unico"
        item_gid.append(gid)
        g = grupos.setdefault(gid, {"id": gid, "tipo": "placa" if gid.startswith("placa:") else ("peca" if gid.startswith("peca:") else "unico"),
                                     "nome": None, "objetos": [], "min": [math.inf] * 3, "max": [-math.inf] * 3,
                                     "triangulos": 0, "tris": []})
        if chave_oid not in g["objetos"]:
            g["objetos"].append(chave_oid)
    for placa in placas:
        g = grupos.get("placa:" + placa["id"])
        if g is not None and placa.get("nome"):
            g["nome"] = placa["nome"]
    # Caixa local de cada objeto-malha (para medir rápido sem expandir triângulos).
    bbox_local: dict[tuple[str, str], tuple[list[float], list[float]] | None] = {}
    for chave, rec in objetos.items():
        vs = [v for v in rec["vertices"] if all(map(math.isfinite, v))]
        if vs and rec["triangulos"]:
            lo = [min(v[i] for v in vs) for i in range(3)]
            hi = [max(v[i] for v in vs) for i in range(3)]
            bbox_local[chave] = (lo, hi)

    estado = {"triangulos": 0, "limite_caixa": False, "limite_pesado": False}
    tris_geo: list[tuple[tuple[float, float, float], tuple[float, float, float], tuple[float, float, float]]] = []
    tris_por_grupo: dict[str, list] = {}
    vistos: set[int] = set()

    def resolver(membro_atual: str, alvo: str) -> str | None:
        if not alvo:
            return membro_atual
        p = alvo.lstrip("/")
        if p in membros:
            return p
        if "/" not in p and membro_atual.lower().startswith("3d/objects/"):
            cand = "3D/Objects/" + p
            if cand in membros:
                return cand
        return None

    def juntar_caixa(g: dict, pa, pb) -> None:
        for i in range(3):
            g["min"][i] = min(g["min"][i], pa[i], pb[i])
            g["max"][i] = max(g["max"][i], pa[i], pb[i])

    def expandir_caixa(membro: str, oid: str, matriz: tuple[float, ...], nivel: int, pilha: tuple, g: dict) -> None:
        if estado["limite_caixa"] or nivel > 40:
            return
        chave = (membro, oid)
        if chave not in objetos or chave in pilha:
            return
        rec = objetos[chave]
        bb = bbox_local.get(chave)
        if bb is not None and rec["triangulos"]:
            lo, hi = bb
            cantos = [(lo[0] if (m & 1) else hi[0], lo[1] if (m & 2) else hi[1], lo[2] if (m & 4) else hi[2]) for m in range(8)]
            ganho = len(rec["triangulos"])
            estado["triangulos"] += ganho
            g["triangulos"] += ganho
            if estado["triangulos"] > _MAX_TRIANGULOS_CAIXA:
                estado["limite_caixa"] = True
                return
            for c in cantos:
                p = _ponto_mat(c, matriz)
                p = (p[0] * fator_raiz, p[1] * fator_raiz, p[2] * fator_raiz)
                for i in range(3):
                    g["min"][i] = min(g["min"][i], p[i])
                    g["max"][i] = max(g["max"][i], p[i])
        for oid_filho, path, mt in rec["componentes"]:
            alvo_membro = resolver(membro, path) if path else membro
            if alvo_membro is None:
                continue
            if fatores.get(alvo_membro) != fator_raiz:
                raise ErroPreparacao(
                    "3mf-unidades-incompativeis",
                    f"O 3MF usa unidades diferentes no modelo principal e no submodelo "
                    f"{alvo_membro!r}; a medição não converte unidades entre submodelos. "
                    "Exporta o projeto com uma única unidade.",
                )
            expandir_caixa(alvo_membro, oid_filho, _mat_mul(mt, matriz), nivel + 1, (*pilha, chave), g)

    for (oid, mt), gid in zip(itens_build, item_gid):
        expandir_caixa(raiz_modelo, oid, mt, 0, (), grupos[gid])
        if estado["limite_caixa"]:
            break

    grupos_validos = []
    for g in grupos.values():
        if g["triangulos"] > 0 and all(math.isfinite(v) for v in g["min"] + g["max"]) and g["min"][0] <= g["max"][0]:
            dims = [round(g["max"][i] - g["min"][i], 3) for i in range(3)]
            g2 = {"id": g["id"], "tipo": g["tipo"], "nome": g.get("nome"),
                  "objetos": g["objetos"][:40], "dimensoes_mm": dims,
                  "caixa_mm": {"min": [round(v, 3) for v in g["min"]], "max": [round(v, 3) for v in g["max"]]},
                  "triangulos": g["triangulos"]}
            grupos_validos.append(g2)
    if estado["limite_caixa"]:
        return {"ok": False, "motivo": (f"O modelo tem mais de {_MAX_TRIANGULOS_CAIXA:,} triângulos instanciados; "
                                       "a caixa envolvente fica limitada por segurança e as dimensões não foram medidas.").replace(",", " "),
                "aviso": _aviso("geometria-caixa-limitada", f"O modelo tem mais de {_MAX_TRIANGULOS_CAIXA:,} triângulos instanciados; as dimensões não foram medidas.".replace(",", " "), "aviso")}
    if not grupos_validos:
        return {"ok": False, "motivo": "O 3MF não tem malhas utilizáveis nos itens de build."}
    # Maior grupo por volume da caixa envolvente.
    maior = max(grupos_validos, key=lambda g: (g["dimensoes_mm"][0] * g["dimensoes_mm"][1] * g["dimensoes_mm"][2], g["triangulos"]))
    caixa_global = {"min": [min(g["caixa_mm"]["min"][i] for g in grupos_validos) for i in range(3)],
                    "max": [max(g["caixa_mm"]["max"][i] for g in grupos_validos) for i in range(3)]}
    dims_globais = [round(caixa_global["max"][i] - caixa_global["min"][i], 3) for i in range(3)]
    dims_maior = maior["dimensoes_mm"]
    multi = len(grupos_validos) > 1
    if len(grupos_validos) > 1:
        tipo_multi = "tabuleiros" if any(g["tipo"] == "placa" for g in grupos_validos) else "objetos"
    else:
        tipo_multi = "unico"
    info_grupos = {
        "quantidade": len(grupos_validos),
        "tipo": tipo_multi,
        "maior": {"id": maior["id"], "nome": maior.get("nome"), "dimensoes_mm": dims_maior,
                  "triangulos": maior["triangulos"]},
        "grupos": grupos_validos[:80],
        "global_dimensoes_mm": dims_globais,
    }
    # ---- análise pesada (saliências e paredes finas), só até 450 001 triângulos
    heavy_ok = estado["triangulos"] <= _MAX_TRIANGULOS_MEDICAO
    motivo_pesado = ""
    if heavy_ok:
        # Expandir triângulos (já se sabe que o total é seguro).
        tris_geo = []
        tris_por_grupo = {}

        def expandir_tris(membro: str, oid: str, matriz: tuple[float, ...], nivel: int, pilha: tuple, gid: str) -> None:
            if estado["limite_pesado"] or nivel > 40:
                return
            chave = (membro, oid)
            if chave not in objetos or chave in pilha:
                return
            rec = objetos[chave]
            if rec["triangulos"]:
                vs = rec["vertices"]
                invertido = _det3(matriz) < 0
                destino = tris_por_grupo.setdefault(gid, [])
                for (i, j, k) in rec["triangulos"]:
                    if i < 0 or j < 0 or k < 0 or i >= len(vs) or j >= len(vs) or k >= len(vs):
                        continue
                    a, b, c = vs[i], vs[j], vs[k]
                    if not (all(map(math.isfinite, a)) and all(map(math.isfinite, b)) and all(map(math.isfinite, c))):
                        continue
                    pa, pb, pc = _ponto_mat(a, matriz), _ponto_mat(b, matriz), _ponto_mat(c, matriz)
                    if invertido:
                        pb, pc = pc, pb
                    tri = ((pa[0] * fator_raiz, pa[1] * fator_raiz, pa[2] * fator_raiz),
                           (pb[0] * fator_raiz, pb[1] * fator_raiz, pb[2] * fator_raiz),
                           (pc[0] * fator_raiz, pc[1] * fator_raiz, pc[2] * fator_raiz))
                    tris_geo.append(tri)
                    destino.append(tri)
                    if len(tris_geo) > _MAX_TRIANGULOS_MEDICAO:
                        estado["limite_pesado"] = True
                        return
            for oid_filho, path, mt in rec["componentes"]:
                alvo_membro = resolver(membro, path) if path else membro
                if alvo_membro is None:
                    continue
                if fatores.get(alvo_membro) != fator_raiz:
                    raise ErroPreparacao(
                        "3mf-unidades-incompativeis",
                        f"O 3MF usa unidades diferentes no modelo principal e no submodelo "
                        f"{alvo_membro!r}; a medição não converte unidades entre submodelos. "
                        "Exporta o projeto com uma única unidade.",
                    )
                expandir_tris(alvo_membro, oid_filho, _mat_mul(mt, matriz), nivel + 1, (*pilha, chave), gid)

        for (oid, mt), gid in zip(itens_build, item_gid):
            expandir_tris(raiz_modelo, oid, mt, 0, (), gid)
            if estado["limite_pesado"]:
                break
        heavy_ok = not estado["limite_pesado"]
    if heavy_ok:
        objetivo = tris_por_grupo.get(maior["id"]) or tris_geo
        geo = analisar_malha([], objetivo, bico_mm)
        geo["triangulos"] = estado["triangulos"]
        medicoes = geo
    else:
        motivo_pesado = (f"O modelo tem {estado['triangulos']:,} triângulos instanciados; "
                         f"acima do limite de {_MAX_TRIANGULOS_MEDICAO:,} para medir saliências e paredes finas. "
                         "Dimensões e cabimento foram medidos; essas duas análises ficaram limitadas.").replace(",", " ")
        avisos.append(_aviso("analise-pesada-limitada", motivo_pesado, "info"))
        medicoes = {
            "disponivel": True, "metodo": "caixa envolvente rápida; saliências e paredes finas limitadas por número de triângulos",
            "dimensoes_mm": {"x": dims_maior[0], "y": dims_maior[1], "z": dims_maior[2], "lista": dims_maior},
            "caixa_mm": maior["caixa_mm"],
            "triangulos": estado["triangulos"],
            "saliencias": {"disponivel": False, "percentagem_superficie": None,
                           "nota": motivo_pesado},
            "paredes_finas": {"disponivel": False, "motivo": motivo_pesado},
            "malha": {"triangulos": estado["triangulos"], "aberta_ou_orientacao_invertida": None},
            "volume_mm3": None, "area_superficie_mm2": None,
            "percentagem_contacto_mesa": None, "area_contacto_mesa_mm2": None,
            "area_saliencia_mm2": None,
            "avisos": [motivo_pesado],
        }
    medicoes["grupos"] = info_grupos
    medicoes["multi_grupo"] = multi
    medicoes["analise_pesada"] = {"disponivel": bool(heavy_ok), "limite_triangulos": _MAX_TRIANGULOS_MEDICAO,
                                  "triangulos_instanciados": estado["triangulos"],
                                  "motivo": motivo_pesado or None}
    return {"ok": bool(medicoes.get("disponivel")), "medicoes": medicoes, "avisos": avisos,
            "unidade": unidades.get(raiz_modelo, "millimeter"),
            "fator_unidade": fatores.get(raiz_modelo, 1.0),
            "objetos_com_geometria": len({(m, o) for (m, o), r in objetos.items() if r["triangulos"]}),
            "grupos": info_grupos,
            "triangulos": estado["triangulos"],
            **({"grupos_triangulos": tris_por_grupo} if heavy_ok else {})}


def grupos_geometria_3mf(caminho: str | Path, bico_mm: str = "0.4") -> dict:
    """Caixa/dimensões por tabuleiro ou objeto de um 3MF (medição rápida).

    Devolve ``ok``, ``grupos`` (quantidade, tipo, maior, lista ``grupos``),
    ``medicoes`` (com ``analise_pesada``) e, quando o total de triângulos cabe
    no limite pesado, ``grupos_triangulos`` (mapa id do grupo -> triângulos).
    """
    path = Path(caminho)
    z, membros = leitura.ler_zip(path)
    with z:
        return _geometria_3mf(z, membros, str(bico_mm or "0.4"))


def info_fatiamento_3mf(caminho: str | Path) -> dict:
    """Resumo só de leitura para o guarda antes de chamar o CLI do slicer.

    Devolve: ``total_placas``, ``total_instancias`` (itens de build),
    ``familia_origem`` (bambu/orca/anycubic/desconhecida), ``posicoes_fora``
    (grupos/placas com dimensões que não cabem numa mesa típica, usando a
    caixa medida), ``caixa_excede_mesa`` (lista de eixos se o maior grupo
    exceder 350 mm), ``multi_placa`` e ``seguro_para_cli`` (bool). Não altera
    nem escreve nada.
    """
    path = Path(caminho)
    info = {"multi_placa": False, "total_placas": 0, "total_instancias": 0, "familia_origem": "desconhecida",
            "maior_grupo_mm": None, "seguro_para_cli": True, "motivo": None,
            "caixa_excede_mesa": [], "multi_grupo": False, "caixa_global_mm": None}
    try:
        z, membros = leitura.ler_zip(path)
    except ErroPreparacao:
        return info
    with z:
        await_placas, _placa_por_obj = _placas_de_model_settings(z, membros)
        nomes = set(membros)
        # Instâncias = itens de build do modelo principal.
        inst = 0
        for nome in sorted(n for n in nomes if n.lower().endswith(".model") and not n.startswith("_rels/")):
            if nome != "3D/3dmodel.model" and inst:
                continue
            try:
                raiz = _ler_xml(z, membros[nome])
            except ErroPreparacao:
                continue
            for b in (e for e in raiz.iter() if _local(e.tag) == "build"):
                inst += sum(1 for c in b if _local(c.tag) == "item")
            if inst:
                break
        info["total_instancias"] = inst
        info["total_placas"] = len(await_placas)
        info["multi_placa"] = len(await_placas) > 1
        fam = "desconhecida"
        for nome in nomes:
            if nome.lower() in ("metadata/project_settings.config",) or nome.lower().endswith("process_settings.config"):
                try:
                    obj = json.loads(z.read(membros[nome]).decode("utf-8-sig"))
                except Exception:
                    continue
                txt = (str(obj.get("app_full_name") or "") + " " + str(obj.get("print_settings_id") or "") + " "
                       + str(obj.get("printer_settings_id") or "")).lower()
                if "bambu" in txt:
                    fam = "bambu"
                elif "orca" in txt:
                    fam = "orca"
                elif "anycubic" in txt:
                    fam = "anycubic"
                if fam != "desconhecida":
                    break
        info["familia_origem"] = fam
        # Layout de outra marca preservado no 3MF (mesmo quando o
        # project_settings já foi reescrito para a marca de destino).
        layout_externo = False
        ms = membros.get("Metadata/model_settings.config")
        if ms is not None:
            try:
                txt_ms = leitura.ler_bytes_membro(z, ms, 8 * 1024 * 1024).decode("utf-8", "ignore")
                layout_externo = ("plater_id" in txt_ms or "Metadata/plate_" in txt_ms) and fam != "anycubic"
            except ErroPreparacao:
                layout_externo = False
        for nome in nomes:
            if nome.lower() == "3d/3dmodel.model":
                try:
                    raiz = _ler_xml(z, membros[nome])
                    if "bambulab" in str(raiz.tag).lower() or "bambustudio" in str(raiz.tag).lower():
                        layout_externo = layout_externo or (fam != "anycubic")
                except ErroPreparacao:
                    pass
        info["layout_externo"] = layout_externo
        try:
            geo = _geometria_3mf(z, membros, "0.4")
        except ErroPreparacao:
            geo = {}
        grupos = (geo.get("medicoes") or {}).get("grupos") if isinstance(geo.get("medicoes"), dict) else None
        info["triangulos_instanciados"] = geo.get("triangulos")
        if isinstance(grupos, dict):
            info["multi_grupo"] = bool(grupos.get("quantidade", 0) > 1)
            maior = grupos.get("maior") if isinstance(grupos.get("maior"), dict) else {}
            dims = maior.get("dimensoes_mm") if isinstance(maior.get("dimensoes_mm"), list) else None
            info["maior_grupo_mm"] = dims
            info["caixa_global_mm"] = grupos.get("global_dimensoes_mm")
            if isinstance(dims, list) and len(dims) >= 3:
                excede = [eixo for eixo, lim, d in (("X", 350.0, dims[0]), ("Y", 350.0, dims[1]), ("Z", 350.0, dims[2])) if float(d) > lim + 0.001]
                info["caixa_excede_mesa"] = excede
    # O CLI do Anycubic caiu (0xC0000005) a carregar um 3MF com muitos
    # tabuleiros/instâncias preservados de outra marca (ex.: 7 placas, 264
    # instâncias, >1,5 M triângulos). Falhar fechado antes de o chamar evita o
    # crash; 3MF pequenos com 2 placas continuam a ser fatiados nos testes.
    inst = int(info.get("total_instancias") or 0)
    tris = int(info.get("triangulos_instanciados") or 0)
    if info["multi_placa"] and (inst > 48 or info["total_placas"] > 4 or tris > 450_000):
        info["seguro_para_cli"] = False
        info["motivo"] = (f"O 3MF tem {info['total_placas']} tabuleiros e {inst} instâncias "
                          f"({tris:,} triângulos instanciados) no layout de um kit de outra marca. "
                          "O fatiador de destino pode fechar inesperadamente ao carregar esse layout; "
                          "a validação por fatiamento não é executada por segurança. "
                          "O 3MF preparado não é alterado e o original fica intacto.").replace(",", " ")
    return info


def _analisar_3mf(path: Path, slots_pedidos: list | None = None, bico_mm: str = "0.4") -> dict:
    z, membros = _ler_zip(path)
    with z:
        nomes = sorted(membros)
        modelos = [n for n in nomes if n.lower().startswith("3d/") and n.lower().endswith(".model")]
        if not modelos:
            raise ErroPreparacao("3mf-sem-modelo", "O arquivo é um ZIP, mas não contém um modelo 3D/….model reconhecível.")
        avisos: list[dict] = []
        if "[Content_Types].xml" not in membros:
            avisos.append(_aviso("sem-content-types", "O 3MF não tem [Content_Types].xml; pode não ser um pacote OPC completo.", "info"))
        else:
            _ler_xml(z, membros["[Content_Types].xml"])
        if not any(n.lower().endswith(".rels") for n in nomes):
            avisos.append(_aviso("sem-relacoes", "O 3MF não contém ficheiros .rels; a origem do modelo pode não ser reconhecida por todos os slicers.", "info"))

        geom = hashlib.sha256()
        paint = hashlib.sha256()
        tipos_objeto: Counter[str] = Counter()
        atributos_pintura: Counter[str] = Counter()
        geometria_objetos = []
        pintura_total = 0
        componentes = 0
        componentes_externos = 0
        builds = 0
        metadados: dict[str, str] = {}
        vertices = triangulos = malhas = 0
        ids_objetos: set[str] = set()

        for nome in modelos:
            raiz = _ler_xml(z, membros[nome])
            if _local(raiz.tag) != "model":
                avisos.append(_aviso("modelo-raiz-estranho", f"O membro {nome} não tem <model> como raiz; foi analisado na mesma.", "info"))
            for elem in raiz.iter():
                ln = _local(elem.tag)
                if ln == "build":
                    builds += sum(1 for c in elem if _local(c.tag) == "item")
                elif ln == "component":
                    componentes += 1
                    if any(_local(k).lower() == "path" and (v or "").strip() for k, v in elem.attrib.items()):
                        componentes_externos += 1
            for obj in (e for e in raiz.iter() if _local(e.tag) == "object"):
                oid = obj.get("id", "")
                ids_objetos.add(oid)
                tipos_objeto[obj.get("type") or "model"] += 1
                # Registar toda a pintura dentro do objeto, incluindo triângulos e modificadores.
                for elem in obj.iter():
                    for k, v in elem.attrib.items():
                        kl = _local(k)
                        if "paint" in kl.lower() or "mmu_segmentation" in kl.lower():
                            atributos_pintura[kl] += 1
                            pintura_total += 1
                            paint.update(json.dumps([nome, oid, _local(elem.tag), kl, v], ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
                            paint.update(b"\n")
                for mesh in (c for c in obj if _local(c.tag) == "mesh"):
                    malhas += 1
                    h_obj = hashlib.sha256()
                    nv = nt = 0
                    for parte in mesh:
                        pl = _local(parte.tag)
                        if pl == "vertices":
                            for v in parte:
                                if _local(v.tag) != "vertex":
                                    continue
                                linha = json.dumps([v.get("x"), v.get("y"), v.get("z")], separators=(",", ":")).encode()
                                h_obj.update(b"v" + linha + b"\n")
                                geom.update(linha + b"\n")
                                nv += 1
                        elif pl == "triangles":
                            for t in parte:
                                if _local(t.tag) != "triangle":
                                    continue
                                linha = json.dumps([t.get("v1"), t.get("v2"), t.get("v3")], separators=(",", ":")).encode()
                                h_obj.update(b"t" + linha + b"\n")
                                geom.update(linha + b"\n")
                                nt += 1
                    vertices += nv
                    triangulos += nt
                    geometria_objetos.append({"membro": nome, "objeto": oid, "vertices": nv, "triangulos": nt, "sha256": h_obj.hexdigest()})
            for elem in raiz:
                if _local(elem.tag) == "metadata" and elem.get("name"):
                    metadados[elem.get("name", "")] = (elem.text or elem.get("value") or "")[:500]

        # Ficheiros de configuração e metadados de placas.
        config = {}
        for nome in nomes:
            low = nome.lower()
            if low.endswith("project_settings.config") or low.endswith("process_settings.config"):
                info = membros[nome]
                if info.file_size > MAX_MEMBRO_XML:
                    raise ErroPreparacao("config-gigante", f"A configuração interna {nome} excede o limite.")
                bruto = leitura.ler_bytes_membro(z, info, MAX_MEMBRO_XML)
                try:
                    obj = json.loads(bruto.decode("utf-8-sig"))
                    if isinstance(obj, dict):
                        config.update(obj)
                except (UnicodeDecodeError, json.JSONDecodeError):
                    avisos.append(_aviso("config-ilegivel", f"A configuração interna {nome} não é JSON legível e foi preservada sem interpretação.", "info"))

        placas_explicitas: set[str] = set()
        for nome in nomes:
            if nome.lower() == "metadata/model_settings.config":
                try:
                    raiz = _ler_xml(z, membros[nome])
                    for elem in raiz.iter():
                        if _local(elem.tag) == "plate":
                            pid = elem.get("id") or elem.get("plater_id") or str(len(placas_explicitas) + 1)
                            placas_explicitas.add(pid)
                except ErroPreparacao as e:
                    avisos.append(_aviso("placas-ilegiveis", f"Não foi possível interpretar model_settings.config ({e.mensagem}); a contagem de placas pode estar incompleta.", "info"))
        for nome in nomes:
            m = re.search(r"(?:^|/)plate_(\d+)\.", nome, re.IGNORECASE)
            if m:
                placas_explicitas.add(m.group(1))

        # G-code personalizado por camada: ler e mostrar; nunca executar nem remover.
        gcode = {"presente": False, "total": 0, "pausas": 0, "trocas_cor": 0, "trocas_ferramenta": 0, "outros": 0, "itens": []}
        for nome in nomes:
            if nome.lower() == "metadata/custom_gcode_per_layer.xml":
                gcode["presente"] = True
                try:
                    raiz = _ler_xml(z, membros[nome])
                    for elem in raiz.iter():
                        if _local(elem.tag) not in ("layer", "layer_gcode"):
                            continue
                        # O formato real do Anycubic/Bambu guarda o G-code no
                        # atributo extra; ficheiros mais antigos podem usá-lo
                        # como texto do elemento. Aceitar ambos.
                        texto = (elem.get("extra") or "".join(elem.itertext())).strip()
                        tipo_codigo = (elem.get("type") or elem.get("tipo") or "").strip()
                        tipo = tipo_codigo.lower()
                        cor = bool(elem.get("color") or elem.get("colour"))
                        # Códigos reais do CustomGCode::Type do BambuStudio/Orca
                        # (src/libslic3r/CustomGCode.hpp): 0=ColorChange,
                        # 1=PausePrint, 2=ToolChange, 3=Template, 4=Custom.
                        # O XML do projeto grava esses inteiros em type="...".
                        pausa = troca = troca_ferramenta = False
                        if tipo in ("0", "color", "colour", "colorchange", "color_change", "colourchange", "cor", "troca_cor"):
                            troca = True
                        elif tipo in ("1", "pause", "pausa", "pauseprint", "pause_print"):
                            pausa = True
                        elif tipo in ("2", "toolchange", "tool_change", "troca_ferramenta"):
                            troca_ferramenta = True
                        elif tipo in ("3", "template"):
                            pass
                        elif tipo in ("4", "custom", "personalizado"):
                            pass
                        else:
                            # Valores antigos/desconhecidos: inferir pelo G-code,
                            # nunca executar nem remover.
                            if re.search(r"\bM600\b", texto, re.IGNORECASE):
                                troca = True
                            elif re.search(r"\bM(?:0|1|601)\b|\bM400\s+U1\b", texto, re.IGNORECASE):
                                pausa = True
                            elif re.search(r"^\s*T\d+\b", texto, re.MULTILINE):
                                troca_ferramenta = True
                            elif "color" in tipo or "colour" in tipo or "cor" in tipo:
                                troca = True
                            elif "pause" in tipo or "pausa" in tipo:
                                pausa = True
                        if pausa:
                            gcode["pausas"] += 1
                        if troca:
                            gcode["trocas_cor"] += 1
                        if troca_ferramenta:
                            gcode["trocas_ferramenta"] += 1
                        if not pausa and not troca and not troca_ferramenta:
                            gcode["outros"] += 1
                        gcode["total"] += 1
                        gcode["itens"].append({
                            "tipo": tipo or "personalizado", "tipo_codigo": tipo_codigo, "z": elem.get("top_z", ""), "camada": elem.get("layer", ""),
                            "cor": elem.get("color") or elem.get("colour") or "", "pausa": pausa, "troca_cor": troca,
                            "troca_ferramenta": troca_ferramenta,
                            "gcode": texto[:1500] + ("…" if len(texto) > 1500 else ""),
                        })
                    if gcode["total"] == 0:
                        avisos.append(_aviso("gcode-sem-camadas", "custom_gcode_per_layer.xml existe, mas não contém camadas reconhecidas. Não foi alterado.", "info"))
                except ErroPreparacao as e:
                    avisos.append(_aviso("gcode-ilegivel", f"O G-code personalizado não pôde ser lido ({e.mensagem}). É preservado como dado bruto.", "aviso"))

        geo3 = _geometria_3mf(z, membros, bico_mm)
        if geo3.get("ok"):
            medicoes = geo3["medicoes"]
            avisos.extend(geo3.get("avisos", []))
            # Não repetir na lista os motivos de medição já emitidos pela
            # geometria (ex.: analise-pesada-limitada).
            _ja_avisados = {str(a.get("mensagem") or "").strip()
                            for a in geo3.get("avisos", []) if isinstance(a, dict)}
            for a in medicoes.get("avisos", []):
                _txt = a if isinstance(a, str) else a.get("mensagem", "")
                if str(_txt or "").strip() not in _ja_avisados:
                    avisos.append(_aviso("medicao-geometrica", _txt, "info"))
        else:
            medicoes = {"disponivel": False, "motivo": geo3.get("motivo", "Sem medição geométrica.")}
            avisos.append(_aviso("geometria-nao-medida", f"Não foi possível medir dimensões/saliências/paredes: {medicoes['motivo']}", "aviso"))

        chaves = ["printer_settings_id", "print_settings_id", "filament_settings_id", "filament_colour", "filament_type", "filament_vendor", "nozzle_diameter", "printer_model", "printer_variant", "curr_bed_type", "model_settings_id"]
        config_resumo = {k: _resumir_valor(config[k]) for k in chaves if k in config}
        cores = [str(c).strip() for c in config.get("filament_colour", [])] if isinstance(config.get("filament_colour"), list) else ([str(config["filament_colour"])] if config.get("filament_colour") else [])
        tipos = [str(c).strip() for c in config.get("filament_type", [])] if isinstance(config.get("filament_type"), list) else ([str(config["filament_type"])] if config.get("filament_type") else [])
        # filament_colour pode usar 8 dígitos (#RRGGBBAA); CIEDE2000 usa os 3 primeiros bytes.
        cores = [c[:7] if re.fullmatch(r"#[0-9A-Fa-f]{8}", c) else c for c in cores]
        slots = _normalizar_slots(slots_pedidos)
        correspondencias, avisos_cores = _analisar_cores(cores, tipos, slots)
        avisos.extend(avisos_cores)
        if pintura_total and not cores:
            avisos.append(_aviso("pintura-sem-paleta", "Há pintura nos objetos, mas o 3MF não declara filament_colour; a correspondência de cores fica por confirmar.", "info"))

        avisos_texto = " ".join(a["mensagem"] for a in avisos)
        if "bambu" in (json.dumps(metadados) + " " + json.dumps(config_resumo)).lower():
            origem = "Bambu Studio ou derivado"
        elif "orca" in (json.dumps(metadados) + " " + json.dumps(config_resumo)).lower():
            origem = "OrcaSlicer ou derivado"
        elif "anycubic" in (json.dumps(metadados) + " " + json.dumps(config_resumo)).lower():
            origem = "Anycubic Slicer Next ou derivado"
        else:
            origem = "3MF genérico ou origem não declarada"
        geometria_saida = {"objetos": sum(tipos_objeto.values()), "tipos_objeto": dict(tipos_objeto), "malhas": malhas, "vertices": vertices, "triangulos": triangulos, "componentes": componentes, "componentes_externos": componentes_externos, "por_objeto": geometria_objetos, "unidade_3mf": geo3.get("unidade")}
        if isinstance(geo3.get("grupos"), dict):
            geometria_saida["grupos"] = geo3["grupos"]
        if medicoes.get("disponivel"):
            geometria_saida["dimensoes_mm"] = medicoes["dimensoes_mm"]["lista"]
        return {
            "valido": True, "tipo": "3mf", "origem_provavel": origem,
            "resumo": f"3MF válido: {triangulos:,} triângulos em {tipos_objeto.get('model', 0)} objeto(s) de modelo e {len(placas_explicitas) or (1 if builds else 0)} placa(s) detetada(s).".replace(",", " "),
            "estrutura": {"membros_zip": len(nomes), "membros_modelo": modelos, "ficheiros_config": sorted(n for n in nomes if n.lower().endswith((".config", ".json")))[:40]},
            "geometria": geometria_saida,
            "medicoes": medicoes,
            "pintura": {"atributos": pintura_total, "por_tipo": dict(atributos_pintura), "presente": pintura_total > 0},
            "placas": {"quantidade": len(placas_explicitas) or (1 if builds else 0), "inferida": not bool(placas_explicitas), "fonte": "metadados do projeto" if placas_explicitas else "regra base: um build = uma placa", "itens_build": builds},
            "definicoes": {"presentes": bool(config), "campos": config_resumo, "total_chaves": len(config), "metadados_modelo": {k: metadados[k] for k in sorted(metadados)[:12]}},
            "cores": {"filamentos": [{"indice": i + 1, "cor": c, "material": tipos[i] if i < len(tipos) else ""} for i, c in enumerate(cores)], "correspondencias": correspondencias, "limite_delta_e_provisorio": obter_regras()["cor"]["delta_e_maximo"]},
            "gcode_personalizado": gcode,
            "avisos": avisos,
            "hashes": {"ficheiro_sha256": _hash_ficheiro(path), "geometria_sha256": geom.hexdigest(), "pintura_sha256": paint.hexdigest()},
        }


def _analisar_stl(path: Path, bico_mm: str = "0.4") -> dict:
    tamanho = path.stat().st_size
    if tamanho < 15:
        raise ErroPreparacao("stl-invalido", "O STL está vazio ou truncado.")
    dados = path.read_bytes()
    eh_binario = False
    n = 0
    if tamanho >= 84:
        n = struct.unpack_from("<I", dados, 80)[0]
        if 84 + 50 * n == tamanho:
            limite_stl = _limites.MAX_TRIANGULOS_STL
            if n > limite_stl:
                raise ErroPreparacao("stl-gigante", f"O STL declara {n} triângulos; o limite é {limite_stl}.")
            eh_binario = True
    if eh_binario:
        h = hashlib.sha256()
        xmin = ymin = zmin = math.inf
        xmax = ymax = zmax = -math.inf
        uniq: set[tuple[int, int, int]] = set()
        coletar = n <= _MAX_TRIANGULOS_MEDICAO
        tris_geo = []
        for i, (nx, ny, nz, ax, ay, az, bx, by, bz, cx, cy, cz, attr) in enumerate(struct.iter_unpack("<12fH", dados[84:])):
            for v in (nx, ny, nz, ax, ay, az, bx, by, bz, cx, cy, cz):
                if not math.isfinite(v):
                    raise ErroPreparacao("stl-nao-finito", f"O triângulo {i + 1} contém coordenadas não finitas (NaN/infinito).")
            for x, y, z in ((ax, ay, az), (bx, by, bz), (cx, cy, cz)):
                xmin, xmax = min(xmin, x), max(xmax, x)
                ymin, ymax = min(ymin, y), max(ymax, y)
                zmin, zmax = min(zmin, z), max(zmax, z)
                uniq.add((round(x * 10000), round(y * 10000), round(z * 10000)))
            if coletar:
                tris_geo.append(((ax, ay, az), (bx, by, bz), (cx, cy, cz)))
            h.update(dados[84 + i * 50:84 + (i + 1) * 50])
        if uniq:
            dim = [round(xmax - xmin, 3), round(ymax - ymin, 3), round(zmax - zmin, 3)]
        else:
            dim = None
        if n == 0:
            raise ErroPreparacao("stl-vazio", "O STL não contém triângulos.")
        caixa_lista = [round(xmin, 3), round(ymin, 3), round(zmin, 3), round(xmax, 3), round(ymax, 3), round(zmax, 3)]
        caixa_dic = {"min": caixa_lista[:3], "max": caixa_lista[3:]}
        if coletar:
            geo = analisar_malha([], tris_geo, bico_mm)
            geo["triangulos"] = n
            avisos_geo = ([_aviso("geometria-nao-medida", "Paredes finas não medidas: " + geo.get("motivo", ""), "aviso")]
                          if not geo.get("disponivel") else [_aviso("parede-fina-estimativa", a, "info") for a in geo.get("avisos", [])])
        else:
            motivo = (f"STL com {n:,} triângulos: acima do limite de {_MAX_TRIANGULOS_MEDICAO:,} para medir "
                      "saliências e paredes finas. As dimensões e o cabimento foram medidos.").replace(",", " ")
            geo = _medicao_rapida_sem_pesada(n, dim, caixa_dic, motivo)
            avisos_geo = [_aviso("analise-pesada-limitada", motivo, "info")]
        geo_saida = {"triangulos": n, "vertices_unicos_aproximados": len(uniq), "dimensoes_mm": dim, "caixa_mm": caixa_lista}
        return {
            "valido": True, "tipo": "stl", "origem_provavel": "STL binário",
            "resumo": f"STL binário válido: {n:,} triângulos, {len(uniq):,} vértices únicos (aproximados).".replace(",", " "),
            "estrutura": {"codificacao": "binaria", "tamanho_bytes": tamanho},
            "geometria": geo_saida,
            "medicoes": geo,
            "pintura": {"atributos": 0, "por_tipo": {}, "presente": False},
            "placas": {"quantidade": 1, "inferida": True, "fonte": "STL não define placas", "itens_build": 1},
            "definicoes": {"presentes": False, "campos": {}, "total_chaves": 0, "metadados_modelo": {}},
            "cores": {"filamentos": [], "correspondencias": [], "limite_delta_e_provisorio": obter_regras()["cor"]["delta_e_maximo"]},
            "gcode_personalizado": {"presente": False, "total": 0, "pausas": 0, "trocas_cor": 0, "trocas_ferramenta": 0, "outros": 0, "itens": []},
            "avisos": [_aviso("stl-sem-cores", "O STL não contém cores nem definições de impressão; serão necessários o bico, os slots e o perfil no slicer.", "info")] + avisos_geo,
            "hashes": {"ficheiro_sha256": hashlib.sha256(dados).hexdigest(), "geometria_sha256": h.hexdigest(), "pintura_sha256": hashlib.sha256(b"").hexdigest()},
        }
    # ASCII: análise conservadora, sem tentar corrigir geometria.
    n = 0
    h = hashlib.sha256()
    xmin = ymin = zmin = math.inf
    xmax = ymax = zmax = -math.inf
    uniq: set[tuple[int, int, int]] = set()
    tris_geo = []
    for tri in leitura.iterar_triangulos_stl(path, ("ascii", 0), _limites.MAX_TRIANGULOS_STL,
                                             exigir_solid=True):
        n += 1
        if n <= _MAX_TRIANGULOS_MEDICAO:
            tris_geo.append(tri)
        elif n == _MAX_TRIANGULOS_MEDICAO + 1:
            tris_geo = []
        for x, y, z in tri:
            xmin, xmax, ymin, ymax, zmin, zmax = min(xmin, x), max(xmax, x), min(ymin, y), max(ymax, y), min(zmin, z), max(zmax, z)
            uniq.add((round(x * 10000), round(y * 10000), round(z * 10000)))
            h.update(struct.pack("<3d", x, y, z))
    coletar = n <= _MAX_TRIANGULOS_MEDICAO
    dim_ascii = [round(xmax - xmin, 3), round(ymax - ymin, 3), round(zmax - zmin, 3)] if n else None
    caixa_ascii = {"min": [round(xmin, 3), round(ymin, 3), round(zmin, 3)], "max": [round(xmax, 3), round(ymax, 3), round(zmax, 3)]}
    if coletar:
        geo = analisar_malha([], tris_geo, bico_mm)
        geo["triangulos"] = n
        avisos_geo = ([_aviso("geometria-nao-medida", "Paredes finas não medidas: " + geo.get("motivo", ""), "aviso")]
                      if not geo.get("disponivel") else [_aviso("parede-fina-estimativa", a, "info") for a in geo.get("avisos", [])])
    else:
        motivo = (f"STL com {n:,} triângulos: acima do limite de {_MAX_TRIANGULOS_MEDICAO:,} para medir "
                  "saliências e paredes finas. As dimensões e o cabimento foram medidos.").replace(",", " ")
        geo = _medicao_rapida_sem_pesada(n, dim_ascii, caixa_ascii, motivo)
        avisos_geo = [_aviso("analise-pesada-limitada", motivo, "info")]
    return {
        "valido": True, "tipo": "stl", "origem_provavel": "STL ASCII",
        "resumo": f"STL ASCII válido: {n:,} triângulos, {len(uniq):,} vértices únicos (aproximados).".replace(",", " "),
        "estrutura": {"codificacao": "ascii", "tamanho_bytes": tamanho},
            "geometria": {"triangulos": n, "vertices_unicos_aproximados": len(uniq), "dimensoes_mm": [round(xmax - xmin, 3), round(ymax - ymin, 3), round(zmax - zmin, 3)]},
            "medicoes": geo,
        "pintura": {"atributos": 0, "por_tipo": {}, "presente": False},
        "placas": {"quantidade": 1, "inferida": True, "fonte": "STL não define placas", "itens_build": 1},
        "definicoes": {"presentes": False, "campos": {}, "total_chaves": 0, "metadados_modelo": {}},
        "cores": {"filamentos": [], "correspondencias": [], "limite_delta_e_provisorio": obter_regras()["cor"]["delta_e_maximo"]},
        "gcode_personalizado": {"presente": False, "total": 0, "pausas": 0, "trocas_cor": 0, "trocas_ferramenta": 0, "outros": 0, "itens": []},
        "avisos": [_aviso("stl-sem-cores", "O STL não contém cores nem definições de impressão; serão necessários o bico, os slots e o perfil no slicer.", "info")] + avisos_geo,
        "hashes": {"ficheiro_sha256": _hash_ficheiro(path), "geometria_sha256": h.hexdigest(), "pintura_sha256": hashlib.sha256(b"").hexdigest()},
    }


def analisar(caminho: str, slots: list | None = None, bico: str = "0.4", objetivo: str = "funcional",
             perfil_dir: str | None = None, impressora: str | None = None,
             tipo_peca: str | None = None, nota_utilizador: str | None = None) -> dict:
    if not caminho:
        raise ErroPreparacao("caminho-vazio", "Não foi indicado nenhum ficheiro.")
    path = Path(caminho)
    try:
        st = path.stat()
    except OSError as e:
        raise ErroPreparacao("ficheiro-inexistente", f"Não foi possível abrir o ficheiro: {caminho}") from e
    if not path.is_file():
        raise ErroPreparacao("nao-e-ficheiro", "O caminho indicado não é um ficheiro.")
    if st.st_size == 0:
        raise ErroPreparacao("ficheiro-vazio", "O ficheiro está vazio.")
    if st.st_size > MAX_FICHEIRO:
        raise ErroPreparacao("ficheiro-gigante", f"O ficheiro tem {st.st_size} bytes e excede o limite de {MAX_FICHEIRO} bytes.")
    ext = path.suffix.lower()
    bico = str(bico or "0.4").replace(",", ".")
    from .impressoras import IMPRESSORA_PADRAO, base_slicer, rotulo
    base_imp = base_slicer(impressora) or IMPRESSORA_PADRAO
    if ext == ".3mf":
        r = _analisar_3mf(path, slots, bico)
    elif ext == ".stl":
        r = _analisar_stl(path, bico)
    else:
        raise ErroPreparacao("extensao-nao-suportada", "Só são aceites ficheiros .3mf e .stl na Fase 1.")
    objetivo = str(objetivo or "funcional")
    slots_norm = _normalizar_slots(slots)
    if ext == ".stl":
        from .recomendacoes import recommend_stl
        rec = recommend_stl(bico, objetivo, slots_norm, perfil_dir, impressora=base_imp,
                            tipo_peca=tipo_peca, nota_utilizador=nota_utilizador,
                            metricas=r.get("medicoes"))
        r["recomendacoes_stl"] = rec
        for a in rec.get("avisos", []):
            r["avisos"].append(a)
        if not rec.get("disponivel"):
            r["avisos"].append(_aviso(rec.get("codigo", "recomendacao-indisponivel"), rec.get("motivo", "Sem recomendação para STL."), "aviso" if rec.get("codigo") == "plaper-025-bloqueado" else "info"))
    from .recomendacoes import bloqueios_025_por_usos
    if ext == ".3mf":
        usos_025 = []
        for c in r.get("cores", {}).get("correspondencias", []):
            if c.get("slot") is None:
                continue
            slot_i = int(c["slot"])
            slot_obj = next((s for s in slots_norm if int(s.get("indice", 0)) == slot_i), {})
            usos_025.append({"slot": slot_i, "material": c.get("material_declarado") or slot_obj.get("material", ""),
                             "marca": slot_obj.get("marca", ""), "cor": slot_obj.get("cor", ""),
                             "nome": slot_obj.get("nome", "")})
        if not usos_025:
            # Sem paleta/cores reconhecidas, não há como saber que slots serão
            # usados: bloquear qualquer PLA+/PETG 0.25 é a opção conservadora.
            usos_025 = [{"slot": s.get("indice"), "material": s.get("material", ""), "marca": s.get("marca", ""),
                         "cor": s.get("cor", ""), "nome": s.get("nome", "")}
                        for s in slots_norm if str(s.get("material", "")).upper() in ("PLA+", "PETG")]
        bloqueios = bloqueios_025_por_usos(bico, usos_025, impressora=base_imp)
    else:
        slot_stl = next((s for s in slots_norm if str(s.get("material", "")).strip().upper() in ("PLA", "PLA+", "PETG")), None)
        uso_stl = ({"slot": slot_stl.get("indice"), "material": slot_stl.get("material", ""),
                    "marca": slot_stl.get("marca", ""), "cor": slot_stl.get("cor", ""),
                    "nome": slot_stl.get("nome", "")} if slot_stl else None)
        bloqueios = bloqueios_025_por_usos(bico, [uso_stl] if uso_stl else [], impressora=base_imp)
    return {
        "schema": 1, "motor": VERSAO, "analisado_em": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "ficheiro": {"nome": path.name, "tamanho_bytes": st.st_size},
        "configuracao_pedida": {"bico_mm": bico, "objetivo": objetivo,
                                 "impressora": base_imp, "impressora_rotulo": rotulo(base_imp)},
        "slots_usados": slots_norm,
        "bloqueios": bloqueios,
        "sugestao_tipo": _sugerir_tipo(r, tipo_peca),
        **r,
    }


def _sugerir_tipo(rep: dict, tipo_peca=None) -> dict:
    """Sugestão geométrica do tipo provável (informativa; nunca altera ``auto``)."""
    try:
        from .tipos_peca import ler_tipo_peca, sugerir_tipo_provavel

        geo = rep.get("geometria") if isinstance(rep.get("geometria"), dict) else {}
        m = rep.get("medicoes") if isinstance(rep.get("medicoes"), dict) else {}
        sug = sugerir_tipo_provavel(
            m, componentes=geo.get("objetos"), objetos=geo.get("componentes"),
        )
        # Só se mostra como aviso no modo automático: uma escolha explícita do
        # utilizador nunca é substituída nem aconselhada a mudar por heurística.
        if sug.get("tipo_provavel") and ler_tipo_peca(tipo_peca) == "auto":
            exp = sug.get("explicacao") or {}
            aviso = _aviso(
                "tipo-provavel-sugerido",
                exp.get("o_que", "Tipo provável (sugestão)."),
                "info",
            )
            aviso["explicacao"] = exp
            aviso["tipo_provavel"] = sug["tipo_provavel"]
            aviso["confianca"] = sug.get("confianca")
            rep.setdefault("avisos", []).append(aviso)
        rep["sugestao_tipo"] = sug
        rep.setdefault("sugestao_tipo", sug)
        return sug
    except Exception:
        from .tipos_peca import explicacao_sugestao_tipo

        return {"disponivel": False, "tipo": None, "tipo_provavel": None,
                "confianca": "indeterminada", "motivo": explicacao_sugestao_tipo(None)["porque"],
                "explicacao": explicacao_sugestao_tipo(None), "metricas": {}}
