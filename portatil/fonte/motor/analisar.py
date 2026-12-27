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
import stat
import struct
import zipfile
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from xml.etree import ElementTree as ET

from . import VERSAO
from .ciede2000 import ciede2000, hex_para_lab
from .cores import cor_por_nome_aproximada, normalizar_cor
from .erros import ErroPreparacao
from .geometria import analisar_malha
from .limites import (
    MAX_DESCOMPRIMIDO_TOTAL, MAX_ENTRADAS_ZIP, MAX_FICHEIRO, MAX_MEMBRO_OUTRO,
    MAX_MEMBRO_XML, MAX_NOs_XML, MAX_TAXA_COMPRESSAO, MAX_TRIANGULOS_STL,
    MIN_TAMANHO_PARA_TAXA,
)
from .regras import obter_regras

_MAGIC_ENTIDADE = re.compile(rb"<!\s*(?:DOCTYPE|ENTITY)", re.IGNORECASE)
_MAGIC_DRIVE = re.compile(r"^[A-Za-z]:")


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _hash_ficheiro(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for bloco in iter(lambda: f.read(1024 * 1024), b""):
            h.update(bloco)
    return h.hexdigest()


def _aviso(codigo: str, mensagem: str, nivel: str = "aviso") -> dict:
    return {"codigo": codigo, "nivel": nivel, "mensagem": mensagem}


def _ler_zip(path: Path) -> tuple[zipfile.ZipFile, dict[str, zipfile.ZipInfo]]:
    try:
        z = zipfile.ZipFile(path, "r")
    except (zipfile.BadZipFile, OSError) as e:
        raise ErroPreparacao("zip-invalido", "O ficheiro não é um 3MF/ZIP válido ou está corrompido. Nada foi alterado.") from e
    try:
        infos = z.infolist()
        if len(infos) > MAX_ENTRADAS_ZIP:
            raise ErroPreparacao("zip-demasiadas-entradas", f"O arquivo tem {len(infos)} entradas; o limite é {MAX_ENTRADAS_ZIP}.")
        vistos: set[str] = set()
        total = 0
        for info in infos:
            nome = info.filename
            if not nome or "\x00" in nome:
                raise ErroPreparacao("zip-nome-invalido", "O arquivo contém um nome de membro inválido.")
            if "\\" in nome:
                raise ErroPreparacao("zip-caminho-invalido", "O arquivo contém caminhos com barras invertidas; isso não é permitido por segurança.")
            partes = nome.rstrip("/").split("/")
            if nome.startswith("/") or _MAGIC_DRIVE.match(nome) or any(p in ("..", "") for p in partes):
                raise ErroPreparacao("zip-slip", "O arquivo contém um caminho que tentaria sair da pasta de destino. Foi recusado sem extrair nada.", {"membro": nome[:160]})
            chave = nome.casefold()
            if chave in vistos:
                raise ErroPreparacao("zip-membro-duplicado", "O arquivo contém membros duplicados e não é seguro de interpretar.", {"membro": nome[:160]})
            vistos.add(chave)
            if info.flag_bits & 1:
                raise ErroPreparacao("zip-cifrado", "O arquivo está cifrado ou protegido por palavra-passe; não é possível analisar sem o abrir primeiro.", {"membro": nome[:160]})
            modo = (info.external_attr >> 16) & 0xFFFF
            if modo and stat.S_ISLNK(modo):
                raise ErroPreparacao("zip-ligacao-simbolica", "O arquivo contém uma ligação simbólica; foi recusado por segurança.", {"membro": nome[:160]})
            limite = MAX_MEMBRO_XML if nome.lower().endswith((".xml", ".rels", ".model", ".config")) else MAX_MEMBRO_OUTRO
            if info.file_size > limite:
                raise ErroPreparacao("zip-membro-gigante", f"O membro {nome[:100]!r} tem {info.file_size} bytes e excede o limite de {limite} bytes.")
            total += info.file_size
            if total > MAX_DESCOMPRIMIDO_TOTAL:
                raise ErroPreparacao("zip-gigante", "O conteúdo descomprimido do 3MF excede o limite de 768 MiB.")
            if info.file_size >= MIN_TAMANHO_PARA_TAXA and info.file_size > max(info.compress_size, 1) * MAX_TAXA_COMPRESSAO:
                raise ErroPreparacao("zip-bomba", "O arquivo tem uma taxa de compressão anormalmente alta e foi recusado como possível ZIP bomba.", {"membro": nome[:160]})
        return z, {i.filename: i for i in infos}
    except Exception:
        z.close()
        raise


def _ler_xml(z: zipfile.ZipFile, info: zipfile.ZipInfo) -> ET.Element:
    if info.file_size > MAX_MEMBRO_XML:
        raise ErroPreparacao("xml-gigante", f"O ficheiro XML interno tem {info.file_size} bytes e excede o limite.")
    with z.open(info) as f:
        dados = f.read(MAX_MEMBRO_XML + 1)
    if len(dados) > MAX_MEMBRO_XML or len(dados) != info.file_size:
        raise ErroPreparacao("xml-invalido", "O ficheiro XML interno está truncado ou é maior do que o declarado.")
    if _MAGIC_ENTIDADE.search(dados[:2_000_000]):
        raise ErroPreparacao("xml-entidades", "O XML contém declarações DOCTYPE/ENTITY, que são tratadas como dados não confiáveis e recusadas.")
    try:
        raiz = ET.fromstring(dados)
    except ET.ParseError as e:
        raise ErroPreparacao("xml-invalido", "O 3MF contém XML inválido ou corrompido.", {"membro": info.filename}) from e
    if sum(1 for _ in raiz.iter()) > MAX_NOs_XML:
        raise ErroPreparacao("xml-demasiados-nos", "O XML interno excede o limite de nós.")
    return raiz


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
                f"As cores {cores_src} do ficheiro foram associadas ao mesmo slot físico {slot_i} da ACE. "
                "O Slicer vai usar a cor do slot nesse slot; duas cores de origem no mesmo slot saem com a mesma cor. Confirma se é intencional.",
                "aviso",
            ))
    familia_pla = {str(x).strip().upper() for x in tipos if str(x).strip().upper() in ("PLA", "PLA+")}
    familia_petg = {str(x).strip().upper() for x in tipos if str(x).strip().upper() == "PETG"}
    if familia_pla and familia_petg:
        avisos.append(_aviso(
            "mistura-pla-petg",
            "Esta impressão mistura PLA/PLA+ com PETG. Confirma no Slicer Next que os dois materiais têm perfis, temperaturas e ventoinhas próprios, e que a torre de purga está ativa para evitar contaminação.",
            "aviso",
        ))
    return resultados, avisos


# ---- geometria 3MF (leitura em memória, sem extrair nem reexportar) ----
_MAT_ID = (1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0)
_MAX_TRIANGULOS_MEDICAO = 450_000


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


def _geometria_3mf(z: zipfile.ZipFile, membros: dict[str, zipfile.ZipInfo], bico_mm: str) -> dict:
    """Lê malhas, componentes e transformações do(s) modelo(s) de um 3MF.

    O 3MF é lido em memória; não é extraído, reescrito nem reexportado.
    """
    avisos: list[dict] = []
    modelos = [n for n in sorted(membros) if n.lower().endswith(".model") and not n.startswith("_rels/")]
    objetos: dict[tuple[str, str], dict] = {}
    builds: dict[str, list[tuple[str, tuple[float, ...]]]] = {}
    for membro in modelos:
        try:
            raiz = _ler_xml(z, membros[membro])
        except ErroPreparacao as e:
            avisos.append(_aviso("geometria-ilegivel", f"Não foi possível ler {membro} para medir a geometria: {e.mensagem}", "info"))
            continue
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
    tris_geo: list[tuple[tuple[float, float, float], tuple[float, float, float], tuple[float, float, float]]] = []
    estado = {"triangulos": 0, "limite": False}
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

    def expandir(membro: str, oid: str, matriz: tuple[float, ...], nivel: int, pilha: tuple) -> None:
        if estado["limite"] or nivel > 24:
            return
        chave = (membro, oid)
        if chave not in objetos:
            return
        if chave in pilha:
            return
        rec = objetos[chave]
        if rec["triangulos"]:
            vs = rec["vertices"]
            invertido = _det3(matriz) < 0
            for (i, j, k) in rec["triangulos"]:
                if i < 0 or j < 0 or k < 0 or i >= len(vs) or j >= len(vs) or k >= len(vs):
                    continue
                a, b, c = vs[i], vs[j], vs[k]
                if not (all(map(math.isfinite, a)) and all(map(math.isfinite, b)) and all(map(math.isfinite, c))):
                    continue
                pa, pb, pc = _ponto_mat(a, matriz), _ponto_mat(b, matriz), _ponto_mat(c, matriz)
                if invertido:
                    pb, pc = pc, pb
                tris_geo.append((pa, pb, pc))
                estado["triangulos"] += 1
                if estado["triangulos"] > _MAX_TRIANGULOS_MEDICAO:
                    estado["limite"] = True
                    return
        for oid_filho, path, mt in rec["componentes"]:
            alvo_membro = resolver(membro, path) if path else membro
            if alvo_membro is None:
                continue
            expandir(alvo_membro, oid_filho, _mat_mul(mt, matriz), nivel + 1, (*pilha, chave))

    for oid, mt in builds[raiz_modelo]:
        expandir(raiz_modelo, oid, mt, 0, ())
    if not tris_geo:
        return {"ok": False, "motivo": "O 3MF não tem malhas utilizáveis nos itens de build."}
    if estado["limite"]:
        return {"ok": False, "motivo": f"O modelo tem mais de {estado['triangulos']:,} triângulos; a medição completa fica limitada por segurança.".replace(",", " ")}
    geo = analisar_malha([], tris_geo, bico_mm)
    return {"ok": bool(geo.get("disponivel")), "medicoes": geo, "avisos": avisos,
            "objetos_com_geometria": len({(m, o) for (m, o), r in objetos.items() if r["triangulos"]})}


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
                with z.open(info) as f:
                    bruto = f.read(MAX_MEMBRO_XML + 1)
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
            avisos.extend(_aviso("medicao-geometrica", a if isinstance(a, str) else a.get("mensagem", ""), "info")
                          for a in medicoes.get("avisos", []))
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
        geometria_saida = {"objetos": sum(tipos_objeto.values()), "tipos_objeto": dict(tipos_objeto), "malhas": malhas, "vertices": vertices, "triangulos": triangulos, "componentes": componentes, "componentes_externos": componentes_externos, "por_objeto": geometria_objetos}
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
            if n > MAX_TRIANGULOS_STL:
                raise ErroPreparacao("stl-gigante", f"O STL declara {n} triângulos; o limite é {MAX_TRIANGULOS_STL}.")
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
        geo = analisar_malha([], tris_geo, bico_mm) if coletar else {
            "disponivel": False, "motivo": f"STL com {n:,} triângulos: acima do limite para medir paredes finas.".replace(",", " ")}
        avisos_geo = ([_aviso("geometria-nao-medida", "Paredes finas não medidas: " + geo.get("motivo", ""), "aviso")]
                      if not geo.get("disponivel") else [_aviso("parede-fina-estimativa", a, "info") for a in geo.get("avisos", [])])
        geo_saida = {"triangulos": n, "vertices_unicos_aproximados": len(uniq), "dimensoes_mm": dim, "caixa_mm": [round(xmin, 3), round(ymin, 3), round(zmin, 3), round(xmax, 3), round(ymax, 3), round(zmax, 3)]}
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
            "avisos": [_aviso("stl-sem-cores", "O STL não contém cores nem definições de impressão; serão necessários o bico, os slots e o perfil no Slicer Next.", "info")] + avisos_geo,
            "hashes": {"ficheiro_sha256": hashlib.sha256(dados).hexdigest(), "geometria_sha256": h.hexdigest(), "pintura_sha256": hashlib.sha256(b"").hexdigest()},
        }
    # ASCII: análise conservadora, sem tentar corrigir geometria.
    try:
        texto = dados.decode("ascii")
    except UnicodeDecodeError as e:
        raise ErroPreparacao("stl-invalido", "O ficheiro não é um STL binário válido nem um STL ASCII legível.") from e
    if not texto.lstrip().lower().startswith("solid"):
        raise ErroPreparacao("stl-invalido", "O ficheiro não parece ser um STL válido (cabeçalho nem binário nem ASCII).")
    numeros = re.findall(r"(?im)^\s*vertex\s+(\S+)\s+(\S+)\s+(\S+)\s*$", texto)
    if not numeros:
        raise ErroPreparacao("stl-invalido", "O STL ASCII não contém vértices de triângulos reconhecíveis.")
    if len(numeros) % 3:
        raise ErroPreparacao("stl-invalido", "O STL ASCII tem um número de vértices que não forma triângulos completos.")
    n = len(numeros) // 3
    if n > MAX_TRIANGULOS_STL:
        raise ErroPreparacao("stl-gigante", f"O STL ASCII tem {n} triângulos; o limite é {MAX_TRIANGULOS_STL}.")
    h = hashlib.sha256()
    xmin = ymin = zmin = math.inf
    xmax = ymax = zmax = -math.inf
    uniq: set[tuple[int, int, int]] = set()
    coletar = n <= _MAX_TRIANGULOS_MEDICAO
    tris_geo = []
    for i, tri in enumerate(range(0, len(numeros), 3)):
        pontos_tri = []
        for token in numeros[tri:tri + 3]:
            try:
                x, y, z = (float(v) for v in token)
            except ValueError as e:
                raise ErroPreparacao("stl-invalido", f"O triângulo {i + 1} do STL ASCII tem coordenadas inválidas.") from e
            if not all(map(math.isfinite, (x, y, z))):
                raise ErroPreparacao("stl-nao-finito", f"O triângulo {i + 1} contém coordenadas não finitas.")
            xmin, xmax, ymin, ymax, zmin, zmax = min(xmin, x), max(xmax, x), min(ymin, y), max(ymax, y), min(zmin, z), max(zmax, z)
            uniq.add((round(x * 10000), round(y * 10000), round(z * 10000)))
            pontos_tri.append((x, y, z))
            h.update(struct.pack("<3d", x, y, z))
        if coletar:
            tris_geo.append(tuple(pontos_tri))
    geo = analisar_malha([], tris_geo, bico_mm) if coletar else {
        "disponivel": False, "motivo": f"STL com {n:,} triângulos: acima do limite para medir paredes finas.".replace(",", " ")}
    avisos_geo = ([_aviso("geometria-nao-medida", "Paredes finas não medidas: " + geo.get("motivo", ""), "aviso")]
                  if not geo.get("disponivel") else [_aviso("parede-fina-estimativa", a, "info") for a in geo.get("avisos", [])])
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
        "avisos": [_aviso("stl-sem-cores", "O STL não contém cores nem definições de impressão; serão necessários o bico, os slots e o perfil no Slicer Next.", "info")] + avisos_geo,
        "hashes": {"ficheiro_sha256": hashlib.sha256(dados).hexdigest(), "geometria_sha256": h.hexdigest(), "pintura_sha256": hashlib.sha256(b"").hexdigest()},
    }


def analisar(caminho: str, slots: list | None = None, bico: str = "0.4", objetivo: str = "funcional",
             perfil_dir: str | None = None, impressora: str | None = None) -> dict:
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
        rec = recommend_stl(bico, objetivo, slots_norm, perfil_dir, impressora=base_imp)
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
        **r,
    }
