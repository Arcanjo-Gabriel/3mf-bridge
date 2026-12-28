"""Leitura/escrita de 3MF pintado/multicor de **uma única peça** para divisão.

Subconjunto seguro (falha fechado fora dele):

- um único item de impressão (``build``);
- um objeto de impressão que é (a) uma malha direta ou (b) um único componente
  que aponta para um ficheiro de modelo com um único objeto-malha;
- ``model_settings.config`` (quando existe) com um único objeto, no máximo uma
  peça ``normal_part`` (sem modificadores/peças negativas) e uma única
  placa/instância;
- atributos por triângulo (``paint_color``, ``paint_speed``, ``paint_seam``,
  ``pid/p1/p2/p3``, …) são preservados nos triângulos originais e nos
  sub-triângulos criados pelo corte. Os triângulos **novos** (tampas de corte e
  conectores) não recebem atributo: usam o material/extrusor base do objeto;
- todos os restantes membros do ZIP (perfis, ``custom_gcode_per_layer.xml``,
  metadados de placas, etc.) são copiados sem alteração.

Qualquer estrutura fora deste subconjunto é bloqueada com
``3mf-composto-nao-suportado`` ou ``3mf-cores-nao-suportadas`` e uma mensagem
clara. O ficheiro original nunca é escrito.
"""

from __future__ import annotations

import io
import json
import math
import os
import uuid
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

from . import leitura
from .erros import ErroPreparacao
from .malha import (
    _matriz_transformacao, _ponto_transformado, _tag, _attrs_3mf, caixa, fator_unidade_3mf,
    normalizar,
)

_IDENTIDADE = (1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0)


def _attr_com_sufixo(elem, sufixo: str):
    for k, v in elem.attrib.items():
        if _tag(k) == sufixo:
            return v
    return None


def _comp(a, b):
    """Compõe transformações 3MF (4×3): aplica ``b`` e depois ``a``."""
    A = [[a[0], a[3], a[6]], [a[1], a[4], a[7]], [a[2], a[5], a[8]]]
    B = [[b[0], b[3], b[6]], [b[1], b[4], b[7]], [b[2], b[5], b[8]]]
    M = [[sum(A[i][k] * B[k][j] for k in range(3)) for j in range(3)] for i in range(3)]
    tb = (b[9], b[10], b[11])
    ta = (a[9], a[10], a[11])
    T = tuple(A[i][0] * tb[0] + A[i][1] * tb[1] + A[i][2] * tb[2] + ta[i] for i in range(3))
    return (M[0][0], M[1][0], M[2][0], M[0][1], M[1][1], M[2][1],
            M[0][2], M[1][2], M[2][2], T[0], T[1], T[2])


def _parse_modelo(dados: bytes, nome: str):
    return leitura.validar_xml(dados, nome)


def _localizar_principal(z: zipfile.ZipFile, nomes: set[str]) -> str:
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
    return principal


def _filhos(elem, nome: str):
    return [f for f in elem if _tag(f.tag) == nome]


def _validar_model_settings(z: zipfile.ZipFile, nomes: set[str], obj_id: str) -> dict:
    info = {"model_settings": False, "gcode_personalizado": "Metadata/custom_gcode_per_layer.xml" in nomes}
    nome = "Metadata/model_settings.config"
    if nome not in nomes:
        return info
    info["model_settings"] = True
    raiz = leitura.ler_xml_membro(z, nome)
    objetos = _filhos(raiz, "object")
    if len(objetos) != 1:
        raise ErroPreparacao(
            "3mf-composto-nao-suportado",
            f"O 3MF tem {len(objetos)} objetos no model_settings.config (vários objetos ou modificadores). "
            "A divisão segura de 3MF pintado só suporta uma peça normal; exporta um STL/3MF simples ou divide no slicer.",
        )
    if str(objetos[0].attrib.get("id") or "") != str(obj_id):
        raise ErroPreparacao(
            "3mf-composto-nao-suportado",
            "A estrutura de objetos do 3MF não corresponde ao item de impressão; a divisão segura foi bloqueada.",
        )
    partes = _filhos(objetos[0], "part")
    if len(partes) > 1:
        raise ErroPreparacao(
            "3mf-composto-nao-suportado",
            f"O 3MF tem {len(partes)} peças no mesmo objeto (volumes/modificadores). "
            "A divisão segura não preserva modificadores; divide no slicer ou exporta um STL/3MF simples.",
        )
    if len(partes) == 1:
        subtipo = str(partes[0].attrib.get("subtype") or "normal_part").strip().lower()
        if subtipo not in ("normal_part", "normalpart", "normal", ""):
            raise ErroPreparacao(
                "3mf-composto-nao-suportado",
                f"O 3MF contém uma peça {subtipo!r} (modificador/negativa/suporte). "
                "A divisão segura não preserva modificadores; divide no slicer ou exporta um STL/3MF simples.",
            )
    placas = _filhos(raiz, "plate")
    if placas:
        if len(placas) != 1:
            raise ErroPreparacao(
                "3mf-composto-nao-suportado",
                f"O 3MF tem {len(placas)} placas; a divisão segura só suporta uma placa/instância.",
            )
        instancias = [f for p in placas for f in p if _tag(f.tag) == "model_instance"]
        if len(instancias) > 1:
            raise ErroPreparacao(
                "3mf-composto-nao-suportado",
                f"O 3MF tem {len(instancias)} instâncias do modelo; a divisão segura só suporta uma instância.",
            )
    return info


def _resolver_geometria(z: zipfile.ZipFile, nomes: set[str], principal: str):
    """Resolve a única malha imprimível e devolve (malha, meta, contexto)."""
    raiz = _parse_modelo(leitura.ler_bytes_membro(z, principal), principal)
    if _tag(raiz.tag) != "model":
        raise ErroPreparacao("3mf-invalido", "O 3MF não tem um elemento <model>.")
    unidade, fator = fator_unidade_3mf(raiz)
    recursos = next((f for f in raiz if _tag(f.tag) == "resources"), None)
    build = next((f for f in raiz if _tag(f.tag) == "build"), None)
    if recursos is None or build is None:
        raise ErroPreparacao("3mf-invalido", "O 3MF não tem recursos ou build.")
    itens = _filhos(build, "item")
    if len(itens) != 1:
        raise ErroPreparacao(
            "3mf-composto-nao-suportado",
            f"O 3MF tem {len(itens)} itens de impressão; a divisão segura de 3MF pintado só suporta uma peça/instância. "
            "Exporta um STL ou um 3MF simples, ou divide no slicer.",
        )
    item = itens[0]
    obj_id = str(item.attrib.get("objectid") or "")
    t_build = _matriz_transformacao(item.attrib.get("transform"))
    objetos = {str(_attrs_3mf(f).get("id")): f for f in recursos if _tag(f.tag) == "object"}
    obj = objetos.get(obj_id)
    if obj is None:
        raise ErroPreparacao("3mf-invalido", "O build do 3MF referencia um objeto inexistente.")
    tipo_obj = str(_attrs_3mf(obj).get("type") or "model").strip().lower()
    if tipo_obj not in ("model", ""):
        raise ErroPreparacao(
            "3mf-composto-nao-suportado",
            f"O objeto de impressão é do tipo {tipo_obj!r}; a divisão segura só suporta objetos 'model'.",
        )
    info = _validar_model_settings(z, nomes, obj_id)
    mesh_elem = next((f for f in obj if _tag(f.tag) == "mesh"), None)
    comp_elem = next((f for f in obj if _tag(f.tag) == "components"), None)
    if mesh_elem is not None and comp_elem is None:
        arquivo_malha, modelo_raiz, mesh_obj = principal, raiz, obj
        t_total = t_build
    elif comp_elem is not None and mesh_elem is None:
        comps = _filhos(comp_elem, "component")
        if len(comps) != 1:
            raise ErroPreparacao(
                "3mf-composto-nao-suportado",
                f"O objeto de impressão tem {len(comps)} componentes; a divisão segura de 3MF pintado só suporta uma peça/malha. "
                "Exporta um STL/3MF simples ou divide no slicer.",
            )
        comp = comps[0]
        caminho_comp = _attr_com_sufixo(comp, "path")
        if not caminho_comp:
            raise ErroPreparacao(
                "3mf-composto-nao-suportado",
                "O componente do 3MF não aponta para um ficheiro de modelo; estrutura não suportada.",
            )
        alvo = str(caminho_comp).lstrip("/")
        if alvo not in nomes:
            raise ErroPreparacao("3mf-invalido", f"O 3MF referencia um modelo em falta: {alvo}.")
        raiz_sub = _parse_modelo(leitura.ler_bytes_membro(z, alvo), alvo)
        unidade_sub, fator_sub = fator_unidade_3mf(raiz_sub)
        if fator_sub != fator:
            raise ErroPreparacao(
                "3mf-unidades-incompativeis",
                f"O 3MF usa unidades diferentes no modelo principal ({unidade!r}) e no submodelo "
                f"{alvo!r} ({unidade_sub!r}); a divisão segura não converte unidades entre submodelos. "
                "Exporta o projeto com uma única unidade.",
            )
        recursos_sub = next((f for f in raiz_sub if _tag(f.tag) == "resources"), None)
        if recursos_sub is None:
            raise ErroPreparacao("3mf-invalido", f"O modelo {alvo} não tem recursos.")
        objetos_sub = _filhos(recursos_sub, "object")
        if len(objetos_sub) != 1:
            raise ErroPreparacao(
                "3mf-composto-nao-suportado",
                f"O modelo {alvo} contém {len(objetos_sub)} objetos; a divisão segura de 3MF pintado só suporta um objeto-malha. "
                "Exporta um STL/3MF simples ou divide no slicer.",
            )
        mesh_obj = objetos_sub[0]
        comp_obj = str(_attrs_3mf(comp).get("objectid") or "")
        if comp_obj and str(_attrs_3mf(mesh_obj).get("id") or "") != comp_obj:
            raise ErroPreparacao(
                "3mf-composto-nao-suportado",
                "O componente do 3MF aponta para outro objeto do ficheiro; estrutura não suportada.",
            )
        if any(_tag(f.tag) == "components" for f in mesh_obj) or not any(_tag(f.tag) == "mesh" for f in mesh_obj):
            raise ErroPreparacao(
                "3mf-composto-nao-suportado",
                "O objeto referenciado pelo componente não tem uma malha direta; estrutura não suportada.",
            )
        t_comp = _matriz_transformacao(_attr_com_sufixo(comp, "transform"))
        t_total = _comp(t_build, t_comp)
        arquivo_malha, modelo_raiz = alvo, raiz_sub
    else:
        raise ErroPreparacao(
            "3mf-composto-nao-suportado",
            "O objeto de impressão não tem uma única malha; a divisão segura foi bloqueada.",
        )
    mesh_elem = next((f for f in mesh_obj if _tag(f.tag) == "mesh"), None)
    if mesh_elem is None:
        raise ErroPreparacao("3mf-composto-nao-suportado", "O objeto de impressão não tem malha.")
    vertices: list[tuple[float, float, float]] = []
    faces: list[tuple[int, int, int]] = []
    attrs: list[dict[str, str]] = []
    for secao in mesh_elem:
        nome_secao = _tag(secao.tag)
        if nome_secao == "vertices":
            for v in secao:
                if _tag(v.tag) != "vertex":
                    continue
                extras = set(_attrs_3mf(v)) - {"x", "y", "z"}
                if extras:
                    raise ErroPreparacao(
                        "3mf-cores-nao-suportadas",
                        f"O 3MF tem vértices com atributos ({', '.join(sorted(extras))}). "
                        "A divisão segura não sabe preservá-los nos novos vértices do corte; exporta um STL/3MF simples.",
                    )
                try:
                    p = (float(v.attrib["x"]), float(v.attrib["y"]), float(v.attrib["z"]))
                except (KeyError, ValueError) as e:
                    raise ErroPreparacao("3mf-invalido", "O 3MF contém vértices inválidos.") from e
                if not all(math.isfinite(x) for x in p):
                    raise ErroPreparacao("3mf-nao-finito", "O 3MF contém coordenadas não finitas.")
                vertices.append(p)
        elif nome_secao == "triangles":
            for t in secao:
                if _tag(t.tag) != "triangle":
                    continue
                attrs_tri = {_tag(k): str(v) for k, v in t.attrib.items()
                             if _tag(k) not in ("v1", "v2", "v3")}
                try:
                    faces.append((int(t.attrib["v1"]), int(t.attrib["v2"]), int(t.attrib["v3"])))
                except (KeyError, ValueError) as e:
                    raise ErroPreparacao("3mf-invalido", "O 3MF contém triângulos inválidos.") from e
                attrs.append(attrs_tri)
    if not vertices or not faces:
        raise ErroPreparacao("3mf-sem-malha", "O 3MF não contém uma malha com vértices e triângulos.")
    # A transformação está nas unidades do modelo principal; converter o
    # resultado final (vértices e translação) para mm.
    finais = []
    for p in vertices:
        q = _ponto_transformado(p, t_total)
        finais.append((q[0] * fator, q[1] * fator, q[2] * fator))
    pintados = sum(1 for a in attrs if a)
    malha = normalizar(finais, faces, casas=9, atributos=attrs if pintados else None, area_minima=1e-30)
    meta = {
        "tipo": "3mf",
        "objeto": str(_attrs_3mf(mesh_obj).get("name") or ""),
        "unidade": unidade,
        "transformacao_aplicada": tuple(t_total) != _IDENTIDADE,
        "pintura": pintados > 0,
        "pintura_atributos": pintados,
        "cores": pintados > 0,
        "composto": False,
        "gcode_personalizado_preservado": bool(info.get("gcode_personalizado")),
        "model_settings": bool(info.get("model_settings")),
        "malha_arquivo": arquivo_malha,
    }
    contexto = {
        "arquivo_malha": arquivo_malha, "object_id": str(_attrs_3mf(mesh_obj).get("id") or ""),
        "t_total": t_total, "principal": principal,
    }
    return malha, meta, contexto


def ler_3mf_divisivel(caminho: str | Path) -> tuple:
    """Lê um 3MF (simples ou pintado de peça única) em coordenadas de impressão."""
    path = Path(caminho)
    z, membros = leitura.ler_zip(path)
    with z:
        nomes = set(membros)
        principal = _localizar_principal(z, nomes)
        malha, meta, _ctx = _resolver_geometria(z, nomes, principal)
        return malha, meta


def _parse_xml_com_namespaces(dados: bytes):
    raiz = leitura.validar_xml(dados)
    try:
        for evento, elem in ET.iterparse(io.BytesIO(dados), events=("start-ns",)):
            if evento == "start-ns":
                prefixo, uri = elem
                try:
                    ET.register_namespace(prefixo or "", uri)
                except ValueError:
                    pass
        return raiz
    except ET.ParseError as e:
        raise ErroPreparacao("3mf-invalido", "O modelo 3MF não é XML válido.") from e


def _formatar_coord(valor: float) -> str:
    # 17 algarismos significativos: ida-e-volta exata do float64; menos do que
    # isto colapsa micro-ressaltos das malhas pintadas e abre arestas.
    return f"{float(valor):.17g}"


def _reescrever_mesh_xml(dados_orig: bytes, object_id: str, vertices, faces, attrs) -> bytes:
    raiz = _parse_xml_com_namespaces(dados_orig)
    # As coordenadas reescritas estão em mm (espaço de impressão), sem as
    # translações/escalas neutralizadas; o modelo tem de declarar milímetros.
    raiz.attrib["unit"] = "millimeter"
    recursos = next((f for f in raiz if _tag(f.tag) == "resources"), None)
    if recursos is None:
        raise ErroPreparacao("3mf-invalido", "O 3MF não tem recursos.")
    alvo = next((f for f in recursos
                 if _tag(f.tag) == "object" and str(_attrs_3mf(f).get("id") or "") == str(object_id)), None)
    if alvo is None:
        raise ErroPreparacao("3mf-invalido", "O objeto-malha do 3MF não foi encontrado para reescrita.")
    mesh = next((f for f in alvo if _tag(f.tag) == "mesh"), None)
    if mesh is None:
        raise ErroPreparacao("3mf-invalido", "O objeto do 3MF não tem malha para reescrita.")
    for filho in list(mesh):
        if _tag(filho.tag) in ("vertices", "triangles"):
            mesh.remove(filho)
    if mesh.tag.startswith("{"):
        q = mesh.tag[: mesh.tag.index("}") + 1]
    else:
        q = ""
    verts_el = ET.SubElement(mesh, q + "vertices")
    for p in vertices:
        ET.SubElement(verts_el, q + "vertex", {
            "x": _formatar_coord(p[0]), "y": _formatar_coord(p[1]), "z": _formatar_coord(p[2]),
        })
    tris_el = ET.SubElement(mesh, q + "triangles")
    for tri, attr in zip(faces, attrs):
        atributos = {"v1": str(tri[0]), "v2": str(tri[1]), "v3": str(tri[2])}
        if isinstance(attr, dict):
            for k, v in attr.items():
                if k not in ("v1", "v2", "v3"):
                    atributos[str(k)] = str(v)
        ET.SubElement(tris_el, q + "triangle", atributos)
    return ET.tostring(raiz, encoding="utf-8", xml_declaration=True)


def _neutralizar_principal(dados_orig: bytes) -> bytes:
    """Remove as transformações do item de build e dos componentes do modelo raiz."""
    raiz = _parse_xml_com_namespaces(dados_orig)
    raiz.attrib["unit"] = "millimeter"
    for build in raiz:
        if _tag(build.tag) == "build":
            for item in build:
                if _tag(item.tag) == "item":
                    item.attrib.pop("transform", None)
    for recursos in raiz:
        if _tag(recursos.tag) != "resources":
            continue
        for obj in recursos:
            if _tag(obj.tag) != "object":
                continue
            for comps in obj:
                if _tag(comps.tag) != "components":
                    continue
                for comp in comps:
                    if _tag(comp.tag) == "component":
                        comp.attrib.pop("transform", None)
    return ET.tostring(raiz, encoding="utf-8", xml_declaration=True)


def _neutralizar_model_settings(dados_orig: bytes) -> bytes:
    """Põe a matriz da peça em identidade (a malha já está em coordenadas de impressão)."""
    raiz = _parse_xml_com_namespaces(dados_orig)
    identidade = "1 0 0 0 0 1 0 0 0 0 1 0 0 0 0 1"
    for obj in raiz:
        if _tag(obj.tag) != "object":
            continue
        for parte in obj:
            if _tag(parte.tag) != "part":
                continue
            for meta in parte:
                if _tag(meta.tag) != "metadata":
                    continue
                chave = meta.attrib.get("key")
                if chave == "matrix":
                    meta.attrib["value"] = identidade
                elif chave in ("source_offset_x", "source_offset_y", "source_offset_z"):
                    meta.attrib["value"] = "0"
    return ET.tostring(raiz, encoding="utf-8", xml_declaration=True)


def _atualizar_plate_json(dados_orig: bytes, malha) -> bytes:
    """Atualiza a caixa da placa no plate_*.json (a geometria está em coordenadas de impressão)."""
    try:
        obj = json.loads(dados_orig.decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError):
        return dados_orig
    if not isinstance(obj, dict):
        return dados_orig
    (x0, y0, _z0), (x1, y1, _z1) = caixa(malha)
    bbox = [round(x0, 3), round(y0, 3), round(x1, 3), round(y1, 3)]
    if "bbox_all" in obj and isinstance(obj["bbox_all"], list) and len(obj["bbox_all"]) == 4:
        obj["bbox_all"] = bbox
    if isinstance(obj.get("bbox_objects"), list):
        for item in obj["bbox_objects"]:
            if isinstance(item, dict):
                if isinstance(item.get("bbox"), list) and len(item["bbox"]) == 4:
                    item["bbox"] = bbox
                if "area" in item:
                    item["area"] = round((x1 - x0) * (y1 - y0), 3)
    return json.dumps(obj, ensure_ascii=False).encode("utf-8")


def escrever_fragmento_3mf(origem: str | Path, malha, destino: str | Path) -> None:
    """Escreve um fragmento 3MF a partir do 3MF de origem, preservando membros e atributos.

    A malha do fragmento está em coordenadas de impressão (build). As
    coordenadas são invertidas para o espaço local do objeto antes de serem
    escritas, mantendo a cadeia de transformações (componente + build) intacta.
    """
    origem = Path(origem)
    destino = Path(destino)
    if malha.atributos is not None and len(malha.atributos) != len(malha.triangulos):
        raise ErroPreparacao(
            "3mf-fragmento-invalido",
            "Os atributos por triângulo do fragmento não estão alinhados com os triângulos; nada foi escrito.",
        )
    z, membros = leitura.ler_zip(origem)
    with z:
        nomes = set(membros)
        principal = _localizar_principal(z, nomes)
        _malha_orig, _meta, ctx = _resolver_geometria(z, nomes, principal)
        attrs = malha.atributos if malha.atributos is not None else [None] * len(malha.triangulos)
        if ctx["arquivo_malha"] == principal:
            # Malha diretamente no modelo raiz: neutralizar o transform do item de build.
            dados_principal = _reescrever_mesh_xml(leitura.ler_bytes_membro(z, principal), ctx["object_id"],
                                                   malha.vertices, malha.triangulos, attrs)
            dados_principal = _neutralizar_principal(dados_principal)
            dados_malha = dados_principal
        else:
            dados_malha = _reescrever_mesh_xml(leitura.ler_bytes_membro(z, ctx["arquivo_malha"]), ctx["object_id"],
                                               malha.vertices, malha.triangulos, attrs)
            dados_principal = _neutralizar_principal(leitura.ler_bytes_membro(z, principal))
        dados_config = (leitura.ler_bytes_membro(z, "Metadata/model_settings.config")
                        if "Metadata/model_settings.config" in nomes else None)
        if dados_config is not None:
            dados_config = _neutralizar_model_settings(dados_config)
        dados_plate = (leitura.ler_bytes_membro(z, "Metadata/plate_1.json")
                       if "Metadata/plate_1.json" in nomes else None)
        if dados_plate is not None:
            dados_plate = _atualizar_plate_json(dados_plate, malha)
        tmp = destino.with_name(destino.name + ".tmp-" + uuid.uuid4().hex[:8])
        try:
            with zipfile.ZipFile(tmp, "w") as zout:
                for info in z.infolist():
                    dados = leitura.ler_bytes_membro(z, info)
                    if info.filename == ctx["arquivo_malha"]:
                        dados = dados_malha
                    elif info.filename == principal:
                        dados = dados_principal
                    elif info.filename == "Metadata/model_settings.config" and dados_config is not None:
                        dados = dados_config
                    elif info.filename == "Metadata/plate_1.json" and dados_plate is not None:
                        dados = dados_plate
                    zout.writestr(info, dados)
            os.replace(tmp, destino)
        finally:
            tmp.unlink(missing_ok=True)
