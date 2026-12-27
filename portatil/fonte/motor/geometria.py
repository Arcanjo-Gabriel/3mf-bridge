"""Medição geométrica dos ficheiros, sem alterar a malha.

Mede dimensões, área de superfície, volume (malhas fechadas), área de contacto
com a mesa, área de saliências que pedem suporte e uma estimativa de paredes
finas por intersecção de raios (superfície → superfície oposta). A espessura é
uma estimativa geométrica, não uma medição física nem uma garantia de
impressão. Nada aqui reexporta 3MF nem altera o ficheiro original.
"""

from __future__ import annotations

import math
from bisect import bisect_left
from dataclasses import dataclass

MAX_TRIANGULOS_ESPESSURA = 450_000
AMOSTRAS_ESPESSURA = 4000
ANGULO_SALIENCIA_GRAUS = 45.0
TOLERANCIA_CONTACTO_MM = 0.3


@dataclass
class _Tri:
    __slots__ = ("a", "b", "c", "nx", "ny", "nz", "area", "cent", "id")
    a: tuple[float, float, float]
    b: tuple[float, float, float]
    c: tuple[float, float, float]
    nx: float
    ny: float
    nz: float
    area: float
    cent: tuple[float, float, float]
    id: int


class _No:
    __slots__ = ("bmin", "bmax", "esq", "dir", "ids")

    def __init__(self, bmin, bmax, ids=None):
        self.bmin = bmin
        self.bmax = bmax
        self.esq = None
        self.dir = None
        self.ids = ids


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _add(a, b):
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def _mul(a, s):
    return (a[0] * s, a[1] * s, a[2] * s)


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _len(a):
    return math.sqrt(_dot(a, a))


def _tri_dados(a, b, c, idx):
    n = _cross(_sub(b, a), _sub(c, a))
    comp = _len(n)
    if comp <= 1e-12:
        return None
    area = comp * 0.5
    nx, ny, nz = n[0] / comp, n[1] / comp, n[2] / comp
    cent = ((a[0] + b[0] + c[0]) / 3.0, (a[1] + b[1] + c[1]) / 3.0, (a[2] + b[2] + c[2]) / 3.0)
    return _Tri(a, b, c, nx, ny, nz, area, cent, idx)


def _bbox_tris(tris, ids):
    xs, ys, zs = [], [], []
    for i in ids:
        t = tris[i]
        xs.extend((t.a[0], t.b[0], t.c[0])); ys.extend((t.a[1], t.b[1], t.c[1])); zs.extend((t.a[2], t.b[2], t.c[2]))
    return (min(xs), min(ys), min(zs)), (max(xs), max(ys), max(zs))


def _construir_bvh(tris, ids=None, folha=8):
    ids = list(range(len(tris))) if ids is None else ids
    bmin, bmax = _bbox_tris(tris, ids)
    no = _No(bmin, bmax)
    if len(ids) <= folha:
        no.ids = ids
        return no
    eixo = max(range(3), key=lambda k: bmax[k] - bmin[k])
    ids.sort(key=lambda i: tris[i].cent[eixo])
    meio = len(ids) // 2
    no.esq = _construir_bvh(tris, ids[:meio], folha)
    no.dir = _construir_bvh(tris, ids[meio:], folha)
    no.ids = None
    return no


def _raio_caixa(o, d, bmin, bmax):
    """Slab test; devolve t_entrada ou None."""
    tmin, tmax = 0.0, math.inf
    for k in range(3):
        oi, di = o[k], d[k]
        if abs(di) < 1e-15:
            if oi < bmin[k] or oi > bmax[k]:
                return None
            continue
        inv = 1.0 / di
        t1 = (bmin[k] - oi) * inv
        t2 = (bmax[k] - oi) * inv
        if t1 > t2:
            t1, t2 = t2, t1
        tmin = max(tmin, t1)
        tmax = min(tmax, t2)
        if tmin > tmax:
            return None
    return tmin


def _raio_tri(o, d, t):
    """Möller–Trumbore; devolve (t, u, v) ou None."""
    e1 = _sub(t.b, t.a)
    e2 = _sub(t.c, t.a)
    p = _cross(d, e2)
    det = _dot(e1, p)
    if abs(det) < 1e-14:
        return None
    inv = 1.0 / det
    s = _sub(o, t.a)
    u = _dot(s, p) * inv
    if u < -1e-9 or u > 1.0 + 1e-9:
        return None
    q = _cross(s, e1)
    v = _dot(d, q) * inv
    if v < -1e-9 or u + v > 1.0 + 1e-9:
        return None
    tt = _dot(e2, q) * inv
    if tt <= 1e-7:
        return None
    return tt, u, v


def _intersecao_proxima(no, o, d, tris, excluir=-1, t_limite=math.inf):
    melhor = None
    pilha = [no]
    while pilha:
        n = pilha.pop()
        if _raio_caixa(o, d, n.bmin, n.bmax) is None:
            continue
        if n.ids is not None:
            for i in n.ids:
                if i == excluir:
                    continue
                r = _raio_tri(o, d, tris[i])
                if r is not None and r[0] < t_limite and (melhor is None or r[0] < melhor):
                    melhor = r[0]
        else:
            pilha.append(n.esq); pilha.append(n.dir)
    return melhor


def _percentil(vals: list[float], p: float) -> float | None:
    if not vals:
        return None
    s = sorted(vals)
    k = min(len(s) - 1, max(0, int(math.ceil(p * len(s))) - 1))
    return s[k]


def _amostrar_espessura(tris, bvh, bico, limite_mm, max_amostras=AMOSTRAS_ESPESSURA):
    total_area = sum(t.area for t in tris)
    if total_area <= 0:
        return {"disponivel": False, "motivo": "Malha sem área."}
    n = min(max_amostras, len(tris))
    if len(tris) <= n:
        escolhidos = list(range(len(tris)))
    else:
        # Amostragem estratificada por área, determinística.
        acum = []
        s = 0.0
        for t in tris:
            s += t.area
            acum.append(s)
        escolhidos = []
        for i in range(n):
            alvo = total_area * (i + 0.5) / n
            j = min(len(acum) - 1, bisect_left(acum, alvo))
            if not escolhidos or escolhidos[-1] != j:
                escolhidos.append(j)
    espessuras = []
    # Origem ligeiramente dentro da superfície, direção para o interior.
    eps = 1e-3
    for i in escolhidos:
        t = tris[i]
        o = (t.cent[0] - t.nx * eps, t.cent[1] - t.ny * eps, t.cent[2] - t.nz * eps)
        d = (-t.nx, -t.ny, -t.nz)
        tt = _intersecao_proxima(bvh, o, d, tris, excluir=i, t_limite=2000.0)
        if tt is not None:
            espessuras.append(tt + eps)
    if not espessuras:
        return {"disponivel": False, "motivo": "A malha parece aberta ou demasiado complexa para medir a espessura por raios."}
    finas = [v for v in espessuras if v < limite_mm]
    p10 = _percentil(espessuras, 0.10)
    p50 = _percentil(espessuras, 0.50)
    return {
        "disponivel": True,
        "metodo": "interseção de raios superfície→superfície oposta, amostragem estratificada por área (estimativa geométrica)",
        "limite_mm": round(limite_mm, 3),
        "amostras_medidas": len(espessuras),
        "amostras_pedidas": len(escolhidos),
        "cobertura_area_pct": round(100.0 * len(espessuras) / max(1, len(escolhidos)), 1),
        "espessura_min_mm": round(min(espessuras), 3),
        "espessura_p10_mm": round(p10, 3) if p10 is not None else None,
        "espessura_mediana_mm": round(p50, 3) if p50 is not None else None,
        "limite_bico_mm": round(max(0.8, 1.5 * float(bico)), 3),
        "amostras_abaixo_limite": len(finas),
        "percentagem_amostras_abaixo_limite": round(100.0 * len(finas) / len(espessuras), 1),
        "area_estimada_abaixo_limite_mm2": round(total_area * len(finas) / len(espessuras), 1),
        "aviso": "Paredes finas é uma estimativa por raios na malha; pode falhar em geometrias abertas, sobrepostas ou muito finas. Confirma no Slicer.",
    }


def analisar_malha(vertices, triangulos, bico_mm: str = "0.4", *,
                   angulo_saliencia_graus: float = ANGULO_SALIENCIA_GRAUS,
                   max_triangulos_espessura: int = MAX_TRIANGULOS_ESPESSURA) -> dict:
    """Analisa uma malha indexada ou uma lista de triângulos de coordenadas.

    ``triangulos`` pode conter índices para ``vertices`` ou tuples de 3 pontos.
    Devolve um relatório JSON-serializável; nunca modifica a malha.
    """
    tris: list[_Tri] = []
    if triangulos and isinstance(triangulos[0][0], (int, float)):
        for idx, (i, j, k) in enumerate(triangulos):
            try:
                a, b, c = vertices[int(i)], vertices[int(j)], vertices[int(k)]
            except (IndexError, ValueError, TypeError):
                continue
            t = _tri_dados(tuple(map(float, a)), tuple(map(float, b)), tuple(map(float, c)), len(tris))
            if t is not None:
                tris.append(t)
    else:
        for tri in triangulos:
            try:
                a, b, c = (tuple(map(float, p)) for p in tri)
            except (ValueError, TypeError):
                continue
            t = _tri_dados(a, b, c, len(tris))
            if t is not None:
                tris.append(t)
    if not tris:
        return {"disponivel": False, "motivo": "Não há triângulos válidos para medir."}
    xs = [p for t in tris for p in (t.a[0], t.b[0], t.c[0])]
    ys = [p for t in tris for p in (t.a[1], t.b[1], t.c[1])]
    zs = [p for t in tris for p in (t.a[2], t.b[2], t.c[2])]
    bmin, bmax = (min(xs), min(ys), min(zs)), (max(xs), max(ys), max(zs))
    dim = [round(bmax[i] - bmin[i], 3) for i in range(3)]
    volume = sum(_dot(t.a, _cross(t.b, t.c)) for t in tris) / 6.0
    # Malhas fechadas com orientação invertida: usar o sinal do volume para
    # escolher a normal exterior. Malhas abertas podem ter volume enganador.
    if volume < 0:
        for t in tris:
            t.nx, t.ny, t.nz = -t.nx, -t.ny, -t.nz
        volume = -volume
    area_total = sum(t.area for t in tris)
    zmin, zmax = bmin[2], bmax[2]
    tolerancia = TOLERANCIA_CONTACTO_MM
    contacto = 0.0
    saliencia = 0.0
    frente_baixo = 0.0
    cos_limite = math.cos(math.radians(angulo_saliencia_graus))
    for t in tris:
        if t.nz < -0.5:
            frente_baixo += t.area
            if t.cent[2] <= zmin + tolerancia and abs(t.nz) >= 0.5:
                contacto += t.area
            elif t.nz <= -cos_limite:
                saliencia += t.area
    bvh = _construir_bvh(tris) if len(tris) <= max_triangulos_espessura else None
    if bvh is not None:
        paredes = _amostrar_espessura(tris, bvh, bico_mm, max(0.8, 1.5 * float(bico_mm)))
    else:
        paredes = {"disponivel": False, "motivo": f"Malha com {len(tris):,} triângulos: acima do limite para medir paredes finas em tempo útil.".replace(",", " ")}
    pct_contacto = (100.0 * contacto / area_total) if area_total else 0.0
    return {
        "disponivel": True,
        "metodo": "malha 3D original, sem alterações; paredes finas por raios (estimativa)",
        "dimensoes_mm": {"x": dim[0], "y": dim[1], "z": dim[2], "lista": dim},
        "caixa_mm": {"min": [round(x, 3) for x in bmin], "max": [round(x, 3) for x in bmax]},
        "volume_mm3": round(volume, 2),
        "area_superficie_mm2": round(area_total, 2),
        "area_contacto_mesa_mm2": round(contacto, 2),
        "percentagem_contacto_mesa": round(pct_contacto, 2),
        "contacto_mesa": {
            "area_mm2": round(contacto, 2),
            "base_projetada_mm2": round(dim[0] * dim[1], 2),
            "tolerancia_altura_mm": tolerancia,
            "nota": "Soma das faces viradas para baixo junto a Z mínimo; não inclui brim nem suportes.",
        },
        "saliencias": {
            "angulo_limite_graus": angulo_saliencia_graus,
            "area_mm2": round(saliencia, 2),
            "percentagem_superficie": round(100.0 * saliencia / area_total, 2) if area_total else 0.0,
            "area_total_virada_para_baixo_mm2": round(frente_baixo, 2),
            "nota": "Faces viradas para baixo com normal Z ≤ -cos(ângulo), excluindo a zona de contacto com a mesa. Indica onde os suportes podem ser necessários.",
        },
        "paredes_finas": paredes,
        "malha": {"triangulos": len(tris), "aberta_ou_orientacao_invertida": volume <= 0.0},
        "avisos": ([] if paredes.get("disponivel") else ["Paredes finas não medidas: " + str(paredes.get("motivo", "motivo desconhecido"))]),
    }
