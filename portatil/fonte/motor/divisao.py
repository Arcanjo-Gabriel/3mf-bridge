"""Divisão segura de modelos por um plano X/Y/Z com conectores pin/buraco.

O corte produz duas peças fechadas (manifold por arestas e vértices) a partir
de STL ou 3MF simples. O ficheiro de origem nunca é escrito. Se o plano não
for geometricamente seguro (fora da peça, sobre vértices/faces, malha aberta,
solução complexa não triangulável), o corte é bloqueado com uma mensagem clara.

Conectores: por omissão, a parte do lado negativo do eixo recebe pinos e a
parte do lado positivo recebe buracos. A folga é radial (o buraco tem
diâmetro do pino + 2×folga) e o fundo do buraco fica mais fundo que o pino.
O encaixe real depende de bico, filamento e calibração e exige teste físico.
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict

from .earcut import triangulate_loops
from .erros import ErroPreparacao
from .malha import Malha, caixa, normalizar, validar_malha

EIXOS = {"x": 0, "y": 1, "z": 2}
MIN_PECA_MM = 0.5
CONECTORES_PADRAO = {
    "numero": 2,
    "diametro_mm": 3.0,
    "folga_mm": 0.2,
    "profundidade_mm": 3.0,
}
_SEGMENTOS_CONECTOR = 24
_EPS = 1e-4


# ---- utilidades de coordenadas ---------------------------------------------

def eixo_indice(valor) -> int:
    if isinstance(valor, int) and valor in (0, 1, 2):
        return valor
    s = str(valor or "").strip().lower()
    if s in EIXOS:
        return EIXOS[s]
    raise ErroPreparacao("eixo-invalido", "Eixo de corte inválido. Usa X, Y ou Z.")


def _uv(p, axis: int) -> tuple[float, float]:
    if axis == 0:
        return (p[1], p[2])
    if axis == 1:
        return (p[2], p[0])
    return (p[0], p[1])


def _p3(u: float, v: float, w: float, axis: int) -> tuple[float, float, float]:
    if axis == 0:
        return (w, u, v)
    if axis == 1:
        return (v, w, u)
    return (u, v, w)


def _vd3(du: float, dv: float, dw: float, axis: int) -> tuple[float, float, float]:
    if axis == 0:
        return (dw, du, dv)
    if axis == 1:
        return (dv, dw, du)
    return (du, dv, dw)


def _chave2(u: float, v: float) -> tuple[float, float]:
    return (round(float(u), 5), round(float(v), 5))


def _area2(poly: list[tuple[float, float]]) -> float:
    s = 0.0
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        s += x1 * y2 - x2 * y1
    return s * 0.5


def _contem_ponto(loops: list[list[tuple[float, float]]], u: float, v: float) -> bool:
    dentro = False
    for poly in loops:
        n = len(poly)
        for i in range(n):
            x1, y1 = poly[i]
            x2, y2 = poly[(i + 1) % n]
            if (y1 > v) != (y2 > v):
                xint = x1 + (v - y1) * (x2 - x1) / (y2 - y1)
                if u < xint:
                    dentro = not dentro
    return dentro


def _limpar_loop(loop: list[tuple[float, float]]) -> list[tuple[float, float]]:
    saida: list[tuple[float, float]] = []
    for p in loop:
        if not saida or saida[-1] != p:
            saida.append(p)
    if len(saida) > 1 and saida[0] == saida[-1]:
        saida.pop()
    return saida


def _de_triplos(triplos: list[tuple[tuple[float, float, float], ...]]) -> Malha:
    vertices: list[tuple[float, float, float]] = []
    faces: list[tuple[int, int, int]] = []
    for tri in triplos:
        i = len(vertices)
        vertices.extend(tri)
        faces.append((i, i + 1, i + 2))
    return normalizar(vertices, faces)


# ---- corte por plano -------------------------------------------------------

def _ajustar_plano(malha: Malha, axis: int, cut: float, bmin, bmax) -> float:
    if not math.isfinite(cut):
        raise ErroPreparacao("corte-invalido", "A posição do plano de corte tem de ser um número finito.")
    low, high = bmin[axis] + MIN_PECA_MM, bmax[axis] - MIN_PECA_MM
    if cut < low - 1e-9 or cut > high + 1e-9:
        raise ErroPreparacao(
            "corte-fora-limites",
            f"O plano {('X', 'Y', 'Z')[axis]}={cut:.3f} mm não deixa duas peças com pelo menos {MIN_PECA_MM} mm. "
            f"Posições seguras neste eixo: {low:.3f}–{high:.3f} mm (relativas à caixa).",
        )
    for i in range(0, 61):
        delta = 0.0 if i == 0 else (0.001 * ((i + 1) // 2)) * (1 if i % 2 else -1)
        c = cut + delta
        if c < low or c > high:
            continue
        if all(abs(p[axis] - c) > 1e-4 for p in malha.vertices):
            return c
    raise ErroPreparacao(
        "corte-inseguro",
        "O plano de corte coincide com vértices ou faces da malha e não é geometricamente seguro. "
        "Escolhe outra posição (por exemplo, desloca o plano alguns décimos de milímetro).",
    )


def _clip_tri(tri_pts, dvals, manter_pos: bool):
    poly = []
    for i in range(3):
        cur = tri_pts[i]
        dc = dvals[i]
        nxt = tri_pts[(i + 1) % 3]
        dn = dvals[(i + 1) % 3]
        cur_in = dc >= 0 if manter_pos else dc <= 0
        nxt_in = dn >= 0 if manter_pos else dn <= 0
        if cur_in:
            poly.append((cur, dc))
        if cur_in != nxt_in:
            t = dc / (dc - dn)
            p = (
                cur[0] + t * (nxt[0] - cur[0]),
                cur[1] + t * (nxt[1] - cur[1]),
                cur[2] + t * (nxt[2] - cur[2]),
            )
            poly.append((p, 0.0))
    return poly


def _loops_das_arestas(arestas: list[tuple[tuple[float, float], tuple[float, float]]], axis: int) -> list[list[tuple[float, float]]]:
    if not arestas:
        raise ErroPreparacao(
            "corte-sem-seccao",
            "O plano não atravessa a peça (secção vazia). Escolhe uma posição dentro do modelo.",
        )
    adj: dict[tuple[float, float], list[tuple[float, float]]] = defaultdict(list)
    entrada = Counter()
    for a, b in arestas:
        adj[a].append(b)
        entrada[b] += 1
    for no, lista in adj.items():
        if len(lista) != 1 or entrada.get(no, 0) != 1:
            raise ErroPreparacao(
                "corte-inseguro",
                "A secção do corte é ambígua (arestas repetidas ou não fechadas). O plano pode passar numa aresta ou vértice; escolhe outra posição.",
            )
    usados: set[tuple[float, float]] = set()
    loops: list[list[tuple[float, float]]] = []
    for inicio in adj:
        if inicio in usados:
            continue
        loop = []
        atual = inicio
        while atual not in usados:
            usados.add(atual)
            loop.append(atual)
            atual = adj[atual][0]
        if atual != inicio:
            raise ErroPreparacao("corte-inseguro", "A secção do corte não forma ciclos fechados; o corte foi bloqueado.")
        loop = _limpar_loop(loop)
        if len(loop) < 3:
            raise ErroPreparacao("corte-inseguro", "A secção do corte tem um ciclo degenerado (menos de 3 pontos).")
        loops.append(loop)
    return loops


def _cortar_bruto(malha: Malha, axis: int, cut: float):
    tris_neg = []
    tris_pos = []
    segs_neg = []
    segs_pos = []
    for a, b, c in malha.triangulos:
        pa, pb, pc = malha.vertices[a], malha.vertices[b], malha.vertices[c]
        da, db, dc = pa[axis] - cut, pb[axis] - cut, pc[axis] - cut
        if da > 0 and db > 0 and dc > 0:
            tris_pos.append((pa, pb, pc))
            continue
        if da < 0 and db < 0 and dc < 0:
            tris_neg.append((pa, pb, pc))
            continue
        if da == 0 or db == 0 or dc == 0:
            # Não deve acontecer depois de _ajustar_plano; bloquear por segurança.
            raise ErroPreparacao(
                "corte-inseguro",
                "O plano de corte toca um vértice da malha; escolhe outra posição.",
            )
        ponto = (pa, pb, pc)
        dvals = (da, db, dc)
        for manter_pos, destino, segs in ((True, tris_pos, segs_pos), (False, tris_neg, segs_neg)):
            poly = _clip_tri(ponto, dvals, manter_pos)
            if len(poly) < 3:
                continue
            for i in range(1, len(poly) - 1):
                destino.append((poly[0][0], poly[i][0], poly[i + 1][0]))
            # A aresta de corte é a aresta do polígono com os dois extremos
            # no plano, na ordem do polígono (pode ser a aresta de fecho).
            aresta_corte = None
            n = len(poly)
            for i in range(n):
                p0, d0 = poly[i]
                p1, d1 = poly[(i + 1) % n]
                if d0 == 0.0 and d1 == 0.0:
                    aresta_corte = (p0, p1)
                    break
            if aresta_corte is None:
                raise ErroPreparacao(
                    "corte-inseguro",
                    "Um triângulo foi intersetado pelo plano de forma não suportada; escolhe outra posição.",
                )
            # As arestas da tampa seguem no sentido oposto às arestas do corte
            # no polígono lateral, para a malha ficar orientada.
            u0, v0 = _uv(aresta_corte[1], axis)
            u1, v1 = _uv(aresta_corte[0], axis)
            segs.append((_chave2(u0, v0), _chave2(u1, v1)))
    loops_neg = _loops_das_arestas(segs_neg, axis)
    loops_pos = _loops_das_arestas(segs_pos, axis)
    return {
        "tris_neg": tris_neg, "tris_pos": tris_pos,
        "loops_neg": loops_neg, "loops_pos": loops_pos,
    }


def _pertence_por_containment(loops, poly):
    area = abs(_area2(poly))
    melhor = None
    melhor_area = None
    px, py = poly[0]
    for cand in loops:
        if cand is poly:
            continue
        a = abs(_area2(cand))
        if a <= area + 1e-12:
            continue
        if _contem_ponto([cand], px, py) and (melhor_area is None or a < melhor_area):
            melhor, melhor_area = cand, a
    return melhor


def _triangular_tampa(loops: list[list[tuple[float, float]]], axis: int, w: float,
                      furos: list[tuple[float, float, float]] | None = None) -> list[tuple[tuple[float, float, float], ...]]:
    """Triangula a tampa planar, com buracos dos conectores."""
    loops = [_limpar_loop(l) for l in loops if len(_limpar_loop(l)) >= 3]
    if not loops:
        raise ErroPreparacao("corte-inseguro", "A tampa do corte ficou vazia.")
    furos = furos or []
    circulos = []
    for (u, v, r) in furos:
        pontos = []
        for i in range(_SEGMENTOS_CONECTOR):
            ang = 2.0 * math.pi * i / _SEGMENTOS_CONECTOR
            pontos.append(_chave2(u + r * math.cos(ang), v + r * math.sin(ang)))
        circulos.append(pontos)
    areas = [_area2(l) for l in loops]
    maior = max(range(len(loops)), key=lambda i: abs(areas[i]))
    sinal = 1 if areas[maior] >= 0 else -1
    exteriores = [l for l, a in zip(loops, areas) if (1 if a >= 0 else -1) == sinal]
    buracos = [l for l, a in zip(loops, areas) if (1 if a >= 0 else -1) != sinal]
    if not exteriores:
        exteriores = [loops[maior]]
        buracos = []
    grupos: list[tuple[list[tuple[float, float]], list[list[tuple[float, float]]]]] = [(ext, []) for ext in exteriores]
    for buraco in buracos + circulos:
        pai = _pertence_por_containment(exteriores, buraco)
        if pai is None:
            raise ErroPreparacao(
                "corte-inseguro",
                "Há um contorno da secção (ou um conector) fora das tampas fechadas; o corte foi bloqueado.",
            )
        idx = exteriores.index(pai)
        grupos[idx][1].append(buraco)
    saida = []
    for externo, lista_furos in grupos:
        tris_idx = triangulate_loops(externo, lista_furos)
        if not tris_idx:
            raise ErroPreparacao(
                "corte-inseguro",
                "Não foi possível triangular a secção do corte com segurança. Escolhe outra posição.",
            )
        pontos = list(externo) + [p for h in lista_furos for p in h]
        sinal_ext = 1 if _area2(externo) >= 0 else -1
        for ia, ib, ic in tris_idx:
            a, b, c = pontos[ia], pontos[ib], pontos[ic]
            ta = (b[0] - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (b[1] - a[1])
            if ta == 0.0:
                continue
            if (1 if ta > 0 else -1) != sinal_ext:
                b, c = c, b
            saida.append((_p3(a[0], a[1], w, axis), _p3(b[0], b[1], w, axis), _p3(c[0], c[1], w, axis)))
    return saida


def _montar_malha(tris_brutos, loops, axis, cut, furos=None, extras=None) -> Malha:
    triplos = list(tris_brutos)
    triplos.extend(_triangular_tampa(loops, axis, cut, furos=furos))
    if extras:
        triplos.extend(extras)
    return _de_triplos(triplos)


def cortar_malha(malha: Malha, eixo, posicao_mm: float | None = None, *,
                 posicao_absoluta_mm: float | None = None) -> dict:
    """Corta uma malha por um plano X/Y/Z, devolvendo duas peças fechadas.

    A posição pode ser relativa ao mínimo da caixa (``posicao_mm``) ou
    absoluta (``posicao_absoluta_mm``). O resultado inclui as malhas em
    ``pecas`` (não é JSON) e os metadados em ``metadados``.
    """
    axis = eixo_indice(eixo)
    bmin, bmax = caixa(malha)
    if posicao_absoluta_mm is not None:
        cut = float(posicao_absoluta_mm)
        rel = cut - bmin[axis]
    else:
        if posicao_mm is None:
            raise ErroPreparacao("corte-invalido", "Indica a posição do plano de corte em mm.")
        rel = float(posicao_mm)
        cut = bmin[axis] + rel
    dim = bmax[axis] - bmin[axis]
    if dim <= 0:
        raise ErroPreparacao("corte-invalido", "A peça não tem dimensão neste eixo.")
    if not (0.0 < rel < dim):
        raise ErroPreparacao(
            "corte-fora-limites",
            f"A posição {rel:.3f} mm está fora da caixa da peça neste eixo (0–{dim:.3f} mm).",
        )
    cut_efetivo = _ajustar_plano(malha, axis, cut, bmin, bmax)
    bruto = _cortar_bruto(malha, axis, cut_efetivo)
    neg = _montar_malha(bruto["tris_neg"], bruto["loops_neg"], axis, cut_efetivo)
    pos = _montar_malha(bruto["tris_pos"], bruto["loops_pos"], axis, cut_efetivo)
    vn, vp = validar_malha(neg), validar_malha(pos)
    if not vn["valida"] or not vp["valida"]:
        erros = []
        if not vn["valida"]:
            erros.append("peça 1: " + "; ".join(vn["erros"][:3]))
        if not vp["valida"]:
            erros.append("peça 2: " + "; ".join(vp["erros"][:3]))
        raise ErroPreparacao(
            "corte-inseguro",
            "O corte não produziu duas peças fechadas/manifold. Nada foi alterado. " + " | ".join(erros),
        )
    return {
        "axis": axis,
        "cut": cut_efetivo,
        "posicao_relativa_mm": round(cut_efetivo - bmin[axis], 4),
        "posicao_absoluta_mm": round(cut_efetivo, 4),
        "caixa_original": (bmin, bmax),
        "bruto": bruto,
        "pecas": [neg, pos],
        "validacao": [vn, vp],
    }


# ---- conectores ------------------------------------------------------------

def normalizar_conectores(opcoes) -> dict:
    if opcoes is None or opcoes is False:
        return {"ativo": False, **CONECTORES_PADRAO}
    if opcoes is True:
        opcoes = {}
    if not isinstance(opcoes, dict):
        raise ErroPreparacao("conectores-invalidos", "As opções dos conectores têm de ser um objeto.")
    ativo = bool(opcoes.get("ativo", True))
    try:
        numero = int(opcoes.get("numero", CONECTORES_PADRAO["numero"]))
        diametro = float(str(opcoes.get("diametro_mm", CONECTORES_PADRAO["diametro_mm"])).replace(",", "."))
        folga = float(str(opcoes.get("folga_mm", CONECTORES_PADRAO["folga_mm"])).replace(",", "."))
        profundidade = float(str(opcoes.get("profundidade_mm", CONECTORES_PADRAO["profundidade_mm"])).replace(",", "."))
    except (TypeError, ValueError) as e:
        raise ErroPreparacao("conectores-invalidos", "Os valores dos conectores têm de ser numéricos.") from e
    if not (1 <= numero <= 8):
        raise ErroPreparacao("conectores-invalidos", "O número de conectores tem de estar entre 1 e 8.")
    if not (1.0 <= diametro <= 30.0):
        raise ErroPreparacao("conectores-invalidos", "O diâmetro do pino tem de estar entre 1 e 30 mm.")
    if not (0.0 <= folga <= 1.0):
        raise ErroPreparacao("conectores-invalidos", "A folga radial tem de estar entre 0 e 1 mm.")
    if not (0.5 <= profundidade <= 100.0):
        raise ErroPreparacao("conectores-invalidos", "A profundidade do pino tem de estar entre 0.5 e 100 mm.")
    return {
        "ativo": ativo, "numero": numero, "diametro_mm": diametro, "folga_mm": folga,
        "profundidade_mm": profundidade,
    }


def _pontos_circulo(u: float, v: float, r: float, n: int = 12):
    return [(u + r * math.cos(2 * math.pi * i / n), v + r * math.sin(2 * math.pi * i / n)) for i in range(n)]


def _dentro_com_folga(loops, u: float, v: float, r: float) -> bool:
    if not _contem_ponto(loops, u, v):
        return False
    for pu, pv in _pontos_circulo(u, v, r, 12):
        if not _contem_ponto(loops, pu, pv):
            return False
    return True


def _escolher_posicoes(loops, numero: int, r_necessario: float, separacao: float) -> list[tuple[float, float]]:
    xs = [p[0] for l in loops for p in l]
    ys = [p[1] for l in loops for p in l]
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    passo = max(0.25, min(1.0, r_necessario * 0.8))
    nx = max(3, min(90, int((x1 - x0) / passo) + 1))
    ny = max(3, min(90, int((y1 - y0) / passo) + 1))
    candidatos: list[tuple[float, float]] = []
    for i in range(nx):
        u = x0 + (x1 - x0) * (i + 0.5) / nx
        for j in range(ny):
            v = y0 + (y1 - y0) * (j + 0.5) / ny
            if _dentro_com_folga(loops, u, v, r_necessario):
                candidatos.append((u, v))
    if not candidatos:
        raise ErroPreparacao(
            "conectores-sem-espaco",
            f"Não há zona interior na face de corte com margem para um conector de raio {r_necessario:.2f} mm. "
            "Reduz o diâmetro/folga, usa outra posição de corte ou desliga os conectores.",
        )
    # Um conector fica ao centro da zona útil. Vários começam numa ponta da
    # zona útil e são distribuídos pelo método do ponto mais afastado, para
    # ocuparem o comprimento/dispersão disponível em vez de ficarem juntos.
    cu = sum(p[0] for p in candidatos) / len(candidatos)
    cv = sum(p[1] for p in candidatos) / len(candidatos)
    if numero == 1:
        escolhidos = [min(candidatos, key=lambda p: (p[0] - cu) ** 2 + (p[1] - cv) ** 2)]
    else:
        xs = [p[0] for p in candidatos]
        ys = [p[1] for p in candidatos]
        usar_u = (max(xs) - min(xs)) >= (max(ys) - min(ys))
        cmin = min(xs) if usar_u else min(ys)
        cmax = max(xs) if usar_u else max(ys)
        ccentro = (cmin + cmax) / 2.0
        # Ponta inferior da zona útil, o mais perto possível do eixo curto.
        primeira = min(
            candidatos,
            key=lambda p: (
                (p[0] if usar_u else p[1] - cmin),
                abs((p[1] if usar_u else p[0]) - (cv if usar_u else cu)),
            ),
        )
        escolhidos = [primeira]
    while len(escolhidos) < numero:
        melhor = None
        melhor_dist = -1.0
        for cand in candidatos:
            d_min = min(math.dist(cand, e) for e in escolhidos)
            if d_min >= separacao and d_min > melhor_dist:
                melhor, melhor_dist = cand, d_min
        if melhor is None:
            raise ErroPreparacao(
                "conectores-sem-espaco",
                f"Não há espaço seguro para {numero} conectores com este diâmetro/folga nesta face de corte; "
                f"o máximo seguro é {len(escolhidos)}. Reduz o número ou o diâmetro, escolhe outro plano ou desliga os conectores.",
            )
        escolhidos.append(melhor)
    return [(round(u, 4), round(v, 4)) for u, v in escolhidos]


def _espessura_ao_longo(triangulos, axis: int, direcao: int, u: float, v: float, w0: float) -> float:
    """Distância (a partir de w0) até à primeira superfície ao longo do eixo."""
    eps = 1e-4
    melhor = None
    for tri in triangulos:
        ps = []
        for p in tri:
            pu, pv = _uv(p, axis)
            ps.append((pu, pv, p[axis]))
        (u1, v1, w1), (u2, v2, w2), (u3, v3, w3) = ps
        den = (v2 - v3) * (u1 - u3) + (u3 - u2) * (v1 - v3)
        if abs(den) < 1e-14:
            continue
        l1 = ((v2 - v3) * (u - u3) + (u3 - u2) * (v - v3)) / den
        l2 = ((v3 - v1) * (u - u3) + (u1 - u3) * (v - v3)) / den
        l3 = 1.0 - l1 - l2
        if l1 < -1e-9 or l2 < -1e-9 or l3 < -1e-9:
            continue
        w = l1 * w1 + l2 * w2 + l3 * w3
        dist = (w - w0) * direcao
        if dist > eps and (melhor is None or dist < melhor):
            melhor = dist
    return melhor if melhor is not None else 0.0


def _circ_tri(a, b, c, desejado):
    ux, uy, uz = b[0] - a[0], b[1] - a[1], b[2] - a[2]
    vx, vy, vz = c[0] - a[0], c[1] - a[1], c[2] - a[2]
    nx, ny, nz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
    if nx * desejado[0] + ny * desejado[1] + nz * desejado[2] < 0:
        return (a, c, b)
    return (a, b, c)


def _geometria_conector(centros, raio: float, altura: float, axis: int, cut: float, direcao: int,
                        tipo: str) -> list[tuple[tuple[float, float, float], ...]]:
    """Cilindro do pino (tipo='pino') ou parede+fundo do buraco (tipo='buraco')."""
    n = _SEGMENTOS_CONECTOR
    saida = []
    for u, v in centros:
        anel0 = []
        anel1 = []
        for i in range(n):
            ang = 2.0 * math.pi * i / n
            du, dv = math.cos(ang), math.sin(ang)
            anel0.append(_p3(u + raio * du, v + raio * dv, cut, axis))
            anel1.append(_p3(u + raio * du, v + raio * dv, cut + direcao * altura, axis))
        for i in range(n):
            j = (i + 1) % n
            ang = 2.0 * math.pi * (i + 0.5) / n
            radial = _vd3(math.cos(ang), math.sin(ang), 0.0, axis)
            desejado = radial if tipo == "pino" else (-radial[0], -radial[1], -radial[2])
            saida.append(_circ_tri(anel0[i], anel0[j], anel1[j], desejado))
            saida.append(_circ_tri(anel0[i], anel1[j], anel1[i], desejado))
        centro_far = _p3(u, v, cut + direcao * altura, axis)
        eixo_v = _vd3(0.0, 0.0, float(direcao), axis)
        desejado_tampa = eixo_v if tipo == "pino" else (-eixo_v[0], -eixo_v[1], -eixo_v[2])
        for i in range(n):
            j = (i + 1) % n
            saida.append(_circ_tri(centro_far, anel1[i], anel1[j], desejado_tampa))
    return saida


def _aplicar_conectores(malha_original: Malha, axis: int, cut: float, bruto: dict,
                        base_neg: Malha, base_pos: Malha, opcoes: dict, bico: str) -> tuple[Malha, Malha, dict]:
    ops = normalizar_conectores(opcoes)
    if not ops["ativo"]:
        return base_neg, base_pos, {
            "pedidos": False, "aplicados": False, "opcoes": ops, "colocados": [], "avisos": [],
            "nota": "Corte sem conectores.",
        }
    loops = bruto["loops_pos"]
    r_pino = ops["diametro_mm"] / 2.0
    folga = ops["folga_mm"]
    r_buraco = r_pino + folga
    folga_fundo = max(folga, 0.2)
    margem = max(0.8, 2.0 * float(bico))
    min_altura = max(0.8, 2.0 * float(bico))
    centros = _escolher_posicoes(loops, ops["numero"], r_buraco + margem,
                                 separacao=2.0 * r_buraco + margem)
    # Pinos no lado negativo (omissão); buracos no positivo.
    pinos_em_neg = True
    direcao = 1 if pinos_em_neg else -1
    malha_buracos = base_pos if pinos_em_neg else base_neg
    tris_buracos = [(malha_buracos.vertices[a], malha_buracos.vertices[b], malha_buracos.vertices[c])
                    for a, b, c in malha_buracos.triangulos]
    espessuras = []
    for u, v in centros:
        amostras = [(u, v)] + _pontos_circulo(u, v, r_buraco + 0.5 * margem, 8)
        for au, av in amostras:
            t = _espessura_ao_longo(tris_buracos, axis, direcao, au, av, cut)
            if t <= 0:
                raise ErroPreparacao(
                    "conectores-parede-fina",
                    "Não foi possível medir a espessura da peça no local do buraco; o conector foi bloqueado por segurança.",
                )
            espessuras.append(t + 0.0001)
    espessura_min = min(espessuras)
    max_pino = math.floor((espessura_min - folga_fundo - margem) * 10.0) / 10.0
    if max_pino < min_altura:
        raise ErroPreparacao(
            "conectores-parede-fina",
            f"A parede da peça no local do buraco é demasiado fina ({espessura_min:.2f} mm): um buraco com folga de fundo "
            f"e margem de parede segura precisaria de mais material. Máximo de profundidade de pino: {max(0.0, max_pino):.1f} mm; "
            f"mínimo aceitável: {min_altura:.1f} mm. Reduz a profundidade, usa outra posição de corte ou desliga os conectores.",
        )
    pedida = ops["profundidade_mm"]
    altura_pino = min(pedida, max_pino)
    altura_pino = math.floor(altura_pino * 10.0) / 10.0
    if altura_pino < min_altura:
        altura_pino = max_pino
    profundidade_buraco = altura_pino + folga_fundo
    avisos = []
    ajustada = altura_pino + 1e-9 < pedida
    if ajustada:
        avisos.append({
            "codigo": "conector-profundidade-ajustada",
            "nivel": "aviso",
            "mensagem": f"Profundidade do pino ajustada de {pedida:.1f} para {altura_pino:.1f} mm para não atravessar a parede "
                        f"(espessura local mínima {espessura_min:.2f} mm; margem de parede {margem:.1f} mm; folga de fundo {folga_fundo:.1f} mm).",
        })
    if folga <= 0:
        avisos.append({"codigo": "conector-sem-folga", "nivel": "aviso", "mensagem": "Folga radial 0: o encaixe pode não montar devido à expansão do filamento."})
    # Tampas com furos e geometria dos conectores.
    furos_pino = [(u, v, r_pino) for u, v in centros]
    furos_buraco = [(u, v, r_buraco) for u, v in centros]
    pins_tris = _geometria_conector(centros, r_pino, altura_pino, axis, cut, direcao, "pino")
    holes_tris = _geometria_conector(centros, r_buraco, profundidade_buraco, axis, cut, direcao, "buraco")
    if pinos_em_neg:
        neg = _montar_malha(bruto["tris_neg"], bruto["loops_neg"], axis, cut, furos=furos_pino, extras=pins_tris)
        pos = _montar_malha(bruto["tris_pos"], bruto["loops_pos"], axis, cut, furos=furos_buraco, extras=holes_tris)
        pinos_parte, buracos_parte = 1, 2
    else:
        neg = _montar_malha(bruto["tris_neg"], bruto["loops_neg"], axis, cut, furos=furos_buraco, extras=holes_tris)
        pos = _montar_malha(bruto["tris_pos"], bruto["loops_pos"], axis, cut, furos=furos_pino, extras=pins_tris)
        pinos_parte, buracos_parte = 2, 1
    vn, vp = validar_malha(neg), validar_malha(pos)
    if not vn["valida"] or not vp["valida"]:
        erros = []
        if not vn["valida"]:
            erros.append("peça 1: " + "; ".join(vn["erros"][:3]))
        if not vp["valida"]:
            erros.append("peça 2: " + "; ".join(vp["erros"][:3]))
        raise ErroPreparacao(
            "corte-inseguro",
            "Os conectores não puderam ser unidos mantendo as peças fechadas/manifold. Nada foi alterado. " + " | ".join(erros),
        )
    n = _SEGMENTOS_CONECTOR
    area_pino = 0.5 * n * r_pino * r_pino * math.sin(2.0 * math.pi / n)
    area_buraco = 0.5 * n * r_buraco * r_buraco * math.sin(2.0 * math.pi / n)
    colocados = []
    for u, v in centros:
        p_face = _p3(u, v, cut, axis)
        colocados.append({
            "u": round(u, 4), "v": round(v, 4),
            "centro_face_mm": [round(x, 4) for x in p_face],
        })
    info = {
        "pedidos": True, "aplicados": True, "opcoes": ops,
        "colocados": colocados,
        "pinos_na_parte": pinos_parte, "buracos_na_parte": buracos_parte,
        "diametro_pino_mm": round(ops["diametro_mm"], 3),
        "diametro_buraco_mm": round(ops["diametro_mm"] + 2 * folga, 3),
        "folga_radial_mm": round(folga, 3), "folga_diametral_mm": round(2 * folga, 3),
        "folga_fundo_mm": round(folga_fundo, 3),
        "profundidade_pino_mm": round(altura_pino, 3),
        "profundidade_buraco_mm": round(profundidade_buraco, 3),
        "espessura_local_minima_mm": round(espessura_min, 2),
        "margem_parede_mm": round(margem, 2),
        "altura_minima_aceitavel_mm": round(min_altura, 2),
        "profundidade_ajustada": bool(ajustada),
        "volume_pinos_estimado_mm3": round(area_pino * altura_pino * ops["numero"], 2),
        "volume_buracos_estimado_mm3": round(area_buraco * profundidade_buraco * ops["numero"], 2),
        "sinal_folga": "positivo: o buraco é maior que o pino",
        "avisos": avisos,
        "nota": "A folga é radial e explícita. O encaixe depende do bico, do filamento e da calibração da impressora e tem de ser testado fisicamente; não há garantia de ajuste.",
    }
    return neg, pos, info


def analisar_corte(caminho: str, eixo, posicao_mm: float, conectores=None, bico: str = "0.4",
                   origem_malha: Malha | None = None) -> dict:
    """Executa o corte (em memória) e devolve metadados + malhas das peças."""
    from .malha import ler_malha

    if origem_malha is None:
        malha, meta = ler_malha(caminho)
    else:
        malha, meta = origem_malha, {"tipo": "memoria"}
    base_val = validar_malha(malha)
    if not base_val["valida"]:
        raise ErroPreparacao(
            "corte-inseguro",
            "A malha de origem não é fechada/manifold e o corte seguro não é possível. "
            + " ".join(base_val["erros"][:3])
            + " Corrige a malha no CAD ou exporta de novo o STL/3MF simples.",
        )
    axis = eixo_indice(eixo)
    bmin, bmax = caixa(malha)
    dims = [bmax[i] - bmin[i] for i in range(3)]
    info0 = cortar_malha(malha, axis, posicao_mm)
    cut = info0["cut"]
    neg_base, pos_base = info0["pecas"]
    neg, pos, con_info = _aplicar_conectores(malha, axis, cut, info0["bruto"], neg_base, pos_base,
                                             conectores, bico)
    partes = []
    for i, m in ((1, neg), (2, pos)):
        papel = "nenhum"
        if con_info.get("aplicados"):
            if con_info.get("pinos_na_parte") == i:
                papel = "pinos"
            elif con_info.get("buracos_na_parte") == i:
                papel = "buracos"
        val = validar_malha(m)
        mn, mx = caixa(m)
        partes.append({
            "indice": i,
            "lado": "negativo" if i == 1 else "positivo",
            "lado_eixo": ("-" if i == 1 else "+") + ("XYZ"[axis]),
            "dimensoes_mm": {"x": round(mx[0] - mn[0], 3), "y": round(mx[1] - mn[1], 3), "z": round(mx[2] - mn[2], 3)},
            "caixa_mm": {"min": [round(x, 3) for x in mn], "max": [round(x, 3) for x in mx]},
            "volume_mm3": val["volume_mm3"], "area_mm2": val["area_mm2"],
            "triangulos": val["triangulos"], "validacao": {
                k: val[k] for k in ("valida", "estanque", "manifold", "manifold_arestas", "manifold_vertices",
                                    "orientacao_consistente", "componentes", "arestas_abertas", "arestas_nao_manifold",
                                    "arestas_inconsistentes", "vertices_nao_manifold", "erros")
            },
            "papel_conectores": papel,
            "volumes_esperados_mm3": None,
        })
    # Referências de volume dos conectores (só para o relatório).
    if con_info.get("aplicados"):
        base_vols = [validar_malha(neg_base)["volume_mm3"], validar_malha(pos_base)["volume_mm3"]]
        for i, p in enumerate(partes):
            if p["papel_conectores"] == "pinos":
                p["volumes_esperados_mm3"] = round(base_vols[i] + con_info["volume_pinos_estimado_mm3"], 2)
            elif p["papel_conectores"] == "buracos":
                p["volumes_esperados_mm3"] = round(base_vols[i] - con_info["volume_buracos_estimado_mm3"], 2)
    avisos = []
    if abs(cut - (bmin[axis] + posicao_mm)) > 1e-9:
        avisos.append({
            "codigo": "corte-posicao-ajustada", "nivel": "aviso",
            "mensagem": f"O plano foi deslocado {cut - (bmin[axis] + posicao_mm):+.4f} mm para não coincidir com vértices/faces da malha.",
        })
    avisos.extend(con_info.get("avisos", []))
    avisos.append({
        "codigo": "encaixe-teste-fisico", "nivel": "info",
        "mensagem": "O encaixe dos conectores depende do bico, do filamento e da calibração; imprime uma amostra e testa fisicamente antes da peça final.",
    })
    resultado = {
        "ok": True,
        "eixo": "XYZ"[axis], "eixo_indice": axis,
        "caixa_original_mm": {"min": [round(x, 3) for x in bmin], "max": [round(x, 3) for x in bmax]},
        "dimensoes_originais_mm": {"x": round(dims[0], 3), "y": round(dims[1], 3), "z": round(dims[2], 3)},
        "posicao_relativa_mm": round(info0["posicao_relativa_mm"], 4),
        "posicao_absoluta_mm": round(cut, 4),
        "limites_validos_relativos_mm": {"min": MIN_PECA_MM, "max": round(dims[axis] - MIN_PECA_MM, 3)},
        "partes": partes,
        "conectores": con_info,
        "origem": meta,
        "volume_original_mm3": round(validar_malha(malha)["volume_mm3"], 3),
        "soma_volumes_partes_mm3": round(sum(p["volume_mm3"] for p in partes), 3),
        "avisos": avisos,
        "garantia": False,
        "nota": "Sugestão geométrica: o corte só é aceite depois de cada peça ser validada e fatiada no slicer. O original não é alterado.",
    }
    return {"resultado": resultado, "malhas": [neg, pos], "original": malha, "meta": meta}


def planear_corte(caminho: str, eixo, posicao_mm: float, conectores=None, bico: str = "0.4") -> dict:
    return analisar_corte(caminho, eixo, posicao_mm, conectores, bico)["resultado"]
