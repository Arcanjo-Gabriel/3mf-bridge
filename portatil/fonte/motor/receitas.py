"""Receitas determinísticas por tipo de peça (Lote 2).

Cada receita é uma lista de propostas de processo limitada pelo perfil oficial
resolvido da impressora de destino. Antes de aplicar uma chave confirma-se que
existe no perfil e que o valor é compatível com o tipo/opção desse slicer; se
não for, a chave é ignorada com uma nota em vez de forçada.

Precedência: perfil oficial -> receita (``regra_receita``) -> calibração aceite
da bobina (``calibracao_bobina``, nunca sobrescrita pela receita em
temperaturas/fluxo/pressure advance) -> IA validada (``ia_validada``).

Nunca se tocam chaves de máquina, identidades, geometria, pintura, G-code,
modificadores nem ``post_process``.
"""

from __future__ import annotations

from .regras import obter_regras
from .tipos_peca import TIPO_PECA_PADRAO, TIPOS_PECA, validar_nota_utilizador, validar_tipo_peca
from .valores import motivo_tabela_interna, resumir_valor, rotulo_tabela_interna

ORIGENS = ("perfil_oficial", "regra_receita", "calibracao_bobina", "ia_validada")

ROTULOS_ORIGEM = {
    "perfil_oficial": "Perfil oficial",
    "regra_receita": "Receita determinística",
    "calibracao_bobina": "Calibração aceite da bobina",
    "ia_validada": "IA validada",
}

ROTULOS_CHAVE = {
    "layer_height": "Altura de camada",
    "wall_loops": "Paredes",
    "top_shell_layers": "Camadas superiores",
    "bottom_shell_layers": "Camadas inferiores",
    "sparse_infill_density": "Preenchimento",
    "sparse_infill_pattern": "Padrão de preenchimento",
    "outer_wall_speed": "Velocidade da parede exterior",
    "inner_wall_speed": "Velocidade da parede interior",
    "initial_layer_speed": "Velocidade da 1.ª camada",
    "enable_support": "Suportes",
    "support_type": "Tipo de suporte",
    "seam_position": "Posição da costura",
    "brim_type": "Tipo de brim",
    "brim_width": "Largura do brim",
    "elefant_foot_compensation": "Compensação do pé de elefante",
    "spiral_mode": "Modo vaso (espiral)",
    "fan_min_speed": "Arrefecimento",
    "fan_max_speed": "Arrefecimento",
    "ventoinha": "Arrefecimento",
}

UNIDADES = {
    "layer_height": "mm",
    "brim_width": "mm",
    "elefant_foot_compensation": "mm",
    "outer_wall_speed": "mm/s",
    "inner_wall_speed": "mm/s",
    "initial_layer_speed": "mm/s",
}

# Valores aceites pelos slicers oficiais confirmados nos perfis instalados
# (Anycubic Slicer Next, Bambu Studio e OrcaSlicer). Se a chave não existir no
# perfil de destino ou o valor não constar, a alteração é ignorada com nota.
ENUMS = {
    "seam_position": ("back", "aligned", "nearest", "random"),
    "sparse_infill_pattern": (
        "grid", "gyroid", "cubic", "triangles", "concentric", "honeycomb",
        "3dhoneycomb", "crosshatch", "zig-zag", "line", "rectilinear",
        "alignedrectilinear", "lightning", "supportcubic",
    ),
    "enable_support": ("0", "1"),
    "support_type": (
        "tree(auto)", "tree(manual)", "normal(auto)", "normal(manual)",
        "tree_slim(auto)", "tree_hybrid(auto)",
    ),
    "brim_type": ("auto_brim", "no_brim", "outer_only", "inner_only", "outer_and_inner"),
    "spiral_mode": ("0", "1"),
    "ironing_type": ("no ironing", "top", "all", "solid layer"),
}

ROTULOS_ENUM = {
    "seam_position": {
        "back": "Atrás", "aligned": "Alinhada", "nearest": "Mais próxima", "random": "Aleatória",
    },
    "support_type": {
        "tree(auto)": "Árvore (automático)", "tree(manual)": "Árvore (manual)",
        "normal(auto)": "Normal (automático)", "normal(manual)": "Normal (manual)",
        "tree_slim(auto)": "Árvore fina (automático)", "tree_hybrid(auto)": "Árvore híbrida (automático)",
    },
    "brim_type": {
        "auto_brim": "Automático (auto_brim)", "no_brim": "Sem brim",
        "outer_only": "Só exterior", "inner_only": "Só interior",
        "outer_and_inner": "Exterior e interior",
    },
    "enable_support": {"0": "Desligados", "1": "Ligados"},
    "spiral_mode": {"0": "Desligado", "1": "Ligado"},
}

# Explicações curtas e acessíveis (o ``o_que`` é preenchido com os valores
# concretos no momento da alteração). Evita jargão sem explicação.
EXPLICACOES = {
    "layer_height": {
        "porque": "Camadas mais finas deixam a superfície mais lisa e os detalhes mais nítidos.",
        "compromisso": "Imprimir demora mais tempo.",
    },
    "wall_loops": {
        "porque": "As paredes são as camadas que contornam a peça; mais paredes dão mais força a peças que aguentam carga.",
        "compromisso": "Usa mais filamento e demora um pouco mais a imprimir.",
    },
    "top_shell_layers": {
        "porque": "As camadas superiores fecham o topo da peça; mais camadas tornam o topo mais resistente e menos poroso.",
        "compromisso": "Usa um pouco mais de filamento.",
    },
    "bottom_shell_layers": {
        "porque": "As camadas inferiores formam a base da peça; mais camadas tornam a base mais sólida.",
        "compromisso": "Usa um pouco mais de filamento.",
    },
    "sparse_infill_density": {
        "porque": "O preenchimento é a grelha interior da peça; mais percentagem dá mais força e menos dá uma peça mais leve.",
        "compromisso": "Mais preenchimento usa mais filamento e aumenta o tempo; menos deixa a peça mais leve.",
    },
    "sparse_infill_pattern": {
        "porque": "O padrão de preenchimento é a forma da grelha interior; gyroid é suave e flexível, grid e cubic são mais rígidos.",
        "compromisso": "O aspeto interior muda, mas a superfície exterior é igual.",
    },
    "outer_wall_speed": {
        "porque": "A parede exterior é a face que se vê; andar mais devagar dá uma superfície mais limpa.",
        "compromisso": "A impressão fica um pouco mais lenta.",
    },
    "inner_wall_speed": {
        "porque": "Paredes interiores mais calmas ajudam a peça a colar-se melhor entre camadas.",
        "compromisso": "A impressão fica um pouco mais lenta.",
    },
    "initial_layer_speed": {
        "porque": "A primeira camada é a que agarra a peça à mesa; andar mais devagar ajuda a colar.",
        "compromisso": "Os primeiros minutos são mais lentos.",
    },
    "enable_support": {
        "porque": "Os suportes são estruturas temporárias que seguram partes no ar; desligados evitam marcas e, nas peças articuladas, evitam colar as juntas móveis.",
        "compromisso": "Se a peça tiver partes no ar sem apoio, podes precisar de os ligar no slicer.",
    },
    "support_type": {
        "porque": "Os suportes em árvore são estruturas temporárias que seguram saltos no ar e saem depois de imprimir; gastam menos material do que os suportes normais.",
        "compromisso": "A remoção pode deixar uma pequena marca na superfície.",
    },
    "seam_position": {
        "porque": "A costura é a linha onde cada camada começa e acaba; atrás ou alinhada fica menos visível.",
        "compromisso": "Pode mudar ligeiramente o aspeto numa das faces.",
    },
    "brim_type": {
        "porque": "O brim é uma saia fina de plástico à volta da base que ajuda a peça a colar-se à mesa.",
        "compromisso": "O brim tem de ser retirado depois de imprimir.",
    },
    "brim_width": {
        "porque": "O brim é uma saia fina de plástico à volta da base; uma base pequena precisa de mais ajuda para se colar.",
        "compromisso": "Sai mais plástico à volta da peça e é preciso aparar.",
    },
    "elefant_foot_compensation": {
        "porque": "O pé de elefante é o inchaço da base causado pela primeira camada; esta compensação reduz esse inchaço.",
        "compromisso": "Em peças muito pequenas a base pode ficar ligeiramente mais estreita.",
    },
    "spiral_mode": {
        "porque": "O modo vaso imprime a peça com uma única parede contínua em espiral, sem movimentos de deslocação, e só é seguro em formas finas e sem partes no ar.",
        "compromisso": "A peça fica mais leve e oca; não serve para peças com detalhes no topo ou encaixes.",
    },
    "arrefecimento": {
        "porque": "A ventoinha arrefece o plástico logo depois de sair do bico; em PLA, mais ar ajuda a manter os detalhes e reduz fios.",
        "compromisso": "Pode reduzir ligeiramente a adesão entre camadas em peças que aguentam carga.",
    },
}

EXPLICACOES_GENERICAS = {
    "perfil_oficial": {
        "porque": "Este valor vem do perfil oficial da impressora e do material selecionados, que é a base segura para este slicer.",
        "compromisso": "Confirma no slicer que o perfil, o bico e o material correspondem à tua máquina.",
    },
    "regra_receita": {
        "porque": "Este valor vem de uma regra determinística do Preparar 3MF, pensada para este objetivo.",
        "compromisso": "É uma proposta para testar; confirma no slicer e ajusta com calibração se for preciso.",
    },
    "calibracao_bobina": {
        "porque": "Este valor vem de uma calibração aceite por ti para esta bobina; prevalece sobre a receita e sobre a IA.",
        "compromisso": "Os valores oficiais continuam visíveis; confirma que a bobina atual é a mesma.",
    },
    "ia_validada": {
        "porque": "Este valor foi proposto pela IA e validado pelos limites do código; não é um valor ótimo garantido.",
        "compromisso": "Testa numa peça pequena e confirma no slicer antes de imprimir a peça final.",
    },
}

AVISOS_EXPLICACOES = {
    "autor-processo-nao-transposto": {
        "o_que": "As definições de processo do autor não foram copiadas para este projeto.",
        "porque": "Esse ficheiro foi criado noutro slicer; as opções de processo têm significados diferentes entre marcas e copiá-las podia tornar o projeto inválido.",
        "compromisso": "A geometria, a pintura, o G-code personalizado e os modificadores foram mantidos; usa-se o perfil oficial de destino e a receita do tipo de peça.",
    },
    "vaso-espiral-nao-confirmado": {
        "o_que": "O modo vaso (espiral) não foi ativado automaticamente.",
        "porque": "Não foi possível confirmar com segurança que a geometria é uma parede fina e sem partes no ar.",
        "compromisso": "A receita usa paredes finas e 0% de preenchimento; confirma no slicer antes de ativar o modo espiral.",
    },
    "articulada-saliências": {
        "o_que": "Peça articulada com saliências elevadas e suportes desligados.",
        "porque": "Os suportes foram desligados para não colar as juntas móveis, mas há partes no ar que podem precisar de apoio.",
        "compromisso": "Confirma no slicer se a peça imprime sem suportes; se falhar, ativa suportes em árvore só nas zonas necessárias.",
    },
    "receita-chave-ignorada": {
        "o_que": "Uma opção da receita não foi aplicada.",
        "porque": "O perfil oficial desta impressora não tem essa opção ou não aceita esse valor.",
        "compromisso": "A receita continua com as restantes opções; confirma no slicer.",
    },
}


def rotulo_origem(origem) -> str:
    return ROTULOS_ORIGEM.get(str(origem or ""), ROTULOS_ORIGEM["perfil_oficial"])


def _primeiro(v):
    if isinstance(v, (list, tuple)):
        return v[0] if v else None
    return v


def _num(v, padrao=None):
    x = _primeiro(v)
    if isinstance(x, bool):
        return padrao
    if isinstance(x, (int, float)):
        return float(x)
    try:
        return float(str(x).strip().rstrip("%").replace(",", "."))
    except (TypeError, ValueError):
        return padrao


def _texto(v) -> str:
    x = _primeiro(v)
    return "" if x is None else str(x)


def _mesmo(a, b) -> bool:
    if a is None or b is None:
        return False
    try:
        return abs(float(str(a).strip().rstrip("%").replace(",", ".")) -
                   float(str(b).strip().rstrip("%").replace(",", "."))) <= 1e-9
    except (TypeError, ValueError):
        return str(a).strip().casefold() == str(b).strip().casefold()


def _mostrar_valor(chave: str, valor) -> str:
    if valor is None:
        return "—"
    if chave == "enable_support":
        return "Ligados" if str(valor).strip().lower() in ("1", "true", "ligados", "sim", "on") else "Desligados"
    if chave == "spiral_mode":
        return "Ligado" if str(valor).strip() in ("1", "true", "True") else "Desligado"
    if chave in ENUMS and isinstance(valor, str):
        return ROTULOS_ENUM.get(chave, {}).get(valor, valor)
    if chave == "sparse_infill_density":
        n = _num(valor)
        if n is None:
            return _texto(valor)
        return f"{int(round(n))}%" if abs(n - round(n)) < 1e-9 else f"{n:g}%"
    if chave in ("layer_height", "brim_width", "elefant_foot_compensation"):
        n = _num(valor)
        return f"{n:g}" if n is not None else _texto(valor)
    if chave in ("outer_wall_speed", "inner_wall_speed", "initial_layer_speed", "fan_min_speed", "fan_max_speed"):
        n = _num(valor)
        return str(int(round(n))) if n is not None else _texto(valor)
    return _texto(valor)


def _mostrar_com_unidade(chave: str, valor) -> str:
    base = _mostrar_valor(chave, valor)
    unidade = UNIDADES.get(chave, "")
    if unidade and base != "—":
        return f"{base} {unidade}"
    return base


def explicacao_para(chave: str, rotulo: str, de, para, origem: str, motivo: str = "") -> dict:
    """Explicação educativa uniforme para qualquer alteração do diff."""
    chave_s = str(chave or "")
    rotulo_s = str(rotulo or ROTULOS_CHAVE.get(chave_s) or chave_s or "Definição")
    base = EXPLICACOES.get(chave_s)
    if chave_s in ("fan_min_speed", "fan_max_speed", "ventoinha"):
        base = EXPLICACOES["arrefecimento"]
    if base is None:
        base = EXPLICACOES_GENERICAS.get(str(origem or ""), EXPLICACOES_GENERICAS["perfil_oficial"])
    display_de = _mostrar_com_unidade(chave_s, de) if chave_s not in ROTULOS_ENUM else _mostrar_valor(chave_s, de)
    display_para = _mostrar_com_unidade(chave_s, para) if chave_s not in ROTULOS_ENUM else _mostrar_valor(chave_s, para)
    if chave_s in ("enable_support", "spiral_mode", "seam_position", "support_type", "brim_type"):
        display_de = _mostrar_valor(chave_s, de)
        display_para = _mostrar_valor(chave_s, para)
    o_que = f"{rotulo_s}: {display_de} → {display_para}"
    return {
        "o_que": o_que,
        "porque": base["porque"],
        "compromisso": base["compromisso"],
    }


def explicacao_aviso(codigo: str) -> dict:
    return dict(AVISOS_EXPLICACOES.get(str(codigo or ""), {
        "o_que": "Aviso do Preparar 3MF.",
        "porque": "Foi encontrada uma situação que deves confirmar no slicer.",
        "compromisso": "Revê o aviso e o diff antes de imprimir.",
    }))


def _metricas_norm(metricas) -> dict:
    if not isinstance(metricas, dict):
        return {"disponivel": False}
    m = metricas.get("medicoes") if isinstance(metricas.get("medicoes"), dict) else metricas
    geo = metricas.get("geometria") if isinstance(metricas.get("geometria"), dict) else {}
    if not isinstance(m, dict):
        return {"disponivel": False}
    dims = m.get("dimensoes_mm") or geo.get("dimensoes_mm") or []
    if isinstance(dims, dict):
        dims = dims.get("lista") or [dims.get("x"), dims.get("y"), dims.get("z")]
    sal = m.get("saliencias") if isinstance(m.get("saliencias"), dict) else {}
    paredes = m.get("paredes_finas") if isinstance(m.get("paredes_finas"), dict) else {}
    malha = m.get("malha") if isinstance(m.get("malha"), dict) else {}
    altura = None
    if isinstance(dims, (list, tuple)) and len(dims) >= 3 and all(isinstance(x, (int, float)) for x in dims):
        altura = float(dims[2])
    return {
        "disponivel": m.get("disponivel") is True,
        "volume_mm3": _num(m.get("volume_mm3")),
        "area_superficie_mm2": _num(m.get("area_superficie_mm2")),
        "percentagem_contacto_mesa": _num(m.get("percentagem_contacto_mesa")),
        "altura_mm": altura,
        "saliencias_pct": _num(sal.get("percentagem_superficie")),
        "paredes_disponivel": paredes.get("disponivel") is True,
        "paredes_p10_mm": _num(paredes.get("espessura_p10_mm")),
        "paredes_cobertura_pct": _num(paredes.get("cobertura_area_pct")),
        "malha_aberta": bool(malha.get("aberta_ou_orientacao_invertida")),
    }


def _limites_camada(perfil: dict, bico: str) -> tuple[float, float]:
    m = perfil.get("maquina") if isinstance(perfil.get("maquina"), dict) else {}
    min_l = _num(m.get("min_layer_height"))
    max_l = _num(m.get("max_layer_height"))
    bico_n = _num(bico, 0.4) or 0.4
    lo = max(0.04, min_l if min_l and min_l > 0 else 0.04)
    hi = min(0.8 * bico_n, max_l if max_l and max_l > 0 else 0.8 * bico_n)
    if hi < lo:
        hi = lo
    return lo, hi


def _adicionar(cambios, ignoradas, chave, valor, perfil, bico, metricas, *, tipo: str, regras: dict,
               rotulo=None, origem="regra_receita", motivo_valor=""):
    """Valida uma proposta e junta a ``cambios`` ou a ``ignoradas``."""
    oficial = perfil.get("oficial") if isinstance(perfil.get("oficial"), dict) else {}
    if chave not in oficial:
        ignoradas.append({"chave": chave, "motivo": "chave não existe no perfil oficial de destino"})
        return False
    if chave == "layer_height":
        lo, hi = _limites_camada(perfil, bico)
        n = _num(valor)
        if n is None:
            ignoradas.append({"chave": chave, "motivo": "valor de camada inválido"})
            return False
        n = round(min(max(n, lo), hi), 2)
        if n <= 0:
            ignoradas.append({"chave": chave, "motivo": "valor de camada fora do intervalo do bico"})
            return False
        valor = n
    elif chave in ("wall_loops", "top_shell_layers", "bottom_shell_layers"):
        n = _num(valor)
        if n is None or n < 1 or n > 15:
            ignoradas.append({"chave": chave, "motivo": "número de camadas/paredes fora do intervalo seguro"})
            return False
        valor = int(round(n))
    elif chave == "sparse_infill_density":
        n = _num(valor)
        if n is None or n < 0 or n > 100:
            ignoradas.append({"chave": chave, "motivo": "percentagem de preenchimento fora de 0–100%"})
            return False
        valor = int(round(n))
    elif chave in ("outer_wall_speed", "inner_wall_speed", "initial_layer_speed"):
        of = _num(oficial.get(chave))
        n = _num(valor)
        if of is None or n is None or n <= 0:
            ignoradas.append({"chave": chave, "motivo": "velocidade inválida ou ausente no perfil oficial"})
            return False
        valor = int(round(min(float(n), of)))
        if valor <= 0:
            ignoradas.append({"chave": chave, "motivo": "velocidade calculada inválida"})
            return False
    elif chave in ("fan_min_speed", "fan_max_speed"):
        n = _num(valor)
        if n is None or n < 0 or n > 100:
            ignoradas.append({"chave": chave, "motivo": "valor de ventoinha fora de 0–100%"})
            return False
        valor = int(round(n))
    elif chave == "brim_width":
        n = _num(valor)
        if n is None or n < 0 or n > 20:
            ignoradas.append({"chave": chave, "motivo": "largura de brim fora do intervalo seguro"})
            return False
        valor = float(n)
    elif chave == "elefant_foot_compensation":
        n = _num(valor)
        if n is None or n < 0 or n > 0.3:
            ignoradas.append({"chave": chave, "motivo": "compensação do pé de elefante fora do intervalo seguro"})
            return False
        valor = round(float(n), 3)
    elif chave in ENUMS:
        s = str(valor)
        if s not in ENUMS[chave]:
            ignoradas.append({"chave": chave, "motivo": f"valor {s!r} não é uma opção confirmada deste slicer"})
            return False
        # Confirma que o valor oficial é coerente com o tipo da opção.
        of = _texto(oficial.get(chave))
        if chave == "enable_support" and of not in ("0", "1", ""):
            ignoradas.append({"chave": chave, "motivo": "opção de suportes não reconhecida no perfil oficial"})
            return False
        valor = s
    else:
        ignoradas.append({"chave": chave, "motivo": "chave não suportada pela receita"})
        return False
    # Não forçar se já for igual ao oficial.
    if _mesmo(oficial.get(chave), valor):
        return False
    cambios.append({
        "chave": chave, "rotulo": rotulo or ROTULOS_CHAVE.get(chave, chave),
        "valor": valor, "unidade": UNIDADES.get(chave, ""), "origem": origem,
        "oficial": oficial.get(chave),
        "explicacao_base": EXPLICACOES.get("arrefecimento" if chave in ("fan_min_speed", "fan_max_speed") else chave)
        or EXPLICACOES_GENERICAS.get(origem, EXPLICACOES_GENERICAS["perfil_oficial"]),
        "motivo": motivo_valor,
    })
    return True


def _primeiro_enum(perfil: dict, chave: str, candidatos: list[str]) -> str | None:
    of = perfil.get("oficial") if isinstance(perfil.get("oficial"), dict) else {}
    if chave not in of:
        return None
    for c in candidatos:
        if str(c) in ENUMS.get(chave, ()):
            return str(c)
    return None


def _suportes(perfil, bico, metricas, cambios, ignoradas, tipo, regras, *, ligar: bool, arvore: bool = True):
    if not ligar:
        _adicionar(cambios, ignoradas, "enable_support", "0", perfil, bico, metricas, tipo=tipo, regras=regras)
        return
    if _adicionar(cambios, ignoradas, "enable_support", "1", perfil, bico, metricas, tipo=tipo, regras=regras):
        if arvore:
            tipo_sup = _primeiro_enum(perfil, "support_type", list(regras.get("suportes") or ["tree(auto)"]) + ["tree(auto)"])
            if tipo_sup:
                _adicionar(cambios, ignoradas, "support_type", tipo_sup, perfil, bico, metricas,
                           tipo=tipo, regras=regras)


def calcular_receita(tipo_peca, objetivo, material, bico, perfil: dict, metricas=None) -> dict:
    """Calcula as alterações da receita para ``tipo_peca``.

    ``perfil`` deve conter ``oficial`` (mapa de chaves do perfil oficial
    resolvido), ``maquina`` (limites de camada) e, opcionalmente, ``marca_id``.
    Devolve ``alteracoes`` (já validadas), ``ignoradas``, ``avisos`` e
    ``criterios``. Não modifica o perfil.
    """
    tipo = validar_tipo_peca(tipo_peca)
    material_u = str(material or "").strip().upper()
    bico_s = str(bico or "0.4").replace(",", ".").strip()
    regras = obter_regras()
    mudos = (regras.get("receitas") or {})
    base = {"tipo_peca": tipo, "alteracoes": [], "ignoradas": [], "avisos": [], "criterios": {}}
    if tipo == TIPO_PECA_PADRAO:
        base["criterios"] = {"auto": "comportamento v0.7.5 mantido"}
        return base
    rec = mudos.get(tipo)
    origem_rec = "regras do utilizador"
    if not isinstance(rec, dict):
        # Regras antigas ou editadas pelo utilizador podem não ter o bloco
        # ``receitas`` (foi acrescentado no Lote 2). Nesse caso usam-se as
        # receitas incluídas no pacote, em vez de dizer que não existe receita.
        try:
            from .regras import carregar_regras, regras_incluidas

            inclu = (regras_incluidas() or {}).get("receitas") or {}
            if isinstance(inclu.get(tipo), dict):
                rec = inclu.get(tipo)
                origem_rec = "regras incluídas (o teu regras.yaml não tinha receitas)"
        except Exception:
            rec = None
    if not isinstance(rec, dict):
        base["avisos"].append({
            "codigo": "receita-ausente", "nivel": "info",
            "mensagem": (f"Não há receita configurada para o tipo de peça {tipo}; "
                         "aplica-se o perfil oficial. As receitas incluídas também não "
                         "têm um bloco para este tipo."),
            "explicacao": explicacao_aviso("receita-chave-ignorada"),
        })
        return base
    m = _metricas_norm(metricas)
    cambios: list[dict] = []
    ignoradas: list[dict] = []
    avisos: list[dict] = []

    def add(chave, valor, *, rotulo=None):
        _adicionar(cambios, ignoradas, chave, valor, perfil, bico_s, metricas, tipo=tipo, regras=rec, rotulo=rotulo)

    # Altura de camada da receita (limitada pelo bico/perfil).
    camada = (rec.get("camada_mm") or {}).get(bico_s)
    if camada is not None:
        add("layer_height", camada)
    add("wall_loops", rec.get("paredes"))
    add("top_shell_layers", rec.get("topo"))
    add("bottom_shell_layers", rec.get("fundo"))
    if rec.get("preenchimento_pct") is not None:
        add("sparse_infill_density", rec.get("preenchimento_pct"))
    candidatos_padrao = list(rec.get("padrao_preenchimento") or [])
    padrao = _primeiro_enum(perfil, "sparse_infill_pattern", candidatos_padrao)
    if padrao:
        add("sparse_infill_pattern", padrao)
    elif candidatos_padrao:
        ignoradas.append({"chave": "sparse_infill_pattern",
                          "motivo": "nenhum padrão de preenchimento da receita é aceite por este perfil"})
    # Velocidades relativas ao oficial (nunca aumentam).
    oficial = perfil.get("oficial") if isinstance(perfil.get("oficial"), dict) else {}
    for chave, chave_pct in (
        ("outer_wall_speed", "velocidade_parede_externa_pct"),
        ("inner_wall_speed", "velocidade_parede_interna_pct"),
        ("initial_layer_speed", "velocidade_primeira_camada_pct"),
    ):
        pct = _num(rec.get(chave_pct))
        of = _num(oficial.get(chave))
        if pct is not None and of is not None and pct < 100:
            add(chave, round(of * pct / 100.0))
    # Costura (primeiro valor aceite pelo slicer).
    costura = _primeiro_enum(perfil, "seam_position", list(rec.get("costura") or []))
    if costura:
        add("seam_position", costura)
    elif rec.get("costura"):
        ignoradas.append({"chave": "seam_position",
                          "motivo": ("chave não existe no perfil oficial de destino"
                                     if "seam_position" not in oficial
                                     else "nenhum valor de costura da receita é aceite por este perfil")})
    # Arrefecimento alto em PLA/PLA+.
    if material_u in ("PLA", "PLA+") and rec.get("arrefecimento_pla_pct") is not None:
        for chave in ("fan_min_speed", "fan_max_speed"):
            if chave in oficial:
                add(chave, rec.get("arrefecimento_pla_pct"), rotulo=ROTULOS_CHAVE["arrefecimento"])
    # Brim apenas se a base for pequena (escultura) ou desligar nos outros tipos.
    brim_limite = _num(rec.get("brim_pct_base_max"))
    contacto = m.get("percentagem_contacto_mesa")
    base_pequena = contacto is not None and brim_limite is not None and contacto <= brim_limite
    if rec.get("brim_mm") is not None:
        if base_pequena:
            add("brim_width", rec.get("brim_mm"))
            bt = _primeiro_enum(perfil, "brim_type", ["auto_brim", "outer_only"])
            if bt:
                add("brim_type", bt)
        elif contacto is not None:
            if "brim_type" in oficial:
                add("brim_type", "no_brim")
            if "brim_width" in oficial:
                add("brim_width", 0)
        elif "brim_type" in oficial or "brim_width" in oficial:
            avisos.append({
                "codigo": "receita-brim-nao-confirmado", "nivel": "info",
                "mensagem": "Não foi possível medir a base da peça; o brim mantém o valor do perfil oficial.",
                "explicacao": explicacao_aviso("receita-chave-ignorada"),
            })
    elif brim_limite is not None:
        # Tipos sem brim por receita (caixa/funcional/articulada/vaso).
        if contacto is not None or tipo != "vaso":
            if "brim_type" in oficial and str(oficial.get("brim_type")) not in ("no_brim", ""):
                add("brim_type", "no_brim")
            if "brim_width" in oficial and _num(oficial.get("brim_width"), 0) != 0:
                add("brim_width", 0)
    # Pé de elefante (caixa e afins).
    if rec.get("pe_elefante_mm") is not None:
        if "elefant_foot_compensation" in oficial:
            add("elefant_foot_compensation", rec.get("pe_elefante_mm"))
    # Suportes e saliências.
    sal_pct = m.get("saliencias_pct")
    limiar_sup = _num(rec.get("suportes_saliências_pct"))
    if tipo == "articulada":
        _suportes(perfil, bico_s, metricas, cambios, ignoradas, tipo, rec, ligar=False)
        aviso_lim = _num(rec.get("saliencias_aviso_pct"))
        if sal_pct is not None and aviso_lim is not None and sal_pct > aviso_lim:
            avisos.append({
                "codigo": "articulada-saliências", "nivel": "aviso",
                "mensagem": "A peça articulada tem saliências elevadas. Os suportes ficam desligados para não colar as juntas móveis; confirma no slicer se a peça imprime sem apoio.",
                "explicacao": explicacao_aviso("articulada-saliências"),
            })
    elif tipo == "funcional":
        if sal_pct is not None and limiar_sup is not None and sal_pct > limiar_sup:
            _suportes(perfil, bico_s, metricas, cambios, ignoradas, tipo, rec, ligar=True)
        else:
            _suportes(perfil, bico_s, metricas, cambios, ignoradas, tipo, rec, ligar=False)
    elif tipo == "escultura":
        if sal_pct is not None and limiar_sup is not None:
            _suportes(perfil, bico_s, metricas, cambios, ignoradas, tipo, rec,
                      ligar=bool(sal_pct > limiar_sup))
        else:
            avisos.append({
                "codigo": "receita-suportes-nao-confirmado", "nivel": "info",
                "mensagem": "Não foi possível medir saliências; os suportes mantêm o valor do perfil oficial.",
                "explicacao": explicacao_aviso("receita-chave-ignorada"),
            })
    else:
        # caixa, vaso: suportes desligados quando possível.
        _suportes(perfil, bico_s, metricas, cambios, ignoradas, tipo, rec, ligar=False)
    # Vaso: elegibilidade do modo espiral.
    criterios = {
        "metricas_disponiveis": bool(m.get("disponivel")),
        "contacto_mesa_pct": contacto,
        "saliencias_pct": sal_pct,
        "altura_mm": m.get("altura_mm"),
        "paredes_p10_mm": m.get("paredes_p10_mm"),
        "paredes_disponivel": bool(m.get("paredes_disponivel")),
    }
    if tipo == "vaso":
        contacto_min = _num(rec.get("espiral_contacto_pct_base_min"), 12.0)
        sal_max = _num(rec.get("espiral_saliências_pct_max"), 0.1)
        altura_min = _num(rec.get("espiral_altura_min_mm"), 20.0)
        esp_max = _num(rec.get("espiral_espessura_max_mm"), 2.5)
        elegivel = (
            m.get("disponivel") is True
            and not m.get("malha_aberta")
            and (m.get("volume_mm3") or 0) > 0
            and m.get("altura_mm") is not None and m["altura_mm"] >= altura_min
            and contacto is not None and contacto >= contacto_min
            and sal_pct is not None and sal_pct <= sal_max
            and m.get("paredes_disponivel") is True
            and m.get("paredes_p10_mm") is not None and m["paredes_p10_mm"] <= esp_max
        )
        criterios["vaso_elegivel_espiral"] = bool(elegivel)
        if elegivel and "spiral_mode" in oficial:
            add("spiral_mode", "1")
            # Em espiral os suportes não são compatíveis (Anycubic/Orca rejeitam).
            _suportes(perfil, bico_s, metricas, cambios, ignoradas, tipo, rec, ligar=False)
        else:
            avisos.append({
                "codigo": "vaso-espiral-nao-confirmado", "nivel": "info",
                "mensagem": "O modo vaso (espiral) não foi ativado automaticamente: não foi possível confirmar com segurança a geometria ou o perfil. A receita usa paredes finas e 0% de preenchimento; confirma no slicer.",
                "explicacao": explicacao_aviso("vaso-espiral-nao-confirmado"),
            })
    # Notas para chaves ignoradas.
    for ig in ignoradas:
        avisos.append({
            "codigo": "receita-chave-ignorada", "nivel": "info",
            "mensagem": f"A receita {tipo} não aplicou {ig['chave']}: {ig['motivo']}.",
            "explicacao": explicacao_aviso("receita-chave-ignorada"),
        })
    base["alteracoes"] = cambios
    base["ignoradas"] = ignoradas
    base["avisos"] = avisos
    base["criterios"] = criterios
    base["origem_receita"] = origem_rec
    return base


def _aplicar_cambios_en_config(cfg: dict, cambios: list[dict]) -> list[dict]:
    """Aplica as alterações validadas a ``cfg`` (project_settings.config)."""
    aplicadas: list[dict] = []
    for c in cambios:
        chave = c["chave"]
        if chave not in cfg:
            continue
        valor = c["valor"]
        actual = cfg.get(chave)
        if valor is True:
            texto = "1"
        elif valor is False:
            texto = "0"
        elif chave == "sparse_infill_density":
            texto = f"{int(round(float(valor)))}%"
        elif isinstance(valor, float):
            texto = f"{valor:g}"
        else:
            texto = str(valor)
        if isinstance(actual, list):
            if all(str(x) == texto for x in actual):
                continue
            cfg[chave] = [texto] * max(1, len(actual))
        else:
            if _mesmo(actual, texto):
                continue
            cfg[chave] = texto
        aplicadas.append({
            **c,
            "de": _mostrar_valor(chave, actual),
            "para": _mostrar_valor(chave, valor),
            "explicacao": explicacao_para(chave, c.get("rotulo"), actual, valor, "regra_receita"),
        })
    return aplicadas


def aplicar_receita_em_config(cfg: dict, tipo_peca, objetivo, material, bico, perfil: dict,
                              metricas=None) -> dict:
    """Calcula e aplica a receita sobre um ``project_settings.config`` (3MF)."""
    res = calcular_receita(tipo_peca, objetivo, material, bico, perfil, metricas)
    aplicadas = _aplicar_cambios_en_config(cfg, res["alteracoes"])
    return {**res, "aplicadas": aplicadas}


def _linha_base(chave: str, rotulo: str, oficial, sugerido, unidade: str, *, motivo: str,
                explica: dict, valor_config, chaves=None) -> dict:
    alterado = not _mesmo(oficial, sugerido) if chave != "ventoinha" else str(oficial) != str(sugerido)
    return {
        "chave": chave, "rotulo": rotulo, "oficial": oficial, "sugerido": sugerido,
        "unidade": unidade, "alterado": alterado, "motivo": motivo,
        "origem": "regra_receita", "origem_uniforme": "regra_receita",
        "explicacao": explica, "valor_config": valor_config,
        **({"chaves": chaves} if chaves else {}),
    }


def aplicar_receita_em_linhas(linhas: list[dict], tipo_peca, objetivo, material, bico,
                              perfil: dict, metricas=None) -> dict:
    """Calcula a receita e atualiza as linhas da tabela STL.

    A linha mantém ``oficial`` (perfil) e recebe ``sugerido`` da receita. As
    chaves de calibração (temperaturas/fluxo/pressure advance) não são tocadas.
    """
    res = calcular_receita(tipo_peca, objetivo, material, bico, perfil, metricas)
    oficial = perfil.get("oficial") if isinstance(perfil.get("oficial"), dict) else {}
    por_chave = {ln.get("chave"): ln for ln in linhas}
    aplicadas: list[dict] = []
    vent = {}
    for c in res["alteracoes"]:
        chave = c["chave"]
        if chave in ("fan_min_speed", "fan_max_speed"):
            vent[chave] = c
            continue
        valor = c["valor"]
        line = por_chave.get(chave)
        if line is None:
            of_val = oficial.get(chave)
            rotulo = c.get("rotulo") or ROTULOS_CHAVE.get(chave, chave)
            of_disp = _mostrar_valor(chave, of_val)
            sug_disp = _mostrar_valor(chave, valor)
            line = _linha_base(
                chave, rotulo, of_disp, sug_disp, c.get("unidade", ""),
                motivo=f"{c['explicacao_base']['porque']} {c['explicacao_base']['compromisso']}".strip(),
                explica={}, valor_config=valor,
            )
            linhas.append(line)
            por_chave[chave] = line
        es_densidade = chave == "sparse_infill_density"
        of_display = line.get("oficial")
        nuevo_config = float(valor) if es_densidade else valor
        nuevo_display = _mostrar_valor(chave, valor)
        line["sugerido"] = nuevo_config
        line["alterado"] = not _mesmo(of_display, nuevo_display) if es_densidade else str(of_display) != str(nuevo_display)
        line["origem"] = "regra_receita"
        line["origem_uniforme"] = "regra_receita"
        line["valor_config"] = valor
        line["motivo"] = f"{c['explicacao_base']['porque']} {c['explicacao_base']['compromisso']}".strip()
        line["explicacao"] = explicacao_para(chave, c.get("rotulo"), of_display, nuevo_display
                                              if chave in ("enable_support", "spiral_mode", "seam_position",
                                                           "support_type", "brim_type") else valor,
                                              "regra_receita")
        line["explicacao"]["porque"] = c["explicacao_base"]["porque"]
        line["explicacao"]["compromisso"] = c["explicacao_base"]["compromisso"]
        if line["alterado"]:
            aplicadas.append({**line, "chave": chave})
    if vent:
        line = por_chave.get("ventoinha")
        vmin = vent.get("fan_min_speed", {}).get("valor")
        vmax = vent.get("fan_max_speed", {}).get("valor")
        if line is None:
            of_min = _num((oficial.get("fan_min_speed") or []), None)
            of_max = _num((oficial.get("fan_max_speed") or []), None)
            of_disp = f"{int(of_min) if of_min is not None else '—'}–{int(of_max) if of_max is not None else '—'}"
            line = {"chave": "ventoinha", "rotulo": "Ventoinha (mín.–máx.)", "oficial": of_disp,
                    "sugerido": of_disp, "unidade": "%", "alterado": False, "motivo": "",
                    "origem": "regra_receita", "origem_uniforme": "regra_receita"}
            linhas.append(line)
            por_chave["ventoinha"] = line
        sug = f"{int(vmin) if vmin is not None else _num((oficial.get('fan_min_speed') or []), 0)}–{int(vmax) if vmax is not None else _num((oficial.get('fan_max_speed') or []), 0)}"
        line["sugerido"] = sug
        line["alterado"] = str(line.get("oficial")) != str(sug)
        line["origem"] = "regra_receita"
        line["origem_uniforme"] = "regra_receita"
        line["chaves"] = ["fan_min_speed", "fan_max_speed"]
        line["valor_config"] = {"fan_min_speed": vmin, "fan_max_speed": vmax}
        base_exp = EXPLICACOES["arrefecimento"]
        line["motivo"] = f"{base_exp['porque']} {base_exp['compromisso']}".strip()
        line["explicacao"] = explicacao_para("ventoinha", "Ventoinha (mín.–máx.)", line.get("oficial"), sug, "regra_receita")
        line["explicacao"]["porque"] = base_exp["porque"]
        line["explicacao"]["compromisso"] = base_exp["compromisso"]
        if line["alterado"]:
            aplicadas.append(line)
    return {**res, "linhas": linhas, "aplicadas": aplicadas}

def _anotar_item(item: dict, origem: str, *, chave=None, de=None, para=None, removida=False, adicionada=False):
    if not isinstance(item, dict):
        return
    ch = chave if chave is not None else item.get("chave")
    origem = origem if origem in ORIGENS else "perfil_oficial"
    item["origem"] = origem
    item["origem_uniforme"] = origem
    rotulo = item.get("rotulo")
    if removida:
        o_que = f"{rotulo or ch}: removida (antes: {_mostrar_valor(ch, item.get('valor_anterior'))})"
        base = EXPLICACOES_GENERICAS[origem]
        item["explicacao"] = {"o_que": o_que, "porque": base["porque"], "compromisso": base["compromisso"]}
    elif adicionada:
        o_que = f"{rotulo or ch}: {_mostrar_valor(ch, item.get('valor'))}"
        base = EXPLICACOES_GENERICAS[origem]
        item["explicacao"] = {"o_que": o_que, "porque": base["porque"], "compromisso": base["compromisso"]}
    else:
        item["explicacao"] = explicacao_para(ch, rotulo, de if de is not None else item.get("de"),
                                             para if para is not None else item.get("para"), origem)


def _anotar_resumos(item: dict, lista: str) -> None:
    """Acrescenta resumos legíveis dos valores longos sem mudar os dados brutos."""
    if not isinstance(item, dict):
        return
    chave = item.get("chave")
    if lista == "removidas":
        valor = item.get("valor_anterior")
        res = resumir_valor(chave, valor)
        if res.get("longo"):
            item["resumo_de"] = res["resumo"]
            item["completo_de"] = res["completo"]
            item["valor_longo"] = True
            item["campo_longo"] = "valor_anterior"
    elif lista == "adicionadas":
        valor = item.get("valor")
        res = resumir_valor(chave, valor)
        if res.get("longo"):
            item["resumo_para"] = res["resumo"]
            item["completo_para"] = res["completo"]
            item["valor_longo"] = True
            item["campo_longo"] = "valor"
    else:
        para = item.get("para")
        res = resumir_valor(chave, para)
        if res.get("longo"):
            item["resumo_para"] = res["resumo"]
            item["completo_para"] = res["completo"]
            item["valor_longo"] = True
            item["campo_longo"] = "para"
        de = item.get("de")
        if de is not None and item.get("valor_longo"):
            res_de = resumir_valor(chave, de)
            if res_de.get("longo"):
                item["resumo_de"] = res_de["resumo"]
                item["completo_de"] = res_de["completo"]
    if not item.get("valor_longo"):
        return
    if resumir_valor(chave, item.get("para", item.get("valor", item.get("valor_anterior")))).get("tabela_interna"):
        item["rotulo"] = rotulo_tabela_interna(chave)
        item["tabela_interna"] = True
        exp = dict(item.get("explicacao") or {})
        exp["o_que"] = rotulo_tabela_interna(chave)
        exp["porque"] = ("É uma tabela técnica do perfil oficial; fica guardada como está e "
                         "não é preciso mexer nela.")
        item["explicacao"] = exp
        item["motivo"] = motivo_tabela_interna(chave)
    else:
        exp = dict(item.get("explicacao") or {})
        resumo = item.get("resumo_para") or item.get("resumo_de")
        if resumo:
            exp["o_que"] = str(resumo)
        item["explicacao"] = exp
        if isinstance(item.get("motivo"), str):
            item["motivo"] = _motivo_simples(chave, item["motivo"])


def _motivo_simples(chave, motivo: str) -> str:
    """Nunca repete valores numéricos; mantém a origem e uma frase simples."""
    m = str(motivo or "").strip()
    if len(m) > 200 and any(ch.isdigit() for ch in m):
        return ("Valor muito longo do perfil oficial; o integral fica no controlo "
                "recolhido para quem quiser inspecionar.")
    return m


def anotar_diff(diff: dict, origens: dict | None = None, padrao: str = "perfil_oficial") -> dict:
    """Aplica origem uniforme e explicação educativa a todas as listas do diff."""
    origens = origens or {}
    if not isinstance(diff, dict):
        return diff

    def origem_de(item):
        ch = item.get("chave")
        o = origens.get(ch) or item.get("origem")
        if o in ORIGENS:
            return o
        return padrao if padrao in ORIGENS else "perfil_oficial"

    for lista, kwargs in (("alteracoes", {}), ("adicionadas", {"adicionada": True}), ("removidas", {"removida": True})):
        for item in diff.get(lista) or []:
            _anotar_item(item, origem_de(item), **kwargs)
            _anotar_resumos(item, lista)
    for item in diff.get("mantidas") or []:
        if isinstance(item, dict):
            o = origem_de(item)
            item["origem"] = o
            item["origem_uniforme"] = o
    return diff
