"""Comparação de tempo e consumo por fatiamento local antes/depois.

O slicer da marca (Slicer Next, Bambu Studio ou OrcaSlicer) é chamado pelo CLI
sobre cópias controladas na pasta de cache da aplicação. Nada é enviado para a
impressora. Sem Slicer, a comparação fica indisponível e a proposta continua a
ser mostrada com o aviso respetivo.
"""

from __future__ import annotations

import re
import shutil
import uuid
from pathlib import Path

from motor.caminhos import dados_dir
from motor.cores import normalizar_cor
from motor.erros import ErroPreparacao
from motor.preparar import _escrever_3mf


def _segundos(texto) -> float | None:
    if not isinstance(texto, str):
        return None
    bruto = texto.strip()
    sinal = 1.0
    if bruto[:1] in ("-", "−"):
        sinal = -1.0
        bruto = bruto[1:]
    total = 0.0
    achou = False
    for valor, unidade in re.findall(r"(\d+(?:\.\d+)?)\s*([dhms])", bruto, re.IGNORECASE):
        achou = True
        total += float(valor) * {"d": 86400, "h": 3600, "m": 60, "s": 1}[unidade.lower()]
    return sinal * total if achou else None


def _texto_tempo(seg: float | None) -> str:
    if seg is None:
        return "—"
    seg = int(round(seg))
    sinal = "-" if seg < 0 else ""
    seg = abs(seg)
    h, m, s = seg // 3600, seg % 3600 // 60, seg % 60
    return sinal + (f"{h}h {m}m {s}s" if h else (f"{m}m {s}s" if m else f"{s}s"))


def _gramas(valor) -> float | None:
    if valor is None:
        return None
    if isinstance(valor, (int, float)):
        return float(valor)
    nums = re.findall(r"-?\d+(?:\.\d+)?", str(valor))
    if not nums:
        return None
    # O G-code pode trazer um valor por filamento ("5.11, 0.0"): o total é a soma.
    return sum(float(x) for x in nums)


def _resumo(plates: list[dict], slicer_curto: str = "Slicer Next") -> dict:
    tempos, gramas, camadas = [], 0.0, 0
    tem_g, tem_t = False, False
    for p in plates or []:
        t = _segundos(p.get("time_normal"))
        if t is not None:
            tempos.append(t); tem_t = True
        g = _gramas(p.get("filament_g"))
        if g is not None:
            gramas += g; tem_g = True
        try:
            camadas += int(p.get("layers") or 0)
        except (TypeError, ValueError):
            pass
    tempo = sum(tempos) if tem_t else None
    return {"tempo_s": round(tempo, 1) if tempo is not None else None, "tempo_texto": _texto_tempo(tempo),
            "consumo_g": round(gramas, 3) if tem_g else None, "camadas": camadas or None,
             "placas": len(plates or []), "fonte": f"estimativas do G-code do {slicer_curto}",
            "detalhe_por_placa": [{k: p.get(k) for k in ("printer", "process", "filament", "time_normal", "filament_g", "layers", "bed_temperature")} for p in plates or []]}


def _delta(a, d, chave: str) -> dict:
    va, vd = a.get(chave), d.get(chave)
    if va is None or vd is None:
        return {"valor": None, "percentagem": None}
    vai = round(vd - va, 3)
    return {"valor": vai, "percentagem": round(100.0 * vai / va, 1) if va else None}


def _indisponivel(motivo: str, **extra) -> dict:
    return {"disponivel": False, "executado": False, "motivo": motivo,
            "antes": None, "depois": None, "diferenca": None, **extra}


def comparar_plano(plano: dict, perfil_dir: str | None = None) -> dict:
    """Fatia antes e depois em cópias de cache. Devolve um relatório comparável."""
    from ponte_slicer import cli as slicer_cli
    from ponte_slicer.catalogo import localizar_exe
    from ponte_slicer.marcas import marca_de_impressora

    if plano.get("tipo") not in ("3mf", "stl") or not plano.get("pode_aplicar"):
        return _indisponivel("O plano tem bloqueios ou tipo desconhecido; não há comparação de fatiamento.")
    opcoes = plano.get("opcoes") or {}
    marca_obj = marca_de_impressora(opcoes.get("impressora"), opcoes.get("marca_id"))
    marca_id = marca_obj.id
    slicer_curto = "Slicer Next" if marca_id == "anycubic" else marca_obj.slicer_nome
    if localizar_exe(marca_id) is None:
        return _indisponivel(f"Sem {slicer_curto} instalado: o ficheiro pode ser preparado, mas não houve fatiamento de teste nem comparação antes/depois.")
    if plano["tipo"] == "3mf":
        try:
            from motor.analisar import info_fatiamento_3mf

            _guarda_comp = info_fatiamento_3mf(plano.get("caminho_entrada") or "")
        except Exception:
            _guarda_comp = None
        if isinstance(_guarda_comp, dict) and _guarda_comp.get("seguro_para_cli") is False:
            return _indisponivel(
                "A comparação antes/depois não foi executada para evitar um fecho inesperado do slicer. "
                + str(_guarda_comp.get("motivo") or ""), codigo="slicer-crash-prevenido")
    pid = str(plano.get("plano_id") or uuid.uuid4())
    base = (dados_dir() / "cache" / "comparacao" / (pid + "-" + uuid.uuid4().hex[:6])).resolve()
    base.mkdir(parents=True, exist_ok=True)
    try:
        if plano["tipo"] == "3mf":
            entrada = Path(plano["caminho_entrada"])
            intern = plano.get("_interno") or {}
            cfg_antes = intern.get("config_antes") or intern.get("config_final")
            cfg_final = intern.get("config_final")
            if not isinstance(cfg_antes, dict) or not isinstance(cfg_final, dict):
                return _indisponivel("O plano não contém as configurações antes/depois necessárias para comparar.")
            pa = base / "antes.3mf"; pd = base / "depois.3mf"
            _escrever_3mf(entrada, pa, cfg_antes)
            _escrever_3mf(entrada, pd, cfg_final)
            try:
                ra = slicer_cli.fatiar_teste(pa, base / "out_antes", output_name="antes", perfil_dir=perfil_dir, marca=marca_id)
                rd = slicer_cli.fatiar_teste(pd, base / "out_depois", output_name="depois", perfil_dir=perfil_dir, marca=marca_id)
            except ErroPreparacao as e:
                if e.codigo in ("slicer-ausente",):
                    return _indisponivel(f"Sem {slicer_curto} instalado: o ficheiro pode ser preparado, mas não houve fatiamento de teste nem comparação antes/depois.")
                return _indisponivel("O fatiamento local de comparação não concluiu: " + e.mensagem[:600], codigo=e.codigo)
            plates_a, plates_d = ra.get("plates") or [], rd.get("plates") or []
        else:
            intern = plano.get("_interno") or {}
            entrada = Path(plano["caminho_entrada"])
            maquina, processo, filamentos = intern.get("maquina"), intern.get("processo"), intern.get("filamentos") or []
            slot_i = intern.get("slot_material")
            slot = next((s for s in (plano.get("opcoes") or {}).get("slots", []) if int(s.get("indice", 0)) == int(slot_i or 0)), {})
            cor = normalizar_cor(str(slot.get("cor") or "")) or "#f2754e"
            try:
                ra = slicer_cli.gerar_projeto_oficial(maquina, processo, filamentos, overrides={}, modelo=entrada,
                                                    output_dir=str(base / "antes"), output_name="antes", perfil_dir=perfil_dir,
                                                    filament_colours=[cor], marca=marca_id)
                rd = slicer_cli.gerar_projeto_oficial(maquina, processo, filamentos, overrides=intern.get("overrides") or {}, modelo=entrada,
                                                    output_dir=str(base / "depois"), output_name="depois", perfil_dir=perfil_dir,
                                                    filament_colours=[cor], marca=marca_id)
            except ErroPreparacao as e:
                if e.codigo in ("slicer-ausente", "perfil-oficial-indisponivel"):
                    return _indisponivel(f"Sem {slicer_curto} instalado: o ficheiro pode ser preparado, mas não houve fatiamento de teste nem comparação antes/depois.")
                return _indisponivel("O fatiamento local de comparação não concluiu: " + e.mensagem[:600], codigo=e.codigo)
            if ra.get("sem_slicer") or rd.get("sem_slicer"):
                return _indisponivel(f"Sem {slicer_curto} instalado: o ficheiro pode ser preparado, mas não houve fatiamento de teste nem comparação antes/depois.")
            plates_a, plates_d = ra.get("plates") or [], rd.get("plates") or []
        antes, depois = _resumo(plates_a, slicer_curto), _resumo(plates_d, slicer_curto)
        if antes.get("tempo_s") is None or depois.get("tempo_s") is None:
            return _indisponivel("O Slicer fatiou mas não devolveu tempo estimado em G-code; não é possível comparar tempo/consumo.")
        return {
            "disponivel": True, "executado": True,
            "antes": antes, "depois": depois,
            "diferenca": {
                "tempo_s": _delta(antes, depois, "tempo_s"), "consumo_g": _delta(antes, depois, "consumo_g"),
                "tempo_texto": _texto_tempo(depois["tempo_s"] - antes["tempo_s"]) if antes.get("tempo_s") is not None and depois.get("tempo_s") is not None else None,
            },
            "significado_antes": ("Projeto adaptado à impressora selecionada, com o processo do autor e os perfis oficiais, antes de calibração/IA." if plano["tipo"] == "3mf"
                                  else "Modelo STL com o processo e os perfis oficiais do objetivo, sem ajustes de regras/calibração/IA."),
            "significado_depois": "Configuração final proposta (regras, calibração aceite e IA validada, quando existirem).",
            "nota": f"Tempo e consumo são estimativas do {slicer_curto} para este ficheiro; não são medições da impressora. As duas cópias são fatiadas localmente, sem impressão nem envio.",
        }
    finally:
        shutil.rmtree(base, ignore_errors=True)
