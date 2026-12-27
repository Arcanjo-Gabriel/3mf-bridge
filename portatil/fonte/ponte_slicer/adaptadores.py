"""Operações comuns e específicas por marca sobre o catálogo de perfis.

Os adaptadores não chamam o slicer; apenas decidem que perfis oficiais são
adequados a cada impressora/bico/material/objetivo. A casca do CLI está em
``ponte_slicer.cli`` e usa estas funções.
"""

from __future__ import annotations

import re
from datetime import date

from .catalogo import KINDS, PresetStore
from .marcas import Marca, fonte_perfis, lista_marcas, marca_de_impressora, obter_marca

MATERIAIS = ("PLA", "PLA+", "PETG")
_RE_NOZZLE = re.compile(r"^(.+?)\s+(\d+(?:\.\d+)?)\s+nozzle$", re.IGNORECASE)
_RE_BAMBU = re.compile(r"^(Bambu Lab .+?)\s+(\d+(?:\.\d+)?)\s+nozzle$", re.IGNORECASE)
_RE_ANYCUBIC = re.compile(r"^(Anycubic .+?)\s+(\d+(?:\.\d+)?)\s+nozzle$", re.IGNORECASE)

# Prioritária: o primeiro perfil compatível com o material lógico do motor.
BAMBU_FILAMENTOS: dict[str, tuple[str, ...]] = {
    "PLA": ("Bambu PLA Basic", "Bambu PLA Matte", "Bambu PLA Lite", "Bambu PLA Pure", "Generic PLA"),
    "PLA+": ("Bambu PLA Tough+", "Bambu PLA Tough"),
    "PETG": ("Bambu PETG Basic", "Bambu PETG HF", "Generic PETG"),
}
_PREFERENCIA_PROCESSO = (
    "Standard", "Optimal", "Fine", "High Quality", "Strength", "Draft", "Extra Draft", "Extra Fine",
)
_IGNORAR_NOMES = (" template ",)


def perfis_do_preset(nome: str) -> bool:
    low = str(nome or "").lower()
    return not any(p in low for p in _IGNORAR_NOMES)


def criar_store(marca=None) -> PresetStore:
    return PresetStore(marca)


def bicos_da_marca(marca=None) -> tuple[str, ...]:
    return tuple(obter_marca(marca).bicos)


def materiais_por_bico(marca=None, bico: str = "0.4") -> tuple[str, ...]:
    m = obter_marca(marca)
    return tuple(m.materiais_por_bico.get(str(bico), ()))


def material_base(marca=None, material: str = "", bico: str = "0.4") -> str:
    """Material lógico cujo perfil oficial serve de base ao material pedido."""
    mat = str(material or "").strip().upper()
    if obter_marca(marca).id == "anycubic" and mat == "PLA+" and str(bico) == "0.25":
        return "PLA"
    return mat


def ajustes_locais_ativos(impressora: str | None = None, marca=None) -> bool:
    """Os ajustes conservadores de regras.yaml são só da família Anycubic.

    A Bambu Studio trabalha com os valores oficiais do perfil, sem herdar a
    mesa +5 °C, o brim mínimo ou o teto de fluxo desenhados para a S1 Max.
    """
    return marca_de_impressora(impressora, marca).id == "anycubic"


def _alturas_objetivo(bico: str) -> list[str]:
    try:
        from motor.regras import obter_regras

        objetivos = obter_regras()["stl"]["objetivos"]
        alturas = {f"{float(o['camadas'][bico]):.2f}" for o in objetivos.values()
                   if isinstance(o, dict) and bico in (o.get("camadas") or {})}
        return sorted(alturas)
    except Exception:
        return []


def _bambu_ranking_processo(nome: str, camada: str) -> int:
    resto = nome[len(f"{camada}mm "):] if nome.startswith(f"{camada}mm ") else nome
    tipo = resto.split(" @")[0].strip()
    try:
        return _PREFERENCIA_PROCESSO.index(tipo)
    except ValueError:
        return len(_PREFERENCIA_PROCESSO)


def processo_bambu(store: PresetStore, maquina: str, camada: str) -> str | None:
    """Escolhe um processo oficial Standard/Fine/etc. com a altura de camada pedida."""
    prefixo = f"{camada}mm "
    candidatos: list[tuple[int, str]] = []
    for nome, preset in store.presets["process"].items():
        if not preset.visible or not nome.startswith(prefixo):
            continue
        try:
            if not store.is_compatible("process", nome, maquina):
                continue
            cfg = store.resolve("process", nome)
        except (LookupError, ValueError):
            continue
        try:
            altura = float(str((cfg.get("layer_height") if not isinstance(cfg.get("layer_height"), list)
                                else (cfg.get("layer_height") or [""])[0])).replace(",", "."))
        except (TypeError, ValueError):
            continue
        if abs(altura - float(camada)) > 0.001:
            continue
        candidatos.append((_bambu_ranking_processo(nome, camada), nome))
    return min(candidatos)[1] if candidatos else None


def filamento_bambu(store: PresetStore, maquina: str, material: str) -> str | None:
    """Mapeia PLA/PLA+/PETG para o perfil oficial Bambu compatível com a impressora."""
    material = str(material or "").strip().upper()
    for base in BAMBU_FILAMENTOS.get(material, ()):
        candidatos: list[tuple[int, int, str]] = []
        for nome, preset in store.presets["filament"].items():
            if not preset.visible:
                continue
            if not (nome == base or nome.startswith(base + " @")):
                continue
            try:
                if not store.is_compatible("filament", nome, maquina):
                    continue
            except (LookupError, ValueError):
                continue
            sufixo = nome.split(" @", 1)[1] if " @" in nome else ""
            generico = 1 if base.startswith("Generic ") else 0
            com_bico = 1 if " nozzle" in sufixo else 0
            candidatos.append((generico, com_bico, nome))
        if candidatos:
            return sorted(candidatos)[0][2]
    return None


def nomes_perfis(marca=None, impressora: str | None = None, bico: str = "0.4",
                 material: str = "PLA", camada: str = "0.20") -> dict:
    """Resolve os três nomes oficiais de perfil (máquina, processo, filamento).

    Levanta ``LookupError`` com uma mensagem legível se a combinação não tiver
    perfis oficiais completos. O motor nunca monta nomes de marca diretamente.
    """
    m = obter_marca(marca_de_impressora(impressora, marca).id)
    base = _base_impressora(impressora) or ("Anycubic Kobra S1 Max" if m.id == "anycubic" else impressora or "")
    maquina = f"{base} {bico} nozzle"
    material = str(material or "").strip().upper()
    if m.id == "anycubic":
        mat_base = material_base("anycubic", material, bico)
        return {
            "marca": m.id, "marca_nome": m.nome, "backend": m.backend, "slicer": m.slicer_nome,
            "maquina": maquina,
            "processo": f"{camada}mm Standard @{maquina}",
            "filamento": f"{m.nome} {mat_base} @{maquina}",
            "material_base": mat_base, "material": material,
        }
    store = criar_store(m.id)
    if store.exe is None:
        raise LookupError("Bambu Studio não está instalado nesta máquina.")
    proc = processo_bambu(store, maquina, camada)
    if not proc:
        raise LookupError(f"Sem processo oficial Bambu para {maquina} com camada {camada} mm.")
    fil = filamento_bambu(store, maquina, material)
    if not fil:
        raise LookupError(f"Sem perfil oficial Bambu para o material {material} em {maquina}.")
    return {
        "marca": m.id, "marca_nome": m.nome, "backend": m.backend, "slicer": m.slicer_nome,
        "maquina": maquina, "processo": proc, "filamento": fil,
        "material_base": material, "material": material,
    }


def filamento_para(marca=None, impressora: str | None = None, bico: str = "0.4",
                   material: str = "PLA") -> str | None:
    m = obter_marca(marca_de_impressora(impressora, marca).id)
    base = _base_impressora(impressora) or ("Anycubic Kobra S1 Max" if m.id == "anycubic" else impressora or "")
    maquina = f"{base} {bico} nozzle"
    material = str(material or "").strip().upper()
    if m.id == "anycubic":
        return f"{m.nome} {material_base('anycubic', material, bico)} @{maquina}"
    store = criar_store(m.id)
    if store.exe is None:
        return None
    return filamento_bambu(store, maquina, material)


def perfil_base_calibracao(material: str, bico: str, impressora: str | None = None, marca=None) -> str | None:
    """Perfil oficial de partida para uma calibração (None se não houver)."""
    material = str(material or "").strip().upper()
    bico = str(bico or "").replace(",", ".").strip()
    m = obter_marca(marca_de_impressora(impressora, marca).id)
    base = _base_impressora(impressora) or ("Anycubic Kobra S1 Max" if m.id == "anycubic" else "")
    if m.id == "anycubic":
        if material == "PLA+" and bico == "0.25":
            return f"Anycubic PLA @{base} 0.25 nozzle"
        return None
    if bico not in m.bicos or not base:
        return None
    return filamento_para("bambu", base, bico, material)


def _base_impressora(valor) -> str | None:
    s = str(valor or "").strip()
    if not s:
        return None
    s = re.sub(r"\s+Combo\s*\+\s*ACE\s*2\s*Pro$", "", s, flags=re.IGNORECASE).strip()
    if s.casefold() in ("anycubic kobra s1 max combo + ace 2 pro", "anycubic kobra s1 max"):
        return "Anycubic Kobra S1 Max"
    m = _RE_NOZZLE.match(s)
    if m:
        return m.group(1).strip()
    if s.casefold().startswith("anycubic ") or s.casefold().startswith("bambu lab "):
        return s
    return None


def dentro_do_catalogo(impressora: str | None, marca=None) -> bool:
    base = _base_impressora(impressora)
    if not base:
        return False
    m = marca_de_impressora(base, marca)
    for item in listar_impressoras(m.id):
        if item.get("id") == base and item.get("marca_id") == m.id:
            return True
    return False


def _maquina_bambu_valida(store: PresetStore, maquina: str) -> bool:
    try:
        p = store.get("machine", maquina)
        if not p.visible or not perfis_do_preset(p.name):
            return False
        cfg = store.resolve("machine", p.name)
    except (LookupError, ValueError):
        return False
    diametros = cfg.get("nozzle_diameter") or []
    if isinstance(diametros, str):
        diametros = [diametros]
    if len(diametros) != 1:
        return False
    try:
        if int(float(cfg.get("extruder_count") or 1)) != 1:
            return False
    except (TypeError, ValueError):
        pass
    return True


def listar_impressoras(marca=None, store: PresetStore | None = None) -> list[dict]:
    """Catálogo dinâmico: só impressoras com perfis oficiais completos."""
    m = obter_marca(marca or (store.marca if store is not None else None))
    store = store or criar_store(m.id)
    if store.marca != m.id:
        store = criar_store(m.id)
    disponiveis: list[dict] = []
    if m.id == "anycubic":
        maquinas = [p.name for p in store.presets.get("machine", {}).values()
                    if getattr(p, "visible", False) and perfis_do_preset(p.name)
                    and p.name.lower().startswith("anycubic ")]
        processos = {p.name for p in store.presets.get("process", {}).values() if getattr(p, "visible", False)}
        filamentos = {p.name for p in store.presets.get("filament", {}).values() if getattr(p, "visible", False)}
        grupos: dict[str, list[str]] = {}
        for nome in maquinas:
            mm = _RE_ANYCUBIC.match(nome)
            if not mm:
                continue
            base, bico = mm.group(1).strip(), mm.group(2)
            if bico in m.bicos:
                grupos.setdefault(base, []).append(bico)
        for base, bicos in grupos.items():
            bons: list[str] = []
            for bico in sorted(set(bicos), key=float):
                alturas = _alturas_objetivo(bico)
                if not alturas:
                    continue
                maquina = f"{base} {bico} nozzle"
                if not all(f"{h}mm Standard @{maquina}" in processos for h in alturas):
                    continue
                materiais = m.materiais_por_bico.get(bico, ())
                if not all(f"{m.nome} {mat} @{maquina}" in filamentos for mat in materiais):
                    continue
                bons.append(bico)
            if bons:
                disponiveis.append({
                    "id": base, "rotulo": base, "bicos": bons, "ace": base == "Anycubic Kobra S1 Max",
                    "marca": m.nome, "marca_id": m.id, "marca_nome": m.nome, "backend": m.backend,
                    "slicer": m.slicer_nome, "perfil_id": base, "sistema_cores": "ACE 2 Pro (confirmado só na S1 Max)",
                })
        if not disponiveis:
            disponiveis.append({
                "id": "Anycubic Kobra S1 Max", "rotulo": "Anycubic Kobra S1 Max", "bicos": list(m.bicos),
                "ace": True, "marca": m.nome, "marca_id": m.id, "marca_nome": m.nome, "backend": m.backend,
                "slicer": m.slicer_nome, "perfil_id": "Anycubic Kobra S1 Max",
                "sistema_cores": "ACE 2 Pro (confirmado só na S1 Max)",
            })
        return disponiveis
    # Bambu: sem executável instalado não se promete preparação/fatiamento.
    if store.exe is None:
        return []
    grupos_b: dict[str, list[str]] = {}
    for p in store.presets.get("machine", {}).values():
        if not getattr(p, "visible", False) or not perfis_do_preset(p.name):
            continue
        mm = _RE_BAMBU.match(p.name)
        if not mm:
            continue
        base, bico = mm.group(1).strip(), mm.group(2)
        if bico == "0.25":
            continue
        grupos_b.setdefault(base, []).append(bico)
    objetivos = None
    try:
        from motor.regras import obter_regras
        objetivos = obter_regras()["stl"]["objetivos"]
    except Exception:
        objetivos = None
    for base, bicos in grupos_b.items():
        bons = []
        for bico in sorted(set(bicos), key=float):
            if bico not in m.bicos:
                continue
            maquina = f"{base} {bico} nozzle"
            if not _maquina_bambu_valida(store, maquina):
                continue
            if not objetivos:
                continue
            faltou = False
            for obj in objetivos.values():
                if not isinstance(obj, dict) or bico not in (obj.get("camadas") or {}):
                    faltou = True
                    break
                camada = f"{float(obj['camadas'][bico]):.2f}"
                if not processo_bambu(store, maquina, camada):
                    faltou = True
                    break
            if faltou:
                continue
            for mat in m.materiais_por_bico.get(bico, ()):
                if not filamento_bambu(store, maquina, mat):
                    faltou = True
                    break
            if faltou:
                continue
            bons.append(bico)
        if bons:
            disponiveis.append({
                "id": base, "rotulo": base, "bicos": bons, "ace": False,
                "marca": m.nome, "marca_id": m.id, "marca_nome": m.nome, "backend": m.backend,
                "slicer": m.slicer_nome, "perfil_id": base,
                "sistema_cores": "AMS (compatibilidade física por confirmar)",
                "perfis_oficiais": "Bambu Studio instalado neste computador (só leitura)",
            })
    return sorted(disponiveis, key=lambda x: (x["id"] != "Anycubic Kobra S1 Max", x["marca_id"] != "anycubic", x["id"].casefold()))


def listar_todas(marca=None) -> list[dict]:
    if marca:
        return listar_impressoras(marca)
    itens: list[dict] = []
    for m in lista_marcas():
        itens += listar_impressoras(m.id)
    return sorted(itens, key=lambda x: (x["id"] != "Anycubic Kobra S1 Max", x.get("marca_id") != "anycubic", x["id"].casefold()))


def info_marca(marca=None) -> dict:
    m = obter_marca(marca)
    return {
        "id": m.id, "nome": m.nome, "backend": m.backend, "slicer": m.slicer_nome,
        "bicos": list(m.bicos), "bundled": m.bundled,
    }


def status_marcas() -> list[dict]:
    """Estado resumido de cada marca/slicer para a UI e o MCP."""
    saida = []
    for m in lista_marcas():
        store = criar_store(m.id)
        st = store.status()
        st["slicer_instalado"] = bool(store.exe)
        st["slicer_pode_fatiar"] = bool(store.exe)
        st["fonte_perfis"] = fonte_perfis(m.id, exe=store.exe, data=store.data)
        st["disponivel"] = bool(store.exe) if not m.bundled else True
        st["impressoras"] = [x["id"] for x in listar_impressoras(m.id, store)]
        saida.append(st)
    return saida


def descricao_origem(marca=None, slicer_instalado: bool = False, versao: str = "") -> str:
    m = obter_marca(marca)
    if slicer_instalado:
        return f"{m.slicer_nome} {versao}".strip()
    if m.bundled:
        return f"sem {m.slicer_nome} instalado; perfis da cópia incluída"
    return f"sem {m.slicer_nome} instalado"


def hoje_iso() -> str:
    return date.today().isoformat()
