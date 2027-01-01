"""Vistas sanitizadas (por lista branca) para o servidor MCP.

O harness MCP nunca recebe o plano real: recebe apenas o que este módulo
construir a partir dele. A chave da API, os valores de calibração, os nomes,
fontes, datas e IDs de calibrações, os caminhos internos e os metadados não
confiáveis ficam de fora.

Há duas barreiras:

1. **Lista branca**: só campos conhecidos e seguros são copiados. Os campos
   ``_interno``, ``calibracao``, ``calibracoes_usadas``, ``conflitos_calibracao``,
   ``recomendacoes_stl`` e ``resultado_previsto.overrides`` nunca são copiados.
2. **Redação defensiva**: antes de devolver, qualquer valor de calibração
   encontrado no objeto real (números, nome, fonte, data, ID) é procurado nos
   textos que restaram e substituído por uma nota. Serve para avisos da IA ou
   motivos que possam ecoar valores; não é a barreira principal.

As chaves de controlo por calibração (``CAMPOS_CALIBRACAO``) são sempre
removidas de ``diff.alteracoes``, ``adicionadas``, ``removidas`` e
``mantidas``, seja qual for a origem, e substituídas por uma nota genérica.
"""

from __future__ import annotations

import re
from typing import Any

from motor.tipos_peca import ler_nota_utilizador, ler_tipo_peca

NOTA_CALIBRACAO = "Foi aplicada uma calibração aceite; esses valores não são partilhados."
NOTA_SEM_CALIBRACAO = "Nenhuma calibração aplicada neste plano."
NOTA_CAMPOS_OMITIDOS = "Os valores de temperatura/fluxo controlados por calibração não são partilhados."

# Chaves de perfil que uma calibração aceite controla. Nunca são mostradas no diff.
CAMPOS_CALIBRACAO = frozenset({
    "nozzle_temperature",
    "nozzle_temperature_initial_layer",
    "filament_flow_ratio",
    "filament_max_volumetric_speed",
    "pressure_advance",
})

# Campos de um objeto de calibração interno que nunca podem sair.
CAMPOS_VALOR_CALIBRACAO = (
    "temperatura_c",
    "temperatura_primeira_camada_c",
    "flow_ratio",
    "fluxo_maximo_mm3_s",
    "pressure_advance",
)

# Chaves que nunca podem existir na vista. Usada também pelos testes.
CHAVES_PROIBIDAS = frozenset({
    "_interno",
    "calibracao",
    "calibracoes_usadas",
    "conflitos_calibracao",
    "recomendacoes_stl",
    "overrides",
    "calibracao_id",
    "bobina_nome",
    "bobina_marca",
    "bobina_cor",
    "bobina_anterior",
    "bobina_atual",
    "id",
    "api_key",
    "chave_guardada",
    "chave_api",
    "ia_chave",
    "token",
    "segredo",
    "segredos",
    "password",
    "senha",
})

BICOS = ("0.25", "0.4", "0.6")
_AVISO_CALIBRACAO_GENERICO = {"codigo": "calibracao-aceite", "nivel": "info", "mensagem": NOTA_CALIBRACAO}
_AVISO_BOBINA_ALTERADA = (
    "Uma calibração guardada não foi usada porque a marca/cor atuais da bobina "
    "não coincidem com a calibração."
)

# Campos de texto livre onde um valor de calibração poderia ser ecoado (avisos
# da IA, motivos, erros). A redação numérica só se aplica aqui; os valores
# estruturados do diff (de/para/valor) ficam intactos, exceto se contiverem
# literalmente um nome/fonte/data/ID de calibração.
_CHAVES_TEXTO_LIVRE = frozenset({
    "motivo", "motivo_ia", "motivo_bloqueio", "mensagem", "resumo", "nota",
    "nota_utilizador",
    "significado_antes", "significado_depois", "erros", "warnings",
    "passos_desbloqueio", "titulo", "aviso", "avisos", "conferir_visualmente",
})


# ---- utilidades -----------------------------------------------------------
def _d(v) -> dict:
    return v if isinstance(v, dict) else {}


def _l(v) -> list:
    return v if isinstance(v, list) else []


def _texto(v, n: int = 1000) -> str:
    if v is None:
        return ""
    s = str(v)
    s = "".join(ch for ch in s if ch in "\n\t" or ch >= " ")
    return s[:n]


def _nome_ficheiro(caminho) -> str:
    """Nome base de um caminho, aceitando separadores Windows e POSIX."""
    s = _texto(caminho, 4000).strip()
    if not s:
        return ""
    return s.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]


def _variantes_numero(v) -> set[str]:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return set()
    if f != f or f in (float("inf"), float("-inf")):
        return set()
    out: set[str] = set()
    if f.is_integer():
        out.add(str(int(f)))
        out.add(f"{int(f)}.0")
    else:
        # Só variantes que representam o MESMO número (não arredondamentos,
        # que fariam 0.037 virar "0" e estragariam textos/valores alheios).
        for s in (repr(f), f"{f:.6f}".rstrip("0").rstrip("."), f"{f:.4f}".rstrip("0").rstrip("."),
                  f"{f:.3f}".rstrip("0").rstrip(".")):
            try:
                if abs(float(s) - f) <= 1e-12:
                    out.add(s)
            except ValueError:
                pass
    # Formas com zeros à direita e com vírgula decimal (texto em português).
    for casas in (2, 3, 4):
        s = f"{f:.{casas}f}"
        try:
            if abs(float(s) - f) <= 1e-12:
                out.add(s)
        except ValueError:
            pass
    out |= {s.replace(".", ",") for s in list(out) if "." in s}
    return out


def _literais(sensiveis) -> list[str]:
    out = []
    for x in sensiveis or ():
        if isinstance(x, str):
            t = x.strip()
            if len(t) >= 3:
                out.append(t)
    return sorted(set(out), key=len, reverse=True)


def _numeros(sensiveis) -> list[float]:
    out = []
    for x in sensiveis or ():
        if isinstance(x, (int, float)) and not isinstance(x, bool):
            out.append(x)
    return out


def redigir_texto(texto, sensiveis=(), *, numerico: bool = True) -> str:
    """Remove dos textos valores/identificadores de calibração conhecidos.

    ``numerico=False`` redige apenas nomes/fontes/datas/IDs literais e deixa os
    números intactos (usado nos valores estruturados do diff).
    """
    s = _texto(texto, 20000)
    if not s or not sensiveis:
        return s
    for lit in _literais(sensiveis):
        s = re.sub(re.escape(lit), "[calibração omitida]", s, flags=re.IGNORECASE)
    if numerico:
        for num in _numeros(sensiveis):
            for var in sorted(_variantes_numero(num), key=len, reverse=True):
                if not var:
                    continue
                padrao = r"(?<![0-9A-Za-z.])" + re.escape(var) + r"(?![0-9A-Za-z]|\.\d)"
                s = re.sub(padrao, "[valor de calibração omitido]", s)
    return s


def _redigir_estrutura(obj, sensiveis, *, numerico: bool = False):
    if isinstance(obj, str):
        return redigir_texto(obj, sensiveis, numerico=numerico)[:4000]
    if isinstance(obj, list):
        return [_redigir_estrutura(x, sensiveis, numerico=numerico) for x in obj]
    if isinstance(obj, dict):
        return {
            str(k): _redigir_estrutura(v, sensiveis, numerico=(numerico or str(k) in _CHAVES_TEXTO_LIVRE))
            for k, v in obj.items()
        }
    return obj


# ---- descoberta de calibrações no objeto real -----------------------------
def _percorrer(obj, vistos: set[int]):
    """Gera objetos que parecem ser calibrações (para redação defensiva)."""
    if isinstance(obj, dict):
        if id(obj) in vistos:
            return
        vistos.add(id(obj))
        if any(k in obj for k in CAMPOS_VALOR_CALIBRACAO):
            yield obj
        elif ("aceite" in obj and "slot" in obj and "material" in obj and "bico_mm" in obj
              and ("nome" in obj or "fonte" in obj)):
            # Entradas de ``calibracoes_usadas``/``fonte.calibracao`` sem os números.
            yield obj
        elif "slot" in obj and "id" in obj and "fonte" in obj and "data" in obj:
            yield obj
        if "calibracao" in obj and "campo" in obj and isinstance(obj.get("calibracao"), (int, float)):
            yield {"_conflito": True, "calibracao": obj.get("calibracao"), "calibracao_id": obj.get("calibracao_id")}
        for v in obj.values():
            yield from _percorrer(v, vistos)
    elif isinstance(obj, (list, tuple)):
        if id(obj) in vistos:
            return
        vistos.add(id(obj))
        for v in obj:
            yield from _percorrer(v, vistos)


def _calibracoes_encontradas(*objs) -> list[dict]:
    out: list[dict] = []
    vistos: set[int] = set()
    for obj in objs:
        for c in _percorrer(obj, vistos):
            out.append(c)
    return out


def _sensiveis_de(cals) -> set:
    out: set = set()
    for c in cals or ():
        if not isinstance(c, dict):
            continue
        if c.get("_conflito"):
            v = c.get("calibracao")
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                out.add(v)
            cid = c.get("calibracao_id")
            if isinstance(cid, str) and cid.strip():
                out.add(cid.strip())
            continue
        for k in CAMPOS_VALOR_CALIBRACAO:
            v = c.get(k)
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                out.add(v)
        for k in ("nome", "fonte", "data", "id"):
            v = c.get(k)
            if isinstance(v, str) and len(v.strip()) >= 3:
                out.add(v.strip())
    return out


def sensiveis_calibracoes_atuais() -> set:
    """Valores/identificadores das calibrações guardadas, só para redação local."""
    try:
        from motor.calibracoes import listar_calibracoes

        return _sensiveis_de(listar_calibracoes())
    except Exception:
        return set()


def _tem_calibracao_usada(plano: dict) -> bool:
    if not isinstance(plano, dict):
        return False
    if isinstance(plano.get("calibracao"), dict):
        return True
    if any(isinstance(c, dict) and c for c in _l(plano.get("calibracoes_usadas"))):
        return True
    for m in _l(plano.get("mapeamento_filamentos")):
        if isinstance(m, dict) and isinstance(m.get("calibracao"), dict):
            return True
    f = _d(plano.get("fonte"))
    if isinstance(f.get("calibracao"), dict):
        return True
    return False


# ---- slots e calibrações --------------------------------------------------
def vista_slots(slots, bico: str = "0.4", impressora: str | None = None) -> list[dict]:
    """Slots com um booleano de calibração ativa; nunca valores nem nomes de calibração."""
    from motor.impressoras import IMPRESSORA_PADRAO, base_slicer

    alvo_imp = base_slicer(impressora) or IMPRESSORA_PADRAO
    out: list[dict] = []
    for s in _l(slots):
        if not isinstance(s, dict):
            continue
        item = {
            "indice": s.get("indice"),
            "nome": _texto(s.get("nome"), 80),
            "marca": _texto(s.get("marca"), 80),
            "cor": _texto(s.get("cor"), 32),
            "material": _texto(s.get("material"), 16),
            "calibracao_ativa": False,
        }
        try:
            from motor.calibracoes import estado_calibracao_slot

            estado = estado_calibracao_slot(s, str(s.get("material") or "").strip().upper(), str(bico or "0.4"),
                                            impressora=alvo_imp)
            item["calibracao_ativa"] = estado.get("estado") == "ativa"
        except Exception:
            item["calibracao_ativa"] = False
        out.append(item)
    return out


def vista_calibracoes_slots(slots, bico: str = "0.4", usados=None, impressora: str | None = None) -> dict:
    """Diz apenas quais os slots com calibração ativa/inativa/não usada.

    Não expõe valores, nomes, fontes, datas nem IDs. ``usados`` é a lista de
    slots que o ficheiro usa (só para 3MF); para STL deve ficar ``None``.
    """
    bico = str(bico or "0.4")
    from motor.impressoras import IMPRESSORA_PADRAO, base_slicer

    alvo_imp = base_slicer(impressora) or IMPRESSORA_PADRAO
    base = {"bico_mm": bico, "ativas": [], "inativas": [], "nao_usadas": [],
            "avisos": [], "nota": "Só se indica se há calibração ativa; valores, nomes, fontes e datas nunca são partilhados."}
    try:
        from motor.calibracoes import estado_calibracao_slot, listar_calibracoes

        cals = [c for c in listar_calibracoes()
                if c.get("impressora", IMPRESSORA_PADRAO) == alvo_imp]
    except Exception:
        base["avisos"] = [{
            "codigo": "calibracoes-indisponiveis", "nivel": "aviso",
            "mensagem": "Não foi possível ler as calibrações guardadas; nesta vista nenhuma foi tida em conta.",
        }]
        return base
    usados_set = None
    if isinstance(usados, (list, tuple, set)):
        usados_set = set()
        for x in usados:
            try:
                usados_set.add(int(x))
            except (TypeError, ValueError):
                pass
    ativas: list[int] = []
    inativas: list[dict] = []
    nao_usadas: list[dict] = []
    for s in _l(slots):
        if not isinstance(s, dict):
            continue
        try:
            i = int(s.get("indice") or 0)
        except (TypeError, ValueError):
            continue
        if i not in (1, 2, 3, 4):
            continue
        mat = str(s.get("material") or "").strip().upper()
        cals_slot = []
        for c in cals:
            try:
                if int(c.get("slot") or 0) == i:
                    cals_slot.append(c)
            except (TypeError, ValueError):
                continue
        if not cals_slot:
            continue
        if not mat:
            inativas.append({"slot": i, "motivo": f"O slot {i} não tem material; a calibração guardada não será usada."})
            continue
        cals_mat = [c for c in cals_slot if str(c.get("material") or "").strip().upper() == mat]
        if not cals_mat:
            inativas.append({"slot": i, "motivo": f"O material atual do slot {i} não corresponde ao da calibração guardada; a calibração não será usada."})
            continue
        try:
            estado = estado_calibracao_slot(s, mat, bico, impressora=alvo_imp)
        except Exception:
            inativas.append({"slot": i, "motivo": f"Não foi possível verificar a calibração do slot {i}; não será usada."})
            continue
        if estado.get("estado") == "ativa":
            ativas.append(i)
            if usados_set is not None and i not in usados_set:
                nao_usadas.append({"slot": i, "motivo": f"O slot {i} tem calibração ativa, mas o ficheiro não usa esse slot; a calibração não será aplicada."})
        elif estado.get("estado") == "bobina-alterada":
            inativas.append({"slot": i, "motivo": f"A calibração do slot {i} não será usada porque a marca/cor atuais da bobina não coincidem com a calibração."})
        else:
            inativas.append({"slot": i, "motivo": f"A calibração do slot {i} é para outro bico; com o bico {bico} mm não será usada."})
    base["ativas"] = sorted(set(ativas))
    base["inativas"] = inativas
    base["nao_usadas"] = nao_usadas
    avisos: list[dict] = []
    for item in inativas:
        avisos.append({"codigo": "calibracao-inativa", "nivel": "aviso", "mensagem": item["motivo"]})
    for item in nao_usadas:
        avisos.append({"codigo": "calibracao-nao-usada", "nivel": "aviso", "mensagem": item["motivo"]})
    if ativas:
        avisos.append({
            "codigo": "calibracao-sensivel-a-alteracoes", "nivel": "info",
            "mensagem": "Alterar o material, a marca ou a cor de um slot com calibração ativa desliga essa calibração; confirma no cartão de calibrações.",
        })
    base["avisos"] = avisos
    return base


# ---- avisos, bloqueios e diff --------------------------------------------
def vista_avisos(avisos, *, houve_calibracao: bool = False, sensiveis=()) -> list[dict]:
    """Avisos sanitizados: sem valores, nomes, fontes, datas ou IDs de calibração."""
    out: list[dict] = []
    vistos: set[tuple[str, str]] = set()
    nota_adicionada = False

    def add(codigo: str, nivel: str, mensagem: str) -> None:
        nonlocal nota_adicionada
        chave = (codigo, mensagem)
        if chave in vistos:
            return
        vistos.add(chave)
        out.append({"codigo": codigo, "nivel": nivel, "mensagem": mensagem})
        if codigo == "calibracao-aceite":
            nota_adicionada = True

    for a in _l(avisos):
        if isinstance(a, str):
            codigo, nivel, mensagem = "aviso", "info", a
        elif isinstance(a, dict):
            codigo = _texto(a.get("codigo") or "aviso", 120)
            nivel = _texto(a.get("nivel") or "info", 20)
            mensagem = _texto(a.get("mensagem") or "", 4000)
        else:
            continue
        if nivel not in ("info", "aviso", "erro"):
            nivel = "info"
        if codigo in ("calibracao-aplicada", "calibracao-difere-do-oficial", "ia-ignorada-calibracao"):
            add(**_AVISO_CALIBRACAO_GENERICO)
            continue
        if codigo == "calibracao-bobina-alterada":
            add("calibracao-bobina-alterada", "aviso", _AVISO_BOBINA_ALTERADA)
            continue
        if codigo == "plaper-025-calibrado":
            add("plaper-025-calibrado", "info",
                "PLA+ 0.25 mm usa uma base oficial PLA e uma calibração aceite; os valores da calibração não são partilhados.")
            continue
        if "calibra" in codigo.lower():
            # Qualquer outro aviso ligado a calibração perde o detalhe.
            add(**_AVISO_CALIBRACAO_GENERICO)
            continue
        if codigo == "ia-ia-sem-chave":
            add(codigo, nivel, "Sem IA configurada; a proposta usa só as regras e calibrações.")
            continue
        if codigo == "ia-ia-desativada":
            add(codigo, nivel, "A IA está desativada; a proposta usa só as regras e calibrações.")
            continue
        msg = redigir_texto(mensagem, sensiveis)
        if not msg.strip():
            continue
        add(codigo, nivel, msg)
    if houve_calibracao:
        add(**_AVISO_CALIBRACAO_GENERICO)
    return out


def vista_bloqueios(bloqueios) -> list[dict]:
    out: list[dict] = []
    for b in _l(bloqueios):
        if not isinstance(b, dict):
            continue
        item: dict[str, Any] = {}
        for k in ("codigo", "titulo", "mensagem"):
            if k in b:
                item[k] = _texto(b.get(k), 2000 if k == "mensagem" else 300)
        if isinstance(b.get("passos_desbloqueio"), list):
            item["passos_desbloqueio"] = [_texto(x, 800) for x in b["passos_desbloqueio"] if isinstance(x, str)][:12]
        if isinstance(b.get("slots"), list):
            item["slots"] = [s for s in b["slots"] if isinstance(s, int) and not isinstance(s, bool)]
        out.append(item)
    return out


def vista_diff(diff, *, houve_calibracao: bool = False, sensiveis=()) -> dict:
    """Diff atual→proposto→motivo sem chaves controladas por calibração."""
    diff = _d(diff)
    alteracoes: list[dict] = []
    adicionadas: list[dict] = []
    removidas: list[dict] = []
    mantidas: list = []
    omitidos = 0

    def controlada(chave) -> bool:
        return str(chave or "") in CAMPOS_CALIBRACAO

    for item in _l(diff.get("alteracoes")):
        if not isinstance(item, dict):
            continue
        if controlada(item.get("chave")):
            omitidos += 1
            continue
        copia = {k: item.get(k) for k in (
            "chave", "rotulo", "de", "para", "unidade", "motivo", "origem", "origem_uniforme",
            "categoria", "parametro_ia", "motivo_ia", "explicacao",
        ) if k in item}
        alteracoes.append(copia)
    for item in _l(diff.get("adicionadas")):
        if not isinstance(item, dict):
            continue
        if controlada(item.get("chave")):
            omitidos += 1
            continue
        adicionadas.append({k: item.get(k) for k in (
            "chave", "rotulo", "valor", "unidade", "motivo", "origem", "origem_uniforme", "explicacao",
        ) if k in item})
    for item in _l(diff.get("removidas")):
        if not isinstance(item, dict):
            continue
        if controlada(item.get("chave")):
            omitidos += 1
            continue
        removidas.append({k: item.get(k) for k in (
            "chave", "valor_anterior", "motivo", "origem", "origem_uniforme", "explicacao",
        ) if k in item})
    for item in _l(diff.get("mantidas")):
        if isinstance(item, str):
            if controlada(item):
                omitidos += 1
                continue
            mantidas.append(item)
        elif isinstance(item, dict):
            if controlada(item.get("chave")):
                omitidos += 1
                continue
            mantidas.append({k: item.get(k) for k in (
                "chave", "rotulo", "valor", "unidade", "origem", "origem_uniforme", "revisar", "motivo",
                "explicacao",
            ) if k in item})
    out: dict[str, Any] = {
        "alteracoes": alteracoes,
        "adicionadas": adicionadas,
        "removidas": removidas,
        "mantidas": mantidas,
        "contagem": {
            "alteradas": len(alteracoes),
            "adicionadas": len(adicionadas),
            "removidas": len(removidas),
            "mantidas": len(mantidas),
        },
    }
    if diff.get("tipo"):
        out["tipo"] = _texto(diff.get("tipo"), 300)
    if houve_calibracao:
        out["nota_calibracoes"] = NOTA_CALIBRACAO
    elif omitidos:
        out["nota_calibracoes"] = NOTA_CAMPOS_OMITIDOS
    return _redigir_estrutura(out, sensiveis)


def vista_mapeamento(mapeamento, *, sensiveis=()) -> list[dict]:
    out: list[dict] = []
    for m in _l(mapeamento):
        if not isinstance(m, dict):
            continue
        item = {k: m.get(k) for k in (
            "indice_origem", "cor_origem", "material_origem", "slot", "slot_nome",
            "slot_cor", "slot_material", "delta_e", "suficiente", "material_compativel",
            "nota", "nota_material", "slot_reutilizado",
        ) if k in m}
        # O objeto de calibração nunca é copiado; só o booleano.
        item["calibracao_ativa"] = isinstance(m.get("calibracao"), dict)
        out.append(item)
    return _redigir_estrutura(out, sensiveis)


# ---- análise --------------------------------------------------------------
def _vista_ficheiro(f) -> dict:
    f = _d(f)
    out = {}
    if "nome" in f:
        out["nome"] = _texto(f.get("nome"), 300)
    if "tamanho_bytes" in f:
        out["tamanho_bytes"] = f.get("tamanho_bytes")
    return out


def _vista_geometria(g) -> dict:
    g = _d(g)
    out = {}
    for k in ("objetos", "tipos_objeto", "malhas", "vertices", "triangulos", "componentes",
              "componentes_externos", "dimensoes_mm", "vertices_unicos_aproximados", "caixa_mm"):
        if k in g:
            out[k] = g.get(k)
    return out


def _vista_medicoes(m) -> dict:
    m = _d(m)
    out: dict[str, Any] = {}
    for k in ("disponivel", "metodo", "dimensoes_mm", "area_superficie_mm2", "volume_mm3",
              "area_contacto_mesa_mm2", "percentagem_contacto_mesa", "caixa_mm"):
        if k in m:
            out[k] = m.get(k)
    if isinstance(m.get("motivo"), str):
        out["motivo"] = _texto(m.get("motivo"), 1000)
    sal = _d(m.get("saliencias"))
    if sal:
        out["saliencias"] = {k: sal.get(k) for k in (
            "angulo_limite_graus", "area_mm2", "percentagem_superficie",
            "area_total_virada_para_baixo_mm2", "nota",
        ) if k in sal}
    par = _d(m.get("paredes_finas"))
    if par:
        out["paredes_finas"] = {k: par.get(k) for k in (
            "disponivel", "limite_mm", "limite_bico_mm", "espessura_min_mm",
            "espessura_p10_mm", "espessura_mediana_mm", "percentagem_amostras_abaixo_limite",
            "area_estimada_abaixo_limite_mm2", "cobertura_area_pct", "amostras_abaixo_limite",
            "amostras_medidas", "amostras_pedidas", "metodo", "aviso",
        ) if k in par}
    if isinstance(m.get("avisos"), list):
        out["avisos"] = [_texto(x, 800) for x in m["avisos"] if isinstance(x, str)][:12]
    return out


def _vista_correspondencias(correspondencias) -> list[dict]:
    out: list[dict] = []
    for c in _l(correspondencias):
        if not isinstance(c, dict):
            continue
        out.append({k: c.get(k) for k in (
            "indice_filamento", "cor", "material_declarado", "slot", "slot_nome",
            "slot_cor", "slot_material", "delta_e", "correspondencia_suficiente",
        ) if k in c})
    return out


def _vista_cores(c) -> dict:
    c = _d(c)
    return {
        "filamentos": [
            {k: f.get(k) for k in ("indice", "cor", "material") if k in f}
            for f in _l(c.get("filamentos")) if isinstance(f, dict)
        ],
        "correspondencias": _vista_correspondencias(c.get("correspondencias")),
        "limite_delta_e_provisorio": c.get("limite_delta_e_provisorio"),
    }


def _vista_definicoes(d) -> dict:
    d = _d(d)
    out: dict[str, Any] = {}
    for k in ("presentes", "total_chaves"):
        if k in d:
            out[k] = d.get(k)
    campos = _d(d.get("campos"))
    if campos:
        out["campos"] = {k: campos.get(k) for k in (
            "printer_settings_id", "print_settings_id", "filament_settings_id",
            "filament_colour", "filament_type", "filament_vendor", "nozzle_diameter",
            "printer_model", "printer_variant", "curr_bed_type", "model_settings_id",
        ) if k in campos}
    return out


def _vista_gcode(g) -> dict:
    g = _d(g)
    return {k: g.get(k) for k in ("presente", "total", "pausas", "trocas_cor", "trocas_ferramenta", "outros") if k in g}


def _vista_placas(p) -> dict:
    p = _d(p)
    return {k: p.get(k) for k in ("quantidade", "inferida", "fonte", "itens_build") if k in p}


def _vista_estrutura(e) -> dict:
    e = _d(e)
    return {k: e.get(k) for k in ("membros_zip", "membros_modelo", "codificacao", "tamanho_bytes") if k in e}


def _vista_pintura(p) -> dict:
    p = _d(p)
    out: dict[str, Any] = {k: p.get(k) for k in ("atributos", "presente") if k in p}
    if isinstance(p.get("por_tipo"), dict):
        out["por_tipo"] = {str(k): v for k, v in p["por_tipo"].items() if isinstance(v, (int, float))}
    return out


def _vista_slots_usados(slots) -> list[dict]:
    out = []
    for s in _l(slots):
        if not isinstance(s, dict):
            continue
        out.append({k: s.get(k) for k in ("indice", "nome", "marca", "cor", "material") if k in s})
    return out


def vista_analise(analise, *, sensiveis=None, houve_calibracao=None) -> dict:
    """Vista segura de uma análise. Exclui ``recomendacoes_stl`` e metadados crus."""
    a = _d(analise)
    cals = _calibracoes_encontradas(a)
    if sensiveis is None:
        sensiveis = _sensiveis_de(cals)
    if houve_calibracao is None:
        houve_calibracao = bool(cals)
    out: dict[str, Any] = {
        "tipo": _texto(a.get("tipo"), 20),
        "valido": bool(a.get("valido")),
        "resumo": _texto(a.get("resumo"), 1200),
        "origem_provavel": _texto(a.get("origem_provavel"), 200),
        "ficheiro": _vista_ficheiro(a.get("ficheiro")),
        "configuracao_pedida": {
            k: v for k, v in _d(a.get("configuracao_pedida")).items()
            if k in ("bico_mm", "objetivo")
        },
        "slots_usados": _vista_slots_usados(a.get("slots_usados")),
        "geometria": _vista_geometria(a.get("geometria")),
        "medicoes": _vista_medicoes(a.get("medicoes")),
        "cores": _vista_cores(a.get("cores")),
        "definicoes": _vista_definicoes(a.get("definicoes")),
        "gcode_personalizado": _vista_gcode(a.get("gcode_personalizado")),
        "placas": _vista_placas(a.get("placas")),
        "estrutura": _vista_estrutura(a.get("estrutura")),
        "pintura": _vista_pintura(a.get("pintura")),
        "avisos": vista_avisos(a.get("avisos"), houve_calibracao=bool(houve_calibracao), sensiveis=sensiveis),
        "bloqueios": vista_bloqueios(a.get("bloqueios")),
    }
    sug = _d(a.get("sugestao_tipo"))
    if sug:
        out["sugestao_tipo"] = {
            "disponivel": bool(sug.get("disponivel")),
            "tipo_provavel": _texto(sug.get("tipo_provavel"), 40) or None,
            "confianca": _texto(sug.get("confianca"), 20),
            "motivo": _texto(sug.get("motivo"), 600),
            "nota": _texto(sug.get("nota"), 300),
        }
    if a.get("motor"):
        out["motor"] = _texto(a.get("motor"), 20)
    return _redigir_estrutura(out, sensiveis)


def vista_propor_slots(analise, slots, bico: str, calibracoes: dict | None = None, impressora: str | None = None) -> dict:
    """Vista de ``propor_slots``: slots atuais, cores do ficheiro e sugestões."""
    a = _d(analise)
    cals = _calibracoes_encontradas(a)
    sensiveis = _sensiveis_de(cals)
    houve = bool(cals)
    correspondencias = _vista_correspondencias(_d(a.get("cores")).get("correspondencias"))
    usados = None
    if a.get("tipo") == "3mf":
        usados = sorted({
            int(c["slot"]) for c in correspondencias
            if isinstance(c.get("slot"), int) and not isinstance(c.get("slot"), bool)
        })
    cal = calibracoes if isinstance(calibracoes, dict) else vista_calibracoes_slots(slots, bico, usados=usados,
                                                                                   impressora=impressora)
    avisos = vista_avisos(a.get("avisos"), houve_calibracao=houve, sensiveis=sensiveis)
    vistos = {(x.get("codigo"), x.get("mensagem")) for x in avisos}
    for x in _l(cal.get("avisos")):
        if isinstance(x, dict) and (x.get("codigo"), x.get("mensagem")) not in vistos:
            vistos.add((x.get("codigo"), x.get("mensagem")))
            avisos.append(x)
    out: dict[str, Any] = {
        "tipo": _texto(a.get("tipo"), 20),
        "resumo": _texto(a.get("resumo"), 1200),
        "ficheiro": _vista_ficheiro(a.get("ficheiro")),
        "slots_atuais": vista_slots(slots, bico, impressora=impressora),
        "cores_do_ficheiro": _vista_cores(a.get("cores")).get("filamentos", []),
        "sugestoes_correspondencia": correspondencias,
        "avisos": avisos,
        "bloqueios": vista_bloqueios(a.get("bloqueios")),
        "calibracoes": cal,
        "nota": "Leitura apenas: nada foi gravado. Usa alterar_slots para propor alterações (exigem confirmação na janela).",
    }
    return _redigir_estrutura(out, sensiveis)


# ---- plano ----------------------------------------------------------------
def _vista_fonte(f) -> dict:
    f = _d(f)
    return {k: _texto(f.get(k), 300) for k in (
        "tipo", "slicer", "fonte_perfis", "data_leitura", "maquina", "processo",
        "material_efetivo", "material_base",
    ) if k in f}


def _vista_resultado_previsto(r) -> dict:
    r = _d(r)
    out = {}
    for k in ("printer_settings_id", "print_settings_id", "filament_settings_id",
              "maquina", "processo", "filamento", "filamento_base", "formato",
              "pintura_preservada", "gcode_personalizado_preservado", "modificadores_preservados"):
        if k in r:
            out[k] = r.get(k)
    return out


def vista_comparacao(comp, *, sensiveis=()) -> dict | None:
    c = _d(comp)
    if not c:
        return None
    out: dict[str, Any] = {"disponivel": bool(c.get("disponivel")), "executado": bool(c.get("executado"))}
    for k in ("motivo", "codigo"):
        if c.get(k):
            out[k] = _texto(c.get(k), 1000)
    for lado in ("antes", "depois"):
        v = c.get(lado)
        if isinstance(v, dict):
            out[lado] = {k: v.get(k) for k in ("tempo_s", "tempo_texto", "consumo_g", "camadas", "placas", "fonte") if k in v}
    d = c.get("diferenca")
    if isinstance(d, dict):
        dif: dict[str, Any] = {}
        for k in ("tempo_s", "consumo_g"):
            if isinstance(d.get(k), dict):
                dif[k] = {kk: d[k].get(kk) for kk in ("valor", "percentagem") if kk in d[k]}
        if "tempo_texto" in d:
            dif["tempo_texto"] = d.get("tempo_texto")
        out["diferenca"] = dif
    for k in ("significado_antes", "significado_depois", "nota"):
        if c.get(k):
            out[k] = _texto(c.get(k), 1200)
    return _redigir_estrutura(out, sensiveis)


def vista_ia(ia, *, sensiveis=()) -> dict | None:
    i = _d(ia)
    if not i:
        return None
    estado = _texto(i.get("estado"), 80)
    codigo = _texto(i.get("codigo"), 120)
    mensagem = _texto(i.get("mensagem"), 1500)
    if codigo == "ia-sem-chave":
        mensagem = "Sem IA configurada; a proposta usa só as regras e calibrações."
    elif codigo == "ia-desativada":
        mensagem = "A IA está desativada; a proposta usa só as regras e calibrações."
    elif codigo == "ia-nao-solicitada":
        mensagem = "A IA não foi usada neste plano."
    elif codigo == "ia-plano-bloqueado":
        mensagem = "O plano tem bloqueios; a IA não foi chamada."
    return _redigir_estrutura({
        "estado": estado,
        "codigo": codigo,
        "mensagem": mensagem,
        "usou_ia": estado == "ok",
        "fornecedor": _texto(i.get("fornecedor"), 80),
        "modelo": _texto(i.get("modelo"), 200),
    }, sensiveis)


def vista_plano(plano: dict) -> dict:
    """Constrói a única vista do plano que o harness pode receber."""
    p = _d(plano)
    cals = _calibracoes_encontradas(p)
    sensiveis = _sensiveis_de(cals)
    aplicada = bool(p.get("pode_aplicar")) and _tem_calibracao_usada(p)
    # Um plano bloqueado pode ter calibração no mapeamento, mas não a aplicou.
    houve = aplicada
    mapeamento = p.get("mapeamento_filamentos")
    slots_cal: set[int] = set()
    if aplicada:
        for m in _l(mapeamento):
            if isinstance(m, dict) and isinstance(m.get("calibracao"), dict) and isinstance(m.get("slot"), int):
                slots_cal.add(int(m["slot"]))
        for c in [p.get("calibracao"), _d(p.get("fonte")).get("calibracao"), *_l(p.get("calibracoes_usadas"))]:
            if isinstance(c, dict) and isinstance(c.get("slot"), int):
                slots_cal.add(int(c["slot"]))
    out: dict[str, Any] = {
        "plano_id": _texto(p.get("plano_id"), 80),
        "sha256_plano": _texto(p.get("sha256_plano"), 80),
        "tipo": _texto(p.get("tipo"), 20),
        "pode_aplicar": bool(p.get("pode_aplicar")),
        "bloqueios": vista_bloqueios(p.get("bloqueios")),
        "avisos": vista_avisos(p.get("avisos"), houve_calibracao=houve, sensiveis=sensiveis),
        "diff": vista_diff(p.get("diff"), houve_calibracao=houve, sensiveis=sensiveis),
        "analise": vista_analise(p.get("analise"), sensiveis=sensiveis, houve_calibracao=houve),
        "calibracoes": {
            "aplicada": aplicada,
            "slots": sorted(slots_cal),
            "nota": NOTA_CALIBRACAO if aplicada else NOTA_SEM_CALIBRACAO,
        },
        "opcoes": {
            "bico_mm": _d(p.get("opcoes")).get("bico_mm"),
            "objetivo": _d(p.get("opcoes")).get("objetivo"),
            "tipo_peca": ler_tipo_peca(_d(p.get("opcoes")).get("tipo_peca")),
            "nota_utilizador": _texto(ler_nota_utilizador(_d(p.get("opcoes")).get("nota_utilizador")), 300),
        },
        "fonte": _vista_fonte(p.get("fonte")),
        "resultado_previsto": _vista_resultado_previsto(p.get("resultado_previsto")),
    }
    cab = p.get("cabimento")
    if isinstance(cab, dict):
        mesa = _d(cab.get("mesa"))
        out["cabimento"] = {
            "dimensoes_mm": cab.get("dimensoes_mm") if isinstance(cab.get("dimensoes_mm"), list) else None,
            "dimensoes_cm": cab.get("dimensoes_cm") if isinstance(cab.get("dimensoes_cm"), list) else None,
            "cabe": cab.get("cabe"),
            "excede": cab.get("excede") if isinstance(cab.get("excede"), list) else [],
            "mesa": {
                "disponivel": bool(mesa.get("disponivel")),
                "x_mm": mesa.get("x_mm"), "y_mm": mesa.get("y_mm"), "z_mm": mesa.get("z_mm"),
                "motivo": _texto(mesa.get("motivo"), 300) if mesa.get("motivo") else None,
            },
            "escala_polegadas_provavel": bool((_d(cab.get("escala_polegadas"))).get("detectada")),
            "base_fora_da_mesa": bool((_d(cab.get("assento"))).get("fora_da_mesa")),
            "correcoes_disponiveis": {
                "escala_polegadas": bool((_d(cab.get("correcoes_disponiveis"))).get("escala_polegadas")),
                "assentar_mesa": bool((_d(cab.get("correcoes_disponiveis"))).get("assentar_mesa")),
            },
        }
    if isinstance(mapeamento, list):
        out["mapeamento"] = vista_mapeamento(mapeamento, sensiveis=sensiveis)
    ia = vista_ia(p.get("ia"), sensiveis=sensiveis)
    if ia is not None:
        out["ia"] = ia
    comp = vista_comparacao(p.get("comparacao"), sensiveis=sensiveis)
    if comp is not None:
        out["comparacao"] = comp
    ma = p.get("malhas_avancado")
    if isinstance(ma, dict):
        malha = _d(ma.get("malha"))
        rep = _d(ma.get("reparacao"))
        rep_pecas = _d(ma.get("reparacao_pecas"))
        simp = _d(ma.get("simplificacao"))
        reorg = _d(ma.get("reorganizacao"))
        niveis = _d(simp.get("niveis"))
        pecas_diag = rep_pecas.get("pecas") if isinstance(rep_pecas.get("pecas"), list) else []
        pecas_resumo = []
        for p in pecas_diag[:200]:
            p = _d(p)
            prob = _d(p.get("problemas"))
            pecas_resumo.append({
                "id": _texto(p.get("id"), 400),
                "nome": _texto(p.get("nome"), 200),
                "objeto": _texto(p.get("objeto"), 80),
                "triangulos": p.get("triangulos") if isinstance(p.get("triangulos"), int) else None,
                "tem_problemas": bool(p.get("tem_problemas")),
                "elegivel": bool(p.get("elegivel")),
                "degeneradas": prob.get("degeneradas") if isinstance(prob.get("degeneradas"), int) else 0,
                "furos_simples": prob.get("furos_simples") if isinstance(prob.get("furos_simples"), int) else 0,
                "orientacao_invertida": bool(prob.get("orientacao_invertida")),
                "tem_pintura": bool(p.get("tem_pintura")),
            })
        resumo: dict[str, Any] = {
            "disponivel": bool(ma.get("disponivel")),
            "malha": {
                "triangulos": malha.get("triangulos") if isinstance(malha.get("triangulos"), int) else None,
                "valida": bool(malha.get("valida")) if malha.get("disponivel") else None,
                "degeneradas": malha.get("degeneradas") if isinstance(malha.get("degeneradas"), int) else None,
                "arestas_abertas": malha.get("arestas_abertas") if isinstance(malha.get("arestas_abertas"), int) else None,
                "orientacao_invertida": bool(malha.get("orientacao_invertida")) if malha.get("disponivel") else None,
            },
            "reparacao": {
                "disponivel": bool(rep.get("disponivel")),
                "motivo": _texto(rep.get("motivo"), 300) if rep.get("motivo") else None,
            },
            "reparacao_pecas": {
                "disponivel": bool(rep_pecas.get("disponivel")),
                "total_pecas": rep_pecas.get("total_pecas") if isinstance(rep_pecas.get("total_pecas"), int) else len(pecas_resumo),
                "com_problemas": rep_pecas.get("com_problemas") if isinstance(rep_pecas.get("com_problemas"), int) else None,
                "pecas_com_problemas": [
                    p for p in pecas_resumo if p.get("tem_problemas")
                ][:40],
                "motivo": _texto(rep_pecas.get("motivo"), 300) if rep_pecas.get("motivo") else None,
            },
            "simplificacao": {
                "disponivel": bool(simp.get("disponivel")),
                "motivo": _texto(simp.get("motivo"), 300) if simp.get("motivo") else None,
                "niveis": {
                    str(k): {
                        "disponivel": bool(_d(v).get("disponivel")),
                        "triangulos_previstos": _d(v).get("triangulos_previstos") if isinstance(_d(v).get("triangulos_previstos"), (int, float)) else None,
                    }
                    for k, v in niveis.items() if k in ("alta", "equilibrada", "leve")
                },
            },
            "reorganizacao": {
                "disponivel": bool(reorg.get("ok")),
                "total_tabuleiros": reorg.get("total_tabuleiros") if isinstance(reorg.get("total_tabuleiros"), int) else None,
                "cores_distintas": reorg.get("cores_distintas") if isinstance(reorg.get("cores_distintas"), int) else None,
                "motivo": _texto(reorg.get("motivo"), 300) if reorg.get("motivo") else None,
            },
        }
        out["malhas_avancado"] = resumo
    g = p.get("gcode_estrangeiro")
    if isinstance(g, dict):
        out["gcode_estrangeiro"] = {
            "presente": bool(g.get("presente")),
            "aplicavel": bool(g.get("aplicavel")),
            "origem": _texto(g.get("origem_rotulo"), 120),
            "destino": _texto(g.get("destino_rotulo"), 120),
            "familia_diferente": bool(g.get("familia_diferente")),
            "origem_indeterminada": bool(g.get("origem_indeterminada")),
            "blocos": g.get("blocos") if isinstance(g.get("blocos"), int) else None,
            "linhas": g.get("linhas") if isinstance(g.get("linhas"), int) else None,
            "membros": [_texto(m, 200) for m in (g.get("membros") or []) if isinstance(m, str)][:10],
            "remocao_disponivel": bool(g.get("remocao_disponivel")),
            "remocao_motivo": _texto(g.get("remocao_motivo"), 500) if g.get("remocao_motivo") else None,
            "nota": _texto(g.get("nota"), 500) if g.get("nota") else None,
        }
        # A pré-visualização (texto G-code bruto) fica só para a janela local;
        # o harness recebe contagens e nomes, não o conteúdo dos comandos.
        out["gcode_estrangeiro"]["previa_disponivel"] = bool(g.get("previa"))
    return _redigir_estrutura(out, sensiveis)


# ---- validação, abertura e aplicação --------------------------------------
def _vista_estrutural(e) -> dict:
    e = _d(e)
    out: dict[str, Any] = {}
    for k in ("ok", "original_intacto", "tipo", "membros_protegidos_iguais",
              "membros_protegidos_total", "gcode_personalizado_presente",
              "gcode_personalizado_total", "pintura_atributos",
              "gcode_personalizado_removido"):
        if k in e:
            out[k] = e.get(k)
    if isinstance(e.get("gcode_personalizado_restantes"), list):
        out["gcode_personalizado_restantes"] = [_texto(x, 200) for x in e["gcode_personalizado_restantes"] if isinstance(x, str)][:10]
    if isinstance(e.get("gcode_referencias_orfas"), list):
        out["gcode_referencias_orfas"] = [_texto(x, 200) for x in e["gcode_referencias_orfas"] if isinstance(x, str)][:10]
    if isinstance(e.get("erros"), list):
        out["erros"] = [_texto(x, 1500) for x in e["erros"] if isinstance(x, str)]
    if isinstance(e.get("hashes"), dict):
        out["hashes"] = {k: _texto(e["hashes"].get(k), 80) for k in (
            "geometria_antes", "geometria_depois", "pintura_antes", "pintura_depois",
        ) if k in e["hashes"]}
    if isinstance(e.get("identidade"), dict):
        out["identidade"] = {k: e["identidade"].get(k) for k in (
            "printer_settings_id", "print_settings_id", "filament_settings_id",
        ) if k in e["identidade"]}
    if isinstance(e.get("geometria_triangulos"), dict):
        out["geometria_triangulos"] = {k: e["geometria_triangulos"].get(k) for k in ("antes", "depois")
                                       if k in e["geometria_triangulos"]}
    if isinstance(e.get("transformacao_geometrica"), dict):
        t = e["transformacao_geometrica"]
        out["transformacao_geometrica"] = {
            "ok": bool(t.get("ok")),
            "erros": [_texto(x, 1000) for x in (t.get("erros") or []) if isinstance(x, str)][:8],
            "esperado": t.get("esperado"), "encontrado": t.get("encontrado"),
        }
    return out


def _vista_fatiamento(f) -> dict:
    f = _d(f)
    out: dict[str, Any] = {}
    for k in ("ok", "executado", "sem_slicer"):
        if k in f:
            out[k] = f.get(k)
    if "codigo" in f:
        out["codigo"] = _texto(f.get("codigo"), 100)
    if "mensagem" in f:
        out["mensagem"] = _texto(f.get("mensagem"), 2000)
    for k in ("printer", "process", "filaments"):
        if k in f:
            out[k] = f.get(k)
    if isinstance(f.get("warnings"), list):
        out["warnings"] = [_texto(x, 800) for x in f["warnings"] if isinstance(x, str)][:20]
    if isinstance(f.get("plates"), list):
        placas = []
        for pl in f["plates"]:
            if not isinstance(pl, dict):
                continue
            # Nunca incluir nozzle_temperature, flow ratio, fluxo máximo, pressure advance, etc.
            placas.append({k: pl.get(k) for k in (
                "printer", "process", "filament", "filament_g", "filament_mm", "layers",
                "time_normal", "first_layer_time", "bed_temperature", "filament_type",
                "layer_height", "wall_loops", "sparse_infill_density", "enable_support",
                "support_type", "brim_type", "brim_width",
            ) if k in pl})
        out["plates"] = placas
    return out


def vista_validacao(resultado, plano: dict | None = None) -> dict:
    res = _d(resultado)
    p = _d(plano)
    cals = _calibracoes_encontradas(p, res)
    sensiveis = _sensiveis_de(cals)
    aplicada = bool(p.get("pode_aplicar")) and _tem_calibracao_usada(p)
    # ``cals`` pode incluir o config_final do plano (que tem a chave
    # ``pressure_advance``), por isso não serve para decidir se foi aplicada
    # uma calibração. A nota genérica só aparece se a calibração foi usada.
    houve = aplicada
    out: dict[str, Any] = {
        "plano_id": _texto(res.get("plano_id") or p.get("plano_id"), 80),
        "valido": bool(res.get("valido")),
        "arquivo_saida_sha256": _texto(res.get("arquivo_saida_sha256"), 80),
        "estrutural": _vista_estrutural(res.get("estrutural")),
        "fatiamento": _vista_fatiamento(res.get("fatiamento")),
        "avisos": vista_avisos(res.get("avisos"), houve_calibracao=houve, sensiveis=sensiveis),
    }
    if isinstance(res.get("conferir_visualmente"), list):
        out["conferir_visualmente"] = [_texto(x, 500) for x in res["conferir_visualmente"] if isinstance(x, str)]
    if isinstance(res.get("remocoes_gcode"), dict):
        out["remocoes_gcode"] = {"gcode_personalizado_estrangeiro": bool(res["remocoes_gcode"].get("gcode_personalizado_estrangeiro"))}
    return _redigir_estrutura(out, sensiveis)


def vista_abertura(abertura, plano: dict | None = None) -> dict:
    a = _d(abertura)
    s = _d(a.get("slicer"))
    sensiveis = _sensiveis_de(_calibracoes_encontradas(_d(plano)))
    arquivo = _texto(a.get("arquivo"), 1000)
    out: dict[str, Any] = {
        "plano_id": _texto(a.get("plano_id") or _d(plano).get("plano_id"), 80),
        "aberto_em": _texto(a.get("aberto_em"), 40),
        "validacao_em": _texto(a.get("validacao_em"), 40),
        "nunca_impresso": bool(a.get("nunca_impresso", True)),
        "nao_fatiado_ao_abrir": bool(a.get("nao_fatiado_ao_abrir", True)),
        "arquivo_sha256": _texto(a.get("arquivo_sha256"), 80),
        "arquivo_nome": _nome_ficheiro(arquivo),
        "slicer": {
            "mensagem": _texto(s.get("mensagem"), 1000),
            "slicer_versao": _texto(s.get("slicer_versao"), 80),
            "origem_ponte": _texto(s.get("origem_ponte"), 80),
            "nunca_impresso": bool(s.get("nunca_impresso", True)),
            "nao_fatiado_ao_abrir": bool(s.get("nao_fatiado_ao_abrir", True)),
        },
    }
    return _redigir_estrutura(out, sensiveis)


def vista_aplicar_confirmado(resposta) -> dict:
    r = _d(resposta)
    saida = _texto(r.get("saida_3mf"), 2000)
    return {
        "ok": True,
        "estado": "confirmado",
        "tipo": "aplicar",
        "mensagem": _texto(r.get("mensagem") or "Ficheiro novo criado.", 500),
        "plano_id": _texto(r.get("plano_id"), 80),
        "ficheiro_criado": _nome_ficheiro(saida),
        "pasta_saida": _texto(r.get("pasta_saida"), 2000),
        "sha256_saida": _texto(r.get("sha256_saida"), 80),
    }
