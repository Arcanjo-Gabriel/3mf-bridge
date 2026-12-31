"""Malhas indexadas em Python puro: STL, 3MF simples, validação e escrita.

Nada aqui altera o ficheiro de origem. A validação é topológica (arestas,
orientação e leque de vértice) e não deteta auto-interseções; é a adequada
para confirmar que as peças cortadas continuam fechadas e manifold por
arestas, que é o critério usado antes de passar ao slicer.
"""

from __future__ import annotations

import math
import struct
import zipfile
from dataclasses import dataclass
from pathlib import Path
from xml.sax.saxutils import quoteattr

from . import VERSAO, leitura
from . import limites as _limites
from .erros import ErroPreparacao

CASAS_PADRAO = 5
MAX_TRIANGULOS = 2_500_000
_FATOR_UNIDADE = {
    "micron": 0.001,
    "millimeter": 1.0,
    "centimeter": 10.0,
    "inch": 25.4,
    "foot": 304.8,
    "meter": 1000.0,
}


def fator_unidade_3mf(raiz, *, tolerar_desconhecida: bool = False) -> tuple[str, float]:
    """Lê ``unit`` de um ``<model>`` e devolve (unidade, fator para mm).

    Sem ``unit`` (ou vazio) assume milímetro, como a especificação 3MF. Aceita
    as variantes de grafia (millimetre, metre, micron..., e símbolos mm/cm/m/in/ft/um)
    e o valor numérico 1.0 (escrito por alguns exportadores e equivalente a
    milímetro). Unidades realmente diferentes (inch, centimeter, meter, foot,
    micron) são convertidas para milímetros.

    Com ``tolerar_desconhecida=True``, um nome/fator desconhecido não levanta
    erro: devolve o nome original (sem o alterar) e fator 1.0, para a análise
    medir os valores tal como estão e emitir o aviso de unidade; nunca inventa
    escala. Por omissão (False) recusa, como antes.
    """
    bruto = str(raiz.attrib.get("unit", "") or "").strip().lower()
    unidade = bruto or "millimeter"
    equivalencias = {
        "millimeter": "millimeter", "millimetre": "millimeter", "millimetres": "millimeter",
        "millimeters": "millimeter", "mm": "millimeter",
        "centimeter": "centimeter", "centimetre": "centimeter", "centimetres": "centimeter",
        "centimeters": "centimeter", "cm": "centimeter",
        "meter": "meter", "metre": "meter", "metres": "meter", "meters": "meter", "m": "meter",
        "inch": "inch", "inches": "inch", "in": "inch",
        "foot": "foot", "feet": "foot", "ft": "foot",
        "micron": "micron", "microns": "micron", "micrometer": "micron",
        "micrometre": "micron", "micrometres": "micron", "um": "micron",
    }
    if unidade in equivalencias:
        unidade = equivalencias[unidade]
    elif _FATOR_UNIDADE.get(unidade) is None:
        try:
            fator_num = float(unidade)
        except ValueError:
            fator_num = None
        if fator_num is not None and abs(fator_num - 1.0) <= 1e-9:
            unidade = "millimeter"
        elif tolerar_desconhecida:
            return (bruto or "desconhecida"), 1.0
        else:
            raise ErroPreparacao(
                "3mf-unidade-nao-suportada",
                f"Unidade 3MF não suportada: {bruto!r}. Só 1.0 equivale a milímetro; "
                "confirma a unidade no slicer.",
            )
    fator = _FATOR_UNIDADE.get(unidade)
    if fator is None:
        if tolerar_desconhecida:
            return (bruto or "desconhecida"), 1.0
        raise ErroPreparacao("3mf-unidade-nao-suportada", f"Unidade 3MF não suportada: {bruto!r}.")
    return unidade, fator


@dataclass
class Malha:
    vertices: list[tuple[float, float, float]]
    triangulos: list[tuple[int, int, int]]
    # Atributos 3MF por triângulo (ex.: paint_color), alinhados a ``triangulos``.
    # ``None`` significa malha sem atributos (STL/simple 3MF).
    atributos: list[dict[str, str] | None] | None = None

def _chave(p: tuple[float, float, float], casas: int = CASAS_PADRAO) -> tuple[float, float, float]:
    return (round(float(p[0]), casas), round(float(p[1]), casas), round(float(p[2]), casas))


def normalizar(vertices, triangulos, casas: int = CASAS_PADRAO, atributos=None,
               area_minima: float = 1e-18) -> Malha:
    """Solda vértices por coordenada, remove triângulos degenerados e compacta."""
    indice: dict[tuple[float, float, float], int] = {}
    novos_vertices: list[tuple[float, float, float]] = []
    novos_tris: list[tuple[int, int, int]] = []
    usar_attrs = atributos is not None
    novos_attrs: list[dict[str, str] | None] = []
    for ordem, tri in enumerate(triangulos):
        attr = None
        if usar_attrs:
            origem_attr = atributos[ordem] if ordem < len(atributos) else None
            attr = dict(origem_attr) if isinstance(origem_attr, dict) else None
        try:
            i, j, k = int(tri[0]), int(tri[1]), int(tri[2])
        except (TypeError, ValueError, IndexError):
            continue
        if min(i, j, k) < 0 or max(i, j, k) >= len(vertices):
            continue
        face: list[int] = []
        for idx in (i, j, k):
            p = tuple(float(v) for v in vertices[idx])
            if len(p) != 3 or not all(math.isfinite(v) for v in p):
                face = []
                break
            key = _chave(p, casas)
            pos = indice.get(key)
            if pos is None:
                pos = len(novos_vertices)
                indice[key] = pos
                novos_vertices.append(key)
            face.append(pos)
        if len(face) != 3 or len(set(face)) != 3:
            continue
        # Área nula também é degenerada.
        a, b, c = (novos_vertices[v] for v in face)
        ux, uy, uz = b[0] - a[0], b[1] - a[1], b[2] - a[2]
        vx, vy, vz = c[0] - a[0], c[1] - a[1], c[2] - a[2]
        nx, ny, nz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
        if nx * nx + ny * ny + nz * nz <= area_minima:
            continue
        novos_tris.append((face[0], face[1], face[2]))
        if usar_attrs:
            novos_attrs.append(attr)
    # Remover vértices não usados.
    usados: dict[int, int] = {}
    compactos: list[tuple[float, float, float]] = []
    faces: list[tuple[int, int, int]] = []
    for a, b, c in novos_tris:
        ff = []
        for v in (a, b, c):
            if v not in usados:
                usados[v] = len(compactos)
                compactos.append(novos_vertices[v])
            ff.append(usados[v])
        faces.append((ff[0], ff[1], ff[2]))
    attrs_final = novos_attrs if (usar_attrs and any(a is not None for a in novos_attrs)) else None
    return Malha(compactos, faces, attrs_final)


def caixa(malha: Malha):
    if not malha.vertices:
        return (0.0, 0.0, 0.0), (0.0, 0.0, 0.0)
    xs = [p[0] for p in malha.vertices]
    ys = [p[1] for p in malha.vertices]
    zs = [p[2] for p in malha.vertices]
    return (min(xs), min(ys), min(zs)), (max(xs), max(ys), max(zs))


def centrar_na_base(malha: Malha) -> Malha:
    """Devolve uma cópia com Z mínimo em 0 (usada para analisar orientações)."""
    (x0, y0, z0), _ = caixa(malha)
    return Malha([(p[0] - x0, p[1] - y0, p[2] - z0) for p in malha.vertices], list(malha.triangulos),
                 malha.atributos)


def transformar(malha: Malha, matriz: list[list[float]] | tuple[tuple[float, ...], ...]) -> Malha:
    """Aplica uma matriz 3×3 (linhas) aos vértices, preservando a topologia."""
    r0, r1, r2 = matriz[0], matriz[1], matriz[2]
    out = []
    for x, y, z in malha.vertices:
        out.append((
            r0[0] * x + r0[1] * y + r0[2] * z,
            r1[0] * x + r1[1] * y + r1[2] * z,
            r2[0] * x + r2[1] * y + r2[2] * z,
        ))
    return normalizar(out, malha.triangulos, atributos=malha.atributos)


def area_triangulo(a, b, c) -> float:
    ux, uy, uz = b[0] - a[0], b[1] - a[1], b[2] - a[2]
    vx, vy, vz = c[0] - a[0], c[1] - a[1], c[2] - a[2]
    nx, ny, nz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
    return 0.5 * math.sqrt(nx * nx + ny * ny + nz * nz)


def volume_assinado(malha: Malha) -> float:
    total = 0.0
    v = malha.vertices
    for a, b, c in malha.triangulos:
        pa, pb, pc = v[a], v[b], v[c]
        total += (
            pa[0] * (pb[1] * pc[2] - pb[2] * pc[1])
            - pa[1] * (pb[0] * pc[2] - pb[2] * pc[0])
            + pa[2] * (pb[0] * pc[1] - pb[1] * pc[0])
        )
    return total / 6.0


def validar_malha(malha: Malha) -> dict:
    """Verifica fecho, manifoldidade por arestas/vértices, orientação e volume."""
    erros: list[str] = []
    tris = malha.triangulos
    verts = malha.vertices
    if not tris or not verts:
        return {
            "valida": False, "estanque": False, "manifold": False, "manifold_arestas": False,
            "manifold_vertices": False, "orientacao_consistente": False, "orientacao_invertida": False,
            "arestas_abertas": 0, "arestas_nao_manifold": 0, "arestas_inconsistentes": 0,
            "vertices_nao_manifold": 0, "triangulos": len(tris), "vertices": len(verts),
            "componentes": 0, "volume_mm3": 0.0, "area_mm2": 0.0,
            "erros": ["A malha não tem triângulos utilizáveis."],
            "nota": "Verificação topológica (arestas e leque de vértice); não deteta auto-interseções.",
        }
    if len(tris) > MAX_TRIANGULOS:
        return {
            "valida": False, "estanque": False, "manifold": False, "manifold_arestas": False,
            "manifold_vertices": False, "orientacao_consistente": False, "orientacao_invertida": False,
            "arestas_abertas": 0, "arestas_nao_manifold": 0, "arestas_inconsistentes": 0,
            "vertices_nao_manifold": 0, "triangulos": len(tris), "vertices": len(verts), "arestas": 0,
            "componentes": 0, "volume_mm3": 0.0, "area_mm2": 0.0,
            "erros": [f"A malha tem {len(tris)} triângulos, acima do limite de validação de {MAX_TRIANGULOS}."],
            "nota": "Validação recusada antes de percorrer a malha por exceder o limite de triângulos.",
        }
    arestas: dict[tuple[int, int], list[tuple[int, int, int]]] = {}
    incidencia: dict[int, list[int]] = {}
    area = 0.0
    for ti, (a, b, c) in enumerate(tris):
        if len({a, b, c}) != 3 or min(a, b, c) < 0 or max(a, b, c) >= len(verts):
            erros.append(f"Triângulo {ti} tem índices inválidos.")
            continue
        area += area_triangulo(verts[a], verts[b], verts[c])
        for vid in (a, b, c):
            incidencia.setdefault(vid, []).append(ti)
        for u, v in ((a, b), (b, c), (c, a)):
            key = (u, v) if u < v else (v, u)
            arestas.setdefault(key, []).append((ti, u, v))
    abertas = [k for k, lst in arestas.items() if len(lst) == 1]
    nao_manifold = [k for k, lst in arestas.items() if len(lst) > 2]
    inconsistentes = []
    for k, lst in arestas.items():
        if len(lst) == 2:
            (_, u1, v1), (_, u2, v2) = lst
            if not (u1 == v2 and v1 == u2):
                inconsistentes.append(k)
    vertices_nao_manifold: list[int] = []
    # Com arestas não-manifold a malha já é inválida; não vale a pena analisar
    # leques de vértice (o caso patológico que antes era O(k²)).
    if not nao_manifold:
        for vid, lista in incidencia.items():
            if len(lista) <= 1:
                continue
            por_aresta: dict[int, list[int]] = {}
            for ti in lista:
                a, b, c = tris[ti]
                for u, w in ((a, b), (b, c), (c, a)):
                    if u == vid:
                        outro = w
                    elif w == vid:
                        outro = u
                    else:
                        continue
                    por_aresta.setdefault(outro, []).append(ti)
            # Union-find local sobre os triângulos incidentes: cada aresta que
            # contém `vid` liga todos os triângulos que a partilham, em O(k).
            pai_local = {ti: ti for ti in lista}

            def achar_local(x: int) -> int:
                while pai_local[x] != x:
                    pai_local[x] = pai_local[pai_local[x]]
                    x = pai_local[x]
                return x

            for outros in por_aresta.values():
                if len(outros) > 1:
                    raiz = achar_local(outros[0])
                    for t in outros[1:]:
                        rt = achar_local(t)
                        if rt != raiz:
                            pai_local[rt] = raiz
            componentes_v = len({achar_local(ti) for ti in lista})
            if componentes_v > 1:
                vertices_nao_manifold.append(vid)
    # Componentes ligados por arestas.
    pai = list(range(len(verts)))

    def achar(x: int) -> int:
        while pai[x] != x:
            pai[x] = pai[pai[x]]
            x = pai[x]
        return x

    for u, v in arestas:
        ru, rv = achar(u), achar(v)
        if ru != rv:
            pai[ru] = rv
    usados = {v for tri in tris for v in tri}
    componentes = len({achar(v) for v in usados})
    vol = volume_assinado(malha)
    orientacao_invertida = vol < -1e-6
    estanque = not abertas
    manifold_arestas = not nao_manifold
    manifold_vertices = not vertices_nao_manifold
    orientacao_ok = not inconsistentes
    valida = bool(
        estanque and manifold_arestas and manifold_vertices and orientacao_ok
        and not orientacao_invertida and abs(vol) > 1e-6 and not erros
    )
    if abertas:
        erros.append(f"{len(abertas)} aresta(s) abertas: a malha não é estanque.")
    if nao_manifold:
        erros.append(f"{len(nao_manifold)} aresta(s) partilhada(s) por mais de dois triângulos (não manifold).")
    if vertices_nao_manifold:
        erros.append(f"{len(vertices_nao_manifold)} vértice(s) com mais de um leque de triângulos (não manifold).")
    if inconsistentes:
        erros.append(f"{len(inconsistentes)} aresta(s) com orientação inconsistente entre triângulos vizinhos.")
    if orientacao_invertida:
        erros.append("O volume é negativo: a orientação da malha está invertida.")
    if abs(vol) <= 1e-6:
        erros.append("O volume é nulo: a malha não define um sólido.")
    return {
        "valida": valida, "estanque": estanque, "manifold": manifold_arestas and manifold_vertices,
        "manifold_arestas": manifold_arestas, "manifold_vertices": manifold_vertices,
        "orientacao_consistente": orientacao_ok, "orientacao_invertida": orientacao_invertida,
        "arestas_abertas": len(abertas), "arestas_nao_manifold": len(nao_manifold),
        "arestas_inconsistentes": len(inconsistentes), "vertices_nao_manifold": len(vertices_nao_manifold),
        "triangulos": len(tris), "vertices": len(verts), "arestas": len(arestas),
        "componentes": componentes, "volume_mm3": round(abs(vol), 3), "volume_assinado_mm3": round(vol, 3),
        "area_mm2": round(area, 3), "erros": erros,
        "verificacao_leque_vertices": "completa" if not nao_manifold else "omitida-devido-a-arestas-nao-manifold",
        "nota": "Verificação topológica (arestas e leque de vértice); não deteta auto-interseções.",
    }


# ---- leitura ---------------------------------------------------------------

def ler_stl(caminho: str | Path) -> Malha:
    path = Path(caminho)
    formato = leitura.detectar_formato_stl(path)
    pontos: list[tuple[float, float, float]] = []
    faces: list[tuple[int, int, int]] = []
    for i, tri in enumerate(leitura.iterar_triangulos_stl(path, formato, _limites.MAX_TRIANGULOS_STL)):
        pontos.extend(tri)
        faces.append((3 * i, 3 * i + 1, 3 * i + 2))
    return normalizar(pontos, faces)


def _tag(nome: str) -> str:
    return nome.rsplit("}", 1)[-1]


def _attrs_3mf(elem) -> dict[str, str]:
    return {_tag(k): v for k, v in elem.attrib.items()}


def _matriz_transformacao(texto: str | None) -> tuple[float, ...]:
    if not texto:
        return (1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0)
    vals = [float(x) for x in str(texto).replace(",", " ").split()]
    if len(vals) != 12 or not all(math.isfinite(v) for v in vals):
        raise ErroPreparacao("3mf-transformacao-invalida", "O 3MF contém uma transformação inválida.")
    return tuple(vals)


def _ponto_transformado(p, m: tuple[float, ...]):
    x, y, z = p
    return (
        x * m[0] + y * m[3] + z * m[6] + m[9],
        x * m[1] + y * m[4] + z * m[7] + m[10],
        x * m[2] + y * m[5] + z * m[8] + m[11],
    )


def ler_3mf_simples(caminho: str | Path) -> tuple[Malha, dict]:
    """Lê um 3MF com um único objeto/malha e sem pintura/cores.

    Qualquer atributo de pintura, cor, material, componente ou objeto extra é
    recusado com uma mensagem clara: o corte só é permitido quando a geometria
    é simples e nada de autoral se perde.
    """
    path = Path(caminho)
    z, membros = leitura.ler_zip(path)
    with z:
        nomes = set(membros)
        principal = None
        if "_rels/.rels" in nomes:
            rels = leitura.ler_xml_membro(z, "_rels/.rels")
            for rel in rels:
                if _tag(rel.tag) == "Relationship" and str(rel.attrib.get("Type", "")).endswith("/3dmodel"):
                    alvo = str(rel.attrib.get("Target", "")).lstrip("/")
                    if alvo in nomes:
                        principal = alvo
                        break
        if principal is None:
            principal = "3D/3dmodel.model"
        if principal not in nomes:
            raise ErroPreparacao("3mf-invalido", "O 3MF não contém um modelo 3D principal.")
        modelos = [n for n in nomes if n.lower().endswith(".model")]
        if len(modelos) > 1:
            raise ErroPreparacao(
                "3mf-composto-nao-suportado",
                "O 3MF tem vários ficheiros de modelo (objetos compostos). Para dividir, exporta primeiro um STL ou um 3MF simples com uma única malha.",
            )
        raiz = leitura.ler_xml_membro(z, principal)
        if _tag(raiz.tag) != "model":
            raise ErroPreparacao("3mf-invalido", "O 3MF não tem um elemento <model>.")
        unidade, fator = fator_unidade_3mf(raiz)
        recursos = None
        build = None
        for filho in raiz:
            nome = _tag(filho.tag)
            if nome == "resources":
                recursos = filho
            elif nome == "build":
                build = filho
        if recursos is None or build is None:
            raise ErroPreparacao("3mf-invalido", "O 3MF não tem recursos ou build.")
        for filho in recursos:
            nome = _tag(filho.tag)
            if nome in ("basematerials", "colorgroup", "texture2d", "texture3d", "multiproperties", "composite"):
                raise ErroPreparacao(
                    "3mf-cores-nao-suportadas",
                    "O 3MF declara materiais/cores/pintura. A divisão ainda só suporta STL e 3MF simples sem atributos de cor ou pintura, para não perder dados do autor. Exporta um STL ou um 3MF só com a malha.",
                )
        objetos = [f for f in recursos if _tag(f.tag) == "object"]
        if len(objetos) != 1:
            raise ErroPreparacao(
                "3mf-composto-nao-suportado",
                f"O 3MF tem {len(objetos)} objetos; a divisão segura só suporta um objeto/malha. Exporta um STL ou um 3MF simples.",
            )
        obj = objetos[0]
        oa = _attrs_3mf(obj)
        for chave in oa:
            if chave not in ("id", "type", "name", "partnumber"):
                raise ErroPreparacao(
                    "3mf-cores-nao-suportadas",
                    f"O objeto 3MF tem atributos de cor/material/pintura ({chave}). A divisão bloqueia para não perder dados; exporta um STL ou um 3MF simples.",
                )
        malha_elem = next((f for f in obj if _tag(f.tag) == "mesh"), None)
        if malha_elem is None:
            raise ErroPreparacao(
                "3mf-composto-nao-suportado",
                "O objeto 3MF não tem uma malha direta (usa componentes). Exporta um STL ou um 3MF simples.",
            )
        for f in obj:
            if _tag(f.tag) == "components":
                raise ErroPreparacao(
                    "3mf-composto-nao-suportado",
                    "O objeto 3MF usa componentes; exporta um STL ou um 3MF simples.",
                )
        itens = [f for f in build if _tag(f.tag) == "item"]
        if len(itens) != 1:
            raise ErroPreparacao(
                "3mf-composto-nao-suportado",
                f"O 3MF tem {len(itens)} itens de impressão; a divisão segura só suporta um item/malha.",
            )
        item = itens[0]
        transform = _matriz_transformacao(item.attrib.get("transform"))
        vertices: list[tuple[float, float, float]] = []
        faces: list[tuple[int, int, int]] = []
        for secao in malha_elem:
            nome = _tag(secao.tag)
            if nome == "vertices":
                for v in secao:
                    if _tag(v.tag) != "vertex":
                        continue
                    try:
                        p = (
                            float(v.attrib["x"]),
                            float(v.attrib["y"]),
                            float(v.attrib["z"]),
                        )
                    except (KeyError, ValueError) as e:
                        raise ErroPreparacao("3mf-invalido", "O 3MF contém vértices inválidos.") from e
                    if not all(math.isfinite(x) for x in p):
                        raise ErroPreparacao("3mf-nao-finito", "O 3MF contém coordenadas não finitas.")
                    # A transformação (incluindo a translação) está nas unidades
                    # do modelo; converter o resultado final para mm.
                    q = _ponto_transformado(p, transform) if item.attrib.get("transform") else p
                    vertices.append((q[0] * fator, q[1] * fator, q[2] * fator))
            elif nome == "triangles":
                for t in secao:
                    if _tag(t.tag) != "triangle":
                        continue
                    atributos = set(_attrs_3mf(t))
                    extras = atributos - {"v1", "v2", "v3"}
                    if extras:
                        raise ErroPreparacao(
                            "3mf-cores-nao-suportadas",
                            f"O 3MF tem triângulos com atributos de pintura/cor/material ({', '.join(sorted(extras))}). A divisão bloqueia para não perder dados; exporta um STL ou um 3MF simples.",
                        )
                    try:
                        faces.append((int(t.attrib["v1"]), int(t.attrib["v2"]), int(t.attrib["v3"])))
                    except (KeyError, ValueError) as e:
                        raise ErroPreparacao("3mf-invalido", "O 3MF contém triângulos inválidos.") from e
        if not vertices or not faces:
            raise ErroPreparacao("3mf-sem-malha", "O 3MF não contém uma malha com vértices e triângulos.")
        malha = normalizar(vertices, faces)
        meta = {
            "tipo": "3mf", "objeto": str(oa.get("name") or ""), "unidade": unidade,
            "transformacao_aplicada": bool(item.attrib.get("transform")),
            "pintura": False, "cores": False,
        }
        return malha, meta


def ler_3mf(caminho: str | Path) -> tuple[Malha, dict]:
    from .pintura3mf import ler_3mf_divisivel
    return ler_3mf_divisivel(caminho)


def ler_malha(caminho: str | Path) -> tuple[Malha, dict]:
    path = Path(caminho)
    ext = path.suffix.lower()
    if ext == ".stl":
        return ler_stl(path), {"tipo": "stl", "pintura": False, "cores": False}
    if ext == ".3mf":
        from .pintura3mf import ler_3mf_divisivel
        return ler_3mf_divisivel(path)
    raise ErroPreparacao("extensao-nao-suportada", "A divisão só aceita .stl ou .3mf simples.")


# ---- escrita ---------------------------------------------------------------

def escrever_stl(malha: Malha, caminho: str | Path, nome: str = "Preparar3MF") -> None:
    path = Path(caminho)
    path.parent.mkdir(parents=True, exist_ok=True)
    header = nome.encode("ascii", "replace")[:80].ljust(80, b" ")
    v = malha.vertices
    partes = [header, struct.pack("<I", len(malha.triangulos))]
    for a, b, c in malha.triangulos:
        pa, pb, pc = v[a], v[b], v[c]
        ux, uy, uz = pb[0] - pa[0], pb[1] - pa[1], pb[2] - pa[2]
        vx, vy, vz = pc[0] - pa[0], pc[1] - pa[1], pc[2] - pa[2]
        nx, ny, nz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
        comp = math.sqrt(nx * nx + ny * ny + nz * nz)
        if comp > 0:
            nx, ny, nz = nx / comp, ny / comp, nz / comp
        partes.append(struct.pack("<12fH", nx, ny, nz, *pa, *pb, *pc, 0))
    path.write_bytes(b"".join(partes))


_CONTENT_TYPES = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    '<Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>'
    "</Types>"
)
_RELS = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Target="/3D/3dmodel.model" Id="rel0" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>'
    "</Relationships>"
)


def modelo_3mf_xml(malha: Malha, nome: str = "parte") -> str:
    vertices = "".join(
        f'<vertex x="{x:.6g}" y="{y:.6g}" z="{z:.6g}"/>' for x, y, z in malha.vertices
    )
    triangulos = "".join(
        f'<triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in malha.triangulos
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<model unit="millimeter" xml:lang="en-US" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">'
        f'<metadata name="Application">Preparar 3MF {VERSAO}</metadata>'
        f'<resources><object id="1" type="model" name={quoteattr(nome)}><mesh>'
        f"<vertices>{vertices}</vertices><triangles>{triangulos}</triangles>"
        "</mesh></object></resources>"
        '<build><item objectid="1"/></build></model>'
    )


def escrever_3mf(malha: Malha, caminho: str | Path, nome: str = "parte") -> None:
    path = Path(caminho)
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", _CONTENT_TYPES)
        z.writestr("_rels/.rels", _RELS)
        z.writestr("3D/3dmodel.model", modelo_3mf_xml(malha, nome))
