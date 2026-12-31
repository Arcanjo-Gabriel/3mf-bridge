"""Mistura a proposta da IA validada no plano base, com calibrações a mandar.

Nada aqui é aplicado ao ficheiro: apenas atualiza o plano/diff que o
utilizador tem de confirmar. Chaves de calibração aceite nunca são tocadas;
os valores propostos pela IA para esses campos ficam registados como ignorados.
"""

from __future__ import annotations

import copy

from motor.preparar import (
    _BOOKKEEPING, _aviso, _definir_lista, _montar_diff_3mf, _owner, _texto_config,
)
from .esquema import CAMPOS_FIL, CAMPOS_PRO, contexto_ia


def _mesmo(a, b) -> bool:
    if a is None or b is None:
        return a is b
    try:
        return abs(float(str(a).strip().rstrip("%")) - float(str(b).strip().rstrip("%"))) <= 1e-9
    except (TypeError, ValueError):
        return str(a).strip().casefold() == str(b).strip().casefold()


def _valor_pro(nome: str, valor):
    if nome == "suportes":
        return "1" if valor else "0"
    if nome == "enchimento_pct":
        return f"{int(round(float(valor)))}%"
    return _texto_config(valor)


def _valor_fil(valor):
    return _texto_config(valor)


def _exibicao(k: str, valor):
    if k == "enable_support":
        return "Ligados" if str(valor).strip().lower() in ("1", "true", "ligados", "sim", "on") else "Desligados"
    return valor


def _vent_par(texto):
    partes = str(texto or "").replace("–", "-").replace("—", "-").split("-")
    def num(x):
        try:
            f = float(str(x).strip())
            return int(f) if f.is_integer() else f
        except (TypeError, ValueError):
            return None
    return (num(partes[0]) if partes else None, num(partes[1]) if len(partes) > 1 else None)


def fmt_vent(v):
    if v is None:
        return "—"
    try:
        f = float(v)
        return str(int(f)) if f.is_integer() else f"{f:g}"
    except (TypeError, ValueError):
        return str(v)


def _chave_fil(nome: str, ctx: dict) -> str:
    if nome == "temperatura_mesa":
        return ctx.get("chave_mesa", "textured_plate_temp")
    if nome == "temperatura_mesa_primeira_camada":
        return ctx.get("chave_mesa", "textured_plate_temp") + "_initial_layer"
    return CAMPOS_FIL[nome][0]


def _motivo(motivos: dict, nome: str, i: int | None = None) -> str:
    candidatos = []
    if i is not None:
        candidatos += [f"{nome}[{i + 1}]", f"filamento.{i + 1}.{nome}", f"filamento {i + 1} {nome}", f"{nome}_{i + 1}"]
    candidatos += [nome, "geral"]
    for c in candidatos:
        if isinstance(motivos.get(c), str) and motivos[c].strip():
            return motivos[c].strip()
    return "Proposta da IA validada pelo código; testa e confirma no slicer."


def _avisos_base(plano: dict) -> list:
    return list(plano.get("avisos") or [])


def _meta_ia(ia: dict) -> dict:
    return {k: v for k, v in ia.items() if k not in ("ajustes",)}


def _acrescentar_avisos(plano: dict, ia: dict, ignorados: list, mudancas: dict) -> None:
    avisos = _avisos_base(plano)
    if ia.get("estado") == "ok":
        avisos.append(_aviso("ia-validada", "A IA devolveu uma proposta válida; o código confirmou os campos permitidos e os limites. Todos os valores são propostas para testar, não valores ótimos.", "info"))
        for a in ia.get("avisos") or []:
            if isinstance(a, str) and a.strip():
                avisos.append(_aviso("ia-aviso", a.strip()[:500], "info"))
        if ignorados:
            txt = "; ".join(f"filamento {x['indice']} {x['campo']} (calibração aceite)" for x in ignorados[:8])
            avisos.append(_aviso("ia-ignorada-calibracao", f"A IA propôs valores diferentes, mas a calibração aceite prevalece e foi mantida em: {txt}.", "info"))
        if not mudancas and not ignorados:
            avisos.append(_aviso("ia-sem-alteracoes", "A IA não propôs alterações face aos valores atuais.", "info"))
    else:
        avisos.append(_aviso("ia-" + str(ia.get("codigo") or "indisponivel"), ia.get("mensagem") or "IA indisponível; continuo só com as regras.", "aviso"))
    plano["avisos"] = avisos


def aplicar_ia_ao_plano(plano: dict, ia: dict) -> dict:
    """Devolve um plano novo com a proposta da IA validada aplicada por cima do base."""
    plano = copy.deepcopy(plano)
    plano["ia"] = _meta_ia(ia)
    plano["ia_sugestoes"] = copy.deepcopy(ia.get("ajustes") or {})
    plano["ia_motivos"] = copy.deepcopy(ia.get("motivos") or {})
    ctx = contexto_ia(plano)
    if ia.get("estado") != "ok" or not ia.get("ajustes"):
        _acrescentar_avisos(plano, ia, [], {})
        return plano
    ajustes = ia["ajustes"]
    motivos = ia.get("motivos") or {}
    ignorados: list[dict] = []
    mudancas: dict[str, dict] = {}

    if plano.get("tipo") == "3mf":
        intern = plano["_interno"]
        cfg_antes_ia = copy.deepcopy(intern["config_final"])
        cfg = copy.deepcopy(intern["config_final"])
        n = ctx["n_filamentos"]
        motivos_chave: dict[str, list[str]] = {}
        # Processo
        for nome, (chave, rotulo, unidade) in CAMPOS_PRO.items():
            if nome not in ajustes:
                continue
            valor = _valor_pro(nome, ajustes[nome])
            anterior = cfg.get(chave)
            mudou = str(anterior) != str(valor)
            if mudou:
                cfg[chave] = valor
                mudancas[nome] = {"de": anterior, "para": ajustes[nome], "motivo": _motivo(motivos, nome)}
                motivos_chave.setdefault(chave, []).append(f"{rotulo}: {_motivo(motivos, nome)}")
        # Filamentos
        for nome in CAMPOS_FIL:
            if nome not in ajustes:
                continue
            chave = _chave_fil(nome, ctx)
            for i in range(n):
                if i in (ctx.get("bloqueados") or {}).get(nome, []):
                    ignorados.append({"indice": i + 1, "campo": nome})
                    continue
                valor = _valor_fil(ajustes[nome][i])
                anterior = None
                lst = cfg.get(chave)
                if isinstance(lst, list) and i < len(lst):
                    anterior = lst[i]
                if str(anterior) != str(valor):
                    _definir_lista(cfg, chave, i, valor, n)
                    mudancas[f"{nome}[{i + 1}]"] = {"de": anterior, "para": ajustes[nome][i],
                                                    "motivo": _motivo(motivos, nome, i)}
                    motivos_chave.setdefault(chave, []).append(f"filamento {i + 1} {CAMPOS_FIL[nome][1]}: {_motivo(motivos, nome, i)}")
        # Recalcular different_settings_to_system contra a base oficial.
        chaves = intern.get("chaves", {})
        k_maq, k_proc, k_fil = set(chaves.get("maquina", [])), set(chaves.get("processo", [])), set(chaves.get("filamento", []))
        base = intern.get("config_base_oficial") or cfg
        proc_ch, fil_ch, maq_ch = set(), set(), set()
        for k, v in cfg.items():
            if k in _BOOKKEEPING or k == "different_settings_to_system":
                continue
            if k in base and base[k] == v:
                continue
            if k in k_maq or _owner(k) == "maquina":
                maq_ch.add(k)
            elif k in k_fil or _owner(k) == "filamento":
                fil_ch.add(k)
            else:
                proc_ch.add(k)
        cfg["different_settings_to_system"] = [";".join(sorted(proc_ch))] + [";".join(sorted(fil_ch))] * n + [";".join(sorted(maq_ch))]
        orig = intern.get("config_original")
        if not isinstance(orig, dict):
            orig = {}
        diff = _montar_diff_3mf(orig, cfg, k_maq, k_proc, k_fil, plano.get("mapeamento_filamentos") or [])
        for lista in ("alteracoes", "adicionadas"):
            for item in diff.get(lista, []):
                razoes = motivos_chave.get(item.get("chave"))
                if razoes:
                    item["motivo_ia"] = "; ".join(dict.fromkeys(razoes))[:1200]
                    item["parametro_ia"] = True
                    item["origem"] = "ia_validada"
                    item["origem_uniforme"] = "ia_validada"
        plano["diff"] = diff
        intern["config_final"] = cfg
        intern["config_antes_ia"] = cfg_antes_ia
        plano["resultado_previsto"]["config_ia_aplicada"] = True
    elif plano.get("tipo") == "stl":
        intern = plano["_interno"]
        rec = plano.get("recomendacoes_stl") or {}
        overrides = copy.deepcopy(intern.get("overrides") or {})
        antes = copy.deepcopy(overrides)
        chave_mesa = ctx.get("chave_mesa", "textured_plate_temp")
        motivos_chave: dict[str, list[str]] = {}
        for nome, (chave, rotulo, unidade) in CAMPOS_PRO.items():
            if nome not in ajustes:
                continue
            valor = _valor_pro(nome, ajustes[nome])
            if not _mesmo(overrides.get(chave), valor):
                overrides[chave] = valor
                mudancas[nome] = {"de": antes.get(chave), "para": ajustes[nome], "motivo": _motivo(motivos, nome)}
                motivos_chave.setdefault(chave, []).append(f"{rotulo}: {_motivo(motivos, nome)}")
        for nome in CAMPOS_FIL:
            if nome not in ajustes:
                continue
            chave = _chave_fil(nome, ctx)
            if 0 in (ctx.get("bloqueados") or {}).get(nome, []):
                ignorados.append({"indice": 1, "campo": nome})
                continue
            # "diferente" compara com o override atual; um campo do perfil oficial
            # que a IA mude também entra no diff.
            valor = _valor_fil(ajustes[nome][0])
            if not _mesmo(overrides.get(chave), valor):
                overrides[chave] = valor
                mudancas[f"{nome}[1]"] = {"de": antes.get(chave, "perfil oficial"), "para": ajustes[nome][0],
                                           "motivo": _motivo(motivos, nome, 0)}
                motivos_chave.setdefault(chave, []).append(f"filamento 1 {CAMPOS_FIL[nome][1]}: {_motivo(motivos, nome, 0)}")
        # Atualizar as linhas da tabela e recalcular o diff com os mesmos critérios.
        linhas = copy.deepcopy(rec.get("linhas") or [])
        for ln in linhas:
            k = ln.get("chave")
            if k in overrides:
                novo = overrides[k]
                if k == "sparse_infill_density":
                    try:
                        novo = f"{int(round(float(str(novo).rstrip('%'))))}%"
                    except ValueError:
                        pass
                novo = _exibicao(k, novo)
                if not _mesmo(ln.get("sugerido"), novo):
                    ln["origem"] = "ia_validada"
                ln["sugerido"] = novo
                ln["alterado"] = not _mesmo(novo, ln.get("oficial"))
                if k in {CAMPOS_PRO[n][0] for n in CAMPOS_PRO} or k in {_chave_fil(n, ctx) for n in CAMPOS_FIL}:
                    for n_nome in list(CAMPOS_PRO) + list(CAMPOS_FIL):
                        if CAMPOS_PRO.get(n_nome, (None,))[0] == k or (n_nome in CAMPOS_FIL and _chave_fil(n_nome, ctx) == k):
                            ln["motivo"] = _motivo(motivos, n_nome, 0 if n_nome in CAMPOS_FIL else None)
                            break
        # Ventoinhas: a tabela tem uma linha única "mín.–máx."; refletir a proposta nela.
        linha_vent = next((ln for ln in linhas if ln.get("chave") == "ventoinha"), None)
        if linha_vent is not None:
            vmin, vmax = _vent_par(linha_vent.get("oficial"))
            final_min = overrides.get("fan_min_speed", antes.get("fan_min_speed", vmin))
            final_max = overrides.get("fan_max_speed", antes.get("fan_max_speed", vmax))
            final_vent = f"{fmt_vent(final_min)}–{fmt_vent(final_max)}"
            if final_min is not None and final_max is not None:
                linha_vent["sugerido"] = final_vent
                linha_vent["alterado"] = not _mesmo(final_vent, linha_vent.get("oficial"))
                if linha_vent["alterado"]:
                    razoes = []
                    for n_nome, ch in (("ventoinha_min", "fan_min_speed"), ("ventoinha_max", "fan_max_speed")):
                        if n_nome in CAMPOS_FIL and ch in overrides and not _mesmo(antes.get(ch), overrides.get(ch)):
                            razoes.append(_motivo(motivos, n_nome, 0))
                    if razoes:
                        linha_vent["origem"] = "ia_validada"
                        linha_vent["motivo"] = "; ".join(dict.fromkeys(razoes))
                        motivos_chave.setdefault("ventoinha", []).append("; ".join(dict.fromkeys(razoes)))
        rec["linhas"] = linhas
        alteracoes, mantidas = [], []
        for ln in linhas:
            k = ln.get("chave")
            valor = overrides.get(k, ln.get("sugerido"))
            valor_ex = _exibicao(k, valor)
            oficial_ex = _exibicao(k, ln.get("oficial"))
            alterado = not _mesmo(valor_ex, oficial_ex)
            if alterado:
                if k in motivos_chave:
                    origem = "ia_validada"
                elif ln.get("origem") == "calibracao_usuario":
                    origem = "calibracao_bobina"
                elif ln.get("origem") == "regra_receita":
                    origem = "regra_receita"
                else:
                    origem = "perfil_oficial"
                motivo = ln.get("motivo") or ""
                if k in motivos_chave:
                    motivo = (motivo + " IA: " if motivo else "") + "; ".join(dict.fromkeys(motivos_chave[k]))
                alteracoes.append({
                    "chave": k, "rotulo": ln.get("rotulo"), "de": oficial_ex, "para": valor_ex,
                    "unidade": ln.get("unidade"), "motivo": motivo[:1500], "origem": origem,
                    "origem_uniforme": origem,
                    **({"parametro_ia": True} if k in motivos_chave else {}),
                })
            else:
                mantidas.append({"chave": k, "rotulo": ln.get("rotulo"), "valor": valor_ex, "unidade": ln.get("unidade"),
                                 "origem": ("calibracao_bobina" if ln.get("origem") == "calibracao_usuario"
                                            else ("regra_receita" if ln.get("origem") == "regra_receita" else "perfil_oficial")),
                                 "origem_uniforme": ("calibracao_bobina" if ln.get("origem") == "calibracao_usuario"
                                                     else ("regra_receita" if ln.get("origem") == "regra_receita" else "perfil_oficial"))})
        if "filament_type" in overrides and str(overrides.get("filament_type")) != "":
            # PLA+ 0.25 calibrado: o tipo real da bobina é uma alteração relevante.
            antigo_ft = (rec.get("limites_filamento") or {}).get("material_base") or "PLA"
            if str(overrides["filament_type"]).upper() != str(antigo_ft).upper():
                alteracoes.append({"chave": "filament_type", "rotulo": "Tipo de filamento", "de": antigo_ft,
                                   "para": overrides["filament_type"], "unidade": "", "origem": "calibracao_bobina",
                                   "origem_uniforme": "calibracao_bobina",
                                   "motivo": "O tipo de filamento passa a refletir o material real da bobina calibrada."})
        # Garantir que o par mesa/1.ª camada aparece no diff quando a IA os separa.
        if "textured_plate_temp_initial_layer" in overrides and not _mesmo(overrides["textured_plate_temp_initial_layer"], overrides.get(chave_mesa)):
            alteracoes.append({"chave": "textured_plate_temp_initial_layer", "rotulo": "Mesa — 1.ª camada",
                               "de": "igual à mesa", "para": overrides["textured_plate_temp_initial_layer"], "unidade": "°C",
                               "motivo": "A IA separou a temperatura da mesa na 1.ª camada; confirma no Slicer.", "origem": "ia_validada",
                               "origem_uniforme": "ia_validada"})
        plano["diff"] = {"tipo": "stl: novo projeto oficial da impressora selecionada; não existe configuração de autor para preservar",
                         "alteracoes": alteracoes, "removidas": [], "mantidas": mantidas,
                         "contagem": {"alteradas": len(alteracoes), "adicionadas": 0, "removidas": 0, "mantidas": len(mantidas)}}
        intern["overrides"] = overrides
        intern["overrides_antes_ia"] = antes
        rec["calibracao"] = rec.get("calibracao")
        plano["recomendacoes_stl"] = rec
        plano["resultado_previsto"]["overrides"] = overrides
        plano["resultado_previsto"]["config_ia_aplicada"] = True
    else:
        raise ValueError("Tipo de plano desconhecido para aplicar a IA.")
    ia_meta = _meta_ia(ia)
    ia_meta["alteracoes_propostas"] = mudancas
    ia_meta["ignorados_calibracao"] = ignorados
    plano["ia"] = ia_meta
    plano["ia_sugestoes"] = copy.deepcopy(ia.get("ajustes") or {})
    plano["ia_motivos"] = copy.deepcopy(ia.get("motivos") or {})
    _acrescentar_avisos(plano, ia, ignorados, mudancas)
    # Lote 2: origem uniforme + explicação educativa em todas as listas.
    try:
        from motor.receitas import anotar_diff

        origen_ia = set()
        for lista in ("alteracoes", "adicionadas"):
            for item in (plano.get("diff") or {}).get(lista) or []:
                if isinstance(item, dict) and (item.get("parametro_ia") or item.get("origem") == "ia_validada"):
                    origen_ia.add(item.get("chave"))
        origens = {ch: "ia_validada" for ch in origen_ia if ch}
        anotar_diff(plano["diff"], origens, padrao="perfil_oficial")
    except Exception:
        pass
    return plano
