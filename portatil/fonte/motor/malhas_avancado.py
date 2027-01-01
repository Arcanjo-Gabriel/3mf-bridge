"""Simplificação, reparação segura de malhas e reorganização por cor (v0.9.0 Fase 3).

Tudo em Python puro, determinístico e sem dependências externas (o runtime
empacotado só traz a biblioteca padrão). Nunca altera o ficheiro original:
qualquer operação escreve apenas numa cópia de trabalho nova.

Simplificação
-------------
Colapso de arestas com erro quadrático (QEM, estilo Garland-Heckbert): cada
vértice tem uma quadric 4x4 somada das faces vizinhas; o colapso mais barato é
escolhido por uma fila de prioridade com desempate determinístico (índices).
Só se aceita um colapso que não crie faces degeneradas, não inverta normais
além de 60° e não parta a topologia (condição de link). Os níveis são
"alta" (mantém mais detalhe), "equilibrada" e "leve" (ficheiro mais pequeno).
Depois valida-se a malha resultante e o volume: se o volume sair da janela
esperada ou a malha deixar de ser fechada/manifold, a operação é recusada e
nada é escrito.

Reparação
---------
 - remove faces degeneradas (área nula ou índices repetidos) e vértices soltos;
 - corrige orientação inconsistente entre vizinhos (BFS) e normais invertidas
   (volume assinado negativo → inverte todas as faces);
 - fecha furos simples (ciclos de fronteira com 3 a 64 arestas), triangulando
   o buraco com o ``earcut`` já incluído no projeto e orientando as faces novas
   como as vizinhas;
 - se a malha já estiver limpa, não há modificação: devolve ``limpa=True`` com
   aviso claro; se a reparação não resultar numa malha válida, recusa.

Reorganização de tabuleiros por cor
-----------------------------------
Lê o modelo principal (build itens e transformações), o
``Metadata/model_settings.config`` (objetos, ``extruder`` e placas) e o
``Metadata/project_settings.config`` (paleta ``filament_colour`` e área útil).
Agrupa os itens de build por cor (índice de extrusor), distribui-os em
tabuleiros de uma só cor (um ou mais por cor, se não couber num só), dentro
da mesa configurada e com espaçamento seguro entre peças. Reescreve só a
tradução X/Y dos itens de build e as placas; o resto do 3MF (geometria,
pintura, G-code, perfis) fica byte a byte igual. O original nunca é escrito.
"""

from __future__ import annotations

import heapq
import io
import json
import math
import os
import re
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

from . import leitura
from .erros import ErroPreparacao
from .malha import Malha, normalizar, validar_malha, volume_assinado

NIVEIS_SIMPLIFICACAO = {
    "alta": {"rotulo": "Alta", "alvo": 0.60, "descricao": "Mantém mais detalhe; ficheiro maior."},
    "equilibrada": {"rotulo": "Equilibrada", "alvo": 0.35, "descricao": "Equilíbrio entre detalhe e tamanho."},
    "leve": {"rotulo": "Leve", "alvo": 0.15, "descricao": "Ficheiro mais pequeno; menos detalhe."},
}
_EPS_AREA = 1e-12
_MAX_TRIANGULOS_SIMPLIFICAR = 400_000
_MAX_TRIANGULOS_REPARAR = 400_000
_COS_NORMAL_MIN = 0.5  # 60 graus
SEPARACAO_SEGURA_MM = 8.0
MARGEM_MESA_MM = 10.0


# ---------------------------------------------------------------------------
# utilidades
# ---------------------------------------------------------------------------

def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _norm(a):
    return math.sqrt(_dot(a, a))


def _normal_tri(p0, p1, p2):
    n = _cross(_sub(p1, p0), _sub(p2, p0))
    comp = _norm(n)
    return ((n[0] / comp, n[1] / comp, n[2] / comp) if comp > 1e-15 else (0.0, 0.0, 0.0), comp)


def _area_tri(p0, p1, p2) -> float:
    return 0.5 * _norm(_cross(_sub(p1, p0), _sub(p2, p0)))


def estado_malha(malha: Malha) -> dict:
    """Resumo leve de uma malha (para antes/depois)."""
    vol = volume_assinado(malha)
    return {"vertices": len(malha.vertices), "triangulos": len(malha.triangulos),
            "volume_mm3": round(abs(vol), 3), "volume_assinado_mm3": round(vol, 3)}


def _problemas(malha: Malha) -> dict:
    tris = malha.triangulos
    verts = malha.vertices
    degeneradas = 0
    usados = set()
    arestas: dict[tuple[int, int], int] = {}
    for tri in tris:
        if len(set(tri)) != 3 or min(tri) < 0 or max(tri) >= len(verts):
            degeneradas += 1
            continue
        usados.update(tri)
        if _area_tri(verts[tri[0]], verts[tri[1]], verts[tri[2]]) <= _EPS_AREA:
            degeneradas += 1
        a, b, c = tri
        for u, w in ((a, b), (b, c), (c, a)):
            key = (u, w) if u < w else (w, u)
            arestas[key] = arestas.get(key, 0) + 1
    vol = volume_assinado(malha)
    return {
        "degeneradas": degeneradas,
        "arestas_abertas": sum(1 for n in arestas.values() if n == 1),
        "arestas_nao_manifold": sum(1 for n in arestas.values() if n > 2),
        "vertices_soltos": len(verts) - len(usados),
        "orientacao_invertida": vol < -1e-6,
        "volume_mm3": round(abs(vol), 3),
    }


# ---------------------------------------------------------------------------
# simplificação (QEM)
# ---------------------------------------------------------------------------

def _quadric_face(p0, p1, p2, area):
    n, _ = _normal_tri(p0, p1, p2)
    a, b, c = n
    d = -(a * p0[0] + b * p0[1] + c * p0[2])
    w = max(area, 1e-12)
    return (a * a * w, a * b * w, a * c * w, a * d * w,
            b * b * w, b * c * w, b * d * w,
            c * c * w, c * d * w, d * d * w)


def _q_soma(q1, q2):
    return tuple(x + y for x, y in zip(q1, q2))


def _q_erro(q, p) -> float:
    x, y, z = p
    return (q[0] * x * x + 2 * q[1] * x * y + 2 * q[2] * x * z + 2 * q[3] * x
            + q[4] * y * y + 2 * q[5] * y * z + 2 * q[6] * y
            + q[7] * z * z + 2 * q[8] * z + q[9])


def _resolver_3x3(m, b1, b2, b3):
    a11, a12, a13, a21, a22, a23, a31, a32, a33 = m
    det = (a11 * (a22 * a33 - a23 * a32) - a12 * (a21 * a33 - a23 * a31) + a13 * (a21 * a32 - a22 * a31))
    if abs(det) < 1e-18:
        return None
    d1 = (b1 * (a22 * a33 - a23 * a32) - a12 * (b2 * a33 - a23 * b3) + a13 * (b2 * a32 - a22 * b3))
    d2 = (a11 * (b2 * a33 - a23 * b3) - b1 * (a21 * a33 - a23 * a31) + a13 * (a21 * b3 - b2 * a31))
    d3 = (a11 * (a22 * b3 - b2 * a32) - a12 * (a21 * b3 - b2 * a31) + b1 * (a21 * a32 - a22 * a31))
    return (d1 / det, d2 / det, d3 / det)


def _posicao_otima(q, p_u, p_v):
    m = _resolver_3x3((q[0], q[1], q[2], q[1], q[4], q[5], q[2], q[5], q[7]), -q[3], -q[6], -q[8])
    if m is None:
        return ((p_u[0] + p_v[0]) / 2.0, (p_u[1] + p_v[1]) / 2.0, (p_u[2] + p_v[2]) / 2.0)
    mx = max(abs(p_u[0] - p_v[0]), abs(p_u[1] - p_v[1]), abs(p_u[2] - p_v[2]), 1.0)
    if (abs(m[0] - p_u[0]) > 2 * mx or abs(m[1] - p_u[1]) > 2 * mx or abs(m[2] - p_u[2]) > 2 * mx):
        return ((p_u[0] + p_v[0]) / 2.0, (p_u[1] + p_v[1]) / 2.0, (p_u[2] + p_v[2]) / 2.0)
    return m


def _colapso_valido(verts, tris, faces_de, u, v, p_novo) -> bool:
    comuns = faces_de[u] & faces_de[v]
    if len(comuns) > 2:
        return False
    viz_u = set()
    for fi in faces_de[u]:
        viz_u.update(tris[fi])
    viz_v = set()
    for fi in faces_de[v]:
        viz_v.update(tris[fi])
    viz_u.discard(u); viz_u.discard(v)
    viz_v.discard(u); viz_v.discard(v)
    comuns_v = viz_u & viz_v
    vertices_comuns_faces = set()
    for fi in comuns:
        vertices_comuns_faces.update(tris[fi])
    vertices_comuns_faces.discard(u); vertices_comuns_faces.discard(v)
    if comuns_v != vertices_comuns_faces:
        return False
    for fi in faces_de[u] - comuns:
        a, b, c = tris[fi]
        n_ant, comp_ant = _normal_tri(verts[a], verts[b], verts[c])
        if comp_ant <= 1e-15:
            return False
        p_a = p_novo if a == u else verts[a]
        p_b = p_novo if b == u else verts[b]
        p_c = p_novo if c == u else verts[c]
        n_nov, comp_nov = _normal_tri(p_a, p_b, p_c)
        if comp_nov <= 1e-15:
            return False
        if _dot(n_ant, n_nov) < _COS_NORMAL_MIN:
            return False
    return True


def _simplificar_qem(malha: Malha, alvo: int) -> Malha:
    verts = [tuple(float(c) for c in v) for v in malha.vertices]
    tris = [tuple(t) for t in malha.triangulos]
    if alvo >= len(tris):
        return malha
    faces_de: dict[int, set[int]] = {i: set() for i in range(len(verts))}
    for fi, (a, b, c) in enumerate(tris):
        faces_de[a].add(fi); faces_de[b].add(fi); faces_de[c].add(fi)
    quad = [(0.0,) * 10 for _ in range(len(verts))]
    for fi, (a, b, c) in enumerate(tris):
        area = _area_tri(verts[a], verts[b], verts[c])
        q = _quadric_face(verts[a], verts[b], verts[c], area)
        quad[a] = _q_soma(quad[a], q); quad[b] = _q_soma(quad[b], q); quad[c] = _q_soma(quad[c], q)
    ativo = [True] * len(verts)
    versao = [0] * len(verts)
    heap: list = []

    def custo(u, v):
        q = _q_soma(quad[u], quad[v])
        p = _posicao_otima(q, verts[u], verts[v])
        return max(0.0, _q_erro(q, p)), p

    for a, b, c in tris:
        for u, v in ((a, b), (b, c), (c, a)):
            if u < v:
                cst, _p = custo(u, v)
                heapq.heappush(heap, (cst, u, v, versao[u], versao[v]))
    removidas: set[int] = set()
    while heap and (len(tris) - len(removidas)) > alvo:
        _cst, u, v, vu, vv = heapq.heappop(heap)
        if not ativo[u] or not ativo[v] or versao[u] != vu or versao[v] != vv:
            continue
        if not (faces_de[u] & faces_de[v]):
            continue
        q = _q_soma(quad[u], quad[v])
        _cst2, p_novo = custo(u, v)
        if not _colapso_valido(verts, tris, faces_de, u, v, p_novo):
            continue
        comuns = faces_de[u] & faces_de[v]
        for fi in comuns:
            removidas.add(fi)
            a, b, c = tris[fi]
            for x in (a, b, c):
                faces_de[x].discard(fi)
        for fi in list(faces_de[u]):
            if fi in removidas:
                continue
            a, b, c = tris[fi]
            tris[fi] = tuple(v if x == u else x for x in (a, b, c))
            faces_de[v].add(fi)
        ativo[u] = False
        versao[u] += 1
        versao[v] += 1
        quad[v] = q
        verts[v] = p_novo
        faces_de[u] = set()
        viz = set()
        for fi in faces_de[v]:
            viz.update(tris[fi])
        viz.discard(v)
        for w in sorted(viz):
            if not ativo[w]:
                continue
            a, b = (v, w) if v < w else (w, v)
            if not (faces_de[a] & faces_de[b]):
                continue
            cst2, _ = custo(a, b)
            heapq.heappush(heap, (cst2, a, b, versao[a], versao[b]))
    novas_tris = [tris[i] for i in range(len(tris)) if i not in removidas]
    mapa = {i: k for k, i in enumerate(i for i in range(len(verts)) if ativo[i])}
    novas_tris = [(mapa[a], mapa[b], mapa[c]) for a, b, c in novas_tris
                  if a in mapa and b in mapa and c in mapa and len({a, b, c}) == 3]
    novos_verts = [verts[i] for i in range(len(verts)) if ativo[i]]
    return normalizar(novos_verts, novas_tris)


def simplificar_malha(malha: Malha, nivel: str) -> tuple[Malha | None, dict]:
    """Simplifica por QEM mantendo topologia e volume.

    Devolve ``(nova_malha, relatorio)``. Se a malha não for fechada/manifold,
    ou o volume se afastar do esperado, devolve ``(None, relatorio)`` com
    ``motivo`` (nada é alterado).
    """
    nivel = str(nivel or "").strip().lower()
    if nivel not in NIVEIS_SIMPLIFICACAO:
        raise ErroPreparacao("simplificacao-invalida", "Nível de simplificação desconhecido. Usa Alta, Equilibrada ou Leve.")
    # Soldar vértices duplicados (comum em 3MF exportados) antes de validar.
    malha = normalizar(malha.vertices, malha.triangulos)
    n0 = len(malha.triangulos)
    rel = {"nivel": nivel, "rotulo": NIVEIS_SIMPLIFICACAO[nivel]["rotulo"],
           "triangulos_antes": n0, "triangulos_depois": n0, "vertices_antes": len(malha.vertices)}
    if n0 > _MAX_TRIANGULOS_SIMPLIFICAR:
        rel["motivo"] = f"A malha tem {n0} triângulos, acima do limite de simplificação de {_MAX_TRIANGULOS_SIMPLIFICAR}."
        return None, rel
    val = validar_malha(malha)
    if not val.get("valida"):
        rel["motivo"] = ("A malha não é fechada e manifold por arestas/vertices; a simplificação só é feita em malhas válidas. "
                         + " ".join(val.get("erros") or [])[:240])
        return None, rel
    alvo = max(12, int(round(n0 * NIVEIS_SIMPLIFICACAO[nivel]["alvo"])))
    if alvo >= n0:
        rel["motivo"] = "A malha já é demasiado pequena para simplificar neste nível."
        return None, rel
    vol_antes = abs(volume_assinado(malha))
    try:
        nova = _simplificar_qem(malha, alvo)
    except Exception:
        rel["motivo"] = "A simplificação falhou; a malha original fica intacta."
        return None, rel
    n1 = len(nova.triangulos)
    rel["triangulos_depois"] = n1
    rel["vertices_depois"] = len(nova.vertices)
    if n1 >= n0 * 0.98:
        rel["motivo"] = "Não foi possível reduzir triângulos com segurança neste nível (a malha já está próxima do mínimo)."
        return None, rel
    val2 = validar_malha(nova)
    if not val2.get("valida"):
        rel["motivo"] = ("A malha simplificada deixou de ser válida; a operação foi abortada e o original fica intacto. "
                         + " ".join(val2.get("erros") or [])[:240])
        return None, rel
    vol_depois = abs(volume_assinado(nova))
    rel["volume_antes_mm3"] = round(vol_antes, 3)
    rel["volume_depois_mm3"] = round(vol_depois, 3)
    if vol_antes > 1e-9:
        ratio = vol_depois / vol_antes
        rel["volume_ratio"] = round(ratio, 4)
        if ratio < 0.95 or ratio > 1.05:
            rel["motivo"] = (f"A simplificação degradou o volume de forma inesperada ({ratio:.3f}); a operação foi abortada "
                             "e a geometria original fica intacta.")
            return None, rel
    rel["ok"] = True
    rel["reducao_percent"] = round(100.0 * (1 - n1 / n0), 1) if n0 else 0.0
    return nova, rel


# ---------------------------------------------------------------------------
# reparação segura
# ---------------------------------------------------------------------------

def _arestas_dirigidas(tris):
    mapa: dict[tuple[int, int], list[tuple[int, int, int]]] = {}
    for fi, (a, b, c) in enumerate(tris):
        for u, w in ((a, b), (b, c), (c, a)):
            key = (u, w) if u < w else (w, u)
            mapa.setdefault(key, []).append((fi, u, w))
    return mapa


def _corrigir_orientacao(tris):
    if not tris:
        return tris, 0
    tris = [tuple(t) for t in tris]
    pares = _arestas_dirigidas(tris)
    viz: list[list[int]] = [[] for _ in tris]
    for key, lst in pares.items():
        if len(lst) != 2:
            continue
        (f1, u1, v1), (f2, u2, v2) = lst
        if u1 == v2 and v1 == u2:
            continue
        viz[f1].append(f2)
        viz[f2].append(f1)
    visto = [False] * len(tris)
    virar = [False] * len(tris)
    for s in range(len(tris)):
        if visto[s]:
            continue
        visto[s] = True
        fila = [s]
        while fila:
            f = fila.pop()
            for g in viz[f]:
                if not visto[g]:
                    visto[g] = True
                    virar[g] = not virar[f]
                    fila.append(g)
    corrigidas = 0
    for fi, v in enumerate(virar):
        if v:
            a, b, c = tris[fi]
            tris[fi] = (a, c, b)
            corrigidas += 1
    return tris, corrigidas


def _loops_fronteira(tris):
    mapa = _arestas_dirigidas(tris)
    depois: dict[int, list[int]] = {}
    for key, lst in mapa.items():
        if len(lst) == 1:
            _fi, u, v = lst[0]
            depois.setdefault(v, []).append(u)
    usados: set[tuple[int, int]] = set()
    loops = []
    for u in sorted(depois):
        for v0 in depois[u]:
            if (u, v0) in usados:
                continue
            loop = [u]
            a, b = u, v0
            ok = False
            while True:
                usados.add((a, b))
                if b == u:
                    ok = True
                    break
                if b in loop or b not in depois:
                    break
                loop.append(b)
                cand = [x for x in depois[b] if (b, x) not in usados]
                if not cand:
                    break
                a, b = b, cand[0]
            if ok and 3 <= len(loop) <= 64:
                loops.append(loop)
    return loops


def _normal_media(tris, verts, faces_idx):
    sx = sy = sz = 0.0
    for fi in faces_idx:
        a, b, c = tris[fi]
        n, comp = _normal_tri(verts[a], verts[b], verts[c])
        sx += n[0] * comp; sy += n[1] * comp; sz += n[2] * comp
    comp = math.sqrt(sx * sx + sy * sy + sz * sz)
    if comp < 1e-15:
        return (0.0, 0.0, 1.0)
    return (sx / comp, sy / comp, sz / comp)


def _soldar_vertices(malha: Malha) -> Malha:
    """Solda vértices por coordenada preservando faces (mesmo degeneradas)."""
    mapa: dict[tuple[float, float, float], int] = {}
    verts: list[tuple[float, float, float]] = []
    remap: list[int] = []
    for v in malha.vertices:
        k = (round(float(v[0]), 5), round(float(v[1]), 5), round(float(v[2]), 5))
        i = mapa.get(k)
        if i is None:
            i = len(verts)
            mapa[k] = i
            verts.append((float(v[0]), float(v[1]), float(v[2])))
        remap.append(i)
    tris = []
    for tri in malha.triangulos:
        a, b, c = tri
        if 0 <= a < len(remap) and 0 <= b < len(remap) and 0 <= c < len(remap):
            tris.append((remap[a], remap[b], remap[c]))
        else:
            tris.append(tuple(tri))
    return Malha(verts, tris)


def reparar_malha(malha: Malha) -> tuple[Malha | None, dict]:
    """Repara faces degeneradas, orientação e furos simples; falha fechado."""
    malha = _soldar_vertices(malha)
    rel: dict = {"limpa": False, "triangulos_antes": len(malha.triangulos), "vertices_antes": len(malha.vertices)}
    if len(malha.triangulos) > _MAX_TRIANGULOS_REPARAR:
        rel["motivo"] = f"A malha tem {len(malha.triangulos)} triângulos, acima do limite de reparação de {_MAX_TRIANGULOS_REPARAR}."
        return None, rel
    problemas = _problemas(malha)
    rel["problemas_antes"] = problemas
    limpa = (problemas["degeneradas"] == 0 and problemas["arestas_abertas"] == 0
             and problemas["arestas_nao_manifold"] == 0 and problemas["vertices_soltos"] == 0
             and not problemas["orientacao_invertida"])
    if limpa and validar_malha(malha).get("valida"):
        rel["limpa"] = True
        rel["motivo"] = "A malha já está limpa: não há faces degeneradas, furos simples nem normais invertidas. Nada foi alterado."
        return None, rel
    verts = [tuple(float(c) for c in v) for v in malha.vertices]
    tris: list[tuple[int, int, int]] = []
    degeneradas = 0
    vistos: set[tuple[int, int, int]] = set()
    for tri in malha.triangulos:
        a, b, c = tri
        if len({a, b, c}) != 3 or max(a, b, c) >= len(verts) or min(a, b, c) < 0:
            degeneradas += 1
            continue
        if _area_tri(verts[a], verts[b], verts[c]) <= _EPS_AREA:
            degeneradas += 1
            continue
        chave = tuple(sorted((a, b, c)))
        if chave in vistos:
            degeneradas += 1
            continue
        vistos.add(chave)
        tris.append((a, b, c))
    rel["degeneradas_removidas"] = degeneradas
    if not tris:
        rel["motivo"] = "A malha não tem faces utilizáveis depois de remover as degeneradas."
        return None, rel
    volume_inicial = volume_assinado(Malha(verts, tris))
    tris, corrigidas = _corrigir_orientacao(tris)
    rel["orientacoes_corrigidas"] = corrigidas
    invertida = volume_inicial < -1e-6
    if invertida:
        tris = [(a, c, b) for a, b, c in tris]
    rel["normal_invertida_corrigida"] = bool(invertida)
    from .earcut import triangulate_loops
    furos = 0
    tris_novas = 0
    for _ciclo in range(64):
        loops = _loops_fronteira(tris)
        if not loops:
            break
        alterou = False
        mapa = _arestas_dirigidas(tris)
        for loop in loops:
            faces_adj = []
            for i in range(len(loop)):
                u, v = loop[i], loop[(i + 1) % len(loop)]
                key = (u, v) if u < v else (v, u)
                lst = mapa.get(key) or []
                if len(lst) == 1:
                    faces_adj.append(lst[0][0])
            if not faces_adj:
                continue
            n_media = _normal_media(tris, verts, faces_adj)
            ref = (1.0, 0.0, 0.0) if abs(n_media[0]) < 0.9 else (0.0, 1.0, 0.0)
            e1 = _cross(n_media, ref)
            comp = _norm(e1)
            if comp < 1e-12:
                continue
            e1 = (e1[0] / comp, e1[1] / comp, e1[2] / comp)
            e2 = _cross(n_media, e1)
            poly = [(_dot(verts[v], e1), _dot(verts[v], e2)) for v in loop]
            try:
                tri_idx = triangulate_loops(poly, ())
            except Exception:
                continue
            if not tri_idx:
                continue
            for a, b, c in tri_idx:
                if len({a, b, c}) != 3:
                    continue
                ia, ib, ic = loop[a], loop[b], loop[c]
                n_tri, comp_n = _normal_tri(verts[ia], verts[ib], verts[ic])
                if comp_n <= 1e-14:
                    continue
                if _dot(n_tri, n_media) < 0:
                    ib, ic = ic, ib
                tris.append((ia, ib, ic))
                tris_novas += 1
            furos += 1
            alterou = True
            break
        if not alterou:
            break
    rel["furos_preenchidos"] = furos
    rel["triangulos_adicionados"] = tris_novas
    nova = normalizar(verts, tris)
    val = validar_malha(nova)
    rel["triangulos_depois"] = len(nova.triangulos)
    rel["vertices_depois"] = len(nova.vertices)
    rel["volume_depois_mm3"] = round(abs(volume_assinado(nova)), 3)
    if not val.get("valida"):
        rel["motivo"] = ("A reparação não conseguiu deixar a malha válida; nada foi alterado. "
                         + " ".join(val.get("erros") or [])[:240])
        return None, rel
    if furos == 0 and degeneradas == 0 and corrigidas == 0 and not invertida:
        rel["limpa"] = True
        rel["motivo"] = "A malha já está limpa: nada foi alterado."
        return None, rel
    rel["ok"] = True
    return nova, rel


# ---------------------------------------------------------------------------
# 3MF simples (um objeto/malha direta)
# ---------------------------------------------------------------------------

def _local(tag: str) -> str:
    return tag.split("}", 1)[-1] if "}" in tag else tag


def malha_de_3mf_simples(membros, membro_modelo: str) -> Malha:
    dados = next((d for info, d in membros if info.filename == membro_modelo), None)
    if dados is None:
        raise ErroPreparacao("3mf-sem-modelo", "O 3MF não contém o modelo principal.")
    raiz = leitura.validar_xml(dados, membro_modelo)
    verts, tris = [], []
    for elem in raiz.iter():
        if _local(elem.tag) == "vertex":
            verts.append((float(elem.attrib["x"]), float(elem.attrib["y"]), float(elem.attrib["z"])))
        elif _local(elem.tag) == "triangle":
            tris.append((int(elem.attrib["v1"]), int(elem.attrib["v2"]), int(elem.attrib["v3"])))
    if not verts or not tris:
        raise ErroPreparacao("3mf-sem-malha", "O 3MF não tem malha com vértices e triângulos.")
    return Malha(verts, tris)


def reescrever_malha_3mf_simples(membros, membro_modelo: str, malha: Malha):
    """Substitui só a malha do modelo principal por ``malha`` (resto igual)."""
    indice = next((i for i, (info, _d) in enumerate(membros) if info.filename == membro_modelo), None)
    if indice is None:
        raise ErroPreparacao("3mf-sem-modelo", "O 3MF não contém o modelo principal.")
    info, dados = membros[indice]
    raiz = leitura.validar_xml(dados, membro_modelo)
    sec_verts = next((e for e in raiz.iter() if _local(e.tag) == "vertices"), None)
    sec_tris = next((e for e in raiz.iter() if _local(e.tag) == "triangles"), None)
    if sec_verts is None or sec_tris is None:
        raise ErroPreparacao("3mf-sem-malha", "O 3MF não tem as secções <vertices>/<triangles>.")
    ns = raiz.tag.split("}", 1)[0][1:] if "}" in raiz.tag else ""
    prefixo = ("{" + ns + "}") if ns else ""
    for filho in list(sec_verts):
        sec_verts.remove(filho)
    for filho in list(sec_tris):
        sec_tris.remove(filho)
    for x, y, z in malha.vertices:
        ET.SubElement(sec_verts, prefixo + "vertex", {"x": f"{x:.9g}", "y": f"{y:.9g}", "z": f"{z:.9g}"})
    for a, b, c in malha.triangulos:
        ET.SubElement(sec_tris, prefixo + "triangle", {"v1": str(a), "v2": str(b), "v3": str(c)})
    if ns:
        ET.register_namespace("", ns)
    xml = ET.tostring(raiz, encoding="utf-8", xml_declaration=True)
    novos = list(membros)
    novos[indice] = (info, xml)
    return novos


# ---------------------------------------------------------------------------
# reorganização de tabuleiros por cor
# ---------------------------------------------------------------------------

def _mat_3mf(texto: str | None) -> tuple[float, ...]:
    if not texto:
        return (1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0)
    v = [float(x) for x in str(texto).replace(",", " ").split()]
    if len(v) != 12:
        raise ValueError("matriz 3MF inválida")
    return (v[0], v[1], v[2], 0.0, v[3], v[4], v[5], 0.0, v[6], v[7], v[8], 0.0, v[9], v[10], v[11], 1.0)


def _mat_mul(a: tuple[float, ...], b: tuple[float, ...]) -> tuple[float, ...]:
    return tuple(sum(a[i * 4 + k] * b[k * 4 + j] for k in range(4)) for i in range(4) for j in range(4))


def _ponto_mat(p, m):
    x, y, z = p
    return (x * m[0] + y * m[4] + z * m[8] + m[12],
            x * m[1] + y * m[5] + z * m[9] + m[13],
            x * m[2] + y * m[6] + z * m[10] + m[14])


def _translation(m):
    return (m[12], m[13], m[14])


def _com_translation(m, x, y, z):
    n = list(m)
    n[12], n[13], n[14] = x, y, z
    return tuple(n)


def _ler_modelos(z: zipfile.ZipFile, membros_info: dict[str, zipfile.ZipInfo]):
    """Lê todos os .model: objetos (malhas/components) e build itens."""
    objetos: dict[tuple[str, str], dict] = {}
    builds: dict[str, list[tuple[str, tuple]]] = {}
    modelos = [n for n in sorted(membros_info) if n.lower().endswith(".model") and not n.startswith("_rels/")]
    for membro in modelos:
        try:
            raiz = leitura.ler_xml_membro(z, membros_info[membro])
        except ErroPreparacao:
            continue
        for obj in (e for e in raiz.iter() if _local(e.tag) == "object"):
            oid = str(obj.get("id") or "")
            rec = {"vertices": [], "componentes": []}
            for filho in obj:
                ln = _local(filho.tag)
                if ln == "mesh":
                    for parte in filho:
                        pl = _local(parte.tag)
                        if pl == "vertices":
                            for v in parte:
                                if _local(v.tag) == "vertex":
                                    try:
                                        rec["vertices"].append((float(v.get("x")), float(v.get("y")), float(v.get("z"))))
                                    except (TypeError, ValueError):
                                        pass
                        elif pl == "triangles":
                            for t in parte:
                                if _local(t.tag) != "triangle":
                                    continue
                                try:
                                    rec.setdefault("triangulos", []).append((int(t.get("v1")), int(t.get("v2")), int(t.get("v3"))))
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
                            mt = _mat_3mf(comp.get("transform"))
                        except ValueError:
                            mt = _mat_3mf(None)
                        rec["componentes"].append((str(comp.get("objectid") or ""), path, mt))
            objetos[(membro, oid)] = rec
        for b in (e for e in raiz.iter() if _local(e.tag) == "build"):
            itens = builds.setdefault(membro, [])
            for item in b:
                if _local(item.tag) != "item":
                    continue
                try:
                    mt = _mat_3mf(item.get("transform"))
                except ValueError:
                    mt = _mat_3mf(None)
                itens.append((str(item.get("objectid") or ""), mt))
    return objetos, builds


def _resolver_membro(atual: str, alvo: str, nomes: set[str]) -> str | None:
    if not alvo:
        return atual
    p = alvo.lstrip("/")
    if p in nomes:
        return p
    for cand in ("3D/" + p, "3D/Objects/" + p, "3D/Objects/" + Path(p).name):
        if cand in nomes:
            return cand
    # relativo à pasta do modelo atual
    base = atual.rsplit("/", 1)[0] if "/" in atual else ""
    rel = (base + "/" + p) if base else p
    if rel in nomes:
        return rel
    return None


def _bbox_objeto(objetos, nomes, membro: str, oid: str, matriz: tuple, pilha: tuple = ()) -> tuple | None:
    """Caixa envolvente (min, max) do objeto na transformação dada."""
    chave = (membro, oid)
    rec = objetos.get(chave)
    if rec is None or chave in pilha or len(pilha) > 40:
        return None
    caixa = None
    if rec.get("vertices"):
        lo = [min(v[i] for v in rec["vertices"]) for i in range(3)]
        hi = [max(v[i] for v in rec["vertices"]) for i in range(3)]
        cantos = [(lo[0] if (m & 1) else hi[0], lo[1] if (m & 2) else hi[1], lo[2] if (m & 4) else hi[2]) for m in range(8)]
        pts = [_ponto_mat(c, matriz) for c in cantos]
        caixa = ([min(p[i] for p in pts) for i in range(3)], [max(p[i] for p in pts) for i in range(3)])
    for oid_f, path, mt in rec.get("componentes") or []:
        alvo = _resolver_membro(membro, path, nomes)
        if alvo is None:
            continue
        b = _bbox_objeto(objetos, nomes, alvo, oid_f, _mat_mul(mt, matriz), (*pilha, chave))
        if b is not None:
            if caixa is None:
                caixa = b
            else:
                caixa = ([min(caixa[0][i], b[0][i]) for i in range(3)], [max(caixa[1][i], b[1][i]) for i in range(3)])
    return caixa


def _leitura_mesa(project_config: dict | None, mesa_mm=None) -> tuple[float | None, float | None, str]:
    """Devolve (largura, altura, origem) da mesa."""
    if mesa_mm and len(mesa_mm) >= 2:
        try:
            return float(mesa_mm[0]), float(mesa_mm[1]), "mesa configurada"
        except (TypeError, ValueError):
            pass
    cfg = project_config or {}
    area = cfg.get("printable_area")
    if isinstance(area, (list, tuple)) and area:
        xs, ys = [], []
        for ponto in area:
            try:
                s = str(ponto).lower().replace("x", " ").split()
                xs.append(float(s[0])); ys.append(float(s[1]))
            except (ValueError, IndexError):
                pass
        if xs and ys:
            return max(xs) - min(xs), max(ys) - min(ys), "printable_area do perfil do projeto"
    return None, None, "indisponível"


def _agrupar_por_cor(builds_main, ms_raiz, objetos, nomes, membro_main):
    """Devolve lista de itens com objectid, matriz, extruder e cor."""
    extr: dict[str, int] = {}
    if ms_raiz is not None:
        for obj in ms_raiz.findall("object"):
            oid = str(obj.get("id") or "")
            e = None
            for m in obj.findall("metadata"):
                if str(m.get("key") or "").lower() == "extruder":
                    try:
                        e = int(str(m.get("value") or "1"))
                    except ValueError:
                        e = 1
            if e is None:
                for part in obj.findall("part"):
                    for m in part.findall("metadata"):
                        if str(m.get("key") or "").lower() == "extruder":
                            try:
                                e = int(str(m.get("value") or "1"))
                            except ValueError:
                                e = 1
            extr[oid] = e or 1
    itens = []
    for idx, (oid, mt) in enumerate(builds_main):
        itens.append({"idx": idx, "objectid": oid, "matriz": mt, "extruder": extr.get(oid, 1)})
    return itens


def _empacotar(itens, largura, altura, sep=SEPARACAO_SEGURA_MM, margem=MARGEM_MESA_MM):
    """Empacota itens (com bbox local) em tabuleiros de largura x altura.

    Devolve (lista de tabuleiros, None) ou (None, motivo). Cada tabuleiro é
    uma lista de (item_idx, pos_x, pos_y, w, h) com a caixa alinhada a margem.
    """
    util_w = largura - 2 * margem
    util_h = altura - 2 * margem
    ordem = sorted(itens, key=lambda it: (-it["bbox"][1], -it["bbox"][0], it["idx"]))
    tabuleiros = []
    atual = []
    x = y = row_h = 0.0
    for it in ordem:
        w, h = it["bbox"]
        if w > util_w + 1e-6 or h > util_h + 1e-6:
            return None, f"A peça {it['objectid']} mede {w:.1f} × {h:.1f} mm e não cabe na mesa útil de {util_w:.1f} × {util_h:.1f} mm."
        if x > 0 and x + w > util_w + 1e-6:
            y += row_h + sep
            x = 0.0
            row_h = 0.0
        if y + h > util_h + 1e-6:
            tabuleiros.append(atual)
            atual = []
            x = y = row_h = 0.0
        atual.append((it["idx"], margem + x, margem + y, w, h))
        x += w + sep
        row_h = max(row_h, h)
    if atual:
        tabuleiros.append(atual)
    return tabuleiros, None


def _reorganizar_em_memoria(membros, *, mesa_mm=None, separacao_mm=SEPARACAO_SEGURA_MM,
                            margem_mm=MARGEM_MESA_MM):
    """Calcula os novos membros e o relatório; devolve (membros, relatorio) ou (None, relatorio)."""
    rel: dict = {"ok": False, "educado": False}
    por_nome = {info.filename: (i, info, dados) for i, (info, dados) in enumerate(membros)}
    nomes = set(por_nome)
    if "3D/3dmodel.model" not in por_nome:
        rel["motivo"] = "O 3MF não tem o modelo principal 3D/3dmodel.model."
        return None, rel
    if "Metadata/model_settings.config" not in por_nome:
        rel["motivo"] = "O 3MF não tem Metadata/model_settings.config; sem metadados de objetos/placas não é possível reorganizar com segurança."
        return None, rel
    try:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zw:
            for info, dados in membros:
                zw.writestr(info, dados)
        buf.seek(0)
        z = zipfile.ZipFile(buf)
    except Exception:
        rel["motivo"] = "Não foi possível abrir os membros do 3MF em memória."
        return None, rel
    with z:
        membros_info = {info.filename: info for info, _d in membros}
        objetos, builds = _ler_modelos(z, membros_info)
        try:
            ms_raiz = leitura.ler_xml_membro(z, membros_info["Metadata/model_settings.config"])
        except ErroPreparacao as e:
            rel["motivo"] = f"model_settings.config ilegível: {e.mensagem}"
            return None, rel
    try:
        project_cfg = json.loads(zipfile.ZipFile(io.BytesIO(buf.getvalue())).read("Metadata/project_settings.config").decode("utf-8-sig"))
        if not isinstance(project_cfg, dict):
            project_cfg = {}
    except Exception:
        project_cfg = {}
    largura, altura, origem_mesa = _leitura_mesa(project_cfg, mesa_mm)
    rel["mesa"] = {"largura_mm": largura, "altura_mm": altura, "origem": origem_mesa}
    if not largura or not altura:
        rel["motivo"] = "Não foi possível ler as dimensões da mesa (printable_area) do projeto nem recebi a mesa configurada."
        return None, rel
    itens_main = builds.get("3D/3dmodel.model") or []
    if not itens_main:
        rel["motivo"] = "O modelo principal não tem itens de build."
        return None, rel
    itens = _agrupar_por_cor(itens_main, ms_raiz, objetos, nomes, "3D/3dmodel.model")
    cores = project_cfg.get("filament_colour") or []
    if isinstance(cores, str):
        cores = [cores]
    for it in itens:
        e = int(it["extruder"])
        it["cor"] = str(cores[e - 1]) if 0 < e <= len(cores) else ""
        it["cor_indice"] = e
        bbox_world = _bbox_objeto(objetos, nomes, "3D/3dmodel.model", it["objectid"], it["matriz"])
        if bbox_world is None:
            rel["motivo"] = f"Não foi possível medir a peça {it['objectid']} (objeto sem malha/componentes legíveis)."
            return None, rel
        it["bbox_world"] = bbox_world
        # Caixa local (com a rotação/escala do item, sem translação).
        bbox_local = _bbox_objeto(objetos, nomes, "3D/3dmodel.model", it["objectid"], _com_translation(it["matriz"], 0.0, 0.0, 0.0))
        if bbox_local is None:
            rel["motivo"] = f"Não foi possível medir a peça {it['objectid']}."
            return None, rel
        it["bbox"] = (max(0.0, bbox_local[1][0] - bbox_local[0][0]), max(0.0, bbox_local[1][1] - bbox_local[0][1]))
        it["bbox_min_local"] = (bbox_local[0][0], bbox_local[0][1])
    cores_unicas = sorted({it["cor_indice"] for it in itens})
    rel["cores_por_indice"] = {str(e): (str(cores[e - 1]) if 0 < e <= len(cores) else "") for e in cores_unicas}
    rel["objetos"] = len(itens)
    rel["cores_distintas"] = len(cores_unicas)
    if len(cores_unicas) <= 1:
        rel["motivo"] = "Todas as peças têm a mesma cor: não há nada a reorganizar por cor."
        rel["sem_alteracao"] = True
        return None, rel
    # Empacotar por cor (um ou mais tabuleiros por cor), preservando os
    # metadados das placas originais dessa cor (filament_maps, ícones, ...).
    plates_orig = list(ms_raiz.findall("plate"))
    meta_por_cor: dict[int, dict[str, str]] = {}
    for pl in plates_orig:
        meta = {str(m.get("key") or ""): str(m.get("value") or "") for m in pl.findall("metadata")}
        ids_pl = [str(mi.find("metadata[@key='object_id']").get("value")) for mi in pl.findall("model_instance")
                  if mi.find("metadata[@key='object_id']") is not None]
        ext_pl = {it["extruder"] for it in itens if it["objectid"] in ids_pl}
        if len(ext_pl) == 1:
            e = next(iter(ext_pl))
            if e not in meta_por_cor:
                # Só metadados de mapeamento de filamento: os ícones das placas
                # originais (thumbnail_file, top_file, ...) ficariam errados
                # nos tabuleiros novos, por isso não são copiados.
                meta_por_cor[e] = {k: v for k, v in meta.items() if k in ("filament_map_mode", "filament_maps")}
    ident_orig: dict[str, list[tuple[str, str]]] = {}
    for pl in plates_orig:
        for mi in pl.findall("model_instance"):
            vals = {str(m.get("key") or ""): str(m.get("value") or "") for m in mi.findall("metadata")}
            oid_mi = vals.get("object_id")
            if oid_mi:
                ident_orig.setdefault(oid_mi, []).append(
                    (vals.get("instance_id", "0"), vals.get("identify_id") or ""))
    tabuleiros: list[dict] = []
    for cor_idx in cores_unicas:
        do_grupo = [it for it in itens if it["cor_indice"] == cor_idx]
        packs, motivo = _empacotar(do_grupo, largura, altura, sep=separacao_mm, margem=margem_mm)
        if packs is None:
            rel["motivo"] = motivo
            return None, rel
        for pack in packs:
            tabuleiros.append({"cor_indice": cor_idx, "cor": str(cores[cor_idx - 1]) if 0 < cor_idx <= len(cores) else "",
                               "itens": pack, "meta_orig": meta_por_cor.get(cor_idx, {})})
    if len(tabuleiros) <= 1:
        rel["motivo"] = "A reorganização não criaria tabuleiros separados por cor (as peças já cabem num só)."
        rel["sem_alteracao"] = True
        return None, rel
    # Disposição dos tabuleiros numa grelha como no OrcaSlicer/BambuStudio:
    # PartPlate.cpp usa ``LOGICAL_PART_PLATE_GAP = 1/5`` (passo = mesa * 1.2)
    # e ``compute_colum_count(n) = round/ceil(sqrt(n))``. O objeto é guardado
    # na grelha global (posição local do tabuleiro + origem do tabuleiro);
    # o código anterior usava passo = mesa (sem a folga de 20%), o que deixava
    # os objetos dos tabuleiros 2+ fora da área de cada tabuleiro no slicer.
    n = len(tabuleiros)
    colunas = int(math.ceil(math.sqrt(n)))
    passo_x = largura * 1.2
    passo_y = altura * 1.2
    for k, tab in enumerate(tabuleiros):
        tab["plater_id"] = k + 1
        col = k % colunas
        row = k // colunas
        tab["offset"] = (col * passo_x, -row * passo_y)
        tab["coluna"] = col
        tab["linha"] = row
    # Atualizar as translações dos itens de build.
    novas_translacoes: dict[int, tuple[float, float]] = {}
    novas_plates: dict[int, dict] = {}
    for tab in tabuleiros:
        for (idx, px, py, w, h) in tab["itens"]:
            it = itens[idx]
            bx, by = it["bbox_min_local"]
            ox, oy = tab["offset"]
            # A caixa local deve ficar com o mínimo em (px, py) dentro do tabuleiro.
            tx = ox + px - bx
            ty = oy + py - by
            novas_translacoes[idx] = (tx, ty)
            novas_plates.setdefault(tab["plater_id"], {"cor": tab["cor"], "cor_indice": tab["cor_indice"],
                                                       "objetos": [], "tabuleiro": tab})
            novas_plates[tab["plater_id"]]["objetos"].append((it["objectid"], it["idx"], it["extruder"]))
    # Construir novos membros: modelo principal + model_settings.
    novo_main, info_main, _dados_main = None, None, None
    i_main, info_main, dados_main = por_nome["3D/3dmodel.model"]
    raiz = leitura.validar_xml(dados_main, "3D/3dmodel.model")
    itens_xml = [e for e in raiz.iter() if _local(e.tag) == "item"]
    if len(itens_xml) != len(itens_main):
        rel["motivo"] = "O número de itens de build mudou durante a leitura; não reorganizo."
        return None, rel
    for it in itens:
        elem = itens_xml[it["idx"]]
        mt = it["matriz"]
        tx, ty = novas_translacoes[it["idx"]]
        tz = mt[14]
        base = list(mt)
        # Escrever a matriz 3MF (12 números: 3x3 em linhas + translação) a
        # partir da 4x4 interna. A leitura (_mat_3mf) e _ponto_mat usam a
        # convenção de vetor-linha do 3MF; a escrita tem de manter a mesma
        # ordem (m00 m01 m02 m10 …). A versão anterior transpunha a rotação,
        # o que trocava as peças rodadas para fora da área útil.
        vals = [base[0], base[1], base[2], base[4], base[5], base[6],
                base[8], base[9], base[10], tx, ty, tz]
        elem.set("transform", " ".join(f"{v:.9g}" for v in vals))
    if "}" in raiz.tag:
        ns = raiz.tag.split("}", 1)[0][1:]
        # preservar prefixos: registar namespace por prefixo do ficheiro
        for pref, uri in (("p", "http://schemas.microsoft.com/3dmanufacturing/production/2015/06"),
                          ("BambuStudio", "http://schemas.bambulab.com/package/2021")):
            if f"xmlns:{pref}=" in dados_main.decode("utf-8", "ignore"):
                ET.register_namespace(pref, uri)
        ET.register_namespace("", ns)
    novo_modelo = ET.tostring(raiz, encoding="utf-8", xml_declaration=True)
    # model_settings: substituir só as <plate>.
    ms_bytes = por_nome["Metadata/model_settings.config"][2]
    ms_raiz2 = leitura.validar_xml(ms_bytes, "Metadata/model_settings.config")
    for p in list(ms_raiz2.findall("plate")):
        ms_raiz2.remove(p)
    assemble = ms_raiz2.find("assemble")
    for k in range(n):
        tab = tabuleiros[k]
        plate = ET.Element("plate")
        ET.SubElement(plate, "metadata", {"key": "plater_id", "value": str(tab["plater_id"])})
        ET.SubElement(plate, "metadata", {"key": "plater_name", "value": f"Cor {tab['cor'] or tab['cor_indice']}"})
        ET.SubElement(plate, "metadata", {"key": "locked", "value": "false"})
        # Preservar o mapeamento de filamento das placas originais da cor
        # (formato real: "1 1 1 1"); só se não existir se usa o índice.
        meta_cor = tab.get("meta_orig") or {}
        ET.SubElement(plate, "metadata", {"key": "filament_map_mode",
                                          "value": str(meta_cor.get("filament_map_mode") or "Auto For Flush")})
        ET.SubElement(plate, "metadata", {"key": "filament_maps",
                                          "value": str(meta_cor.get("filament_maps") or tab["cor_indice"])})
        vistos_inst: dict[str, int] = {}
        for (oid, idx, ext) in novas_plates[tab["plater_id"]]["objetos"]:
            inst = vistos_inst.get(oid, 0)
            vistos_inst[oid] = inst + 1
            orig_lista = ident_orig.get(oid) or []
            orig_inst = orig_lista[inst] if inst < len(orig_lista) else ("0", "")
            mi = ET.SubElement(plate, "model_instance")
            ET.SubElement(mi, "metadata", {"key": "object_id", "value": str(oid)})
            ET.SubElement(mi, "metadata", {"key": "instance_id", "value": orig_inst[0]})
            if orig_inst[1]:
                ET.SubElement(mi, "metadata", {"key": "identify_id", "value": orig_inst[1]})
        if assemble is not None:
            ms_raiz2.insert(list(ms_raiz2).index(assemble), plate)
        else:
            ms_raiz2.append(plate)
    # Atualizar <assemble_item> (vista de montagem do Orca/Bambu): a
    # transformação de cada instância tem a mesma posição global X/Y que o
    # <item> de build, mantendo rotação/escala/Z próprios da vista de montagem.
    # O carregador Orca (bbs_3mf.cpp: _handle_start_assemble_item) lê este
    # elemento; deixá-lo com as coordenadas antigas tornava a vista de
    # montagem inconsistente com os tabuleiros novos.
    assemble2 = ms_raiz2.find("assemble")
    if assemble2 is not None:
        por_oid: dict[str, dict[str, ET.Element]] = {}
        for ai in assemble2.findall("assemble_item"):
            por_oid.setdefault(str(ai.get("object_id") or ""), {})[
                str(ai.get("instance_id") or "0")] = ai
        ocr: dict[str, int] = {}
        for it in itens:
            oid = str(it["objectid"])
            k_inst = ocr.get(oid, 0)
            ocr[oid] = k_inst + 1
            orig_lista = ident_orig.get(oid) or []
            inst_id = orig_lista[k_inst][0] if k_inst < len(orig_lista) else "0"
            ai = por_oid.get(oid, {}).get(str(inst_id))
            if ai is None or not ai.get("transform"):
                continue
            try:
                am = _mat_3mf(ai.get("transform"))
            except ValueError:
                continue
            tx, ty = novas_translacoes[it["idx"]]
            vals = [am[0], am[1], am[2], am[4], am[5], am[6], am[8], am[9], am[10],
                    tx, ty, am[14]]
            ai.set("transform", " ".join(f"{v:.9g}" for v in vals))
        # Os <offset> originais (0 0 0 no formato real do tanque) ficam intactos.
        _ = assemble2
    novo_ms = ET.tostring(ms_raiz2, encoding="utf-8", xml_declaration=True)
    novos = list(membros)
    novos[i_main] = (info_main, novo_modelo)
    i_ms, info_ms, _dms = por_nome["Metadata/model_settings.config"]
    novos[i_ms] = (info_ms, novo_ms)
    # Os ficheiros Metadata/plate_N.json guardam a caixa (bbox) da primeira
    # camada na disposição antiga. No 3MF reorganizado ficariam errados para
    # todos os tabuleiros; remove-se só essa cache derivada (nunca geometria,
    # perfis, G-code, pintura nem miniaturas PNG) e o slicer recalcula-a.
    _re_prev = re.compile(r"^Metadata/plate_\d+\.json$", re.I)
    _previstas = [(info, dados) for (info, dados) in novos if not _re_prev.match(info.filename)]
    novos = _previstas
    rel.update({
        "ok": True, "educado": True,
        "grelha": {"colunas": colunas, "passo_x_mm": passo_x, "passo_y_mm": passo_y,
                   "folga_logica": 0.2},
        "tabuleiros": [{"plater_id": t["plater_id"], "cor": t["cor"], "cor_indice": t["cor_indice"],
                        "objetos": len(t["itens"]),
                        "coluna": t.get("coluna"), "linha": t.get("linha"),
                        "offset_mm": [round(t["offset"][0], 3), round(t["offset"][1], 3)],
                        "dimensoes_mm": [
                            round(max((i[1] + i[3]) for i in t["itens"]) - min(i[1] for i in t["itens"]), 1) if t["itens"] else 0.0,
                            round(max((i[2] + i[4]) for i in t["itens"]) - min(i[2] for i in t["itens"]), 1) if t["itens"] else 0.0,
                            0.0]} for t in tabuleiros],
        "total_tabuleiros": len(tabuleiros),
        "separacao_mm": separacao_mm, "margem_mm": margem_mm,
        "original_nao_alterado": True,
        "nota": "A disposição original fica intacta no ficheiro de origem; a reorganização só é aplicada à cópia nova. "
                "Tabuleiros 2+ seguem a grelha global do slicer (passo = mesa × 1.2).",
    })
    return novos, rel


def reorganizar_tabuleiros_por_cor(origem: str | Path, destino: str | Path, *,
                                   mesa_mm=None, separacao_mm: float = SEPARACAO_SEGURA_MM,
                                   margem_mm: float = MARGEM_MESA_MM) -> dict:
    """Escreve uma cópia nova do 3MF com os objetos agrupados por cor em tabuleiros.

    Nunca altera ``origem``. Se não for possível reorganizar com segurança,
    não escreve nada e devolve ``ok=False`` com ``motivo``.
    """
    origem = Path(origem)
    destino = Path(destino)
    if origem.resolve() == destino.resolve():
        raise ErroPreparacao("destino-igual-origem", "A reorganização nunca escreve por cima do ficheiro original.")
    z = zipfile.ZipFile(origem)
    membros = [(info, z.read(info.filename)) for info in z.infolist()]
    z.close()
    novos, rel = _reorganizar_em_memoria(membros, mesa_mm=mesa_mm, separacao_mm=separacao_mm, margem_mm=margem_mm)
    if not rel.get("ok") or novos is None:
        return rel
    tmp = destino.with_name(destino.name + ".tmp")
    with zipfile.ZipFile(tmp, "w") as zout:
        for info, dados in novos:
            zout.writestr(info, dados)
    os.replace(tmp, destino)
    rel["ficheiro"] = str(destino)
    return rel


def prever_reorganizacao(origem: str | Path, *, mesa_mm=None, separacao_mm: float = SEPARACAO_SEGURA_MM,
                         margem_mm: float = MARGEM_MESA_MM) -> dict:
    """Calcula o resultado sem escrever nada (para mostrar na revisão)."""
    z = zipfile.ZipFile(origem)
    membros = [(info, z.read(info.filename)) for info in z.infolist()]
    z.close()
    _novos, rel = _reorganizar_em_memoria(membros, mesa_mm=mesa_mm, separacao_mm=separacao_mm, margem_mm=margem_mm)
    return rel


# ---------------------------------------------------------------------------
# API de alto nível: pré-visualização, normalização e aplicação das operações
# ---------------------------------------------------------------------------

_LIMITE_PREVIA_QEM = 20_000
_LIMITE_PREVIA_REPARAR = 60_000


def _ler_membros_zip(origem: str | Path) -> list[tuple[zipfile.ZipInfo, bytes]]:
    z = zipfile.ZipFile(origem)
    try:
        return [(info, z.read(info.filename)) for info in z.infolist() if not info.is_dir()]
    finally:
        z.close()


def _e_malha_simples(z, nomes: set[str], membros_info: dict[str, zipfile.ZipInfo]) -> tuple[str | None, str | None]:
    """Devolve (membro .model, motivo) quando o 3MF tem uma única malha direta sem cores."""
    modelos = [n for n in sorted(nomes) if n.lower().endswith(".model") and not n.startswith("_rels/")]
    if len(modelos) != 1:
        return None, "O 3MF tem vários ficheiros de modelo; simplificar/reparar só é seguro num 3MF com uma única malha direta."
    membro = modelos[0]
    try:
        raiz = leitura.ler_xml_membro(z, membros_info[membro])
    except ErroPreparacao as e:
        return None, e.mensagem
    if _local(raiz.tag) != "model":
        return None, "O membro principal não tem <model>."
    unit = str(raiz.get("unit") or "millimeter").lower()
    if unit not in ("millimeter", "micron", "centimeter", "inch", "foot", "meter"):
        return None, f"Unidade 3MF não suportada: {unit}."
    recursos = next((f for f in raiz if _local(f.tag) == "resources"), None)
    if recursos is None:
        return None, "O 3MF não tem <resources>."
    for filho in recursos:
        if _local(filho.tag) in ("basematerials", "colorgroup", "texture2d", "texture3d", "multiproperties", "composite"):
            return None, "O 3MF declara materiais/cores/texturas; a malha não é alterada para não perder dados do autor."
    objetos = [f for f in recursos if _local(f.tag) == "object"]
    if len(objetos) != 1:
        return None, "O 3MF tem vários objetos (peças ou modificadores); simplificar/reparar só é seguro com uma única malha direta."
    obj = objetos[0]
    for chave in obj.attrib:
        if _local(chave) not in ("id", "type", "name", "partnumber"):
            return None, f"O objeto 3MF tem atributos de cor/material/pintura ({_local(chave)}); a malha não é alterada."
    malha = next((f for f in obj if _local(f.tag) == "mesh"), None)
    if malha is None or any(_local(f.tag) == "components" for f in obj):
        return None, "O objeto 3MF não é uma malha direta (usa componentes); a malha não é alterada."
    for elem in malha.iter():
        for k in elem.attrib:
            kl = _local(k).lower()
            if "paint" in kl or "mmu_segmentation" in kl:
                return None, "O 3MF tem pintura/cor por triângulo; a malha não é alterada para não perder a pintura."
        if _local(elem.tag) == "triangle":
            extras = {_local(k) for k in elem.attrib} - {"v1", "v2", "v3"}
            if extras:
                return None, f"O 3MF tem atributos por triângulo ({', '.join(sorted(extras))}); a malha não é alterada."
    return membro, None


def _resumo_problemas(malha: Malha) -> tuple[dict, bool]:
    prob = _problemas(malha)
    problemas = bool(prob["degeneradas"] or prob["arestas_abertas"] or prob["arestas_nao_manifold"]
                     or prob["vertices_soltos"] or prob["orientacao_invertida"])
    return prob, problemas


def prever_operacoes(origem: str | Path, *, membros=None, mesa_mm=None) -> dict:
    """Pré-visualizações para a revisão (não escreve nada).

    Para STL e 3MF simples calcula o que a reparação e cada nível de
    simplificação fariam (de forma estimada acima de um teto de triângulos).
    Para qualquer 3MF calcula ainda a reorganização por cor.
    """
    origem = Path(origem)
    tipo = origem.suffix.lower().lstrip(".")
    rel: dict = {"schema": 1, "tipo": tipo, "disponivel": False, "motivo": None,
                 "malha": {"disponivel": False, "motivo": None},
                 "reparacao": {"disponivel": False, "motivo": None},
                 "simplificacao": {"disponivel": False, "motivo": None, "niveis": {}},
                 "reorganizacao": None}
    if tipo == "3mf":
        try:
            if membros is None:
                membros = _ler_membros_zip(origem)
            nomes = {info.filename for info, _d in membros}
            membros_info = {info.filename: info for info, _d in membros}
            z_buf = io.BytesIO()
            with zipfile.ZipFile(z_buf, "w", zipfile.ZIP_DEFLATED) as zw:
                for info, dados in membros:
                    zw.writestr(info, dados)
            z_buf.seek(0)
            with zipfile.ZipFile(z_buf) as z:
                membro, motivo_simples = _e_malha_simples(z, nomes, membros_info)
            rel["reorganizacao"] = prever_reorganizacao(origem, mesa_mm=mesa_mm)
        except (zipfile.BadZipFile, OSError, ErroPreparacao) as e:
            rel["motivo"] = f"Não foi possível ler o 3MF para pré-visualizar as operações: {e}"
            return rel
    else:
        membro, motivo_simples = None, None

    if tipo == "stl":
        try:
            from .malha import ler_stl
            malha = ler_stl(origem)
        except ErroPreparacao as e:
            rel["motivo"] = e.mensagem
            return rel
    else:
        if membro is None:
            rel["malha"]["motivo"] = motivo_simples
            rel["reparacao"]["motivo"] = motivo_simples
            rel["simplificacao"]["motivo"] = motivo_simples
            return rel
        try:
            malha = malha_de_3mf_simples(membros, membro)
        except ErroPreparacao as e:
            rel["malha"]["motivo"] = e.mensagem
            rel["reparacao"]["motivo"] = e.mensagem
            rel["simplificacao"]["motivo"] = e.mensagem
            return rel
    try:
        malha = normalizar(malha.vertices, malha.triangulos)
    except Exception:
        rel["motivo"] = "Não foi possível preparar a malha para análise."
        return rel
    n0 = len(malha.triangulos)
    prob, tem_problemas = _resumo_problemas(malha)
    val = validar_malha(malha)
    vol = abs(volume_assinado(malha))
    rel["malha"] = {
        "disponivel": True, "motivo": None, "triangulos": n0, "vertices": len(malha.vertices),
        "valida": bool(val.get("valida")), "erros": list(val.get("erros") or [])[:4],
        "degeneradas": prob["degeneradas"], "arestas_abertas": prob["arestas_abertas"],
        "arestas_nao_manifold": prob["arestas_nao_manifold"],
        "vertices_soltos": prob["vertices_soltos"],
        "orientacao_invertida": prob["orientacao_invertida"],
        "volume_mm3": round(vol, 3),
    }
    rel["disponivel"] = True
    # Reparação
    rep_rel = {"disponivel": False, "estimativa": False, "problemas_antes": prob,
               "triangulos_antes": n0, "triangulos_previstos": n0, "ficaria_valida": False, "motivo": None}
    base_simplificacao = None
    if tem_problemas and n0 <= _MAX_TRIANGULOS_REPARAR:
        if n0 > _LIMITE_PREVIA_REPARAR:
            rep_rel.update({"disponivel": True, "estimativa": True,
                            "motivo": "Malha grande: a contagem final só é conhecida ao aplicar."})
        else:
            try:
                nova_rep, r_rep = reparar_malha(malha)
                rep_rel["motivo"] = r_rep.get("motivo")
                if nova_rep is not None:
                    rep_rel["disponivel"] = True
                    rep_rel["triangulos_previstos"] = len(nova_rep.triangulos)
                    rep_rel["ficaria_valida"] = bool(validar_malha(nova_rep).get("valida"))
                    base_simplificacao = nova_rep
                else:
                    rep_rel["motivo"] = r_rep.get("motivo") or "A reparação não conseguiu deixar a malha válida."
            except Exception:
                rep_rel["motivo"] = "A reparação falhou ao ser calculada; nada será alterado."
    elif tem_problemas:
        rep_rel["motivo"] = f"A malha tem {n0} triângulos, acima do limite de reparação de {_MAX_TRIANGULOS_REPARAR}."
    else:
        rep_rel["motivo"] = "A malha já está limpa: não há nada a reparar."
    rel["reparacao"] = rep_rel
    # Simplificação
    base = base_simplificacao if base_simplificacao is not None else malha
    base_valida = bool(validar_malha(base).get("valida"))
    simp = {"disponivel": False, "motivo": None, "precisa_reparar": False, "estimativa": False, "niveis": {}}
    if not base_valida:
        simp["motivo"] = ("A malha não é fechada e manifold; a simplificação só é feita em malhas válidas."
                          + (" Podes ativar a reparação antes de simplificar." if rep_rel["disponivel"] else ""))
        simp["precisa_reparar"] = bool(rep_rel["disponivel"])
    elif n0 > _MAX_TRIANGULOS_SIMPLIFICAR:
        simp["motivo"] = f"A malha tem {n0} triângulos, acima do limite de simplificação de {_MAX_TRIANGULOS_SIMPLIFICAR}."
    elif n0 < 24:
        simp["motivo"] = "A malha já é demasiado pequena para simplificar."
    else:
        estimar = n0 > _LIMITE_PREVIA_QEM
        simp["estimativa"] = estimar
        n_base = len(base.triangulos)
        algum = False
        for nivel, info in NIVEIS_SIMPLIFICACAO.items():
            alvo = max(12, int(round(n_base * info["alvo"])))
            item = {"rotulo": info["rotulo"], "alvo": info["alvo"], "descricao": info["descricao"],
                    "triangulos_antes": n_base, "triangulos_previstos": alvo, "disponivel": False, "motivo": None}
            if alvo >= n_base * 0.98:
                item["motivo"] = "A malha já é demasiado pequena para simplificar neste nível."
            elif estimar:
                item.update({"disponivel": True, "estimativa": True,
                             "motivo": "Estimativa pelo alvo do nível; a contagem final e o volume só são confirmados ao aplicar."})
                algum = True
            else:
                try:
                    nova, r_s = simplificar_malha(base, nivel)
                except Exception:
                    r_s, nova = {"motivo": "A simplificação falhou ao ser calculada."}, None
                if nova is not None:
                    item.update({"disponivel": True, "triangulos_previstos": len(nova.triangulos),
                                 "reducao_percent": r_s.get("reducao_percent"),
                                 "volume_ratio": r_s.get("volume_ratio")})
                    algum = True
                else:
                    item["motivo"] = r_s.get("motivo") or "Não foi possível simplificar neste nível."
            simp["niveis"][nivel] = item
        simp["disponivel"] = algum
        if not algum and not simp["motivo"]:
            simp["motivo"] = "Não foi possível simplificar com segurança em nenhum nível."
        if simp["disponivel"]:
            simp["precisa_reparar"] = bool(rel["reparacao"]["disponivel"])
    rel["simplificacao"] = simp
    return rel


def normalizar_reorganizacao(valor, previa: dict | None) -> dict:
    """Valida o pedido de reorganização por cor contra a pré-visualização."""
    if valor in (None, False):
        return {"reorganizar": False}
    if valor is not True:
        raise ErroPreparacao("reorganizacao-invalida", "A opção de reorganizar tabuleiros tem de ser verdadeira ou falsa.")
    reorg = previa.get("reorganizacao") if isinstance(previa, dict) else None
    total = reorg.get("total_tabuleiros") if isinstance(reorg, dict) else None
    if (not isinstance(reorg, dict) or not reorg.get("ok")
            or not isinstance(total, int) or total < 2):
        motivo = (reorg or {}).get("motivo") if isinstance(reorg, dict) else None
        raise ErroPreparacao("reorganizacao-nao-disponivel",
                             "A reorganização por cor não está disponível para este ficheiro. "
                             + str(motivo or "Nada foi alterado."))
    return {"reorganizar": True}


def aplicar_operacoes_membros(membros, *, operacoes: dict, reorganizar: bool = False,
                              mesa_mm=None, separacao_mm: float = SEPARACAO_SEGURA_MM,
                              margem_mm: float = MARGEM_MESA_MM) -> tuple[list | None, dict]:
    """Aplica reparação/simplificação e/ou reorganização a membros de um 3MF em memória.

    ``membros`` é a lista ``[(ZipInfo, bytes)]`` da cópia original. Devolve
    ``(novos_membros, relatorio)``. Em caso de erro levanta ``ErroPreparacao``;
    a cópia original nunca é alterada.
    """
    operacoes = operacoes if isinstance(operacoes, dict) else {}
    fazer_malha = bool(operacoes.get("reparar") or operacoes.get("simplificar"))
    rel: dict = {"ok": True, "alterada": False, "malha": None, "reorganizacao": None}
    novos = list(membros)
    if fazer_malha:
        nomes = {info.filename for info, _d in membros}
        membros_info = {info.filename: info for info, _d in membros}
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zw:
            for info, dados in membros:
                zw.writestr(info, dados)
        buf.seek(0)
        with zipfile.ZipFile(buf) as z:
            membro, motivo = _e_malha_simples(z, nomes, membros_info)
        if membro is None:
            raise ErroPreparacao("malha-3mf-nao-simples", "A reparação/simplificação não é possível neste 3MF: " + str(motivo or "malha não é simples.") + " Nada foi alterado.")
        malha = malha_de_3mf_simples(membros, membro)
        nova, r = aplicar_malha(malha, operacoes)
        rel["malha"] = {"membro": membro, **r}
        if r.get("alterada"):
            novos = reescrever_malha_3mf_simples(novos, membro, nova)
            rel["alterada"] = True
    if reorganizar:
        r_org_novos, r_org = _reorganizar_em_memoria(novos, mesa_mm=mesa_mm, separacao_mm=separacao_mm, margem_mm=margem_mm)
        rel["reorganizacao"] = r_org
        if not r_org.get("ok") or r_org_novos is None:
            raise ErroPreparacao("reorganizacao-falhou",
                                 "A reorganização por cor não foi possível: " + str(r_org.get("motivo") or "sem alteração.") + " Nada foi alterado.")
        novos = r_org_novos
        rel["alterada"] = True
    return novos, rel


def aplicar_operacoes_stl(origem: str | Path, destino: str | Path, operacoes: dict) -> dict:
    """Aplica reparação/simplificação a um STL e escreve uma cópia nova."""
    from .malha import escrever_stl, ler_stl
    origem = Path(origem)
    destino = Path(destino)
    if origem.resolve() == destino.resolve():
        raise ErroPreparacao("destino-igual-origem", "A reparação/simplificação nunca escreve por cima do ficheiro original.")
    malha = ler_stl(origem)
    nova, r = aplicar_malha(malha, operacoes)
    r["origem"] = str(origem)
    r["destino"] = str(destino)
    r["ficheiro"] = str(destino)
    if r.get("alterada"):
        escrever_stl(nova, destino)
    return r


def normalizar_operacoes(operacoes, previa: dict | None) -> dict:
    """Valida as operações de malha pedidas contra a pré-visualização; falha fechado."""
    if operacoes is None:
        return {"reparar": False, "simplificar": None}
    if not isinstance(operacoes, dict):
        raise ErroPreparacao("operacoes-malha-invalidas", "As operações de malha têm de ser um objeto.")
    entrada = operacoes
    reparar = entrada.get("reparar")
    if reparar not in (None, False, True):
        raise ErroPreparacao("operacoes-malha-invalidas", "A opção de reparação tem de ser verdadeira ou falsa.")
    reparar = reparar is True
    nivel = entrada.get("simplificar")
    if nivel in (None, False, ""):
        nivel = None
    else:
        nivel = str(nivel).strip().lower()
        if nivel not in NIVEIS_SIMPLIFICACAO:
            raise ErroPreparacao("simplificacao-invalida", "Nível de simplificação desconhecido. Usa Alta, Equilibrada ou Leve.")
    if not reparar and nivel is None:
        return {"reparar": False, "simplificar": None}
    previa = previa if isinstance(previa, dict) else {}
    if reparar:
        rep = previa.get("reparacao") if isinstance(previa.get("reparacao"), dict) else {}
        if not rep.get("disponivel"):
            raise ErroPreparacao("reparacao-nao-disponivel",
                                 "A reparação não está disponível para este ficheiro. "
                                 + str(rep.get("motivo") or "Nada foi alterado."))
    if nivel is not None:
        simp = previa.get("simplificacao") if isinstance(previa.get("simplificacao"), dict) else {}
        if not simp.get("disponivel"):
            raise ErroPreparacao("simplificacao-nao-disponivel",
                                 "A simplificação não está disponível para este ficheiro. "
                                 + str(simp.get("motivo") or "Nada foi alterado."))
        if simp.get("precisa_reparar") and not reparar and not bool((previa.get("malha") or {}).get("valida")):
            raise ErroPreparacao("reparacao-necessaria",
                                 "A malha não é válida: ativa primeiro a reparação e só depois a simplificação. Nada foi alterado.")
        item = (simp.get("niveis") or {}).get(nivel) if isinstance(simp.get("niveis"), dict) else None
        if not isinstance(item, dict) or not item.get("disponivel"):
            raise ErroPreparacao("simplificacao-nao-disponivel",
                                 "O nível de simplificação pedido não está disponível para este ficheiro. Nada foi alterado.")
    return {"reparar": reparar, "simplificar": nivel}


def aplicar_malha(malha: Malha, operacoes: dict) -> tuple[Malha, dict]:
    """Aplica reparação e/ou simplificação em memória, falhando fechado."""
    rel: dict = {"alterada": False, "reparacao": None, "simplificacao": None}
    nova = malha
    if operacoes.get("reparar"):
        candidata, r_rep = reparar_malha(nova)
        rel["reparacao"] = r_rep
        if candidata is None:
            if not r_rep.get("limpa"):
                raise ErroPreparacao("reparacao-falhou", r_rep.get("motivo") or "A reparação falhou; nada foi alterado.")
        else:
            nova = candidata
    if operacoes.get("simplificar"):
        candidata, r_s = simplificar_malha(nova, str(operacoes["simplificar"]))
        rel["simplificacao"] = r_s
        if candidata is None:
            raise ErroPreparacao("simplificacao-falhou", r_s.get("motivo") or "A simplificação falhou; nada foi alterado.")
        nova = candidata
    rel["alterada"] = nova is not malha
    rel["antes"] = {"triangulos": len(malha.triangulos), "vertices": len(malha.vertices)}
    rel["depois"] = {"triangulos": len(nova.triangulos), "vertices": len(nova.vertices)}
    rel["volume_antes_mm3"] = round(abs(volume_assinado(malha)), 3)
    rel["volume_depois_mm3"] = round(abs(volume_assinado(nova)), 3)
    return nova, rel


def auditar_reorganizacao(caminho: str | Path, esperado: dict | None) -> dict:
    """Confere que o 3MF reorganizado tem os tabuleiros/cores esperados."""
    esperado = esperado if isinstance(esperado, dict) else {}
    try:
        membros = _ler_membros_zip(caminho)
        nomes = {info.filename for info, _d in membros}
        membros_info = {info.filename: info for info, _d in membros}
        if "3D/3dmodel.model" not in nomes or "Metadata/model_settings.config" not in nomes:
            return {"ok": False, "erros": ["O 3MF reorganizado não tem o modelo principal ou os metadados de placas."]}
        z_buf = io.BytesIO()
        with zipfile.ZipFile(z_buf, "w", zipfile.ZIP_DEFLATED) as zw:
            for info, dados in membros:
                zw.writestr(info, dados)
        z_buf.seek(0)
        with zipfile.ZipFile(z_buf) as z:
            objetos, builds = _ler_modelos(z, membros_info)
            ms = leitura.ler_xml_membro(z, membros_info["Metadata/model_settings.config"])
            try:
                cfg = json.loads(z.read("Metadata/project_settings.config").decode("utf-8-sig")) if "Metadata/project_settings.config" in membros_info else {}
            except Exception:
                cfg = {}
        cores = cfg.get("filament_colour") if isinstance(cfg, dict) else []
        if isinstance(cores, str):
            cores = [cores]
        cores = cores or []
        extr: dict[str, int] = {}
        for obj in ms.findall("object"):
            oid = str(obj.get("id") or "")
            e = 1
            for m in list(obj.findall("metadata")) + [m for p in obj.findall("part") for m in p.findall("metadata")]:
                if str(m.get("key") or "").lower() == "extruder":
                    try:
                        e = int(str(m.get("value") or "1"))
                    except ValueError:
                        e = 1
            extr[oid] = e or 1
        vistas: dict[int, dict] = {}
        for p in ms.findall("plate"):
            pid = None
            for m in p.findall("metadata"):
                if str(m.get("key") or "") == "plater_id":
                    try:
                        pid = int(str(m.get("value")))
                    except ValueError:
                        pid = None
            if pid is None:
                continue
            inst_pares = []
            for mi in p.findall("model_instance"):
                oid_mi = inst_mi = None
                for m in mi.findall("metadata"):
                    if str(m.get("key") or "") == "object_id":
                        oid_mi = str(m.get("value"))
                    elif str(m.get("key") or "") == "instance_id":
                        inst_mi = str(m.get("value") or "0")
                if oid_mi is not None:
                    inst_pares.append((oid_mi, inst_mi or "0"))
            ids = [o for o, _i in inst_pares]
            exts = {extr.get(oid, 1) for oid in ids}
            vistas[pid] = {"plater_id": pid, "objetos": len(ids), "extrusores": sorted(exts),
                           "ids": ids, "pares": inst_pares}
        errores = []
        tab_esp = esperado.get("tabuleiros") if isinstance(esperado.get("tabuleiros"), list) else []
        # Posição real de cada tabuleiro (OrcaSlicer/BambuStudio): os objetos
        # estão na grelha global (origem do tabuleiro = col * mesa*1.2,
        # -row * mesa*1.2) e a caixa de cada peça tem de caber dentro do
        # retângulo [origem, origem+mesa] do seu tabuleiro.
        largura, altura, _origem = _leitura_mesa(cfg if isinstance(cfg, dict) else {})
        n_plates = len(vistas)
        colunas = int(math.ceil(math.sqrt(max(1, n_plates))))
        if largura and altura and n_plates:
            # Mapa por object_id -> placas onde aparece e instance_ids dessas placas.
            por_oid_placas: dict[str, set[int]] = {}
            for pid, v in vistas.items():
                for (oid, _inst) in v.get("pares") or []:
                    por_oid_placas.setdefault(str(oid), set()).add(pid)
            for pid, v in sorted(vistas.items()):
                k = pid - 1
                col = k % colunas
                row = k // colunas
                ox = col * largura * 1.2
                oy = -row * altura * 1.2
                pares_placa = set(v.get("pares") or [])
                inst_da_placa = {str(inst) for (_o, inst) in pares_placa}
                caixa = None
                ocorrencias: dict[str, int] = {}
                for idx, (oid, mt) in enumerate(builds.get("3D/3dmodel.model") or []):
                    k_oc = ocorrencias.get(str(oid), 0)
                    ocorrencias[str(oid)] = k_oc + 1
                    oid_s = str(oid)
                    placas_oid = por_oid_placas.get(oid_s) or set()
                    if len(placas_oid) == 1:
                        if pid not in placas_oid:
                            continue
                    else:
                        # Mesmo objeto repetido em várias placas: a ocorrência k
                        # corresponde ao instance_id k (numeração sequencial das
                        # instâncias no build).
                        if str(k_oc) not in inst_da_placa:
                            continue
                    b = _bbox_objeto(objetos, nomes, "3D/3dmodel.model", str(oid), mt)
                    if b is None:
                        continue
                    if caixa is None:
                        caixa = [b[0][0], b[0][1], b[1][0], b[1][1]]
                    else:
                        caixa = [min(caixa[0], b[0][0]), min(caixa[1], b[0][1]),
                                 max(caixa[2], b[1][0]), max(caixa[3], b[1][1])]
                if caixa is None:
                    continue
                tol = 1e-3
                if (caixa[0] < ox - tol or caixa[1] < oy - tol
                        or caixa[2] > ox + largura + tol or caixa[3] > oy + altura + tol):
                    errores.append(
                        f"O tabuleiro {pid} tem peças fora da área útil "
                        f"(caixa X=[{caixa[0]:.1f},{caixa[2]:.1f}] Y=[{caixa[1]:.1f},{caixa[3]:.1f}], "
                        f"esperado X=[{ox:.1f},{ox + largura:.1f}] Y=[{oy:.1f},{oy + altura:.1f}]).")
                v["caixa_global_mm"] = [round(x, 2) for x in caixa]
                v["origem_mm"] = [round(ox, 2), round(oy, 2)]
        if len(vistas) != len(tab_esp):
            errores.append(f"O 3MF reorganizado tem {len(vistas)} tabuleiro(s); eram esperados {len(tab_esp)}.")
        for t in tab_esp:
            pid = t.get("plater_id")
            v = vistas.get(pid)
            if v is None:
                errores.append(f"Falta o tabuleiro {pid} no 3MF reorganizado.")
                continue
            if v["objetos"] != t.get("objetos"):
                errores.append(f"O tabuleiro {pid} tem {v['objetos']} objeto(s); eram esperados {t.get('objetos')}.")
            if v["extrusores"] and v["extrusores"] != [int(t.get("cor_indice"))]:
                errores.append(f"O tabuleiro {pid} mistura cores ({v['extrusores']}); era esperada uma só cor.")
        total_itens = sum(len(v) for v in builds.values())
        if isinstance(esperado.get("objetos"), int) and total_itens != esperado["objetos"]:
            errores.append(f"O 3MF reorganizado tem {total_itens} item(ns) de impressão; eram esperados {esperado['objetos']}.")
        return {"ok": not errores, "erros": errores, "tabuleiros_encontrados": len(vistas)}
    except Exception as e:
        return {"ok": False, "erros": [f"Não foi possível auditar a reorganização ({type(e).__name__})."]}
