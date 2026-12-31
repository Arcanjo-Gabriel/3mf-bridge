"""Definições iniciais para STL a partir dos perfis oficiais instalados.

Um STL não traz bico, material nem processo. Quando o utilizador escolhe o
bico e indica o material num slot, este módulo lê os perfis oficiais da
impressora Anycubic selecionada que estão no Slicer Next, resolve a herança
através da ponte e propõe uma base com ajustes conservadores para uma divisão a
~17 °C.

Os limites e ajustes por objetivo vêm de ``dados/regras.yaml``. Uma
calibração aceite do utilizador pode substituir valores do perfil oficial,
mas o oficial nunca é apagado e cada conflito fica visível no plano. Nada
aqui é aplicado ao Slicer nem ao ficheiro.
"""

from __future__ import annotations

from datetime import date

from .calibracoes import aplicar_em_linhas, estado_calibracao_slot
from .dominio import BED_KEYS as _BED_KEYS, BICOS, MATERIAIS
from .erros import ErroPreparacao
from .impressoras import (
    IMPRESSORA_PADRAO, base_slicer as _base_impressora, maquina_para, suporta as _suporta,
    marca_id as _marca_id, info_marca as _info_marca, ajustes_locais_ativos as _ajustes_locais_ativos,
    perfis_para as _perfis_para, perfil_base_calibracao as _perfil_base_calibracao,
)
from .regras import obter_regras
from .tipos_peca import validar_nota_utilizador, validar_tipo_peca


_KEYS_PROCESSO = [
    "layer_height", "initial_layer_print_height", "wall_loops", "top_shell_layers", "bottom_shell_layers",
    "sparse_infill_density", "sparse_infill_pattern", "outer_wall_speed", "inner_wall_speed",
    "initial_layer_speed", "brim_type", "brim_width", "enable_support", "support_type",
    "seam_position", "elefant_foot_compensation", "spiral_mode", "ironing_type",
]
_KEYS_FILAMENTO = [
    "nozzle_temperature", "nozzle_temperature_initial_layer", "nozzle_temperature_range_low",
    "nozzle_temperature_range_high", "textured_plate_temp", "textured_plate_temp_initial_layer",
    "hot_plate_temp", "hot_plate_temp_initial_layer", "cool_plate_temp", "cool_plate_temp_initial_layer",
    "eng_plate_temp", "eng_plate_temp_initial_layer", "textured_cool_plate_temp",
    "textured_cool_plate_temp_initial_layer", "supertack_plate_temp", "supertack_plate_temp_initial_layer",
    "filament_max_volumetric_speed", "filament_flow_ratio", "pressure_advance",
    "filament_type", "fan_min_speed", "fan_max_speed",
]
_KEYS_MAQUINA = ["min_layer_height", "max_layer_height", "nozzle_diameter", "printable_height", "curr_bed_type"]

PASSOS_PLA_PLUS_025 = [
    "No Slicer Next, escolhe a impressora {maquina}.",
    "Aba Filamento: escolhe um perfil oficial de 0.25 mm apenas como base e guarda uma cópia com um nome teu, por exemplo «PLA+ [fabricante] 0.25 calibrado». Não uses o perfil oficial como se já fosse PLA+.",
    "No menu Calibração, escolhe Calibração de Temperatura, seleciona esse perfil e o bico 0.25 mm, imprime a torre e guarda no teu perfil a temperatura com melhor aspeto e ligação.",
    "Com a temperatura escolhida, abre Calibração → Calibração de Fluxo (flow rate), imprime o teste e guarda o flow ratio no mesmo perfil.",
    "Se vires subextrusão em velocidade, usa Calibração → Calibração de fluxo volumétrico máximo e baixa o fluxo máximo para o valor estável. Guarda o perfil.",
    "Estas calibrações são iniciadas por ti no Slicer Next e imprimem na tua impressora; o pacote não as inicia. Regista no cartão «Calibrações por bobina» a temperatura, o flow ratio, o fluxo máximo e o pressure advance medidos, com fonte/data, e confirma a aceitação. Só então Propor/Aplicar usa uma base PLA 0.25 com o teu PLA+ calibrado.",
]

PASSOS_PETG_025 = [
    "No Slicer Next, escolhe a impressora {maquina} e um perfil oficial PETG 0.25 apenas como base; guarda uma cópia com um nome teu.",
    "O perfil oficial PETG 0.25 instalado indica temperaturas de bico abaixo da faixa oficial do PETG. Não uses esse perfil como está: faz a torre de temperatura e escolhe uma temperatura dentro da faixa do fabricante (ou atualiza o perfil no Slicer).",
    "Corre a calibração de fluxo (flow ratio) e, se houver subextrusão em velocidade, a de fluxo volumétrico máximo; guarda os valores medidos no teu perfil.",
    "Regista no cartão «Calibrações por bobina» a marca e a cor da bobina, a temperatura normal e da 1.ª camada, flow ratio, fluxo máximo, pressure advance, fonte e data, e aceita explicitamente. Só então Propor/Aplicar usa o PETG 0.25 calibrado.",
]


def _bloqueio_025(bico: str, usos: list[dict], impressora: str | None = None) -> list[dict]:
    """Bloqueia PLA+ e PETG a 0.25 sem calibração aceite ligada à bobina atual."""
    if bico != "0.25":
        return []
    maquina = maquina_para(impressora, bico)
    passos = [linha.format(maquina=maquina) for linha in PASSOS_PLA_PLUS_025]
    passos_petg = [linha.format(maquina=maquina) for linha in PASSOS_PETG_025]
    saida: list[dict] = []
    for material, codigo, titulo, guia in (
        ("PLA+", "plaper-025-bloqueado", "PLA+ com bico 0.25 mm — Aplicar bloqueado", passos),
        ("PETG", "petg-025-bloqueado", "PETG com bico 0.25 mm — Aplicar bloqueado", passos_petg),
    ):
        alvos = [u for u in usos if str(u.get("material", "")).strip().upper() == material]
        if not alvos:
            continue
        pendentes = []
        for u in alvos:
            estado = estado_calibracao_slot(
                {"indice": u.get("slot"), "marca": u.get("marca", ""), "cor": u.get("cor", ""), "nome": u.get("nome", "")},
                material, bico,
                impressora=impressora,
            )
            if estado.get("estado") != "ativa":
                pendentes.append((u, estado))
        if not pendentes:
            continue
        detalhe_bobina = ""
        if any(e.get("estado") == "bobina-alterada" for _, e in pendentes):
            detalhe_bobina = (
                " Há uma calibração guardada, mas está ligada a outra bobina (marca/cor). "
                "Confirma a mudança de bobina no cartão «Calibrações por bobina» antes de a usar."
            )
        if material == "PLA+":
            mensagem = (
                "Não existe perfil oficial PLA+ para o bico 0.25 mm nos perfis instalados do Slicer Next. "
                "Analisar e Propor continuam disponíveis, mas Aplicar fica bloqueado até guardares uma calibração aceite "
                "deste slot, ligada à bobina atual (marca e cor), com temperatura, flow ratio, fluxo máximo, pressure advance, fonte e data."
            )
        else:
            mensagem = (
                "O perfil oficial PETG 0.25 instalado tem temperaturas contraditórias face à faixa oficial do filamento. "
                "Aplicar fica bloqueado até guardares uma calibração aceite deste slot, ligada à bobina atual (marca e cor), "
                "com temperatura normal e da 1.ª camada, flow ratio, fluxo máximo, pressure advance, fonte e data."
            )
        saida.append({
            "codigo": codigo, "titulo": titulo, "mensagem": mensagem + detalhe_bobina,
            "passos_desbloqueio": guia,
            "slots": [u.get("slot") for u, _ in pendentes],
        })
    return saida


def bloqueios_025_por_usos(bico: str, usos: list[dict], impressora: str | None = None) -> list[dict]:
    """API pública para o plano: usos = slot/material/marca/cor efetivamente usados."""
    return _bloqueio_025(str(bico).replace(",", "."), usos, impressora)


def _primeiro(v):
    if isinstance(v, list):
        return v[0] if v else ""
    return v


def _num(v, padrao=None):
    try:
        return float(_primeiro(v))
    except (TypeError, ValueError):
        return padrao


def _texto(v) -> str:
    x = _primeiro(v)
    return "" if x is None else str(x)


def _pct(v) -> float | None:
    s = _texto(v).strip().rstrip("%")
    try:
        return float(s)
    except ValueError:
        return None


def _linha(chave, rotulo, oficial, unidade, sugerido=None, motivo="", tipo="oficial", origem=None):
    return {
        "chave": chave, "rotulo": rotulo, "oficial": oficial,
        "sugerido": oficial if sugerido is None else sugerido,
        "unidade": unidade, "alterado": sugerido is not None and sugerido != oficial,
        "motivo": motivo,
        "origem": origem or ("estimativa" if sugerido is not None and sugerido != oficial else tipo),
    }


def bloqueios_pla_plus_025(bico: str, slots: list[dict], calibracoes: list[dict] | None = None,
                          impressora: str | None = None) -> list[dict]:
    """Bloqueia PLA+ 0.25 sem uma calibração aceite para o slot usado.

    Se a lista de calibrações não for fornecida, é lido o ficheiro de
    calibrações do pacote. Uma calibração de outro slot, material ou bico
    nunca desbloqueia este caso.
    """
    if bico != "0.25":
        return []
    slots_pla_plus = [s for s in slots if str(s.get("material", "")).strip().upper() == "PLA+"]
    if not slots_pla_plus:
        return []
    if calibracoes is not None:
        aceites = {(int(c["slot"]), c["material"], c["bico_mm"]) for c in calibracoes if c.get("aceite") is True}
        por_slot = {int(s.get("indice", i)) for i, s in enumerate(slots_pla_plus, 1)}
        if por_slot and all((slot, "PLA+", "0.25") in aceites for slot in por_slot):
            return []
        devolver = []
    usos = [{"slot": s.get("indice", i), "material": "PLA+", "marca": s.get("marca", ""), "cor": s.get("cor", ""), "nome": s.get("nome", "")}
            for i, s in enumerate(slots_pla_plus, 1)]
    return _bloqueio_025("0.25", usos, impressora)


def _material_do_stl(slots_norm: list[dict]) -> tuple[str, int] | tuple[None, None]:
    for i, s in enumerate(slots_norm, 1):
        m = str(s.get("material", "")).strip().upper()
        if m in MATERIAIS:
            return m, int(s.get("indice", i))
    return None, None


def _nao_disponivel(bico: str, objetivo: str, motivo: str, codigo: str, **extra) -> dict:
    return {
        "disponivel": False, "tipo": "stl", "bico_mm": bico, "objetivo": objetivo,
        "ambiente_referencia": "Divisão não aquecida, cerca de 17 °C; bobinas de plástico; PLA já falhou uma vez (spaghetti).",
        "motivo": motivo, "codigo": codigo,
        **extra,
    }


def recommend_stl(bico: str, objetivo: str, slots: list[dict], perfil_dir: str | None = None,
                  impressora: str | None = None, tipo_peca: str | None = None,
                  nota_utilizador: str | None = None, metricas: dict | None = None) -> dict:
    from ponte_slicer import cli as slicer_cli

    regras = obter_regras()
    objetivos = regras["stl"]["objetivos"]
    ajustes = regras["stl"]["ajustes"]
    tipo_peca = validar_tipo_peca(tipo_peca)
    nota_utilizador = validar_nota_utilizador(nota_utilizador)
    bico = str(bico or "0.4").replace(",", ".")
    objetivo = str(objetivo or "funcional")
    base_imp = _base_impressora(impressora) or IMPRESSORA_PADRAO
    marca_id = _marca_id(base_imp)
    marca = _info_marca(marca_id)
    aplicar_ajustes = _ajustes_locais_ativos(base_imp)
    slicer_curto = "Slicer Next" if marca_id == "anycubic" else marca["slicer"]
    if bico not in BICOS:
        return _nao_disponivel(bico, objetivo, "Escolhe um bico de 0.25, 0.4 ou 0.6 mm para obter a recomendação.", "bico-invalido")
    if objetivo not in objetivos:
        return _nao_disponivel(bico, objetivo, "Objetivo desconhecido; escolhe um dos objetivos configurados nas regras.", "objetivo-invalido")
    if not _suporta(base_imp, bico):
        return _nao_disponivel(bico, objetivo,
                               f"A impressora {base_imp} não tem perfis oficiais completos para o bico {bico} mm nos objetivos/materiais suportados. Escolhe outro bico ou outra impressora em Avançado > Máquina.",
                               "impressora-sem-perfil", impressora=base_imp)
    material, slot_n = _material_do_stl(slots)
    if not material:
        return _nao_disponivel(
            bico, objetivo,
            "O STL não traz material. Preenche o campo Material de pelo menos um slot da ACE (PLA, PLA+ ou PETG). A recomendação usa o primeiro slot com material preenchido; o bico vem do seletor acima.",
            "material-em-falta",
        )
    slot_obj = next((s for s in slots if int(s.get("indice", 0)) == int(slot_n)), None)
    estado_cal = estado_calibracao_slot(slot_obj, material, bico, impressora=base_imp) if slot_obj else {"estado": "nenhuma"}
    calibracao = estado_cal.get("calibracao") if estado_cal.get("estado") == "ativa" else None
    if material in ("PLA+", "PETG") and bico == "0.25":
        usos = [{"slot": slot_n, "material": material, "marca": (slot_obj or {}).get("marca", ""),
                 "cor": (slot_obj or {}).get("cor", ""), "nome": (slot_obj or {}).get("nome", "")}]
        bloqueios = bloqueios_025_por_usos(bico, usos, impressora=base_imp)
        if bloqueios:
            b = bloqueios[0]
            avisos_bloqueio = []
            if estado_cal.get("estado") == "bobina-alterada":
                avisos_bloqueio.append({
                    "codigo": "calibracao-bobina-alterada", "nivel": "aviso",
                    "mensagem": estado_cal.get("mensagem", "A calibração guardada pertence a outra bobina."),
                })
            return _nao_disponivel(
                bico, objetivo, b["mensagem"], b["codigo"], material=material, slot_material=slot_n,
                passos_desbloqueio=b["passos_desbloqueio"], calibracao=None,
                estado_calibracao=estado_cal.get("estado"),
                avisos=avisos_bloqueio,
            )
    camada = f"{objetivos[objetivo]['camadas'][bico]:.2f}"
    try:
        nomes = _perfis_para(base_imp, bico, material, camada)
    except LookupError as e:
        return _nao_disponivel(
            bico, objetivo, f"Não foi possível encontrar os perfis oficiais desta impressora: {e}",
            "perfis-indisponiveis", material=material, slot_material=slot_n,
        )
    # PLA+ 0.25 não tem perfil próprio na Anycubic: parte do PLA oficial 0.25
    # e usa a calibração aceite para os valores medidos. O caso é mostrado na fonte.
    machine, proceso, filamento = nomes["maquina"], nomes["processo"], nomes["filamento"]
    base_material = nomes.get("material_base") or material
    try:
        lote = slicer_cli.consultar_lote([
            {"kind": "machine", "name": machine, "keys": _KEYS_MAQUINA},
            {"kind": "process", "name": proceso, "printer": machine, "keys": _KEYS_PROCESSO},
            {"kind": "filament", "name": filamento, "printer": machine, "keys": _KEYS_FILAMENTO},
        ], perfil_dir, marca=marca_id)
    except ErroPreparacao as e:
        return _nao_disponivel(bico, objetivo, f"Não foi possível ler os perfis oficiais instalados: {e.mensagem}", "perfis-indisponiveis", material=material, slot_material=slot_n)
    maq, proc, fil = lote["resultados"]
    if not isinstance(proc, dict) or not isinstance(fil, dict):
        return _nao_disponivel(bico, objetivo, "A leitura dos perfis oficiais devolveu uma resposta inesperada; nada foi aplicado.", "perfis-indisponiveis", material=material, slot_material=slot_n)
    avisos: list[dict] = []
    if marca_id == "bambu":
        avisos.append({
            "codigo": "impressora-nao-padrao", "nivel": "info",
            "mensagem": f"Impressora selecionada: {base_imp}. Os perfis oficiais são do Bambu Studio instalado; os ajustes locais das regras (mesa +5 °C, brim mínimo e teto de fluxo) foram desenhados para a Anycubic Kobra S1 Max e não são aplicados à Bambu. Confirma no Bambu Studio e usa calibrações aceites por bobina.",
        })
    elif base_imp != IMPRESSORA_PADRAO:
        avisos.append({
            "codigo": "impressora-nao-padrao", "nivel": "info",
            "mensagem": f"Impressora selecionada: {base_imp}. Os perfis oficiais são desta impressora; os ajustes das regras (mesa +5 °C, brim, teto de fluxo) foram pensados para a Kobra S1 Max e as calibrações só são aplicadas se foram guardadas para esta impressora. Confirma no {slicer_curto}.",
        })
    if estado_cal.get("estado") == "bobina-alterada":
        avisos.append({
            "codigo": "calibracao-bobina-alterada", "nivel": "aviso",
            "mensagem": estado_cal.get("mensagem", "A calibração guardada pertence a outra bobina."),
        })
    revisar: set[str] = set()
    # Ler valores oficiais e convertê-los para tipos simples.
    temp = _num(fil.get("nozzle_temperature"))
    temp0 = _num(fil.get("nozzle_temperature_initial_layer"))
    tmin = _num(fil.get("nozzle_temperature_range_low"))
    tmax = _num(fil.get("nozzle_temperature_range_high"))
    bed_type = _texto(proc.get("curr_bed_type")) or _texto(maq.get("curr_bed_type")) or "Textured PEI Plate"
    bed_key = _BED_KEYS.get(bed_type, "textured_plate_temp")
    bed = _num(fil.get(bed_key))
    if bed is None and bed_key != "textured_plate_temp":
        bed_type, bed_key = "Textured PEI Plate", "textured_plate_temp"
        bed = _num(fil.get(bed_key))
    bed0 = _num(fil.get(bed_key + "_initial_layer"), bed)
    flow_max = _num(fil.get("filament_max_volumetric_speed"))
    flow_ratio = _num(fil.get("filament_flow_ratio"))
    pressure_advance = _num(fil.get("pressure_advance"))
    layer = _num(proc.get("layer_height"))
    layer0 = _num(proc.get("initial_layer_print_height"))
    walls = _num(proc.get("wall_loops"))
    top = _num(proc.get("top_shell_layers"))
    bottom = _num(proc.get("bottom_shell_layers"))
    infill = _pct(proc.get("sparse_infill_density"))
    infill_pat = _texto(proc.get("sparse_infill_pattern"))
    outer = _num(proc.get("outer_wall_speed"))
    inner = _num(proc.get("inner_wall_speed"))
    first_speed = _num(proc.get("initial_layer_speed"))
    brim = _texto(proc.get("brim_type"))
    brim_w = _num(proc.get("brim_width"))
    support = _texto(proc.get("enable_support"))
    support_type = _texto(proc.get("support_type"))
    fan_min = _num(fil.get("fan_min_speed"))
    fan_max = _num(fil.get("fan_max_speed"))

    linhas: list[dict] = []
    if temp is not None:
        linhas.append(_linha("nozzle_temperature", "Bico — temperatura normal", temp, "°C"))
    if temp0 is not None:
        linhas.append(_linha("nozzle_temperature_initial_layer", "Bico — 1.ª camada", temp0, "°C"))
    if bed is not None:
        rotulo_mesa = "Mesa — placa texturizada" if bed_key == "textured_plate_temp" else f"Mesa — {bed_type}"
        if aplicar_ajustes:
            # A mesa é o único valor oficial que se adapta ao ambiente frio, e só como proposta.
            bed_sug = min(bed + ajustes["acrescimo_mesa_c"], ajustes["mesa_maxima_c"])
            motivo_mesa = (f"Ambiente referido ~17 °C, sem aquecimento: +{ajustes['acrescimo_mesa_c']:g} °C na mesa é uma margem conservadora de aderência (regras.yaml). "
                           "É uma estimativa, não um valor oficial; confirma a placa selecionada e o limite da máquina no Slicer.")
            linhas.append(_linha(bed_key, rotulo_mesa, bed, "°C", bed_sug if bed_sug > bed else None, motivo_mesa))
        else:
            linhas.append(_linha(
                bed_key, rotulo_mesa, bed, "°C",
                motivo=f"Valor oficial do perfil para a placa {bed_type}; não foi aplicado o ajuste local de mesa de outra marca. Confirma no {slicer_curto}.",
            ))
    if flow_max is not None:
        if aplicar_ajustes:
            teto = ajustes["teto_fluxo_mm3_s"].get(material, flow_max)
            flow_sug = min(flow_max, teto)
            motivo = (f"Teto conservador de {teto:g} mm³/s para o primeiro teste em 17 °C (regras.yaml); o oficial é {flow_max:g}. "
                      "Não é um valor oficial nem ótimo: sobe depois com calibração de fluxo máximo.")
            linhas.append(_linha("filament_max_volumetric_speed", "Fluxo máximo", flow_max, "mm³/s", flow_sug if flow_sug < flow_max else None,
                                 motivo if flow_sug < flow_max else "O oficial já fica abaixo do teto conservador; mantém-se."))
        else:
            linhas.append(_linha(
                "filament_max_volumetric_speed", "Fluxo máximo", flow_max, "mm³/s",
                motivo="Valor oficial do perfil de filamento; não foi aplicado o teto conservador das regras locais (desenhadas para a S1 Max). Afina por bobina com calibração.",
            ))
    if flow_ratio is not None:
        linhas.append(_linha("filament_flow_ratio", "Flow ratio", flow_ratio, "×",
                             motivo="Valor oficial do perfil de filamento; afina por bobina com a calibração de fluxo. Não foi alterado."))
    if pressure_advance is not None:
        linhas.append(_linha("pressure_advance", "Pressure advance", pressure_advance, "×",
                             motivo="Valor oficial do perfil de filamento; só uma calibração aceite do utilizador o substitui."))
    if layer is not None:
        linhas.append(_linha("layer_height", "Altura de camada", layer, "mm"))
    if layer0 is not None:
        linhas.append(_linha("initial_layer_print_height", "Altura da 1.ª camada", layer0, "mm"))

    obj = objetivos[objetivo]
    if walls is not None:
        alvo = obj.get("paredes_min")
        alvo = int(alvo) if alvo is not None else None
        apl = max(int(walls), alvo) if alvo else int(walls)
        linhas.append(_linha("wall_loops", "Paredes", int(walls), "", apl if apl > int(walls) else None,
                             f"Objetivo {obj['rotulo']}: pelo menos {alvo} paredes (regras.yaml). Sugestão de engenharia, não é valor oficial; custa mais tempo e material." if alvo and apl > int(walls) else ""))
    if top is not None:
        alvo = obj.get("camadas_superiores_min")
        alvo = int(alvo) if alvo is not None else None
        apl = max(int(top), alvo) if alvo else int(top)
        linhas.append(_linha("top_shell_layers", "Camadas superiores", int(top), "", apl if apl > int(top) else None,
                             f"Objetivo {obj['rotulo']}: pelo menos {alvo} camadas superiores (regras.yaml). Sugestão de engenharia." if alvo and apl > int(top) else ""))
    if bottom is not None:
        alvo = obj.get("camadas_inferiores_min")
        alvo = int(alvo) if alvo is not None else None
        apl = max(int(bottom), alvo) if alvo else int(bottom)
        linhas.append(_linha("bottom_shell_layers", "Camadas inferiores", int(bottom), "", apl if apl > int(bottom) else None,
                             f"Objetivo {obj['rotulo']}: pelo menos {alvo} camadas inferiores (regras.yaml). Sugestão de engenharia." if alvo and apl > int(bottom) else ""))
    if infill is not None:
        alvo = obj.get("preenchimento_min_pct")
        alvo = float(alvo) if alvo is not None else None
        inf_sug = max(infill, alvo) if alvo else infill
        linhas.append(_linha("sparse_infill_density", "Preenchimento", infill, "%", inf_sug if inf_sug > infill else None,
                             f"Objetivo {obj['rotulo']}: pelo menos {alvo:g}% em vez de {infill:g}% para mais rigidez (regras.yaml). Sugestão de engenharia; aumenta tempo e consumo." if alvo and inf_sug > infill else ""))
    if infill_pat:
        linhas.append(_linha("sparse_infill_pattern", "Padrão de preenchimento", infill_pat, ""))
    if outer is not None:
        linhas.append(_linha("outer_wall_speed", "Velocidade da parede exterior", outer, "mm/s"))
    if inner is not None:
        linhas.append(_linha("inner_wall_speed", "Velocidade da parede interior", inner, "mm/s"))
    if first_speed is not None:
        linhas.append(_linha("initial_layer_speed", "Velocidade da 1.ª camada", first_speed, "mm/s"))
    if fan_min is not None and fan_max is not None:
        linhas.append(_linha("ventoinha", "Ventoinha (mín.–máx.)", f"{fan_min:g}–{fan_max:g}", "%",
                             motivo="Valores oficiais do perfil de filamento; não foram alterados sem um teste de arrefecimento."))
    if brim_w is not None:
        if aplicar_ajustes:
            bw_sug = max(brim_w, ajustes["brim_minimo_mm"])
            linhas.append(_linha("brim_width", "Largura do brim", brim_w, "mm", bw_sug if bw_sug > brim_w else None,
                                 f"Regras locais: brim mínimo de {ajustes['brim_minimo_mm']:g} mm no primeiro teste em 17 °C (regras.yaml). Estimativa; mantém o tipo de brim oficial e testa numa peça pequena." if bw_sug > brim_w else ""))
        else:
            linhas.append(_linha(
                "brim_width", "Largura do brim", brim_w, "mm",
                motivo="Valor oficial do perfil de processo; não foi aplicado o brim mínimo das regras locais (desenhadas para a S1 Max).",
            ))
    if brim:
        linhas.append(_linha("brim_type", "Tipo de brim", "Automático (auto_brim)" if brim == "auto_brim" else brim, ""))
    if support:
        linhas.append(_linha("enable_support", "Suportes", "Ligados" if support in ("1", "true", "True") else "Desligados", "",
                             motivo=f"O perfil oficial Standard usa suportes {'ligados' if support in ('1', 'true', 'True') else 'desligados'} ({support_type or 'tipo não indicado'}). A análise do STL não decide suportes pela forma; ativa-os no Slicer se houver balanços."))

    # Coerência do perfil oficial: não esconder uma contradição do Slicer.
    if temp is not None and tmin is not None and tmax is not None and not (tmin <= temp <= tmax):
        revisar.update({"nozzle_temperature", "nozzle_temperature_initial_layer"})
        if temp0 is not None:
            temperaturas = f"bico {temp:g}/{temp0:g} °C (normal/1.ª camada)"
        else:
            temperaturas = f"bico {temp:g} °C (normal; 1.ª camada não declarada)"
        avisos.append({
            "codigo": "perfil-oficial-inconsistente", "nivel": "aviso",
            "mensagem": f"O perfil oficial {filamento} instalado indica {temperaturas}, mas a própria faixa oficial do filamento é {tmin:g}–{tmax:g} °C. Não escolhas a temperatura às cegas: atualiza/confirma o perfil no {slicer_curto} ou faz a torre de temperatura.",
        })
    if revisar:
        for ln in linhas:
            if ln["chave"] in revisar:
                ln["revisar"] = True
                ln["motivo"] = "Perfil oficial instalado contradiz a faixa oficial do filamento; confirmar antes de usar."

    # Lote 2: receita determinística por tipo de peça (STL). Só atua fora de
    # "auto"; limita-se ao perfil oficial e nunca toca valores de calibração.
    receita_info: dict | None = None
    if tipo_peca != "auto":
        from .receitas import aplicar_receita_em_linhas

        perfil = {
            "oficial": {k: proc.get(k) for k in _KEYS_PROCESSO if k in proc},
            "maquina": {k: maq.get(k) for k in _KEYS_MAQUINA if k in maq},
            "marca_id": marca_id,
        }
        rec2 = aplicar_receita_em_linhas(linhas, tipo_peca, objetivo, material, bico, perfil,
                                         metricas if isinstance(metricas, dict) else None)
        linhas = rec2["linhas"]
        receita_info = {
            "tipo_peca": tipo_peca,
            "alteracoes": rec2["aplicadas"],
            "ignoradas": rec2["ignoradas"],
            "criterios": rec2["criterios"],
        }
        avisos.extend(rec2["avisos"])

    conflitos_calibracao: list[dict] = []
    if calibracao:
        referencia_cal = str(calibracao.get("origem") or "medicao") == "referencia_oficial"
        if "pressure_advance" in calibracao and not any(ln.get("chave") == "pressure_advance" for ln in linhas):
            linhas.append(_linha(
                "pressure_advance", "Pressure advance", None, "×", calibracao["pressure_advance"],
                motivo=(
                    "Referência oficial aceite do utilizador; o perfil não declara pressure advance."
                    if referencia_cal
                    else "Medição aceite do utilizador; o perfil oficial não declara pressure advance."
                ),
            ))
        linhas, conflitos_calibracao = aplicar_em_linhas(linhas, calibracao)
        if calibracao["material"] == "PLA+" and calibracao["bico_mm"] == "0.25":
            avisos.append({
                "codigo": "plaper-025-calibrado", "nivel": "info",
                "mensagem": (
                    "PLA+ 0.25 mm desbloqueado por uma referência oficial aceite deste slot; a base oficial é PLA 0.25 e os valores vêm do perfil oficial de referência. Confirma o resultado no Slicer antes de imprimir."
                    if referencia_cal
                    else "PLA+ 0.25 mm desbloqueado por uma calibração aceite deste slot; a base oficial é PLA 0.25 e os valores medidos são os da tua calibração. Confirma o resultado no Slicer antes de imprimir."
                ),
            })
        if conflitos_calibracao:
            detalhes = "; ".join(f"{c['rotulo']}: oficial {c['oficial']} → calibração {c['calibracao']}" for c in conflitos_calibracao)
            avisos.append({
                "codigo": "calibracao-difere-do-oficial", "nivel": "aviso",
                "mensagem": (
                    f"A referência oficial aceite do slot {slot_n} difere do perfil oficial: {detalhes}. O plano usa a referência e mantém o valor oficial visível na tabela."
                    if referencia_cal
                    else f"A calibração aceite do slot {slot_n} difere do perfil oficial: {detalhes}. O plano usa a calibração e mantém o valor oficial visível na tabela."
                ),
            })
        avisos.append({
            "codigo": "calibracao-aplicada", "nivel": "info",
            "mensagem": (
                f"Referência oficial aceite do slot {slot_n} ({calibracao['nome'] or 'sem apelido'}) aplicada à proposta: {calibracao['fonte']} ({calibracao['data']}). Não é uma medição desta bobina."
                if referencia_cal
                else f"Calibração aceite do slot {slot_n} ({calibracao['nome'] or 'sem apelido'}) aplicada à proposta: {calibracao['fonte']} ({calibracao['data']})."
            ),
        })

    if material != "PETG" and objetivo == "exterior":
        avisos.append({
            "codigo": "material-exterior", "nivel": "aviso",
            "mensagem": f"Para exterior/sol escolheste {material}. PLA e PLA+ perdem rigidez com calor e podem deformar ao sol; o PETG é em geral mais adequado. Se mantiveres {material}, usa sombra e testa uma peça de sacrifício.",
        })
    if material == "PLA" and bico == "0.25":
        avisos.append({
            "codigo": "perfil-estreito", "nivel": "info",
            "mensagem": "O perfil oficial de PLA para 0.25 mm tem fluxo máximo 2 mm³/s; não foi aumentado. Confirma a temperatura e o fluxo com a tua bobina.",
        })
    notas = [obj["nota"]]
    if not aplicar_ajustes:
        notas.append(f"A mesa indicada é a placa {bed_type} do perfil oficial; os ajustes locais de mesa, brim e teto de fluxo das regras (desenhados para a Anycubic S1 Max) não foram aplicados a esta marca. Confirma no {slicer_curto}.")
    notas.append(f"A mesa é a da placa texturizada do perfil oficial. Se usares outra placa no {slicer_curto}, escolhe a temperatura dessa placa; os valores oficiais podem diferir." if bed_key == "textured_plate_temp" else f"A mesa é a da placa {bed_type} do perfil oficial. Se usares outra placa no {slicer_curto}, escolhe a temperatura dessa placa; os valores oficiais podem diferir.")
    notas.append(f"Os ajustes «sugeridos» diferentes do oficial são estimativas para testar. Nada foi aplicado ao {slicer_curto} nem ao ficheiro; a proposta mostrará cada alteração no diff e pedirá o teu OK.")
    passos = [
        f"Confirma no {slicer_curto} a placa, o bico e o perfil oficial indicados. Não alteres o perfil oficial; guarda uma cópia de utilizador para as tuas calibrações.",
        "Faz primeiro uma torre de temperatura (menu Calibração → Calibração de Temperatura) com esta bobina. Escolhe a temperatura com melhor superfície e ligação e guarda-a no teu perfil.",
        "Corre a Calibração de Fluxo (flow rate) e ajusta o flow ratio da bobina. Se houver subextrusão em velocidade, calibra também o fluxo volumétrico máximo.",
        "Só depois usa os valores oficiais/sugeridos como ponto de partida. Para a primeira impressão, prefere uma peça pequena com base larga ou brim; confirma a primeira camada antes de imprimir a peça completa.",
    ]
    if marca_id == "anycubic":
        fonte_slicer = (f"Anycubic Slicer Next {lote.get('slicer_versao') or '2.0.0.7'}" if lote.get("slicer_instalado")
                        else "sem Slicer Next instalado; perfis da cópia incluída")
        fonte_tipo = "perfis oficiais instalados" if lote.get("slicer_instalado") else "cópia incluída dos perfis (sem Slicer Next instalado)"
        metodo = "Herança resolvida pela ponte direta ao Slicer Next; leitura apenas. Nenhum perfil foi guardado ou alterado."
    else:
        versao = lote.get("slicer_versao") or ""
        fonte_slicer = (f"{marca['slicer']} {versao}".strip() if lote.get("slicer_instalado")
                        else f"sem {marca['slicer']} instalado")
        fonte_tipo = "perfis oficiais instalados" if lote.get("slicer_instalado") else "sem perfis oficiais instalados"
        metodo = "Herança e includes resolvidos a partir dos perfis oficiais instalados; leitura apenas. Nenhum perfil foi guardado ou alterado."
    fonte = {
        "tipo": fonte_tipo, "slicer": fonte_slicer,
        "data_leitura": date.today().isoformat(), "origem_anycubic": lote.get("origem", ""),
        "origem_perfis": lote.get("origem", ""),
        "marca": marca["nome"], "marca_id": marca["id"], "backend": marca["backend"], "slicer_nome": marca["slicer"],
        "processo": proceso, "filamento": filamento, "maquina": machine,
        "material_efetivo": material, "material_base": base_material,
        "metodo": metodo,
    }
    if calibracao:
        fonte["calibracao"] = {
            "id": calibracao["id"], "slot": calibracao["slot"], "data": calibracao["data"],
            "fonte": calibracao["fonte"], "perfil_base": _perfil_base_calibracao(material, bico, base_imp),
            "origem": calibracao.get("origem") or "medicao",
        }
        if calibracao.get("perfil_oficial"):
            fonte["calibracao"]["perfil_oficial"] = calibracao["perfil_oficial"]
    return {
        "disponivel": True, "tipo": "stl", "bico_mm": bico, "material": material, "slot_material": slot_n,
        "objetivo": objetivo, "objetivo_rotulo": obj["rotulo"],
        "tipo_peca": tipo_peca, "nota_utilizador": nota_utilizador,
        "receita": receita_info,
        "ambiente_referencia": "Divisão não aquecida, cerca de 17 °C; bobinas de plástico; PLA já falhou uma vez (spaghetti).",
        "fonte": fonte,
        "linhas": linhas, "avisos": avisos, "revisar": sorted(revisar),
        "calibracao": calibracao, "conflitos_calibracao": conflitos_calibracao,
        "limites_filamento": {
            "temperatura_min_c": tmin, "temperatura_max_c": tmax,
            "temperatura_oficial_normal_c": temp, "temperatura_oficial_primeira_camada_c": temp0,
            "fluxo_max_oficial_mm3_s": flow_max, "mesa_oficial_c": bed, "mesa_oficial_primeira_camada_c": bed0,
            "placa": bed_type, "mesa_chave": bed_key,
            "camada_min_mm": _num((maq or {}).get("min_layer_height")), "camada_max_mm": _num((maq or {}).get("max_layer_height")),
        },
        "notas": notas, "passos_calibracao": passos,
    }
