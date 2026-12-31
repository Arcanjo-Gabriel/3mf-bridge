"""G-code personalizado de outra família de slicer: inspeção segura e remoção opcional.

Tudo aqui é somente leitura sobre o 3MF de origem: nada é executado nem
interpretado. A pré-visualização é texto curto, sanitizado e truncado. A
remoção (opcional, sempre desligada por omissão) só retira os membros XML de
G-code personalizado do 3MF de origem ao escrever a cópia nova; todos os
restantes membros (geometria, pintura, placas, perfis, G-code de máquina do
perfil oficial de destino, …) são preservados byte a byte.
"""

from __future__ import annotations

import re
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

from . import leitura
from .erros import ErroPreparacao

_RE_CONTROLO = re.compile(r"[\x00-\x1f\x7f]")
_RE_URL = re.compile(r"(?i)\b(?:https?|ftp|file)://\S+")
_RE_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
MAX_PREVIA = 5
MAX_TEXTO = 160

_ROTULO_FAMILIA = {
    "anycubic": "Anycubic Slicer Next",
    "bambu": "Bambu Studio",
    "orca": "OrcaSlicer",
    None: "origem indeterminada",
}


def eh_membro_gcode_personalizado(nome: str) -> bool:
    """Membro XML de G-code personalizado (ex.: custom_gcode_per_layer.xml)."""
    low = str(nome or "").replace("\\", "/").lower()
    if not low.startswith("metadata/") or not low.endswith(".xml"):
        return False
    base = low.rsplit("/", 1)[-1]
    return "custom_gcode" in base


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def sanitizar_texto_gcode(texto, limite: int = MAX_TEXTO) -> str:
    """Texto simples, sem controlos, sem segredos óbvios e truncado."""
    s = str(texto or "")
    s = s.replace("\r", " ").replace("\n", " ").replace("\t", " ")
    s = _RE_CONTROLO.sub(" ", s)
    s = _RE_URL.sub("[url removida]", s)
    s = _RE_EMAIL.sub("[email removido]", s)
    s = s.replace("<", "‹").replace(">", "›")
    s = re.sub(r"\s+", " ", s).strip()
    if len(s) > limite:
        s = s[: max(0, limite - 1)] + "…"
    return s


def _membros_custom(z: zipfile.ZipFile, nomes: set[str]) -> list[str]:
    return sorted(n for n in nomes if eh_membro_gcode_personalizado(n))


def _blocos_do_membro(z: zipfile.ZipFile, membro: str) -> list[dict]:
    """Lê blocos de G-code personalizado sem interpretar nem executar."""
    blocos: list[dict] = []
    try:
        raiz = leitura.ler_xml_membro(z, membro)
    except ErroPreparacao:
        return blocos
    for elem in raiz.iter():
        ln = _local(elem.tag)
        extra = ""
        for k, v in elem.attrib.items():
            if _local(k).lower() == "extra":
                extra = v or ""
                break
        texto = extra or "".join(elem.itertext()).strip()
        if ln in ("layer", "layer_gcode") or extra:
            if not texto.strip():
                continue
            blocos.append({
                "membro": membro,
                "tipo": str(elem.get("type") or elem.get("tipo") or ""),
                "z": str(elem.get("top_z") or ""),
                "gcode": texto,
            })
    if not blocos:
        # Formato desconhecido mas com texto: registar o texto do membro como um bloco.
        texto = "".join(raiz.itertext()).strip()
        if texto:
            blocos.append({"membro": membro, "tipo": "", "z": "", "gcode": texto})
    return blocos


def inspecionar(caminho: str | Path) -> dict:
    """Inspeção de só leitura dos membros de G-code personalizado de um 3MF."""
    path = Path(caminho)
    info = {
        "presente": False, "membros": [], "blocos": 0, "linhas": 0,
        "pausas": 0, "trocas_cor": 0, "trocas_ferramenta": 0, "outros": 0,
        "previa": [], "previa_truncada": False, "erro_leitura": None,
    }
    try:
        z, membros = leitura.ler_zip(path)
    except ErroPreparacao as e:
        info["erro_leitura"] = e.mensagem
        return info
    with z:
        nomes = set(membros)
        alvos = _membros_custom(z, nomes)
        if not alvos:
            return info
        info["presente"] = True
        info["membros"] = alvos
        todos: list[dict] = []
        for nome in alvos:
            todos.extend(_blocos_do_membro(z, nome))
        info["blocos"] = len(todos)
        linhas = []
        for b in todos:
            for ln in str(b.get("gcode") or "").splitlines():
                if ln.strip():
                    linhas.append(ln.strip())
        info["linhas"] = len(linhas)
        info["previa"] = [
            {
                "membro": b["membro"], "z": sanitizar_texto_gcode(b.get("z"), 30),
                "tipo": sanitizar_texto_gcode(b.get("tipo"), 30),
                "gcode": sanitizar_texto_gcode(b.get("gcode"), MAX_TEXTO),
            }
            for b in todos[:MAX_PREVIA]
        ]
        info["previa_truncada"] = len(todos) > MAX_PREVIA
    return info


def referencias_aos_membros(caminho: str | Path, removidos: list[str] | None = None) -> list[str]:
    """Procura referências textuais aos membros de G-code noutros membros do 3MF."""
    alvos = [str(n) for n in (removidos or [])]
    if not alvos:
        return []
    bases = {a.replace("\\", "/").rsplit("/", 1)[-1].lower() for a in alvos}
    achadas: set[str] = set()
    try:
        z, membros = leitura.ler_zip(caminho)
    except ErroPreparacao:
        return []
    with z:
        for nome, info in membros.items():
            if eh_membro_gcode_personalizado(nome):
                continue
            if info.file_size > 4 * 1024 * 1024:
                continue
            try:
                texto = leitura.ler_bytes_membro(z, info, 4 * 1024 * 1024).decode("utf-8", "ignore").lower()
            except ErroPreparacao:
                continue
            if any(b and b in texto for b in bases):
                achadas.add(nome)
    return sorted(achadas)


def avaliar(caminho: str | Path, analise: dict | None, familia_origem: str | None,
            familia_destino: str | None, destino_rotulo: str | None = None) -> dict:
    """Avalia se há G-code personalizado de outra família/indeterminado a avisar."""
    insp = inspecionar(caminho)
    presente = bool(insp.get("presente"))
    origem_indeterminada = familia_origem is None
    familia_diferente = bool(familia_origem is not None and familia_destino is not None
                             and familia_origem != familia_destino)
    aplicavel = bool(presente and (origem_indeterminada or familia_diferente))
    gcode_analise = (analise or {}).get("gcode_personalizado") if isinstance(analise, dict) else None
    detalhe = gcode_analise if isinstance(gcode_analise, dict) else {}
    referencias = referencias_aos_membros(caminho, insp.get("membros") or []) if presente else []
    remocao_disponivel = bool(aplicavel and not referencias)
    remocao_motivo = None
    if aplicavel and referencias:
        remocao_motivo = ("O G-code personalizado é referenciado por outros membros do 3MF ("
                          + ", ".join(referencias[:4]) + "); a remoção não é segura e fica só o aviso.")
    return {
        "schema": 1,
        "presente": presente,
        "aplicavel": aplicavel,
        "referencias": referencias,
        "origem_familia": familia_origem,
        "destino_familia": familia_destino,
        "origem_rotulo": _ROTULO_FAMILIA.get(familia_origem, "origem indeterminada"),
        "destino_rotulo": destino_rotulo or _ROTULO_FAMILIA.get(familia_destino, "impressora de destino"),
        "origem_indeterminada": origem_indeterminada,
        "familia_diferente": familia_diferente,
        "membros": insp.get("membros") or [],
        "blocos": int(detalhe.get("total") or insp.get("blocos") or 0),
        "linhas": int(insp.get("linhas") or 0),
        "pausas": int(detalhe.get("pausas") or 0),
        "trocas_cor": int(detalhe.get("trocas_cor") or 0),
        "trocas_ferramenta": int(detalhe.get("trocas_ferramenta") or 0),
        "outros": int(detalhe.get("outros") or 0),
        "previa": insp.get("previa") or [],
        "previa_truncada": bool(insp.get("previa_truncada")),
        "remocao_disponivel": remocao_disponivel,
        "remocao_motivo": remocao_motivo,
        "remocao_descricao": ("Remover G-code personalizado da marca original na cópia nova" if remocao_disponivel else None),
        "nota": ("Este G-code foi preservado do 3MF de origem; nada foi executado nem interpretado. "
                 "A pré-visualização é apenas texto curto e sanitizado." if presente else None),
    }


def avisos_gcode_estrangeiro(info: dict | None) -> list[dict]:
    if not isinstance(info, dict) or not info.get("aplicavel"):
        return []
    return [{
        "codigo": "gcode-estrangeiro-marca",
        "nivel": "aviso",
        "mensagem": ("Há G-code personalizado escrito para outra marca ou impressora. "
                     "Comandos de outra marca podem causar pausas estranhas ou falhas na impressora de destino. "
                     "Nada foi executado nem interpretado; a pré-visualização na revisão é só texto. "
                     "Se quiseres, podes pedir a remoção na cópia nova na revisão."),
    }]


def normalizar_remocoes(remocoes, info: dict | None) -> dict:
    """Valida a opção de remoção de G-code estrangeiro; falha fechado."""
    entrada = remocoes if isinstance(remocoes, dict) else {}
    valor = entrada.get("gcode_personalizado_estrangeiro")
    if valor not in (None, False, True):
        raise ErroPreparacao("remocao-invalida", "A opção de remoção de G-code personalizado tem de ser verdadeira ou falsa.")
    pedido = valor is True
    if not pedido:
        return {"gcode_personalizado_estrangeiro": False}
    if not isinstance(info, dict) or not info.get("aplicavel") or not info.get("remocao_disponivel"):
        raise ErroPreparacao(
            "remocao-nao-disponivel",
            "A remoção de G-code personalizado não está disponível para este plano (não há G-code de outra família ou indeterminado a remover). Nada foi alterado.",
        )
    return {"gcode_personalizado_estrangeiro": True}


def remover_membros_gcode(membros: list[tuple[zipfile.ZipInfo, bytes]]) -> tuple[list, dict]:
    """Devolve os membros sem os XML de G-code personalizado e o resumo."""
    removidos = []
    novos = []
    for info, data in membros:
        if eh_membro_gcode_personalizado(info.filename):
            removidos.append({"nome": info.filename, "tamanho": len(data)})
        else:
            novos.append((info, data))
    if not removidos:
        raise ErroPreparacao("remocao-nada-a-remover", "Não foi encontrado G-code personalizado para remover. Nada foi alterado.")
    return novos, {"removidos": removidos, "total_membros_removidos": len(removidos)}


def membros_custom_presentes(membros: list[tuple[zipfile.ZipInfo, bytes]]) -> list[str]:
    return sorted(info.filename for info, _data in membros if eh_membro_gcode_personalizado(info.filename))
