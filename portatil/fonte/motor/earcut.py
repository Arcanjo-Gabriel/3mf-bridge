"""Triangulação de polígonos simples com buracos (ear clipping).

Porte mínimo e independente, em Python puro, do algoritmo ``earcut`` de
Mapbox (ISC License, Copyright (c) 2016 Mapbox). Só usa listas ligadas e
devolve índices de triângulos (counter-clockwise no sistema 2D de entrada).
Não usa hash z-order: as secções de corte e os conectores têm poucos
vértices, pelo que o método O(n²) é suficiente e mais previsível.

Este módulo não depende de numpy nem de bibliotecas externas. Ver
``THIRD_PARTY_NOTICES.md`` para a atribuição da licença ISC.
"""

from __future__ import annotations

from typing import Iterable, Sequence


class _Node:
    __slots__ = ("i", "x", "y", "prev", "next", "steiner")

    def __init__(self, i: int, x: float, y: float) -> None:
        self.i = i
        self.x = x
        self.y = y
        self.prev = self
        self.next = self
        self.steiner = False


def _insert_node(i: int, x: float, y: float, last: _Node | None) -> _Node:
    node = _Node(i, x, y)
    if last is not None:
        node.next = last.next
        node.prev = last
        last.next.prev = node
        last.next = node
    return node


def _remove_node(p: _Node) -> _Node:
    p.next.prev = p.prev
    p.prev.next = p.next
    return p.next


def _equals(p1: _Node, p2: _Node) -> bool:
    return p1.x == p2.x and p1.y == p2.y


def _signed_area(data: Sequence[float], start: int, end: int, dim: int) -> float:
    total = 0.0
    j = end - dim
    i = start
    while i < end:
        total += (data[j] - data[i]) * (data[i + 1] + data[j + 1])
        j = i
        i += dim
    return total


def _linked_list(data: Sequence[float], start: int, end: int, dim: int, clockwise: bool) -> _Node | None:
    last: _Node | None = None
    if clockwise == (_signed_area(data, start, end, dim) > 0):
        i = start
        while i < end:
            last = _insert_node(i, data[i], data[i + 1], last)
            i += dim
    else:
        i = end - dim
        while i >= start:
            last = _insert_node(i, data[i], data[i + 1], last)
            i -= dim
    if last is not None and _equals(last, last.next):
        _remove_node(last)
        last = last.next
    return last


def _filter_points(start: _Node | None, end: _Node | None = None) -> _Node | None:
    if start is None:
        return None
    if end is None:
        end = start
    p = start
    while True:
        again = False
        if not p.steiner and (_equals(p, p.next) or _area(p.prev, p, p.next) == 0.0):
            _remove_node(p)
            p = end = p.prev
            if p is p.next:
                break
            again = True
        else:
            p = p.next
        if not again and p is end:
            break
    return end


def _area(p: _Node, q: _Node, r: _Node) -> float:
    return (q.y - p.y) * (r.x - q.x) - (q.x - p.x) * (r.y - q.y)


def _equals_pt(p: _Node, q: _Node) -> bool:  # alias para clareza
    return p.x == q.x and p.y == q.y


def _point_in_triangle(ax: float, ay: float, bx: float, by: float, cx: float, cy: float, px: float, py: float) -> bool:
    return (
        (cx - px) * (ay - py) >= (ax - px) * (cy - py)
        and (ax - px) * (by - py) >= (bx - px) * (ay - py)
        and (bx - px) * (cy - py) >= (cx - px) * (by - py)
    )


def _is_ear(ear: _Node) -> bool:
    a, b, c = ear.prev, ear, ear.next
    if _area(a, b, c) >= 0:
        return False
    ax, ay, bx, by, cx, cy = a.x, a.y, b.x, b.y, c.x, c.y
    x0 = min(ax, bx, cx)
    y0 = min(ay, by, cy)
    x1 = max(ax, bx, cx)
    y1 = max(ay, by, cy)
    p = c.next
    while p is not a:
        if (
            x0 <= p.x <= x1
            and y0 <= p.y <= y1
            and _point_in_triangle(ax, ay, bx, by, cx, cy, p.x, p.y)
            and _area(p.prev, p, p.next) >= 0
        ):
            return False
        p = p.next
    return True


def _sign(num: float) -> int:
    return 1 if num > 0 else (-1 if num < 0 else 0)


def _on_segment(p: _Node, q: _Node, r: _Node) -> bool:
    return (
        min(p.x, r.x) <= q.x <= max(p.x, r.x)
        and min(p.y, r.y) <= q.y <= max(p.y, r.y)
    )


def _intersects(p1: _Node, q1: _Node, p2: _Node, q2: _Node) -> bool:
    o1 = _sign(_area(p1, q1, p2))
    o2 = _sign(_area(p1, q1, q2))
    o3 = _sign(_area(p2, q2, p1))
    o4 = _sign(_area(p2, q2, q1))
    if o1 != o2 and o3 != o4:
        return True
    if o1 == 0 and _on_segment(p1, p2, q1):
        return True
    if o2 == 0 and _on_segment(p1, q2, q1):
        return True
    if o3 == 0 and _on_segment(p2, p1, q2):
        return True
    if o4 == 0 and _on_segment(p2, q1, q2):
        return True
    return False


def _intersects_polygon(a: _Node, b: _Node) -> bool:
    p = a
    while True:
        if (
            p.i != a.i
            and p.next.i != a.i
            and p.i != b.i
            and p.next.i != b.i
            and _intersects(p, p.next, a, b)
        ):
            return True
        p = p.next
        if p is a:
            break
    return False


def _locally_inside(a: _Node, b: _Node) -> bool:
    if _area(a.prev, a, a.next) < 0:
        return _area(a, b, a.next) >= 0 and _area(a, a.prev, b) >= 0
    return _area(a, b, a.prev) < 0 or _area(a, a.next, b) < 0


def _middle_inside(a: _Node, b: _Node) -> bool:
    p = a
    inside = False
    px = (a.x + b.x) / 2
    py = (a.y + b.y) / 2
    while True:
        if (
            (p.y > py) != (p.next.y > py)
            and p.next.y != p.y
            and px < (p.next.x - p.x) * (py - p.y) / (p.next.y - p.y) + p.x
        ):
            inside = not inside
        p = p.next
        if p is a:
            break
    return inside


def _is_valid_diagonal(a: _Node, b: _Node) -> bool:
    return (
        a.next.i != b.i
        and a.prev.i != b.i
        and not _intersects_polygon(a, b)
        and (
            (
                _locally_inside(a, b)
                and _locally_inside(b, a)
                and _middle_inside(a, b)
                and (_area(a.prev, a, b.prev) != 0 or _area(a, b.prev, b) != 0)
            )
            or (
                _equals_pt(a, b)
                and _area(a.prev, a, a.next) > 0
                and _area(b.prev, b, b.next) > 0
            )
        )
    )


def _split_polygon(a: _Node, b: _Node) -> _Node:
    a2 = _Node(a.i, a.x, a.y)
    b2 = _Node(b.i, b.x, b.y)
    an = a.next
    bp = b.prev
    a.next = b
    b.prev = a
    a2.next = an
    an.prev = a2
    b2.next = a2
    a2.prev = b2
    bp.next = b2
    b2.prev = bp
    return b2


def _cure_local_intersections(start: _Node, triangles: list[int], dim: int) -> _Node | None:
    p = start
    while True:
        a = p.prev
        b = p.next.next
        if (
            not _equals(a, b)
            and _intersects(a, p, p.next, b)
            and _locally_inside(a, b)
            and _locally_inside(b, a)
        ):
            triangles.append(a.i // dim)
            triangles.append(p.i // dim)
            triangles.append(b.i // dim)
            _remove_node(p)
            _remove_node(p.next)
            p = start = b
        p = p.next
        if p is start:
            break
    return _filter_points(p)


def _split_earcut(start: _Node, triangles: list[int], dim: int) -> None:
    a = start
    while True:
        b = a.next.next
        while b is not a.prev:
            if a.i != b.i and _is_valid_diagonal(a, b):
                c = _split_polygon(a, b)
                a = _filter_points(a, a.next)
                c = _filter_points(c, c.next)
                if a is not None:
                    _earcut_linked(a, triangles, dim, 0)
                if c is not None:
                    _earcut_linked(c, triangles, dim, 0)
                return
            b = b.next
        a = a.next
        if a is start:
            break


def _earcut_linked(ear: _Node | None, triangles: list[int], dim: int, pass_: int) -> None:
    if ear is None:
        return
    stop = ear
    while ear.prev is not ear.next:
        prev = ear.prev
        nxt = ear.next
        if _is_ear(ear):
            triangles.append(prev.i // dim)
            triangles.append(ear.i // dim)
            triangles.append(nxt.i // dim)
            _remove_node(ear)
            ear = nxt.next
            stop = nxt.next
            continue
        ear = nxt
        if ear is stop:
            if pass_ == 0:
                _earcut_linked(_filter_points(ear), triangles, dim, 1)
            elif pass_ == 1:
                ear = _cure_local_intersections(_filter_points(ear), triangles, dim)
                _earcut_linked(ear, triangles, dim, 2)
            elif pass_ == 2:
                _split_earcut(ear, triangles, dim)
            break


def _get_leftmost(start: _Node) -> _Node:
    p = start
    leftmost = start
    while True:
        if p.x < leftmost.x or (p.x == leftmost.x and p.y < leftmost.y):
            leftmost = p
        p = p.next
        if p is start:
            break
    return leftmost


def _sector_contains_sector(m: _Node, p: _Node) -> bool:
    return _area(m.prev, m, p.prev) < 0 and _area(p.next, m, m.next) < 0


def _find_hole_bridge(hole: _Node, outer_node: _Node) -> _Node | None:
    p = outer_node
    hx = hole.x
    hy = hole.y
    qx = -float("inf")
    m: _Node | None = None
    while True:
        if hy <= p.y and hy >= p.next.y and p.next.y != p.y:
            x = p.x + (hy - p.y) * (p.next.x - p.x) / (p.next.y - p.y)
            if x <= hx and x > qx:
                qx = x
                m = p if p.x < p.next.x else p.next
                if x == hx:
                    return m
        p = p.next
        if p is outer_node:
            break
    if m is None:
        return None
    stop = m
    mx, my = m.x, m.y
    tan_min = float("inf")
    p = m
    while True:
        if (
            hx >= p.x >= mx
            and hx != p.x
            and _point_in_triangle(
                hx if hy < my else qx, hy, mx, my, qx if hy < my else hx, hy, p.x, p.y
            )
        ):
            tan = abs(hy - p.y) / (hx - p.x)
            if _locally_inside(p, hole) and (
                tan < tan_min
                or (
                    tan == tan_min
                    and (p.x > m.x or (p.x == m.x and _sector_contains_sector(m, p)))
                )
            ):
                m = p
                tan_min = tan
        p = p.next
        if p is stop:
            break
    return m


def _eliminate_hole(hole: _Node, outer_node: _Node) -> _Node:
    bridge = _find_hole_bridge(hole, outer_node)
    if bridge is None:
        return outer_node
    bridge_reverse = _split_polygon(bridge, hole)
    _filter_points(bridge_reverse, bridge_reverse.next)
    result = _filter_points(bridge, bridge.next)
    return result if result is not None else outer_node


def _eliminate_holes(data: Sequence[float], hole_indices: Sequence[int], outer_node: _Node, dim: int) -> _Node:
    queue: list[_Node] = []
    length = len(hole_indices)
    for i in range(length):
        start = hole_indices[i] * dim
        end = hole_indices[i + 1] * dim if i < length - 1 else len(data)
        node = _linked_list(data, start, end, dim, False)
        if node is None:
            continue
        if node is node.next:
            node.steiner = True
        queue.append(_get_leftmost(node))
    queue.sort(key=lambda n: (n.x, n.y))
    for hole in queue:
        outer_node = _eliminate_hole(hole, outer_node)
    return outer_node


def earcut(data: Iterable[float], hole_indices: Iterable[int] = (), dim: int = 2) -> list[int]:
    """Triangula um polígono (anel exterior + buracos).

    ``data`` é uma lista plana [x0, y0, x1, y1, ...] e ``hole_indices`` são os
    índices (em vértices, não em floats) onde começam os buracos. Devolve uma
    lista de índices de vértices (3 por triângulo).
    """
    coords = [float(v) for v in data]
    holes = list(hole_indices)
    has_holes = bool(holes)
    outer_len = holes[0] * dim if has_holes else len(coords)
    outer = _linked_list(coords, 0, outer_len, dim, True)
    triangles: list[int] = []
    if outer is None or outer.next is outer:
        return triangles
    if has_holes:
        outer = _eliminate_holes(coords, holes, outer, dim)
    _earcut_linked(outer, triangles, dim, 0)
    return triangles


def triangulate_loops(outer: Sequence[tuple[float, float]], holes: Sequence[Sequence[tuple[float, float]]] = ()) -> list[tuple[int, int, int]]:
    """Conveniência: devolve triângulos (índices em ``outer + holes``)."""
    coords: list[float] = []
    for x, y in outer:
        coords.extend((x, y))
    hole_indices: list[int] = []
    count = len(outer)
    for hole in holes:
        hole_indices.append(count)
        for x, y in hole:
            coords.extend((x, y))
        count += len(hole)
    flat = earcut(coords, hole_indices)
    return [(flat[i], flat[i + 1], flat[i + 2]) for i in range(0, len(flat), 3)]
