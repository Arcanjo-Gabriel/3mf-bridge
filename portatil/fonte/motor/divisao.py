"""Divisão segura de modelos por planos de corte com conectores.

- Planos alinhados aos eixos X/Y/Z ou **oblíquos** (normal 3D arbitrária) e
  vários cortes em sequência, produzindo N fragmentos fechados/manifold.
- Conectores: pino/buraco (omissão), cauda de andorinha, encaixe em L,
  ímanes e alojamentos para parafuso/inserto (cegos, dos dois lados), com
  presets e validação de paredes finas.
- O ficheiro de origem nunca é escrito. Se qualquer peça não ficar fechada
  (estanque, manifold por arestas e vértices, orientação consistente), o
  plano inteiro é bloqueado com uma mensagem clara.

A aplicação exige confirmação explícita + SHA do plano mostrado, feita pelo
serviço; cada saída fica numa pasta nova. Nunca se imprime nem envia nada
para a impressora.
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict

from .earcut import triangulate_loops
from .erros import ErroPreparacao
from .malha import Malha, caixa, normalizar, validar_malha

EIXOS = {"x": 0, "y": 1, "z": 2}
MIN_PECA_MM = 0.5
MAX_CORTES = 6
MAX_PARTES = 12
_SEGMENTOS_CONECTOR = 24
CONECTORES_PADRAO = {
    "ativo": True,
    "tipo": "pino",
    "numero": 2,
    "diametro_mm": 3.0,
    "folga_mm": 0.2,
    "profundidade_mm": 3.0,
    "angulo_graus": 10.0,
    "comprimento_mm": 6.0,
    "espessura_mm": 1.5,
    "rotacao_graus": None,
}
TIPOS_CONECTOR = ("pino", "cauda_andorinha", "encaixe_L", "iman", "parafuso")
_ALIAS_TIPO = {
    "pino": "pino", "pin": "pino", "buraco": "pino", "pinos": "pino",
    "cauda_andorinha": "cauda_andorinha", "cauda-de-andorinha": "cauda_andorinha",
    "cauda de andorinha": "cauda_andorinha", "dovetail": "cauda_andorinha",
    "rabo_andorinha": "cauda_andorinha", "rabo-de-andorinha": "cauda_andorinha",
    "encaixe_l": "encaixe_L", "encaixe-l": "encaixe_L", "encaixe em l": "encaixe_L",
    "l": "encaixe_L", "l_fit": "encaixe_L", "fit_l": "encaixe_L",
    "iman": "iman", "íman": "iman", "imanes": "iman", "ímanes": "iman",
    "magnet": "iman", "magnete": "iman", "magnetos": "iman",
    "parafuso": "parafuso", "parafusos": "parafuso", "screw": "parafuso",
    "inserto": "parafuso", "insertos": "parafuso", "insert": "parafuso",
}
# Presets conservadores: nome -> opções (sobrepõem-se ao padrão e à opção do utilizador).
PRESETS_CONECTORES = {
    "pino_pla": {"tipo": "pino", "numero": 2, "diametro_mm": 3.0, "folga_mm": 0.20, "profundidade_mm": 3.0},
    "pino_petg": {"tipo": "pino", "numero": 2, "diametro_mm": 3.0, "folga_mm": 0.25, "profundidade_mm": 3.0},
    "cauda_andorinha_8": {
        "tipo": "cauda_andorinha", "numero": 1, "diametro_mm": 8.0, "folga_mm": 0.20,
        "profundidade_mm": 4.0, "angulo_graus": 10.0, "comprimento_mm": 8.0,
    },
    "encaixe_l_4": {
        "tipo": "encaixe_L", "numero": 1, "diametro_mm": 4.0, "folga_mm": 0.20,
        "profundidade_mm": 4.0, "comprimento_mm": 8.0, "espessura_mm": 1.5,
    },
    "iman_6x2": {"tipo": "iman", "numero": 2, "diametro_mm": 6.0, "folga_mm": 0.10, "profundidade_mm": 2.0},
    "parafuso_m3_inserto": {
        "tipo": "parafuso", "numero": 2, "diametro_mm": 4.0, "folga_mm": 0.10, "profundidade_mm": 4.0,
    },
}


# ---- utilidades de vetores / 2D --------------------------------------------

def _dot(a, b) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _norm(a):
    comp = math.sqrt(_dot(a, a))
    if not math.isfinite(comp) or comp < 1e-12:
        raise ErroPreparacao("corte-invalido", "A normal do corte não pode ser nula.")
    return (a[0] / comp, a[1] / comp, a[2] / comp)


def _normal_eixo(axis: int):
    return tuple(1.0 if i == axis else 0.0 for i in range(3))


def eixo_indice(valor) -> int:
    if isinstance(valor, int) and valor in (0, 1, 2):
        return valor
    s = str(valor or "").strip().lower()
    if s in EIXOS:
        return EIXOS[s]
    raise ErroPreparacao("eixo-invalido", "Eixo de corte inválido. Usa X, Y ou Z.")


def _eixo_de_normal(n) -> int | None:
    for i in range(3):
        if abs(abs(n[i]) - 1.0) < 1e-9 and all(abs(n[j]) < 1e-9 for j in range(3) if j != i):
            return i
    return None


def _frame_axis(axis: int, cut: float | None) -> dict:
    """Enquadramento ortonormado (u, v, n) que reproduz o mapeamento histórico."""
    if axis == 0:
        n, U, V = (1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)
    elif axis == 1:
        n, U, V = (0.0, 1.0, 0.0), (0.0, 0.0, 1.0), (1.0, 0.0, 0.0)
    else:
        n, U, V = (0.0, 0.0, 1.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0)
    origem = (n[0] * (cut or 0.0), n[1] * (cut or 0.0), n[2] * (cut or 0.0))
    return {"n": n, "u": U, "v": V, "origem": origem}


def _frame_de(normal, offset: float) -> dict:
    """Plano ``dot(normal, p) = offset`` com base (u, v, n) destra."""
    n = _norm(normal)
    axis = _eixo_de_normal(n)
    if axis is not None:
        base = _frame_axis(axis, offset)
        if n[axis] > 0:
            return base
        # Normal negativa: mantém base destra (u × v = n).
        if axis == 0:
            U, V = (0.0, 1.0, 0.0), (0.0, 0.0, -1.0)
        elif axis == 1:
            U, V = (0.0, 0.0, 1.0), (-1.0, 0.0, 0.0)
        else:
            U, V = (1.0, 0.0, 0.0), (0.0, -1.0, 0.0)
        origem = (n[0] * offset, n[1] * offset, n[2] * offset)
        return {"n": n, "u": U, "v": V, "origem": origem}
    ref_i = min(range(3), key=lambda i: abs(n[i]))
    ref = tuple(1.0 if i == ref_i else 0.0 for i in range(3))
    U = _norm(_cross(ref, n))
    V = _cross(n, U)
    origem = (n[0] * offset, n[1] * offset, n[2] * offset)
    return {"n": n, "u": U, "v": V, "origem": origem}


def _frame_p3(f, u: float, v: float, w: float = 0.0):
    o, U, V, n = f["origem"], f["u"], f["v"], f["n"]
    return (
        o[0] + U[0] * u + V[0] * v + n[0] * w,
        o[1] + U[1] * u + V[1] * v + n[1] * w,
        o[2] + U[2] * u + V[2] * v + n[2] * w,
    )


def _frame_uv(f, p):
    o = f["origem"]
    d = (p[0] - o[0], p[1] - o[1], p[2] - o[2])
    return (_dot(d, f["u"]), _dot(d, f["v"]))


def _frame_w(f, p) -> float:
    o = f["origem"]
    return _dot((p[0] - o[0], p[1] - o[1], p[2] - o[2]), f["n"])


def _chave2(u: float, v: float) -> tuple[float, float]:
    # Sem arredondamento aqui: em planos oblíquos, arredondar em 2D e projetar
    # em 3D deixa de coincidir com as arestas laterais (que ficam em 3D exato).
    # A fusão de pontos quase coincidentes é feita em _fundir_nos (1e-4 mm) e
    # o arredondamento final em 3D é feito por malha.normalizar.
    return (float(u), float(v))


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


def _de_triplos(triplos: list[tuple[tuple[float, float, float], ...]], atributos=None) -> Malha:
    vertices: list[tuple[float, float, float]] = []
    faces: list[tuple[int, int, int]] = []
    for tri in triplos:
        i = len(vertices)
        vertices.extend(tri)
        faces.append((i, i + 1, i + 2))
    # 9 casas: malhas com micro-ressaltos (1e-7 mm) não podem colapsar na
    # tampa do corte, ou ficariam triângulos degenerados/arestas abertas.
    return normalizar(vertices, faces, casas=9, atributos=atributos, area_minima=1e-30)


# ---- corte por plano (eixo ou oblíquo) -------------------------------------

def _ajustar_offset(malha: Malha, normal, cut: float, low: float, high: float) -> float:
    if not math.isfinite(cut):
        raise ErroPreparacao("corte-invalido", "A posição do plano de corte tem de ser um número finito.")
    for i in range(0, 61):
        delta = 0.0 if i == 0 else (0.01 * ((i + 1) // 2)) * (1 if i % 2 else -1)
        c = cut + delta
        if c < low or c > high:
            continue
        # 1e-3 mm de margem: um plano a 1 µm de um vértice cria triângulos
        # degenerados e arredondamentos instáveis na secção.
        if all(abs(_dot(p, normal) - c) > 1e-3 for p in malha.vertices):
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


def _atributos_nao_uniformes(attr) -> list[str]:
    """Nomes de atributos paint_* com árvore de subdivisão com estados diferentes."""
    if not isinstance(attr, dict):
        return []
    nao_uniformes = []
    for nome, valor in attr.items():
        if not str(nome).lower().startswith("paint"):
            continue
        texto = str(valor or "").strip()
        if not texto:
            continue
        try:
            bits = [(int(ch, 16) >> i) & 1 for ch in reversed(texto) for i in range(4)]
        except ValueError:
            nao_uniformes.append(str(nome))
            continue
        estados: list[int] = []
        pos = 0
        falhou = False

        def ler(n: int) -> int:
            nonlocal pos
            if pos + n > len(bits):
                raise IndexError
            v = sum(bits[pos + k] << k for k in range(n))
            pos += n
            return v

        def node():
            split = ler(2)
            if split == 0:
                estado = ler(2)
                if estado == 3:
                    estado += ler(4)
                estados.append(estado)
                return
            ler(2)  # lado especial da subdivisão
            for _ in range(split + 1):
                node()

        try:
            node()
        except IndexError:
            falhou = True
        if falhou or len(set(estados)) != 1:
            nao_uniformes.append(str(nome))
    return nao_uniformes


def _loops_das_arestas(arestas: list[tuple[tuple[float, float], tuple[float, float]]]) -> list[list[tuple[float, float]]]:
    arestas = _fundir_nos(arestas)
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


def _fundir_nos(arestas, tol: float = 1e-4):
    """Solda pontos da secção que deviam ser o mesmo (erro de vírgula flutuante).

    Os dois triângulos que partilham uma aresta calculam o ponto de interseção
    com a mesma aresta mas em sentidos opostos; o resultado pode diferir num
    último dígito e partir um ciclo em dois nós quase coincidentes.
    """
    grade: dict[tuple[int, int], list[tuple[float, float]]] = {}

    def canon(p):
        gx, gy = int(round(p[0] / tol)), int(round(p[1] / tol))
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for q in grade.get((gx + dx, gy + dy), ()):
                    if abs(q[0] - p[0]) <= tol and abs(q[1] - p[1]) <= tol:
                        return q
        grade.setdefault((gx, gy), []).append(p)
        return p

    saida = []
    for a, b in arestas:
        ca, cb = canon(a), canon(b)
        if ca != cb:
            saida.append((ca, cb))
    return saida


def _cortar_bruto(malha: Malha, frame: dict):
    tris_neg = []
    tris_pos = []
    attrs_orig = malha.atributos
    attrs_neg = [] if attrs_orig is not None else None
    attrs_pos = [] if attrs_orig is not None else None
    segs_neg = []
    segs_pos = []
    pintura_intersetada: Counter = Counter()
    for ordem, (a, b, c) in enumerate(malha.triangulos):
        attr = None
        if attrs_orig is not None:
            attr = attrs_orig[ordem] if ordem < len(attrs_orig) else None
        pa, pb, pc = malha.vertices[a], malha.vertices[b], malha.vertices[c]
        da, db, dc = _frame_w(frame, pa), _frame_w(frame, pb), _frame_w(frame, pc)
        if da > 0 and db > 0 and dc > 0:
            tris_pos.append((pa, pb, pc))
            if attrs_pos is not None:
                attrs_pos.append(attr)
            continue
        if da < 0 and db < 0 and dc < 0:
            tris_neg.append((pa, pb, pc))
            if attrs_neg is not None:
                attrs_neg.append(attr)
            continue
        if da == 0 or db == 0 or dc == 0:
            # Não deve acontecer depois de _ajustar_offset; bloquear por segurança.
            raise ErroPreparacao(
                "corte-inseguro",
                "O plano de corte toca um vértice da malha; escolhe outra posição.",
            )
        ponto = (pa, pb, pc)
        dvals = (da, db, dc)
        for nome in _atributos_nao_uniformes(attr):
            pintura_intersetada[nome] += 1
        for manter_pos, destino, segs, attrs_dest in (
            (True, tris_pos, segs_pos, attrs_pos), (False, tris_neg, segs_neg, attrs_neg),
        ):
            poly = _clip_tri(ponto, dvals, manter_pos)
            if len(poly) < 3:
                continue
            for i in range(1, len(poly) - 1):
                destino.append((poly[0][0], poly[i][0], poly[i + 1][0]))
                if attrs_dest is not None:
                    attrs_dest.append(dict(attr) if isinstance(attr, dict) else None)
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
            u0, v0 = _frame_uv(frame, aresta_corte[1])
            u1, v1 = _frame_uv(frame, aresta_corte[0])
            segs.append((_chave2(u0, v0), _chave2(u1, v1)))
    return {
        "tris_neg": tris_neg, "tris_pos": tris_pos,
        "attrs_neg": attrs_neg, "attrs_pos": attrs_pos,
        "loops_neg": _loops_das_arestas(segs_neg), "loops_pos": _loops_das_arestas(segs_pos),
        "pintura_intersetada": dict(pintura_intersetada),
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


def _triangular_tampa(loops: list[list[tuple[float, float]]], frame: dict,
                      furos: list[tuple[float, float, float]] | None = None,
                      furos_poligonos: list[list[tuple[float, float]]] | None = None) -> list[tuple[tuple[float, float, float], ...]]:
    """Triangula a tampa planar, com buracos circulares e/ou poligonais."""
    loops = [_limpar_loop(l) for l in loops if len(_limpar_loop(l)) >= 3]
    if not loops:
        raise ErroPreparacao("corte-inseguro", "A tampa do corte ficou vazia.")
    furos = furos or []
    furos_poligonos = furos_poligonos or []
    circulos = []
    for (u, v, r) in furos:
        pontos = []
        for i in range(_SEGMENTOS_CONECTOR):
            ang = 2.0 * math.pi * i / _SEGMENTOS_CONECTOR
            pontos.append(_chave2(u + r * math.cos(ang), v + r * math.sin(ang)))
        circulos.append(pontos)
    poligonos = []
    for p in furos_poligonos:
        limpo = _limpar_loop(list(p))
        if len(limpo) >= 3:
            poligonos.append(limpo)
    areas = [_area2(l) for l in loops]
    maior = max(range(len(loops)), key=lambda i: abs(areas[i]))
    sinal = 1 if areas[maior] >= 0 else -1
    exteriores = [l for l, a in zip(loops, areas) if (1 if a >= 0 else -1) == sinal]
    buracos = [l for l, a in zip(loops, areas) if (1 if a >= 0 else -1) != sinal]
    if not exteriores:
        exteriores = [loops[maior]]
        buracos = []
    grupos: list[tuple[list[tuple[float, float]], list[list[tuple[float, float]]]]] = [(ext, []) for ext in exteriores]
    for buraco in buracos + circulos + poligonos:
        pai = _pertence_por_containment(exteriores, buraco)
        if pai is None:
            raise ErroPreparacao(
                "corte-inseguro",
                "Há um contorno da secção (ou um conector) fora das tampas fechadas; o corte foi bloqueado.",
            )
        if not all(_contem_ponto([pai], px, py) for px, py in buraco):
            raise ErroPreparacao(
                "corte-inseguro",
                "O contorno de um conector sai da tampa da secção; o corte foi bloqueado por segurança.",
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
            saida.append((_frame_p3(frame, a[0], a[1], 0.0),
                          _frame_p3(frame, b[0], b[1], 0.0),
                          _frame_p3(frame, c[0], c[1], 0.0)))
    return saida


def _montar_malha(tris_brutos, loops, frame, furos=None, furos_poligonos=None, extras=None,
                  attrs_brutos=None) -> Malha:
    triplos = list(tris_brutos)
    tampa = _triangular_tampa(loops, frame, furos=furos, furos_poligonos=furos_poligonos)
    triplos.extend(tampa)
    attrs = None
    if attrs_brutos is not None or extras:
        attrs = list(attrs_brutos or [None] * len(tris_brutos))
        attrs.extend([None] * len(tampa))
    if extras:
        triplos.extend(extras)
        attrs.extend([None] * len(extras))
    return _de_triplos(triplos, attrs)


def _erro_pecas(malhas: list[Malha], contexto: str) -> None:
    erros = []
    for i, m in enumerate(malhas, 1):
        v = validar_malha(m)
        if not v["valida"]:
            erros.append(f"peça {i}: " + "; ".join(v["erros"][:3]))
    if erros:
        raise ErroPreparacao(
            "corte-inseguro",
            f"{contexto} Nada foi alterado. " + " | ".join(erros),
        )


def cortar_malha(malha: Malha, eixo, posicao_mm: float | None = None, *,
                 posicao_absoluta_mm: float | None = None) -> dict:
    """Corta uma malha por um plano X/Y/Z, devolvendo duas peças fechadas.

    A posição pode ser relativa ao mínimo da caixa (``posicao_mm``) ou
    absoluta (``posicao_absoluta_mm``). O resultado inclui as malhas em
    ``pecas`` (não é JSON) e os metadados em ``metadados``.
    """
    axis = eixo_indice(eixo)
    bmin, bmax = caixa(malha)
    n = _normal_eixo(axis)
    projs = [_dot(p, n) for p in malha.vertices]
    pmin, pmax = min(projs), max(projs)
    if posicao_absoluta_mm is not None:
        cut = float(posicao_absoluta_mm)
        rel = cut - pmin
    else:
        if posicao_mm is None:
            raise ErroPreparacao("corte-invalido", "Indica a posição do plano de corte em mm.")
        rel = float(posicao_mm)
        cut = pmin + rel
    dim = pmax - pmin
    if dim <= 0:
        raise ErroPreparacao("corte-invalido", "A peça não tem dimensão neste eixo.")
    if not (0.0 < rel < dim):
        raise ErroPreparacao(
            "corte-fora-limites",
            f"A posição {rel:.3f} mm está fora da caixa da peça neste eixo (0–{dim:.3f} mm).",
        )
    low, high = pmin + MIN_PECA_MM, pmax - MIN_PECA_MM
    if cut < low - 1e-9 or cut > high + 1e-9:
        raise ErroPreparacao(
            "corte-fora-limites",
            f"O plano {('X', 'Y', 'Z')[axis]}={cut:.3f} mm não deixa duas peças com pelo menos {MIN_PECA_MM} mm. "
            f"Posições seguras neste eixo: {low:.3f}–{high:.3f} mm (relativas à caixa).",
        )
    cut_efetivo = _ajustar_offset(malha, n, cut, low, high)
    frame = _frame_de(n, cut_efetivo)
    bruto = _cortar_bruto(malha, frame)
    avisos = []
    intersetados = bruto.get("pintura_intersetada") or {}
    if intersetados:
        total = sum(intersetados.values())
        nomes = ", ".join(sorted(intersetados))
        avisos.append({
            "codigo": "pintura-subdividida-corte", "nivel": "aviso",
            "mensagem": (
                f"O plano de corte interseta {total} triângulo(s) com pintura subdividida ({nomes}) por vários "
                "estados. A cópia literal do código para os sub-triângulos não recalcula a subdivisão: a área "
                "pintada pode ficar distorcida no slicer. Revê a pintura nas faces cortadas; para pintura "
                "uniforme a cópia mantém-se correta."
            ),
        })
    neg = _montar_malha(bruto["tris_neg"], bruto["loops_neg"], frame, attrs_brutos=bruto.get("attrs_neg"))
    pos = _montar_malha(bruto["tris_pos"], bruto["loops_pos"], frame, attrs_brutos=bruto.get("attrs_pos"))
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
        "posicao_relativa_mm": round(cut_efetivo - pmin, 4),
        "posicao_absoluta_mm": round(cut_efetivo, 4),
        "caixa_original": (bmin, bmax),
        "bruto": bruto,
        "pecas": [neg, pos],
        "validacao": [vn, vp],
        "avisos": avisos,
    }


# ---- conectores ------------------------------------------------------------

def _normalizar_tipo_conector(valor) -> str:
    chave = str(valor or "pino").strip()
    if chave in TIPOS_CONECTOR:
        return chave
    norm = _ALIAS_TIPO.get(chave.lower())
    if norm is None:
        raise ErroPreparacao(
            "conectores-invalidos",
            f"Tipo de conector desconhecido: {valor!r}. Tipos disponíveis: {', '.join(TIPOS_CONECTOR)}.",
        )
    return norm


def presets_conectores(material: str | None = None) -> list[dict]:
    """Presets de conectores disponíveis (com sugestão de recomendação)."""
    mat = str(material or "").strip().upper()
    itens = []
    for nome, cfg in PRESETS_CONECTORES.items():
        item = {"id": nome, **cfg}
        recomendado = (nome == "pino_petg" and mat == "PETG") or (nome == "pino_pla" and mat != "PETG")
        item["recomendado"] = bool(recomendado)
        itens.append(item)
    return itens


def normalizar_conectores(opcoes) -> dict:
    if opcoes is None or opcoes is False:
        return {**CONECTORES_PADRAO, "ativo": False}
    if opcoes is True:
        opcoes = {}
    if not isinstance(opcoes, dict):
        raise ErroPreparacao("conectores-invalidos", "As opções dos conectores têm de ser um objeto.")
    base = dict(CONECTORES_PADRAO)
    preset = opcoes.get("preset")
    if preset:
        chave = str(preset).strip().lower()
        if chave not in PRESETS_CONECTORES:
            raise ErroPreparacao(
                "conectores-invalidos",
                f"Preset de conector desconhecido: {preset!r}. Presets disponíveis: {', '.join(sorted(PRESETS_CONECTORES))}.",
            )
        base.update(PRESETS_CONECTORES[chave])
    base.update({k: v for k, v in opcoes.items() if k != "preset"})
    ativo = bool(base.get("ativo", True))
    tipo = _normalizar_tipo_conector(base.get("tipo", "pino"))
    try:
        numero = int(base.get("numero", CONECTORES_PADRAO["numero"]))
        diametro = float(str(base.get("diametro_mm", CONECTORES_PADRAO["diametro_mm"])).replace(",", "."))
        folga = float(str(base.get("folga_mm", CONECTORES_PADRAO["folga_mm"])).replace(",", "."))
        profundidade = float(str(base.get("profundidade_mm", CONECTORES_PADRAO["profundidade_mm"])).replace(",", "."))
        angulo = float(str(base.get("angulo_graus", CONECTORES_PADRAO["angulo_graus"])).replace(",", "."))
        comprimento = float(str(base.get("comprimento_mm", CONECTORES_PADRAO["comprimento_mm"])).replace(",", "."))
        espessura = float(str(base.get("espessura_mm", CONECTORES_PADRAO["espessura_mm"])).replace(",", "."))
        rot = base.get("rotacao_graus", CONECTORES_PADRAO["rotacao_graus"])
        rotacao = None if rot is None or str(rot).strip() == "" else float(str(rot).replace(",", "."))
    except (TypeError, ValueError) as e:
        raise ErroPreparacao("conectores-invalidos", "Os valores dos conectores têm de ser numéricos.") from e
    for nome_val, valor in (("diâmetro", diametro), ("folga", folga), ("profundidade", profundidade),
                            ("ângulo", angulo), ("comprimento", comprimento), ("espessura", espessura)):
        if not math.isfinite(valor):
            raise ErroPreparacao("conectores-invalidos", f"O valor de {nome_val} tem de ser finito.")
    if rotacao is not None and not math.isfinite(rotacao):
        raise ErroPreparacao("conectores-invalidos", "A rotação tem de ser um número finito.")
    if not (1 <= numero <= 8):
        raise ErroPreparacao("conectores-invalidos", "O número de conectores tem de estar entre 1 e 8.")
    if not (1.0 <= diametro <= 30.0):
        raise ErroPreparacao("conectores-invalidos", "O diâmetro do pino tem de estar entre 1 e 30 mm.")
    if not (0.0 <= folga <= 1.0):
        raise ErroPreparacao("conectores-invalidos", "A folga radial tem de estar entre 0 e 1 mm.")
    if not (0.8 <= profundidade <= 100.0):
        raise ErroPreparacao("conectores-invalidos", "A profundidade do conector tem de estar entre 0.8 e 100 mm.")
    if not (0.0 <= angulo <= 35.0):
        raise ErroPreparacao("conectores-invalidos", "O ângulo da cauda de andorinha tem de estar entre 0 e 35 graus.")
    if not (1.0 <= comprimento <= 100.0):
        raise ErroPreparacao("conectores-invalidos", "O comprimento do conector tem de estar entre 1 e 100 mm.")
    if not (0.5 <= espessura <= 50.0):
        raise ErroPreparacao("conectores-invalidos", "A espessura do encaixe em L tem de estar entre 0.5 e 50 mm.")
    if tipo == "encaixe_L" and espessura >= comprimento:
        raise ErroPreparacao("conectores-invalidos", "No encaixe em L, a espessura tem de ser menor que o comprimento.")
    return {
        "ativo": ativo, "tipo": tipo, "numero": numero, "diametro_mm": diametro, "folga_mm": folga,
        "profundidade_mm": profundidade, "angulo_graus": angulo, "comprimento_mm": comprimento,
        "espessura_mm": espessura, "rotacao_graus": rotacao,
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


def _distribuir_candidatos(candidatos, numero: int, separacao: float, mensagem_sem_espaco: str,
                           mensagem_sem_numero: str) -> list[tuple[float, float]]:
    if not candidatos:
        raise ErroPreparacao("conectores-sem-espaco", mensagem_sem_espaco)
    cu = sum(p[0] for p in candidatos) / len(candidatos)
    cv = sum(p[1] for p in candidatos) / len(candidatos)
    if numero == 1:
        escolhidos = [min(candidatos, key=lambda p: (p[0] - cu) ** 2 + (p[1] - cv) ** 2)]
    else:
        xs = [p[0] for p in candidatos]
        ys = [p[1] for p in candidatos]
        usar_u = (max(xs) - min(xs)) >= (max(ys) - min(ys))
        cmin = min(xs) if usar_u else min(ys)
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
            raise ErroPreparacao("conectores-sem-espaco", mensagem_sem_numero.format(maximo=len(escolhidos)))
        escolhidos.append(melhor)
    return [(round(u, 4), round(v, 4)) for u, v in escolhidos]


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
    return _distribuir_candidatos(
        candidatos, numero, separacao,
        f"Não há zona interior na face de corte com margem para um conector de raio {r_necessario:.2f} mm. "
        "Reduz o diâmetro/folga, usa outra posição de corte ou desliga os conectores.",
        f"Não há espaço seguro para {{numero}} conectores com este diâmetro/folga nesta face de corte; "
        f"o máximo seguro é {{maximo}}. Reduz o número ou o diâmetro, escolhe outro plano ou desliga os conectores.",
    )


def _cabe_perfil(loops, u: float, v: float, pontos, margem: float) -> bool:
    if not _dentro_com_folga(loops, u, v, margem):
        return False
    for du, dv in pontos:
        if not _dentro_com_folga(loops, u + du, v + dv, margem):
            return False
    return True


def _escolher_posicoes_perfil(loops, numero: int, pontos, margem: float,
                              r_foot: float) -> list[tuple[float, float]]:
    xs = [p[0] for l in loops for p in l]
    ys = [p[1] for l in loops for p in l]
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    passo = max(0.25, min(1.0, r_foot * 0.5))
    nx = max(3, min(90, int((x1 - x0) / passo) + 1))
    ny = max(3, min(90, int((y1 - y0) / passo) + 1))
    candidatos: list[tuple[float, float]] = []
    for i in range(nx):
        u = x0 + (x1 - x0) * (i + 0.5) / nx
        for j in range(ny):
            v = y0 + (y1 - y0) * (j + 0.5) / ny
            if _cabe_perfil(loops, u, v, pontos, margem):
                candidatos.append((u, v))
    return _distribuir_candidatos(
        candidatos, numero, 2.0 * r_foot + margem,
        f"Não há zona interior na face de corte com margem para o conector (raio útil {r_foot:.2f} mm). "
        "Reduz o tamanho/folga, usa outra posição de corte ou desliga os conectores.",
        "Não há espaço seguro para {numero} conectores com este tamanho/folga nesta face de corte; "
        "o máximo seguro é {maximo}. Reduz o número ou o tamanho, escolhe outro plano ou desliga os conectores.",
    )


def _espessura_ao_longo(triangulos, frame: dict, direcao: int, u: float, v: float, w0: float = 0.0) -> float:
    """Distância (a partir de w0) até à primeira superfície ao longo da normal."""
    eps = 1e-4
    melhor = None
    for tri in triangulos:
        ps = []
        for p in tri:
            ps.append((_frame_uv(frame, p)[0], _frame_uv(frame, p)[1], _frame_w(frame, p)))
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


def _geometria_conector(frame: dict, centros, raio: float, altura: float, direcao: int,
                        tipo: str) -> list[tuple[tuple[float, float, float], ...]]:
    """Cilindro do pino (tipo='pino') ou parede+fundo do buraco (tipo='buraco')."""
    n = _SEGMENTOS_CONECTOR
    nrm = frame["n"]
    saida = []
    for u, v in centros:
        anel0 = []
        anel1 = []
        for i in range(n):
            ang = 2.0 * math.pi * i / n
            du, dv = math.cos(ang), math.sin(ang)
            anel0.append(_frame_p3(frame, u + raio * du, v + raio * dv, 0.0))
            anel1.append(_frame_p3(frame, u + raio * du, v + raio * dv, direcao * altura))
        for i in range(n):
            j = (i + 1) % n
            ang = 2.0 * math.pi * (i + 0.5) / n
            U, V = frame["u"], frame["v"]
            radial = (U[0] * math.cos(ang) + V[0] * math.sin(ang),
                      U[1] * math.cos(ang) + V[1] * math.sin(ang),
                      U[2] * math.cos(ang) + V[2] * math.sin(ang))
            desejado = radial if tipo == "pino" else (-radial[0], -radial[1], -radial[2])
            saida.append(_circ_tri(anel0[i], anel0[j], anel1[j], desejado))
            saida.append(_circ_tri(anel0[i], anel1[j], anel1[i], desejado))
        centro_far = _frame_p3(frame, u, v, direcao * altura)
        eixo_v = (nrm[0] * direcao, nrm[1] * direcao, nrm[2] * direcao)
        desejado_tampa = eixo_v if tipo == "pino" else (-eixo_v[0], -eixo_v[1], -eixo_v[2])
        for i in range(n):
            j = (i + 1) % n
            saida.append(_circ_tri(centro_far, anel1[i], anel1[j], desejado_tampa))
    return saida


def _prisma_perfil(frame: dict, centros, perfil, largura_s: float, t_dir, s_dir,
                   tipo: str) -> list[tuple[tuple[float, float, float], ...]]:
    """Prisma de um perfil 2D (t, w) extrudido em s; omite a aresta de abertura (w=0)."""
    n = frame["n"]
    U, V = frame["u"], frame["v"]
    t3 = (U[0] * t_dir[0] + V[0] * t_dir[1], U[1] * t_dir[0] + V[1] * t_dir[1], U[2] * t_dir[0] + V[2] * t_dir[1])
    s3 = (U[0] * s_dir[0] + V[0] * s_dir[1], U[1] * s_dir[0] + V[1] * s_dir[1], U[2] * s_dir[0] + V[2] * s_dir[1])
    m = len(perfil)
    tris = []

    def local3(cu, cv, t, s, w):
        u = cu + t * t_dir[0] + s * s_dir[0]
        v = cv + t * t_dir[1] + s * s_dir[1]
        return _frame_p3(frame, u, v, w)

    for cu, cv in centros:
        for i in range(m):
            ta, wa = perfil[i]
            tb, wb = perfil[(i + 1) % m]
            if abs(wa) < 1e-12 and abs(wb) < 1e-12:
                continue  # abertura: fica ligada à tampa (não é parede)
            dt, dw = tb - ta, wb - wa
            ox, ow = dw, -dt  # normal exterior 2D (perfil CCW)
            if tipo == "buraco":
                ox, ow = -ox, -ow
            desejado = (t3[0] * ox + n[0] * ow, t3[1] * ox + n[1] * ow, t3[2] * ox + n[2] * ow)
            pa = local3(cu, cv, ta, -largura_s / 2.0, wa)
            pb = local3(cu, cv, tb, -largura_s / 2.0, wb)
            pc = local3(cu, cv, tb, largura_s / 2.0, wb)
            pd = local3(cu, cv, ta, largura_s / 2.0, wa)
            tris.append(_circ_tri(pa, pb, pc, desejado))
            tris.append(_circ_tri(pa, pc, pd, desejado))
        for sinal in (-1.0, 1.0):
            want = (s3[0] * sinal, s3[1] * sinal, s3[2] * sinal)
            if tipo == "buraco":
                want = (-want[0], -want[1], -want[2])
            for ia, ib, ic in triangulate_loops(perfil):
                a = local3(cu, cv, perfil[ia][0], sinal * largura_s / 2.0, perfil[ia][1])
                b = local3(cu, cv, perfil[ib][0], sinal * largura_s / 2.0, perfil[ib][1])
                c = local3(cu, cv, perfil[ic][0], sinal * largura_s / 2.0, perfil[ic][1])
                tris.append(_circ_tri(a, b, c, want))
    return tris


def _pontos_retangulo(tmin: float, tmax: float, smin: float, smax: float, t_dir, s_dir):
    cantos = [(tmin, smin), (tmax, smin), (tmax, smax), (tmin, smax)]
    pts = []
    for i in range(4):
        a = cantos[i]
        b = cantos[(i + 1) % 4]
        for tt, ss in (a, ((a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0)):
            pts.append((tt * t_dir[0] + ss * s_dir[0], tt * t_dir[1] + ss * s_dir[1]))
    return pts


def _rotacao_automatica(loops, ops) -> float:
    rot = ops.get("rotacao_graus")
    if rot is not None:
        return float(rot)
    xs = [p[0] for l in loops for p in l]
    ys = [p[1] for l in loops for p in l]
    return 0.0 if (max(xs) - min(xs)) >= (max(ys) - min(ys)) else 90.0


def _perfis_poligono(tipo: str, ops: dict, h: float):
    """Devolve (perfil_tenon, perfil_buraco, folga_fundo, largura_socket)."""
    a = ops["diametro_mm"]
    f = ops["folga_mm"]
    W = ops["comprimento_mm"]
    b = ops["espessura_mm"]
    ff = max(f, 0.2)
    if tipo == "cauda_andorinha":
        ang = math.radians(ops["angulo_graus"])
        tan = math.tan(ang)
        w1 = a + 2.0 * h * tan
        tenon = [(-a / 2.0, 0.0), (a / 2.0, 0.0), (w1 / 2.0, h), (-w1 / 2.0, h)]
        hs = h + ff
        w0s = a + 2.0 * f
        w1s = w0s + 2.0 * hs * tan
        buraco = [(-w0s / 2.0, 0.0), (w0s / 2.0, 0.0), (w1s / 2.0, hs), (-w1s / 2.0, hs)]
        return tenon, buraco, ff, W + 2.0 * f
    # encaixe_L: perna (a × H) + lábio (c = a) no fundo, com folga
    c = a
    if h <= b + 0.05:
        raise ErroPreparacao(
            "conectores-parede-fina",
            f"O encaixe em L com espessura de lábio {b:.2f} mm precisa de uma profundidade maior que o lábio; "
            "aumenta a profundidade ou reduz a espessura.",
        )
    tenon = [(-a / 2.0, 0.0), (a / 2.0, 0.0), (a / 2.0, h - b), (a / 2.0 + c, h - b),
             (a / 2.0 + c, h), (-a / 2.0, h)]
    af = a + 2.0 * f
    hs = h + ff
    w_sh = max(0.05, h - b - f)
    t0, t1 = -af / 2.0, af / 2.0
    t2 = a / 2.0 + c + 2.0 * f
    buraco = [(t0, 0.0), (t1, 0.0), (t1, w_sh), (t2, w_sh), (t2, hs), (t0, hs)]
    return tenon, buraco, ff, W + 2.0 * f


def _poligono_para_ponto(t_dir, s_dir, cu: float, cv: float, t: float, s: float):
    return (cu + t * t_dir[0] + s * s_dir[0], cv + t * t_dir[1] + s * s_dir[1])


def _perfil_buraco_abertura(tipo: str, ops: dict, t_dir, s_dir, cu: float, cv: float):
    """Contorno da abertura do buraco na tampa (polígono 2D em u,v)."""
    a = ops["diametro_mm"]
    f = ops["folga_mm"]
    W = ops["comprimento_mm"]
    ws = W + 2.0 * f
    t0, t1 = -(a / 2.0 + f), (a / 2.0 + f)
    cantos = [(t0, -ws / 2.0), (t1, -ws / 2.0), (t1, ws / 2.0), (t0, ws / 2.0)]
    return [_poligono_para_ponto(t_dir, s_dir, cu, cv, t, s) for t, s in cantos]


def _retangulo_abertura(largura_t: float, largura_s: float, t_dir, s_dir, cu: float, cv: float):
    """Contorno retangular (em u,v) da raiz do tenon na face de corte."""
    t0, t1 = -largura_t / 2.0, largura_t / 2.0
    s0, s1 = -largura_s / 2.0, largura_s / 2.0
    cantos = [(t0, s0), (t1, s0), (t1, s1), (t0, s1)]
    return [_poligono_para_ponto(t_dir, s_dir, cu, cv, t, s) for t, s in cantos]


def _aplicar_conectores(frame: dict, bruto: dict, base_neg: Malha, base_pos: Malha,
                        opcoes: dict, bico: str) -> tuple[Malha, Malha, dict]:
    ops = normalizar_conectores(opcoes)
    if not ops["ativo"]:
        return base_neg, base_pos, {
            "pedidos": False, "aplicados": False, "opcoes": ops, "colocados": [], "avisos": [],
            "nota": "Corte sem conectores.",
        }
    loops = bruto["loops_pos"]
    tipo = ops["tipo"]
    r_pino = ops["diametro_mm"] / 2.0
    folga = ops["folga_mm"]
    r_buraco = r_pino + folga
    folga_fundo = max(folga, 0.2)
    margem = max(0.8, 2.0 * float(bico))
    min_altura = max(0.8, 2.0 * float(bico))
    pinos_em_neg = True
    direcao = 1 if pinos_em_neg else -1
    tris_neg = [(base_neg.vertices[a], base_neg.vertices[b], base_neg.vertices[c]) for a, b, c in base_neg.triangulos]
    tris_pos = [(base_pos.vertices[a], base_pos.vertices[b], base_pos.vertices[c]) for a, b, c in base_pos.triangulos]

    # ---- ímanes / alojamentos de parafuso: bolsos cegos nos dois lados ------
    if tipo in ("iman", "parafuso"):
        r_bolso = r_buraco
        centros = _escolher_posicoes(loops, ops["numero"], r_bolso + margem,
                                     separacao=2.0 * r_bolso + margem)
        esp_neg, esp_pos = [], []
        for u, v in centros:
            amostras = [(u, v)] + _pontos_circulo(u, v, r_bolso + 0.5 * margem, 8)
            for au, av in amostras:
                tn = _espessura_ao_longo(tris_neg, frame, -1, au, av)
                tp = _espessura_ao_longo(tris_pos, frame, 1, au, av)
                if tn <= 0 or tp <= 0:
                    raise ErroPreparacao(
                        "conectores-parede-fina",
                        "Não foi possível medir a espessura da peça no local do alojamento; o conector foi bloqueado por segurança.",
                    )
                esp_neg.append(tn + 0.0001)
                esp_pos.append(tp + 0.0001)
        espessura_min = min(esp_neg + esp_pos)
        max_prof = math.floor((min(min(esp_neg), min(esp_pos)) - margem) * 10.0) / 10.0
        if max_prof < min_altura:
            raise ErroPreparacao(
                "conectores-parede-fina",
                f"A parede da peça no local do alojamento é demasiado fina ({espessura_min:.2f} mm): "
                f"máximo de profundidade seguro: {max(0.0, max_prof):.1f} mm; mínimo aceitável: {min_altura:.1f} mm. "
                "Reduz a profundidade, usa outra posição de corte ou desliga os conectores.",
            )
        pedida = ops["profundidade_mm"]
        if pedida < min_altura:
            raise ErroPreparacao(
                "conectores-profundidade-invalida",
                f"A profundidade pedida ({pedida:.2f} mm) é inferior ao mínimo geométrico de {min_altura:.2f} mm "
                f"para um bico de {float(bico):.2f} mm. Aumenta a profundidade ou desliga os conectores.",
            )
        ajustada = pedida > max_prof + 1e-9
        altura = max_prof if ajustada else pedida
        avisos = []
        if ajustada:
            avisos.append({
                "codigo": "conector-profundidade-ajustada", "nivel": "aviso",
                "mensagem": f"Profundidade do alojamento ajustada de {pedida:.1f} para {altura:.1f} mm para não atravessar a parede "
                            f"(espessura local mínima {espessura_min:.2f} mm; margem de parede {margem:.1f} mm).",
            })
        if folga <= 0:
            avisos.append({"codigo": "conector-sem-folga", "nivel": "aviso",
                           "mensagem": "Folga 0: o encaixe pode não montar devido à expansão do filamento."})
        furos = [(u, v, r_bolso) for u, v in centros]
        neg = _montar_malha(bruto["tris_neg"], bruto["loops_neg"], frame, furos=furos,
                            extras=_geometria_conector(frame, centros, r_bolso, altura, -1, "buraco"),
                            attrs_brutos=bruto.get("attrs_neg"))
        pos = _montar_malha(bruto["tris_pos"], bruto["loops_pos"], frame, furos=furos,
                            extras=_geometria_conector(frame, centros, r_bolso, altura, 1, "buraco"),
                            attrs_brutos=bruto.get("attrs_pos"))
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
        area_bolso = 0.5 * n * r_bolso * r_bolso * math.sin(2.0 * math.pi / n)
        vol_por_lado = area_bolso * altura * ops["numero"]
        rotulo = "bolsos" if tipo == "iman" else "alojamentos"
        colocados = []
        for u, v in centros:
            p_face = _frame_p3(frame, u, v, 0.0)
            colocados.append({"u": round(u, 4), "v": round(v, 4), "centro_face_mm": [round(x, 4) for x in p_face]})
        info = {
            "pedidos": True, "aplicados": True, "opcoes": ops, "tipo": tipo,
            "colocados": colocados,
            "pinos_na_parte": None, "buracos_na_parte": None,
            "diametro_pino_mm": round(ops["diametro_mm"], 3),
            "diametro_buraco_mm": round(ops["diametro_mm"] + 2 * folga, 3),
            "folga_radial_mm": round(folga, 3), "folga_diametral_mm": round(2 * folga, 3),
            "folga_fundo_mm": 0.0,
            "profundidade_pino_mm": None,
            "profundidade_buraco_mm": round(altura, 3),
            "profundidade_alojamento_mm": round(altura, 3),
            "espessura_local_minima_mm": round(espessura_min, 2),
            "margem_parede_mm": round(margem, 2),
            "altura_minima_aceitavel_mm": round(min_altura, 2),
            "profundidade_ajustada": bool(ajustada),
            "volume_pinos_estimado_mm3": 0.0,
            "volume_buracos_estimado_mm3": round(2.0 * vol_por_lado, 2),
            "volume_adicionado_neg_mm3": 0.0, "volume_adicionado_pos_mm3": 0.0,
            "volume_removido_neg_mm3": round(vol_por_lado, 2), "volume_removido_pos_mm3": round(vol_por_lado, 2),
            "papeis_por_parte": {1: rotulo, 2: rotulo},
            "avisos": avisos,
            "nota": ("Alojamentos cegos dos dois lados para ímanes (colar com polaridade confirmada). "
                     if tipo == "iman" else
                     "Alojamentos cegos dos dois lados para insertos roscados/varão roscado; não é um furo passante. ")
                    + "A folga é explícita. O encaixe depende do bico, do filamento e da calibração da impressora e tem de ser testado fisicamente; não há garantia de ajuste.",
        }
        return neg, pos, info

    # ---- cauda de andorinha / encaixe em L ---------------------------------
    if tipo in ("cauda_andorinha", "encaixe_L"):
        rot = _rotacao_automatica(loops, ops)
        ang = math.radians(rot)
        t_dir = (math.cos(ang), math.sin(ang))
        s_dir = (-math.sin(ang), math.cos(ang))
        pedida = ops["profundidade_mm"]
        W = ops["comprimento_mm"]
        ff = max(folga, 0.2)
        min_h = min_altura
        if tipo == "encaixe_L":
            min_h = max(min_h, ops["espessura_mm"] + folga + 0.4)
        if pedida < min_h:
            raise ErroPreparacao(
                "conectores-profundidade-invalida",
                f"A profundidade pedida ({pedida:.2f} mm) é inferior ao mínimo geométrico de {min_h:.2f} mm "
                f"para o conector {tipo!r}. Aumenta a profundidade ou desliga os conectores.",
            )
        if tipo == "cauda_andorinha":
            tan = math.tan(math.radians(ops["angulo_graus"]))
            half_t = ops["diametro_mm"] / 2.0 + folga + (pedida + ff) * tan
            rect = (-half_t, half_t, -(W / 2.0 + folga), W / 2.0 + folga)
        else:
            rect = (-(ops["diametro_mm"] / 2.0 + folga),
                    ops["diametro_mm"] / 2.0 + ops["diametro_mm"] + 2.0 * folga,
                    -(W / 2.0 + folga), W / 2.0 + folga)
        pontos = _pontos_retangulo(rect[0], rect[1], rect[2], rect[3], t_dir, s_dir)
        r_foot = max(math.hypot(x, y) for x, y in pontos)
        centros = _escolher_posicoes_perfil(loops, ops["numero"], pontos, margem, r_foot)
        espessuras = []
        for u, v in centros:
            amostras = [(0.0, 0.0)] + pontos
            for du, dv in amostras:
                tt = _espessura_ao_longo(tris_pos, frame, 1, u + du, v + dv)
                if tt <= 0:
                    raise ErroPreparacao(
                        "conectores-parede-fina",
                        "Não foi possível medir a espessura da peça no local do conector; o conector foi bloqueado por segurança.",
                    )
                espessuras.append(tt + 0.0001)
        espessura_min = min(espessuras)
        max_h = math.floor((espessura_min - ff - margem) * 10.0) / 10.0
        if max_h < min_h:
            raise ErroPreparacao(
                "conectores-parede-fina",
                f"A parede da peça no local do conector é demasiado fina ({espessura_min:.2f} mm): "
                f"máximo de profundidade seguro: {max(0.0, max_h):.1f} mm; mínimo aceitável: {min_h:.1f} mm. "
                "Reduz a profundidade, usa outra posição de corte ou desliga os conectores.",
            )
        ajustada = pedida > max_h + 1e-9
        h = max_h if ajustada else pedida
        perfil_tenon, perfil_buraco, ff, ws = _perfis_poligono(tipo, ops, h)
        avisos = []
        if ajustada:
            avisos.append({
                "codigo": "conector-profundidade-ajustada", "nivel": "aviso",
                "mensagem": f"Profundidade do conector ajustada de {pedida:.1f} para {h:.1f} mm para não atravessar a parede "
                            f"(espessura local mínima {espessura_min:.2f} mm; margem de parede {margem:.1f} mm).",
            })
        if folga <= 0:
            avisos.append({"codigo": "conector-sem-folga", "nivel": "aviso",
                           "mensagem": "Folga 0: o encaixe pode não montar devido à expansão do filamento."})
        tenon_tris = _prisma_perfil(frame, centros, perfil_tenon, W, t_dir, s_dir, "pino")
        buraco_tris = _prisma_perfil(frame, centros, perfil_buraco, ws, t_dir, s_dir, "buraco")
        furos_tenon = [_retangulo_abertura(ops["diametro_mm"], W, t_dir, s_dir, u, v) for u, v in centros]
        furos_poligonos = [_perfil_buraco_abertura(tipo, ops, t_dir, s_dir, u, v) for u, v in centros]
        neg = _montar_malha(bruto["tris_neg"], bruto["loops_neg"], frame,
                            furos_poligonos=furos_tenon, extras=tenon_tris,
                            attrs_brutos=bruto.get("attrs_neg"))
        pos = _montar_malha(bruto["tris_pos"], bruto["loops_pos"], frame,
                            furos_poligonos=furos_poligonos, extras=buraco_tris,
                            attrs_brutos=bruto.get("attrs_pos"))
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
        area_tenon = abs(_area2(perfil_tenon))
        area_buraco = abs(_area2(perfil_buraco))
        vol_add = area_tenon * W * ops["numero"]
        vol_rem = area_buraco * ws * ops["numero"]
        colocados = []
        for u, v in centros:
            p_face = _frame_p3(frame, u, v, 0.0)
            colocados.append({"u": round(u, 4), "v": round(v, 4), "centro_face_mm": [round(x, 4) for x in p_face]})
        info = {
            "pedidos": True, "aplicados": True, "opcoes": ops, "tipo": tipo,
            "colocados": colocados,
            "pinos_na_parte": 1, "buracos_na_parte": 2,
            "diametro_pino_mm": round(ops["diametro_mm"], 3),
            "diametro_buraco_mm": round(ops["diametro_mm"] + 2 * folga, 3),
            "folga_radial_mm": round(folga, 3), "folga_diametral_mm": round(2 * folga, 3),
            "folga_fundo_mm": round(ff, 3),
            "profundidade_pino_mm": round(h, 3),
            "profundidade_buraco_mm": round(h + ff, 3),
            "espessura_local_minima_mm": round(espessura_min, 2),
            "margem_parede_mm": round(margem, 2),
            "altura_minima_aceitavel_mm": round(min_altura, 2),
            "profundidade_ajustada": bool(ajustada),
            "angulo_graus": round(ops["angulo_graus"], 2),
            "comprimento_mm": round(ops["comprimento_mm"], 2),
            "espessura_mm": round(ops["espessura_mm"], 2),
            "rotacao_graus": round(rot, 2),
            "volume_pinos_estimado_mm3": round(vol_add, 2),
            "volume_buracos_estimado_mm3": round(vol_rem, 2),
            "volume_adicionado_neg_mm3": round(vol_add, 2), "volume_adicionado_pos_mm3": 0.0,
            "volume_removido_neg_mm3": 0.0, "volume_removido_pos_mm3": round(vol_rem, 2),
            "papeis_por_parte": {1: "pinos", 2: "buracos"},
            "avisos": avisos,
            "nota": "A folga é radial/explícita. O encaixe depende do bico, do filamento e da calibração da impressora e tem de ser testado fisicamente; não há garantia de ajuste.",
        }
        return neg, pos, info

    # ---- pino/buraco (omissão, comportamento histórico) ---------------------
    centros = _escolher_posicoes(loops, ops["numero"], r_buraco + margem,
                                 separacao=2.0 * r_buraco + margem)
    malha_buracos = base_pos if pinos_em_neg else base_neg
    tris_buracos = [(malha_buracos.vertices[a], malha_buracos.vertices[b], malha_buracos.vertices[c])
                    for a, b, c in malha_buracos.triangulos]
    espessuras = []
    for u, v in centros:
        amostras = [(u, v)] + _pontos_circulo(u, v, r_buraco + 0.5 * margem, 8)
        for au, av in amostras:
            t = _espessura_ao_longo(tris_buracos, frame, direcao, au, av)
            if t <= 0:
                raise ErroPreparacao(
                    "conectores-parede-fina",
                    "Não foi possível medir a espessura da peça no local do buraco; o conector foi bloqueado por segurança.",
                )
            espessuras.append(t + 0.0001)
    espessura_min = min(espessuras)
    max_pino = math.floor((espessura_min - folga_fundo - margem) * 10.0) / 10.0
    pedida = ops["profundidade_mm"]
    if pedida < min_altura:
        raise ErroPreparacao(
            "conectores-profundidade-invalida",
            f"A profundidade pedida ({pedida:.2f} mm) é inferior ao mínimo geométrico de {min_altura:.2f} mm "
            f"para um bico de {float(bico):.2f} mm. Aumenta a profundidade ou desliga os conectores.",
        )
    if max_pino < min_altura:
        raise ErroPreparacao(
            "conectores-parede-fina",
            f"A parede da peça no local do buraco é demasiado fina ({espessura_min:.2f} mm): um buraco com folga de fundo "
            f"e margem de parede segura precisaria de mais material. Máximo de profundidade de pino: {max(0.0, max_pino):.1f} mm; "
            f"mínimo aceitável: {min_altura:.1f} mm. Reduz a profundidade, usa outra posição de corte ou desliga os conectores.",
        )
    ajustada = pedida > max_pino + 1e-9
    altura_pino = max_pino if ajustada else pedida
    profundidade_buraco = altura_pino + folga_fundo
    avisos = []
    if ajustada:
        avisos.append({
            "codigo": "conector-profundidade-ajustada",
            "nivel": "aviso",
            "mensagem": f"Profundidade do pino ajustada de {pedida:.1f} para {altura_pino:.1f} mm para não atravessar a parede "
                        f"(espessura local mínima {espessura_min:.2f} mm; margem de parede {margem:.1f} mm; folga de fundo {folga_fundo:.1f} mm).",
        })
    if folga <= 0:
        avisos.append({"codigo": "conector-sem-folga", "nivel": "aviso", "mensagem": "Folga radial 0: o encaixe pode não montar devido à expansão do filamento."})
    furos_pino = [(u, v, r_pino) for u, v in centros]
    furos_buraco = [(u, v, r_buraco) for u, v in centros]
    pins_tris = _geometria_conector(frame, centros, r_pino, altura_pino, direcao, "pino")
    holes_tris = _geometria_conector(frame, centros, r_buraco, profundidade_buraco, direcao, "buraco")
    if pinos_em_neg:
        neg = _montar_malha(bruto["tris_neg"], bruto["loops_neg"], frame, furos=furos_pino, extras=pins_tris,
                            attrs_brutos=bruto.get("attrs_neg"))
        pos = _montar_malha(bruto["tris_pos"], bruto["loops_pos"], frame, furos=furos_buraco, extras=holes_tris,
                            attrs_brutos=bruto.get("attrs_pos"))
        pinos_parte, buracos_parte = 1, 2
    else:
        neg = _montar_malha(bruto["tris_neg"], bruto["loops_neg"], frame, furos=furos_buraco, extras=holes_tris,
                            attrs_brutos=bruto.get("attrs_neg"))
        pos = _montar_malha(bruto["tris_pos"], bruto["loops_pos"], frame, furos=furos_pino, extras=pins_tris,
                            attrs_brutos=bruto.get("attrs_pos"))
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
    vol_add = area_pino * altura_pino * ops["numero"]
    vol_rem = area_buraco * profundidade_buraco * ops["numero"]
    colocados = []
    for u, v in centros:
        p_face = _frame_p3(frame, u, v, 0.0)
        colocados.append({
            "u": round(u, 4), "v": round(v, 4),
            "centro_face_mm": [round(x, 4) for x in p_face],
        })
    info = {
        "pedidos": True, "aplicados": True, "opcoes": ops, "tipo": "pino",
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
        "volume_pinos_estimado_mm3": round(vol_add, 2),
        "volume_buracos_estimado_mm3": round(vol_rem, 2),
        "volume_adicionado_neg_mm3": round(vol_add if pinos_parte == 1 else 0.0, 2),
        "volume_adicionado_pos_mm3": round(vol_add if pinos_parte == 2 else 0.0, 2),
        "volume_removido_neg_mm3": round(vol_rem if buracos_parte == 1 else 0.0, 2),
        "volume_removido_pos_mm3": round(vol_rem if buracos_parte == 2 else 0.0, 2),
        "papeis_por_parte": {1: "pinos" if pinos_parte == 1 else "buracos",
                             2: "pinos" if pinos_parte == 2 else "buracos"},
        "sinal_folga": "positivo: o buraco é maior que o pino",
        "avisos": avisos,
        "nota": "A folga é radial e explícita. O encaixe depende do bico, do filamento e da calibração da impressora e tem de ser testado fisicamente; não há garantia de ajuste.",
    }
    return neg, pos, info


# ---- normalização de planos de corte ---------------------------------------

def normalizar_corte(spec: dict, conectores_padrao=None) -> dict:
    if not isinstance(spec, dict):
        raise ErroPreparacao("corte-invalido", "Cada corte tem de ser um objeto com eixo/normal e posição.")
    normal = spec.get("normal")
    if normal is not None:
        try:
            vals = [float(str(x).replace(",", ".")) for x in normal]
        except (TypeError, ValueError) as e:
            raise ErroPreparacao("corte-invalido", "A normal do corte tem de ter três números.") from e
        if len(vals) != 3 or not all(math.isfinite(x) for x in vals):
            raise ErroPreparacao("corte-invalido", "A normal do corte tem de ter três números finitos.")
        n = _norm(tuple(vals))
        axis = _eixo_de_normal(n)
    else:
        axis = eixo_indice(spec.get("eixo") or "z")
        n = _normal_eixo(axis)
    if spec.get("posicao_mm") is not None:
        try:
            rel = float(str(spec["posicao_mm"]).replace(",", "."))
        except (TypeError, ValueError) as e:
            raise ErroPreparacao("corte-invalido", "Indica a posição do plano de corte em mm.") from e
        if not math.isfinite(rel):
            raise ErroPreparacao("corte-invalido", "Indica uma posição de corte finita, em milímetros.")
        pos = {"posicao_mm": rel, "posicao_absoluta_mm": None}
    elif spec.get("posicao_absoluta_mm") is not None:
        try:
            absoluta = float(str(spec["posicao_absoluta_mm"]).replace(",", "."))
        except (TypeError, ValueError) as e:
            raise ErroPreparacao("corte-invalido", "Indica a posição do plano de corte em mm.") from e
        if not math.isfinite(absoluta):
            raise ErroPreparacao("corte-invalido", "Indica uma posição de corte finita, em milímetros.")
        rel = None
        pos = {"posicao_mm": None, "posicao_absoluta_mm": absoluta}
    else:
        raise ErroPreparacao("corte-invalido", "Indica a posição do plano de corte em mm.")
    con = spec.get("conectores", conectores_padrao)
    if con is None:
        con = {"ativo": False}
    return {
        "eixo": "XYZ"[axis] if axis is not None else "personalizado",
        "eixo_indice": axis,
        "normal": [round(float(x), 12) for x in n],
        "posicao_mm": pos["posicao_mm"],
        "posicao_absoluta_mm": pos["posicao_absoluta_mm"],
        "conectores": normalizar_conectores(con),
    }


def normalizar_cortes(cortes, conectores_padrao=None) -> list[dict]:
    if not isinstance(cortes, list) or not cortes:
        raise ErroPreparacao("corte-invalido", "A lista de cortes tem de ter pelo menos um plano.")
    if len(cortes) > MAX_CORTES:
        raise ErroPreparacao("demasiados-cortes", f"O limite é {MAX_CORTES} planos de corte por plano de divisão.")
    return [normalizar_corte(c, conectores_padrao) for c in cortes]


def _offset_corte(corte: dict, malha_original: Malha):
    n = corte["normal"]
    projs = [_dot(v, n) for v in malha_original.vertices]
    pmin, pmax = min(projs), max(projs)
    dim = pmax - pmin
    if dim <= 0:
        raise ErroPreparacao("corte-invalido", "A peça não tem dimensão nesta direção.")
    if corte.get("posicao_absoluta_mm") is not None:
        absoluta = float(corte["posicao_absoluta_mm"])
        rel = absoluta - pmin
    else:
        rel = float(corte["posicao_mm"])
        absoluta = pmin + rel
    if not (0.0 < rel < dim):
        raise ErroPreparacao(
            "corte-fora-limites",
            f"A posição {rel:.3f} mm está fora da caixa da peça nesta direção (0–{dim:.3f} mm).",
        )
    return absoluta, rel, pmin, pmax


def _rotulo_lado(axis: int | None, positivo: bool) -> str:
    if axis is not None:
        return ("+" if positivo else "-") + "XYZ"[axis]
    return "+normal" if positivo else "-normal"


def _aplicar_cortes(malha: Malha, cortes_n: list[dict], bico: str):
    bmin, bmax = caixa(malha)
    dims = [bmax[i] - bmin[i] for i in range(3)]
    vol_orig = validar_malha(malha)["volume_mm3"]
    pecas = [{
        "malha": malha, "papeis": [], "volume_esperado": None,
        "lado": "fragmento", "lado_eixo": "", "indice_corte": None, "positivo": None,
    }]
    resultados_cortes = []
    avisos_cortes = []
    pintura_intersetada_total: Counter = Counter()
    for ci, corte in enumerate(cortes_n, 1):
        n = corte["normal"]
        d_plan, rel_n, pmin_n, pmax_n = _offset_corte(corte, malha)
        axis = corte.get("eixo_indice")
        novas = []
        tocadas = 0
        cortes_por_parte = []
        for pos_idx, peca in enumerate(pecas, 1):
            m = peca["malha"]
            plano = _frame_de(n, d_plan)
            vals = [_frame_w(plano, v) for v in m.vertices]
            minv, maxv = min(vals), max(vals)
            if minv >= -1e-7 or maxv <= 1e-7:
                novas.append(peca)
                continue
            lo, hi = -minv, maxv
            if lo < MIN_PECA_MM - 1e-9 or hi < MIN_PECA_MM - 1e-9:
                raise ErroPreparacao(
                    "corte-fora-limites",
                    f"O corte {ci} deixa uma parte com menos de {MIN_PECA_MM} mm "
                    f"(lado negativo {lo:.3f} mm, lado positivo {hi:.3f} mm). Nada foi alterado.",
                )
            low_abs = d_plan + MIN_PECA_MM - lo
            high_abs = d_plan + hi - MIN_PECA_MM
            d_ef = _ajustar_offset(m, n, d_plan, low_abs, high_abs)
            if abs(d_ef - d_plan) > 1e-9:
                avisos_cortes.append({
                    "codigo": "corte-posicao-ajustada", "nivel": "aviso",
                    "mensagem": f"O corte {ci} foi deslocado {d_ef - d_plan:+.4f} mm para não coincidir com vértices/faces da malha.",
                })
            plano_ef = _frame_de(n, d_ef)
            br = _cortar_bruto(m, plano_ef)
            for nome, n_tri in (br.get("pintura_intersetada") or {}).items():
                pintura_intersetada_total[nome] += int(n_tri)
            neg_base = _montar_malha(br["tris_neg"], br["loops_neg"], plano_ef,
                                     attrs_brutos=br.get("attrs_neg"))
            pos_base = _montar_malha(br["tris_pos"], br["loops_pos"], plano_ef,
                                     attrs_brutos=br.get("attrs_pos"))
            _erro_pecas([neg_base, pos_base], "O corte não produziu peças fechadas/manifold.")
            neg, pos, con_info = _aplicar_conectores(plano_ef, br, neg_base, pos_base, corte["conectores"], bico)
            _erro_pecas([neg, pos], "Os conectores não puderam ser unidos mantendo as peças fechadas/manifold.")
            vn_base = validar_malha(neg_base)["volume_mm3"]
            vp_base = validar_malha(pos_base)["volume_mm3"]
            add_neg = float(con_info.get("volume_adicionado_neg_mm3") or 0.0)
            add_pos = float(con_info.get("volume_adicionado_pos_mm3") or 0.0)
            rem_neg = float(con_info.get("volume_removido_neg_mm3") or 0.0)
            rem_pos = float(con_info.get("volume_removido_pos_mm3") or 0.0)
            papel_neg = None
            papel_pos = None
            if con_info.get("aplicados"):
                papeis = con_info.get("papeis_por_parte") or {}
                papel_neg = papeis.get(1)
                papel_pos = papeis.get(2)
            base_papeis = list(peca["papeis"])
            nova_neg = {
                "malha": neg, "papeis": base_papeis + ([{"corte": ci, "papel": papel_neg, "tipo": con_info.get("tipo"), "normal": list(n)}] if papel_neg else []),
                "volume_esperado": vn_base + add_neg - rem_neg,
                "lado": "negativo", "lado_eixo": _rotulo_lado(axis, False),
                "indice_corte": ci, "positivo": False,
            }
            nova_pos = {
                "malha": pos, "papeis": base_papeis + ([{"corte": ci, "papel": papel_pos, "tipo": con_info.get("tipo"), "normal": list(n)}] if papel_pos else []),
                "volume_esperado": vp_base + add_pos - rem_pos,
                "lado": "positivo", "lado_eixo": _rotulo_lado(axis, True),
                "indice_corte": ci, "positivo": True,
            }
            novas.extend([nova_neg, nova_pos])
            tocadas += 1
            cortes_por_parte.append({"parte_origem": pos_idx, "posicao_absoluta_mm": round(d_ef, 4)})
        if tocadas == 0:
            raise ErroPreparacao(
                "corte-sem-seccao",
                f"O corte {ci} não atravessa nenhuma das partes atuais (plano fora ou coincidente com um corte anterior). "
                "Nada foi alterado.",
            )
        pecas = novas
        if len(pecas) > MAX_PARTES:
            raise ErroPreparacao(
                "demasiados-fragmentos",
                f"O plano produziria mais de {MAX_PARTES} fragmentos; reduz o número de cortes ou o tamanho das peças. Nada foi alterado.",
            )
        if len(cortes_por_parte) == 1:
            pos_abs = cortes_por_parte[0]["posicao_absoluta_mm"]
        else:
            pos_abs = round(d_plan, 4)
        resultados_cortes.append({
            "indice": ci, "eixo": corte["eixo"], "eixo_indice": axis,
            "normal": list(n),
            "posicao_relativa_mm": round(rel_n, 4),
            "posicao_absoluta_mm": pos_abs,
            "posicao_absoluta_planeada_mm": round(d_plan, 4),
            "posicoes_efetivas_por_parte": cortes_por_parte,
            "conectores": con_info,
            "partes_divididas": tocadas,
        })
        avisos_cortes.extend(con_info.get("avisos", []))
    if len(pecas) < 2:
        raise ErroPreparacao(
            "corte-sem-seccao",
            "O plano não atravessa a peça (secção vazia). Escolhe uma posição dentro do modelo.",
        )
    if pintura_intersetada_total:
        total = sum(pintura_intersetada_total.values())
        nomes = ", ".join(sorted(pintura_intersetada_total))
        avisos_cortes.append({
            "codigo": "pintura-subdividida-corte", "nivel": "aviso",
            "mensagem": (
                f"O corte interseta {total} triângulo(s) com pintura subdividida ({nomes}) por vários estados. "
                "A cópia literal do código para os sub-triângulos não recalcula a subdivisão: a área pintada "
                "pode ficar distorcida no slicer. Revê a pintura nas faces cortadas; para pintura uniforme a "
                "cópia mantém-se correta."
            ),
        })
    return pecas, resultados_cortes, avisos_cortes, bmin, bmax, dims, vol_orig


def analisar_corte(caminho: str, eixo=None, posicao_mm: float | None = None, conectores=None,
                   bico: str = "0.4", origem_malha: Malha | None = None, *, cortes=None) -> dict:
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
    legado = cortes is None
    if legado:
        if eixo is None or posicao_mm is None:
            raise ErroPreparacao("corte-invalido", "Indica a posição do plano de corte em mm.")
        axis = eixo_indice(eixo)
        con_norm = normalizar_conectores(conectores)
        cortes_n = [{
            "eixo": "XYZ"[axis], "eixo_indice": axis, "normal": list(_normal_eixo(axis)),
            "posicao_mm": float(str(posicao_mm).replace(",", ".")), "posicao_absoluta_mm": None,
            "conectores": con_norm,
        }]
    else:
        con_padrao = normalizar_conectores(conectores) if conectores is not None else None
        cortes_n = normalizar_cortes(cortes, conectores_padrao=con_padrao)
    if not cortes_n:
        raise ErroPreparacao("corte-invalido", "Indica pelo menos um plano de corte.")
    if len(cortes_n) > MAX_CORTES:
        raise ErroPreparacao("demasiados-cortes", f"O limite é {MAX_CORTES} planos de corte por plano de divisão.")
    pecas, cuts_res, avisos_cortes, bmin, bmax, dims, vol_orig = _aplicar_cortes(malha, cortes_n, bico)
    pintura_subdiv = any(a.get("codigo") == "pintura-subdividida-corte" for a in avisos_cortes)
    primeiro = cuts_res[0]
    axis0 = primeiro.get("eixo_indice")
    any_con = any(bool(c["conectores"].get("aplicados")) for c in cuts_res)
    partes = []
    atributos_pintura_total = 0
    for i, peca in enumerate(pecas, 1):
        m = peca["malha"]
        val = validar_malha(m)
        mn, mx = caixa(m)
        n_pintados = sum(1 for a in (m.atributos or []) if a)
        atributos_pintura_total += n_pintados
        papeis = peca["papeis"]
        rotulos = [p["papel"] for p in papeis if p.get("papel")]
        if not rotulos:
            papel = "nenhum"
        elif len(set(rotulos)) == 1:
            papel = rotulos[0]
        else:
            papel = "misto"
        partes.append({
            "indice": i,
            "lado": peca.get("lado") or "fragmento",
            "lado_eixo": peca.get("lado_eixo") or "",
            "dimensoes_mm": {"x": round(mx[0] - mn[0], 3), "y": round(mx[1] - mn[1], 3), "z": round(mx[2] - mn[2], 3)},
            "caixa_mm": {"min": [round(x, 3) for x in mn], "max": [round(x, 3) for x in mx]},
            "volume_mm3": val["volume_mm3"], "area_mm2": val["area_mm2"],
            "triangulos": val["triangulos"], "validacao": {
                k: val[k] for k in ("valida", "estanque", "manifold", "manifold_arestas", "manifold_vertices",
                                    "orientacao_consistente", "componentes", "arestas_abertas", "arestas_nao_manifold",
                                    "arestas_inconsistentes", "vertices_nao_manifold", "erros")
            },
            "papel_conectores": papel,
            "papeis_conectores": papeis,
            "atributos_pintura": n_pintados,
            "pintura_preservada": bool(m.atributos is not None),
            "volumes_esperados_mm3": (round(peca["volume_esperado"], 2)
                                      if any_con and peca.get("volume_esperado") is not None else None),
        })
    avisos = list(avisos_cortes)
    avisos.extend([
        {"codigo": "encaixe-teste-fisico", "nivel": "info",
         "mensagem": "O encaixe dos conectores depende do bico, do filamento e da calibração; imprime uma amostra e testa fisicamente antes da peça final."},
    ])
    if len(cortes_n) == 1:
        con_resumo = primeiro["conectores"]
    else:
        con_resumo = {
            "aplicados": any_con,
            "cortes": [c["conectores"] for c in cuts_res],
            "nota": "Cada corte tem os seus próprios conectores; consulta «cortes» para o detalhe por superfície.",
        }
    if legado:
        eixo_res = "XYZ"[axis0] if axis0 is not None else "personalizado"
    else:
        eixo_res = primeiro["eixo"]
    resultado = {
        "ok": True,
        "eixo": eixo_res, "eixo_indice": axis0,
        "caixa_original_mm": {"min": [round(x, 3) for x in bmin], "max": [round(x, 3) for x in bmax]},
        "dimensoes_originais_mm": {"x": round(dims[0], 3), "y": round(dims[1], 3), "z": round(dims[2], 3)},
        "posicao_relativa_mm": primeiro["posicao_relativa_mm"],
        "posicao_absoluta_mm": primeiro["posicao_absoluta_mm"],
        "limites_validos_relativos_mm": ({
            "min": MIN_PECA_MM,
            "max": round(dims[axis0] - MIN_PECA_MM, 3),
        } if axis0 is not None else {"min": MIN_PECA_MM, "max": None}),
        "partes": partes,
        "conectores": con_resumo,
        "cortes": cuts_res,
        "multiplo": len(cortes_n) > 1,
        "origem": meta,
        "pintura": {
            "presente": bool(meta.get("pintura")),
            "atributos": atributos_pintura_total,
            "preservada": bool(meta.get("pintura")),
            "subdividida": pintura_subdiv,
            "novas_faces": "sem atributo de pintura: usam o material/extrusor base do objeto",
        },
        "volume_original_mm3": round(vol_orig, 3),
        "soma_volumes_partes_mm3": round(sum(p["volume_mm3"] for p in partes), 3),
        "avisos": avisos,
        "garantia": False,
        "nota": "Sugestão geométrica: o corte só é aceite depois de cada peça ser validada e fatiada no slicer. O original não é alterado.",
    }
    return {"resultado": resultado, "malhas": [p["malha"] for p in pecas], "original": malha, "meta": meta}


def planear_corte(caminho: str, eixo=None, posicao_mm: float | None = None, conectores=None,
                  bico: str = "0.4", *, cortes=None) -> dict:
    return analisar_corte(caminho, eixo, posicao_mm, conectores, bico, cortes=cortes)["resultado"]
