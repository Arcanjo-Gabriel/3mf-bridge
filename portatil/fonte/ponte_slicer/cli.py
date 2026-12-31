"""Ligação direta aos slicers suportados, sem plugin antigo.

O Anycubic Slicer Next, o Bambu Studio e o OrcaSlicer são os programas externos. Este módulo:
- lê perfis (instalados primeiro, cópia incluída como fallback);
- chama o CLI do slicer escolhido apenas sobre cópias controladas, para gerar projeto
  e fatiar localmente;
- abre a janela do slicer só quando o motor já validou plano + ficheiro;
- nunca envia para a impressora, nunca imprime e nunca escreve nos perfis.

Sem Slicer instalado, gera um projeto 3MF com perfis resolvidos e geometria
do STL (ou usa o projeto de referência), avisando que não houve fatiamento.
"""

from __future__ import annotations

import copy
import json
import math
import os
import re
import shutil
import subprocess
import time
import uuid
import zipfile
from pathlib import Path

from motor import VERSAO, leitura as _leitura
from motor.caminhos import dados_dir, recursos_dir
from motor.cores import normalizar_cor
from motor.dominio import BED_KEYS
from motor.erros import ErroPreparacao
from motor.hashing import sha256_ficheiro
from motor.numeros import num_percentual
from .catalogo import KINDS, PresetStore
from .marcas import (
    fonte_perfis, marca_de_impressora, marca_id_do_nome, normalizar_marca, obter_marca,
)

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_HEX = re.compile(r"#[0-9A-Fa-f]{6}")
_SETTING_KEY = re.compile(r"[a-z][a-z0-9_]*")
_GCODE_ENTRY = re.compile(r"Metadata/plate_\d+\.gcode(\.md5|\.metadata)?")
_IDENTITY = {
    "different_settings_to_system", "inherits", "name", "from", "version", "setting_id",
    "filament_settings_id", "print_settings_id", "printer_settings_id", "compatible_printers",
    "compatible_printers_condition", "compatible_prints", "compatible_prints_condition",
    "filament_colour", "filament_colour_info", "type",
}
_EXTRA_OVERRIDE = {"enable_pressure_advance", "pressure_advance"}
_REFERENCIA_STL = "cubo-referencia.stl"
_REFERENCIA_3MF = "referencia-anycubic-0.4-pla.3mf"


def _agora() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _novo_store(marca=None) -> PresetStore:
    return PresetStore(marca)


def _sha_curto() -> str:
    return uuid.uuid4().hex[:10]


def _fonte_perfis(store: PresetStore) -> str:
    return fonte_perfis(store.marca, exe=store.exe, data=store.data)


def slicker_status(store: PresetStore | None = None, marca=None) -> dict:
    store = store or _novo_store(marca)
    st = store.status()
    st["slicer_instalado"] = bool(store.exe)
    st["fonte_perfis"] = _fonte_perfis(store)
    st["slicer_pode_fatiar"] = bool(store.exe)
    return st


def listar_perfis(kind: str, printer: str | None = None, search: str | None = None,
                  include_incompatible: bool = False, marca=None) -> dict:
    m = marca_de_impressora(printer, marca)
    store = _novo_store(m.id)
    if kind not in KINDS:
        raise ErroPreparacao("tipo-perfil-invalido", "Tipo de perfil inválido.")
    itens = store.list(kind, printer, search, include_incompatible)
    return {"count": len(itens), "presets": itens, "origem": slicker_status(store)}


def verificar(perfil_dir: str | None = None, marca=None) -> dict:
    """Compatibilidade no sentido em que o motor a usa: existe alguma impressora completa?"""
    m = obter_marca(marca)
    store = _novo_store(m.id)
    st = slicker_status(store)
    from motor.impressoras import listar_disponiveis

    disponiveis = listar_disponiveis(store=store, marca=m.id)
    maquinas = [x for x in disponiveis if x.get("bicos")]
    problemas = []
    if not maquinas:
        if m.bundled:
            problemas.append(f"Não há perfis completos de nenhuma impressora {m.nome} suportada (cópia incluída em falta).")
        else:
            problemas.append(f"Não há perfis completos de nenhuma impressora {m.nome} suportada. Instala o {m.slicer_nome} e confirma os perfis oficiais.")
    for kind in ("process", "filament"):
        if not any(p.visible for p in store.presets[kind].values()):
            problemas.append(f"Não há perfis de {kind}.")
    compat = not problemas
    if m.id == "anycubic":
        mensagem_ok = "Ligação direta ao Slicer Next pronta; os perfis do Slicer instalado têm prioridade sobre a cópia incluída."
    else:
        mensagem_ok = f"Ligação direta ao {m.slicer_nome} pronta; os perfis oficiais instalados são lidos do computador."
    return {
        "origem_escolhida": "direta", "compativel": compat, "mensagem": (
            mensagem_ok if compat else " ".join(problemas)
        ),
        "slicer_status": st, "fonte_perfis": _fonte_perfis(store),
        "slicer_instalado": bool(store.exe), "slicer_exe": str(store.exe) if store.exe else "",
        "impressoras_disponiveis": disponiveis, "perfis": st["perfis"],
        "marca": m.id, "marca_nome": m.nome, "backend": m.backend, "slicer_nome": m.slicer_nome,
        "nota": "Nunca usa o plugin antigo; lê perfis e chama o slicer diretamente.",
    }


def garantir(perfil_dir: str | None = None, marca=None) -> dict:
    r = verificar(perfil_dir, marca=marca)
    if not r.get("compativel"):
        raise ErroPreparacao("perfis-indisponiveis", r.get("mensagem", "Perfis do Slicer indisponíveis."), {"compatibilidade": r})
    return r


def _texto(v) -> str:
    if isinstance(v, bool):
        return "1" if v else "0"
    if isinstance(v, list):
        v = v[0] if v else ""
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)


def _num(v, padrao=None):
    return num_percentual(v, padrao)


def set_value(cfg: dict, key: str, value) -> None:
    """Guarda o valor como os perfis do Slicer: texto e listas espelhadas."""
    if key.endswith("_gcode") or key == "post_process":
        raise ValueError(f"A chave {key!r} pode executar G-code/programas e não é permitida.")
    def text(v):
        if v is None or isinstance(v, (dict, list)):
            raise ValueError(f"Valor inválido para {key!r}: {v!r}")
        s = ("1" if v else "0") if isinstance(v, bool) else str(v)
        if any(ord(c) < 32 and c != "\t" for c in s):
            raise ValueError(f"O valor de {key!r} contém caracteres de controlo.")
        return s
    current = cfg.get(key)
    if isinstance(value, list):
        cfg[key] = [text(v) for v in value]
    elif isinstance(current, list):
        cfg[key] = [text(value)] * max(1, len(current))
    else:
        cfg[key] = text(value)


def check_setting_keys(overrides: dict) -> None:
    if not isinstance(overrides, dict):
        raise ValueError("overrides tem de ser um objeto.")
    for key in overrides:
        if not isinstance(key, str) or not _SETTING_KEY.fullmatch(key):
            raise ValueError(f"Chave de definição inválida: {key!r}")
        if key == "post_process" or key.endswith("_gcode"):
            raise ValueError(f"A chave {key!r} pode executar código e não é permitida.")


def _variant_keys(cfg: dict, key: str, given: dict) -> list[str]:
    return [key + v for v in ("_HS", "_BRASS") if key + v in cfg and key + v not in given]


def apply_overrides(configs: dict[str, dict], overrides: dict, extra_filaments: list[dict]) -> dict[str, str]:
    check_setting_keys(overrides)
    placed: dict[str, str] = {}
    for key, value in overrides.items():
        if not any(key in configs[c] for c in ("process", "filament", "machine")):
            if key in _EXTRA_OVERRIDE:
                # Algumas opções de projeto (por exemplo enable_pressure_advance)
                # não estão nos perfis resolvidos, mas o CLI aceita-as no
                # processo; só são escritas quando um plano as pede.
                configs["process"].setdefault(key, "")
            else:
                raise ValueError(f"Definição desconhecida para os perfis da impressora selecionada: {key!r}")
        target = next(c for c in ("process", "filament", "machine") if key in configs[c])
        cfgs = [configs[target], *(extra_filaments if target == "filament" else ())]
        for k in [key, *_variant_keys(configs[target], key, overrides)]:
            placed[k] = target
            for cfg in cfgs:
                if k in cfg or k == key:
                    set_value(cfg, k, value)
    return placed


def _apply_colours(filament_cfgs: list[dict], colours: list[str]) -> list[str]:
    placeholders = ("#F2754E", "#1E6FD9", "#3CB043", "#F4D03F", "#8E44AD", "#FFFFFF", "#2C2C2C", "#E91E63")
    for i, cfg in enumerate(filament_cfgs):
        cor = colours[i] if i < len(colours) else (placeholders[i % len(placeholders)] if len(filament_cfgs) > 1 else "#f2754e")
        cfg["filament_colour"] = [cor]
        cfg["default_filament_colour"] = [cor]
    avisos = []
    if len(filament_cfgs) > 1 and len(colours) < len(filament_cfgs):
        avisos.append("Foram usadas cores de reserva para filamentos sem cor de slot.")
    return avisos


def _preset_configs(store: PresetStore, printer: str, process: str, filaments: list[str]):
    system_printer = store.system_root_name("machine", printer)
    configs = {
        "machine": _sem_chaves_executaveis(store.resolve("machine", printer)),
        "process": _sem_chaves_executaveis(store.resolve("process", process)),
        "filament": None,
    }
    if configs["machine"]["name"] != system_printer:
        configs["machine"]["inherits"] = system_printer
    compat = sorted({system_printer, printer})
    configs["process"]["compatible_printers"] = compat
    configs["process"]["compatible_printers_condition"] = ""
    # A aplicação apresenta os valores da placa texturizada (padrão nos
    # perfis usados). Fixar a placa no processo evita que o slicer escolha
    # outra chapa por omissão e que a tabela mostrada divirja do G-code.
    configs["process"]["curr_bed_type"] = "Textured PEI Plate"
    fil_cfgs = []
    for f in filaments:
        cfg = _sem_chaves_executaveis(store.resolve("filament", f))
        cfg["compatible_printers"] = compat
        cfg["compatible_printers_condition"] = ""
        cfg["compatible_prints"] = []
        cfg["compatible_prints_condition"] = ""
        fil_cfgs.append(cfg)
    configs["filament"] = fil_cfgs[0]
    return configs, fil_cfgs


def _sem_chaves_executaveis(obj):
    """Cópia de uma configuração sem ``post_process`` (qualquer capitalização)."""
    if isinstance(obj, dict):
        return {
            k: _sem_chaves_executaveis(v)
            for k, v in obj.items()
            if str(k).casefold() != "post_process"
        }
    if isinstance(obj, list):
        return [_sem_chaves_executaveis(v) for v in obj]
    return obj


def _write_settings(work: Path, configs: dict[str, dict], fil_cfgs: list[dict]) -> list[str]:
    def _dados(cfg: dict) -> bytes:
        limpo = _sem_chaves_executaveis(cfg)
        limpo = {k: v for k, v in limpo.items() if not str(k).startswith("_origem")}
        dados = json.dumps(limpo, indent=1, ensure_ascii=False).encode("utf-8")
        if _scripts_in_config(dados):
            raise ErroPreparacao(
                "post-process-ativo",
                "Os perfis resolvidos contêm post_process ativo; nada foi entregue ao slicer.",
            )
        return dados

    for name, cfg in (("machine.json", configs["machine"]), ("process.json", configs["process"])):
        (work / name).write_bytes(_dados(cfg))
    files = []
    for i, cfg in enumerate(fil_cfgs):
        fn = f"filament_{i}.json"
        (work / fn).write_bytes(_dados(cfg))
        files.append(fn)
    return ["--load-settings", "machine.json;process.json", "--load-filaments", ";".join(files)]


def _run_cli(exe: Path, args: list[str], cwd: Path, timeout_s: int, marca=None) -> tuple[int, str]:
    slicer = obter_marca(marca).slicer_nome
    if not exe.is_file():
        raise ErroPreparacao("slicer-ausente", f"O {slicer} não está instalado nesta máquina.")
    try:
        proc = subprocess.run(
            [str(exe), *args], cwd=str(cwd), stdin=subprocess.DEVNULL, capture_output=True,
            text=True, encoding="utf-8", errors="replace", timeout=max(10, int(timeout_s)),
            creationflags=NO_WINDOW if os.name == "nt" else 0,
        )
    except subprocess.TimeoutExpired as e:
        raise ErroPreparacao("slicer-tempo-esgotado", f"O {slicer} demorou mais de {timeout_s} s a fatiar. Nada foi enviado para a impressora.") from e
    except OSError as e:
        raise ErroPreparacao("slicer-cli-falhou", f"Não foi possível executar o {slicer}: {e}") from e
    code = proc.returncode
    if code > 0x7FFFFFFF:
        code -= 1 << 32
    return code, proc.stdout + proc.stderr


def _eh_ruido_calc_exclude(texto: str) -> bool:
    """Linhas conhecidas de ruído de ``calc_exclude_triangles`` (não são a causa)."""
    low = str(texto or "").lower()
    return "calc_exclude_triangles" in low or "is not there, create it" in low


def _erros_log(log: str) -> list[str]:
    """Resumo curto e limpo do log do slicer para a UI/mensagem de erro.

    Filtra sempre o ruído ``calc_exclude_triangles`` (mesmo no fallback) e
    destaca primeiro as linhas de crash (Crashreporter/start crash report/
    falha de acesso), que nunca devem ficar escondidas pelo filtro.
    """
    linhas = [ln.strip() for ln in (log or "").splitlines() if ln.strip()]
    crash: list[str] = []
    erros: list[str] = []
    vistos: set[str] = set()
    for ln in linhas:
        low = ln.lower()
        if _eh_ruido_calc_exclude(ln):
            continue
        if ("crashreport" in low or "crash report" in low or "start crash" in low
                or "access violation" in low or "0xc0000005" in low):
            if ln not in vistos:
                vistos.add(ln)
                crash.append(ln)
            continue
        if "[error]" in low:
            txt = ln.split("]", 3)[-1].strip()
            if txt and txt not in vistos and not _eh_ruido_calc_exclude(txt):
                vistos.add(txt)
                erros.append(txt)
    if crash:
        out = crash[:4]
        if erros:
            out = out + ["Detalhes técnicos: " + "; ".join(erros[:6])]
        return out
    if erros:
        return erros[:12]
    return [ln for ln in linhas if not _eh_ruido_calc_exclude(ln)][-6:]


def _eh_codigo_crash(code) -> bool:
    """True para códigos de terminação anormal do processo do slicer."""
    try:
        c = int(code)
    except (TypeError, ValueError):
        return False
    return c in (0xC0000005, -1073741819, 0xC0000006, -1073741824, 0xC0000409, -1073740791,
                 3221225477, 3221226505, 0xC000001D, 0xC00000FD) or c < 0


def _detalhe_result_json(out_dir: Path) -> str:
    """O CLI da Bambu escreve result.json com o motivo exato quando falha."""
    p = out_dir / "result.json"
    if not p.is_file():
        return ""
    try:
        obj = json.loads(p.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return ""
    if not isinstance(obj, dict):
        return ""
    msg = str(obj.get("error_string") or "").strip()
    if not msg or msg.casefold() == "success.":
        return ""
    return msg


def _scripts_in_config(data: bytes) -> bool:
    try:
        txt = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return True
    # ``model_settings.config`` e ``slice_info.config`` são XML, não JSON;
    # não são analisados como configurações do slicer.
    if txt.lstrip().startswith("<"):
        return "post_process" in txt.casefold()
    try:
        obj = json.loads(txt)
    except ValueError:
        return True

    def contem(o) -> bool:
        if isinstance(o, dict):
            for k, v in o.items():
                if str(k).casefold() == "post_process":
                    vals = v if isinstance(v, list) else [v]
                    if any(str(x).strip() for x in vals):
                        return True
                if contem(v):
                    return True
        elif isinstance(o, list):
            return any(contem(x) for x in o)
        return False
    return contem(obj)


def garantir_sem_scripts(caminho: Path) -> None:
    if caminho.suffix.lower() != ".3mf":
        return
    z, _membros = _leitura.ler_zip(caminho)
    with z:
        for info in z.infolist():
            low = info.filename.lower()
            if info.is_dir() or not low.endswith((".config", ".json")):
                continue
            if info.file_size > 32 * 1024 * 1024:
                raise ErroPreparacao("3mf-grande", "Um ficheiro de configuração do 3MF é demasiado grande; nada foi fatiado.")
            if _scripts_in_config(_leitura.ler_bytes_membro(z, info, 32 * 1024 * 1024)):
                raise ErroPreparacao("post-process-ativo", "O 3MF contém post_process ativo. Por segurança não é fatiado nem aberto; aplica de novo pelo preparador para o remover.")


def consultar_lote(consultas: list[dict], perfil_dir: str | None = None, marca=None) -> dict:
    # Perfis Bambu e Anycubic vivem em catálogos separados. Sem marca explícita,
    # um nome Bambu identifica-se pelo prefixo; o resto mantém Anycubic.
    if marca is None:
        nomes = " ".join(str(c.get("name") or "") for c in consultas if isinstance(c, dict))
        marca = "bambu" if "bambu" in nomes.casefold() else "anycubic"
    store = _novo_store(marca)
    resultados = []
    origens = {}
    for c in consultas:
        kind, name = c.get("kind"), c.get("name")
        if kind not in KINDS or not name:
            raise ErroPreparacao("perfil-invalido", f"Consulta de perfil inválida: {kind!r}, {name!r}")
        try:
            preset = store.get(kind, name, c.get("printer"))
            cfg = store.resolve(kind, preset.name)
        except (LookupError, ValueError) as e:
            raise ErroPreparacao("perfil-oficial-indisponivel", f"Não foi possível ler o perfil oficial {name!r}: {e}") from e
        keys = c.get("keys")
        if keys:
            resultados.append({k: cfg.get(k) for k in keys if k in cfg})
        else:
            resultados.append({k: v for k, v in cfg.items() if not k.startswith("_")})
        origens[preset.name] = {"source": preset.source, "path": str(preset.path)}
    st = slicker_status(store)
    return {"origem": "direta", "resultados": resultados, "origens": origens,
            "slicer_versao": st.get("versao", ""), "slicer_exe": st.get("exe", ""),
            "fonte_perfis": st.get("fonte_perfis"), "slicer_instalado": st.get("slicer_instalado")}


# ---- G-code stats -------------------------------------------------------
def _ler_config_gcode(path: Path) -> dict[str, str]:
    cfg, dentro = {}, False
    try:
        with path.open(encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if line.startswith("; CONFIG_BLOCK_START"):
                    dentro = True
                elif line.startswith("; CONFIG_BLOCK_END"):
                    break
                elif dentro and line.startswith(";") and "=" in line:
                    k, v = line[1:].split("=", 1)
                    cfg[k.strip()] = v.strip()
    except OSError:
        pass
    return cfg


def gcode_stats(path: str | Path) -> dict:
    path = Path(path)
    stats: dict = {}
    # Os metadados de tempo/consumo ficam antes de `; CONFIG_BLOCK_START` em
    # Anycubic Slicer Next e Bambu Studio, mas o OrcaSlicer 2.5.x escreve-os
    # **depois** de `; CONFIG_BLOCK_END` (no fim do G-code). Saltamos apenas o
    # interior do bloco de configuração em vez de parar no seu início.
    dentro_config = False
    with path.open(encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if line.startswith("; CONFIG_BLOCK_START"):
                dentro_config = True
                continue
            if line.startswith("; CONFIG_BLOCK_END"):
                dentro_config = False
                continue
            if dentro_config:
                continue
            if not line.startswith(";"):
                continue
            body = line[1:].strip()
            sep = "=" if "=" in body else (":" if ":" in body else None)
            if not sep:
                continue
            k, v = (s.strip() for s in body.split(sep, 1))
            kl = k.lower()
            if "filament used [g]" in kl and "filament_g" not in stats:
                stats["filament_g"] = v.replace('"', "")
            elif "filament used [mm]" in kl and "filament_mm" not in stats:
                stats["filament_mm"] = v.replace('"', "")
            elif "total filament weight [g]" in kl and "filament_g" not in stats:
                stats["filament_g"] = v.replace('"', "")
            elif "total filament length [mm]" in kl and "filament_mm" not in stats:
                stats["filament_mm"] = v.replace('"', "")
            elif "total filament cost" in kl and "filament_cost" not in stats:
                stats["filament_cost"] = v.replace('"', "")
            elif "total layers count" in kl and "layers" not in stats:
                try:
                    stats["layers"] = int(float(v.split()[0]))
                except ValueError:
                    pass
            elif "total layer number" in kl and "layers" not in stats:
                try:
                    stats["layers"] = int(float(v.split()[0]))
                except ValueError:
                    pass
            elif "estimated printing time (normal mode)" in kl and "time_normal" not in stats:
                stats["time_normal"] = v.replace('"', "")
            elif "model printing time" in kl and "time_normal" not in stats:
                # Formato Bambu Studio: "14m 28s; total estimated time: 20m 44s".
                partes = re.split(r"total estimated time\s*:\s*", v, flags=re.IGNORECASE)
                stats["time_normal"] = partes[-1].strip().replace('"', "")
            elif "estimated first layer printing time (normal mode)" in kl and "first_layer_time" not in stats:
                stats["first_layer_time"] = v.replace('"', "")
    cfg = _ler_config_gcode(path)
    for key, dest in (("printer_settings_id", "printer"), ("print_settings_id", "process"),
                      ("filament_settings_id", "filament"), ("filament_type", "filament_type"),
                      ("layer_height", "layer_height"), ("wall_loops", "wall_loops"),
                      ("sparse_infill_density", "sparse_infill_density"),
                      ("nozzle_temperature", "nozzle_temperature"),
                      ("nozzle_temperature_initial_layer", "nozzle_temperature_initial_layer"),
                      ("filament_max_volumetric_speed", "filament_max_volumetric_speed"),
                      ("filament_flow_ratio", "filament_flow_ratio"), ("pressure_advance", "pressure_advance"),
                      ("enable_support", "enable_support"), ("support_type", "support_type"),
                      ("brim_type", "brim_type"), ("brim_width", "brim_width")):
        if key in cfg:
            val = cfg[key].split(",")[0].strip().strip('"')
            if re.fullmatch(r"-?\d+(?:\.\d+)?", val) and dest in {
                "layer_height", "wall_loops", "nozzle_temperature", "nozzle_temperature_initial_layer",
                "filament_max_volumetric_speed", "filament_flow_ratio", "pressure_advance", "brim_width",
            }:
                num = float(val)
                stats[dest] = int(num) if num.is_integer() else num
            else:
                stats[dest] = val
    bed_key = BED_KEYS.get(cfg.get("curr_bed_type", ""), "textured_plate_temp")
    if bed_key in cfg:
        n = _num(cfg[bed_key].split(",")[0])
        if n is not None:
            stats["bed_temperature"] = int(n) if n.is_integer() else n
    return stats


def gcode_suporte_stats(path: str | Path) -> dict:
    """Estimativa da extrusão marcada como suporte no G-code (mm e gramas).

    Lê ``;TYPE:`` (Orca/Anycubic) e ``; FEATURE:`` (Bambu) e soma o E positivo
    dos movimentos de extrusão nesses segmentos. Não é uma medição da
    impressora; é uma estimativa a partir do G-code gerado pelo slicer.
    """
    path = Path(path)
    tipo_atual = ""
    absoluto = True
    ultimo_e = 0.0
    total_mm = 0.0
    suporte_mm = 0.0
    diametro = 1.75
    densidade = 1.24
    try:
        with path.open(encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if line.startswith("; CONFIG_BLOCK_END"):
                    break
                if "filament_diameter" in line and "=" in line:
                    vals = re.findall(r"-?\d+(?:\.\d+)?", line.split("=", 1)[1])
                    if vals:
                        diametro = float(vals[0])
                elif "filament_density" in line and "=" in line:
                    vals = re.findall(r"-?\d+(?:\.\d+)?", line.split("=", 1)[1])
                    if vals:
                        densidade = float(vals[0])
    except OSError:
        pass
    try:
        with path.open(encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if line.startswith(";"):
                    corpo = line[1:].strip()
                    if line.startswith(";TYPE:"):
                        tipo_atual = corpo.split(":", 1)[1].strip()
                    elif line.startswith("; FEATURE:") or line.startswith(";FEATURE:"):
                        tipo_atual = corpo.split(":", 1)[1].strip()
                    continue
                if not line or line[0] not in "GMm":
                    continue
                cmd = line.split(";", 1)[0].strip()
                if cmd.startswith("M82"):
                    absoluto = True
                    continue
                if cmd.startswith("M83"):
                    absoluto = False
                    continue
                if cmd.startswith("G92"):
                    m = re.search(r"\bE(-?(?:\d+(?:\.\d*)?|\.\d+))", cmd)
                    if m:
                        ultimo_e = float(m.group(1))
                    continue
                if not (cmd.startswith("G1 ") or cmd.startswith("G0 ") or cmd.startswith("G2 ") or cmd.startswith("G3 ")):
                    continue
                m = re.search(r"\bE(-?(?:\d+(?:\.\d*)?|\.\d+))", cmd)
                if not m:
                    continue
                e = float(m.group(1))
                if absoluto:
                    delta = e - ultimo_e
                    ultimo_e = e
                else:
                    delta = e
                if delta > 0:
                    total_mm += delta
                    if "support" in tipo_atual.lower():
                        suporte_mm += delta
    except OSError:
        pass
    area = math.pi * (diametro / 2.0) ** 2

    def converter(mm: float) -> float:
        return area * mm / 1000.0 * densidade

    return {
        "suporte_mm": round(suporte_mm, 2), "suporte_g": round(converter(suporte_mm), 3),
        "total_extrusao_mm": round(total_mm, 2), "material_gcode_g": round(converter(total_mm), 3),
        "percentagem_extrusao_suporte": round(100.0 * suporte_mm / total_mm, 2) if total_mm else 0.0,
        "diametro_filamento_mm": diametro, "densidade_g_cm3": densidade,
        "metodo": "soma de extrusões em segmentos marcados como suporte no G-code; estimativa",
    }


def _project_stem(name: str) -> str:
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", str(name or "projeto")).strip(" .")
    name = re.sub(r"(\.gcode)+$", "", name, flags=re.IGNORECASE).strip(" .")
    return name or "projeto"


def _strip_gcode(src: Path, dst: Path) -> None:
    tmp = dst.with_name(dst.name + ".tmp-" + _sha_curto())
    try:
        with zipfile.ZipFile(src) as zin, zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
            for info in zin.infolist():
                name = info.filename
                if _GCODE_ENTRY.fullmatch(name) or name == "Metadata/slice_info.config":
                    continue
                data = zin.read(info)
                if name == "Metadata/_rels/model_settings.config.rels":
                    data = re.sub(rb'\s*<Relationship [^>]*\.gcode"[^>]*/>', b"", data)
                zout.writestr(info, data)
        os.replace(tmp, dst)
    finally:
        tmp.unlink(missing_ok=True)


# ---- fallback: perfis + geometria, sem CLI ------------------------------
def _texto_projeto(v):
    if isinstance(v, bool):
        return "1" if v else "0"
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)


def _config_projeto(store: PresetStore, printer: str, process: str, filaments: list[str],
                    overrides: dict | None = None, cores: list[str] | None = None) -> dict:
    """Constrói project_settings.config a partir dos perfis resolvidos (sem CLI)."""
    configs, fil_cfgs = _preset_configs(store, printer, process, filaments)
    overrides = overrides or {}
    placed = apply_overrides(configs, overrides, fil_cfgs[1:]) if overrides else {}
    avisos = _apply_colours(fil_cfgs, cores or [])
    base = _ler_config_referencia()
    cfg = copy.deepcopy(base)
    # Machine keys: preservar listas como no project_settings.config.
    for k, v in configs["machine"].items():
        if k.startswith("_") or k not in cfg or k in ("name", "inherits", "type", "from", "version", "setting_id"):
            continue
        if isinstance(cfg[k], list):
            cfg[k] = [_texto_projeto(x) for x in (v if isinstance(v, list) else [v])]
        elif not isinstance(v, list):
            cfg[k] = _texto_projeto(v)
    for k, v in configs["process"].items():
        if k.startswith("_") or k not in cfg or k in ("name", "inherits", "type", "from", "version", "setting_id"):
            continue
        if k in ("compatible_printers",):
            continue
        if isinstance(cfg[k], list):
            cfg[k] = [_texto_projeto(x) for x in (v if isinstance(v, list) else [v])]
        elif not isinstance(v, list):
            cfg[k] = _texto_projeto(v)
    for k in list(fil_cfgs[0].keys()):
        if k.startswith("_") or k in _IDENTITY or k in ("version", "setting_id", "instantiation",
                                                         "is_custom_defined", "filament_id",
                                                         "filament_adhesiveness_category") or k not in cfg:
            continue
        if not isinstance(cfg.get(k), list):
            continue
        vals = []
        for fc in fil_cfgs:
            v = fc.get(k)
            if isinstance(v, list):
                v = v[0] if v else ""
            vals.append(_texto_projeto(v))
        cfg[k] = vals
    cfg["printer_settings_id"] = printer
    cfg["print_settings_id"] = process
    cfg.setdefault("curr_bed_type", "Textured PEI Plate")
    cfg["filament_settings_id"] = filaments
    cfg["filament_colour"] = [c for c in (cores or [])] or [normalizar_cor(fc.get("default_filament_colour", [""])[0]) or "#f2754e" for fc in fil_cfgs]
    cfg["filament_colour_info"] = list(cfg["filament_colour"])
    cfg["filament_type"] = [_texto_projeto(fc.get("filament_type", ["PLA"])[0] if isinstance(fc.get("filament_type"), list) else fc.get("filament_type", "PLA")) for fc in fil_cfgs]
    n = len(fil_cfgs)
    marks = ["", *[""] * n, ""]
    for key, target in placed.items():
        idx = 0 if target == "process" else (n + 1 if target == "machine" else 1)
        for j in range(1, n + 1) if target == "filament" else (idx,):
            prev = marks[j].split(";") if marks[j] else []
            if key not in prev:
                prev.append(key)
            marks[j] = ";".join(sorted(prev))
    cfg["different_settings_to_system"] = marks
    cfg.pop("post_process", None)
    return cfg


def _referencia_3mf() -> Path:
    ref = recursos_dir() / "projetos-referencia" / _REFERENCIA_3MF
    if not ref.is_file():
        raise ErroPreparacao("referencia-ausente", "O projeto de referência incluído não existe.")
    return ref


def _ler_config_referencia() -> dict:
    """Lê as definições base do 3MF de referência; falha fechado se não servir."""
    ref = _referencia_3mf()
    try:
        with zipfile.ZipFile(ref) as z:
            if "Metadata/project_settings.config" not in set(z.namelist()):
                raise ErroPreparacao(
                    "referencia-invalida",
                    "O projeto de referência incluído não tem definições (project_settings.config).",
                )
            base = json.loads(z.read("Metadata/project_settings.config").decode("utf-8-sig"))
    except ErroPreparacao:
        raise
    except (OSError, ValueError, KeyError, RuntimeError, zipfile.BadZipFile) as e:
        raise ErroPreparacao(
            "referencia-invalida",
            "O projeto de referência incluído está corrompido ou não tem definições legíveis.",
        ) from e
    if not isinstance(base, dict) or not base:
        raise ErroPreparacao(
            "referencia-invalida",
            "O projeto de referência incluído não tem definições utilizáveis.",
        )
    return base


def _stl_triangulos(path: Path) -> tuple[list[tuple[float, float, float]], list[tuple[int, int, int]]]:
    dados = path.read_bytes()
    if len(dados) >= 84:
        n = int.from_bytes(dados[80:84], "little")
        if 84 + 50 * n == len(dados) and n > 0:
            if n > 2_500_000:
                raise ErroPreparacao("stl-gigante", "O STL é demasiado grande para gerar um projeto sem Slicer.")
            import struct
            tris = []
            for i in range(n):
                vals = struct.unpack_from("<12f", dados, 84 + 50 * i)
                tris.append((vals[3:6], vals[6:9], vals[9:12]))
            return _dedupe(tris)
    try:
        txt = dados.decode("ascii")
    except UnicodeDecodeError as e:
        raise ErroPreparacao("stl-invalido", "STL inválido para gerar o projeto.") from e
    verts = re.findall(r"(?im)^\s*vertex\s+(\S+)\s+(\S+)\s+(\S+)\s*$", txt)
    if not verts or len(verts) % 3:
        raise ErroPreparacao("stl-invalido", "STL ASCII inválido para gerar o projeto.")
    tris = []
    for i in range(0, len(verts), 3):
        pts = []
        for j in range(3):
            pts.append(tuple(float(x) for x in verts[i + j]))
        tris.append(tuple(pts))
    return _dedupe(tris)


def _dedupe(tris):
    idx: dict[tuple[float, float, float], int] = {}
    verts: list[tuple[float, float, float]] = []
    faces: list[tuple[int, int, int]] = []
    fmt = lambda p: (round(float(p[0]), 6), round(float(p[1]), 6), round(float(p[2]), 6))
    for tri in tris:
        ff = []
        for p in tri:
            key = fmt(p)
            if key not in idx:
                idx[key] = len(verts)
                verts.append(key)
            ff.append(idx[key])
        if len(set(ff)) == 3:
            faces.append(tuple(ff))
    return verts, faces


def _modelo_3mf_de_stl(path: Path) -> str:
    verts, faces = _stl_triangulos(path)
    if not faces:
        raise ErroPreparacao("stl-vazio", "O STL não contém triângulos utilizáveis.")
    from xml.sax.saxutils import escape
    nome = escape(path.name)
    v = "".join(f'<vertex x="{x:.6g}" y="{y:.6g}" z="{z:.6g}"/>' for x, y, z in verts)
    t = "".join(f'<triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in faces)
    return ('<?xml version="1.0" encoding="UTF-8"?>\n'
            '<model unit="millimeter" xml:lang="en-US" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">'
            f'<metadata name="Application">Preparar 3MF {VERSAO}</metadata>'
            f'<resources><object id="1" type="model" name="{nome}"><mesh><vertices>{v}</vertices>'
            f'<triangles>{t}</triangles></mesh></object></resources>'
            '<build><item objectid="1"/></build></model>')


_CONTENT_TYPES = ('<?xml version="1.0" encoding="UTF-8"?>'
                  '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                  '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                  '<Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>'
                  '<Default Extension="config" ContentType="application/xml"/>'
                  '<Default Extension="xml" ContentType="application/xml"/>'
                  '</Types>')
_RELS = ('<?xml version="1.0" encoding="UTF-8"?>'
         '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
         '<Relationship Target="/3D/3dmodel.model" Id="rel0" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>'
         '</Relationships>')


def _escrever_projeto_puro_sem_cli(destino: Path, modelo: Path | None, config: dict) -> None:
    """3MF válido com project_settings.config; sem G-code e sem envio para impressora."""
    cfg_bytes = (json.dumps(config, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    if modelo is not None and modelo.suffix.lower() == ".stl":
        modelo_xml = _modelo_3mf_de_stl(modelo).encode("utf-8")
        with zipfile.ZipFile(destino, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("[Content_Types].xml", _CONTENT_TYPES)
            z.writestr("_rels/.rels", _RELS)
            z.writestr("3D/3dmodel.model", modelo_xml)
            z.writestr("Metadata/project_settings.config", cfg_bytes)
        return
    # Sem modelo STL: usar o projeto de referência incluído e substituir só a configuração.
    ref = _referencia_3mf()
    _ler_config_referencia()
    tmp = destino.with_name(destino.name + ".tmp-" + _sha_curto())
    try:
        try:
            with zipfile.ZipFile(ref) as zin, zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
                viu = False
                for info in zin.infolist():
                    data = zin.read(info)
                    if info.filename == "Metadata/project_settings.config":
                        data = cfg_bytes
                        viu = True
                    zout.writestr(info, data)
                if not viu:
                    zout.writestr("Metadata/project_settings.config", cfg_bytes)
        except (OSError, RuntimeError, zipfile.BadZipFile) as e:
            raise ErroPreparacao(
                "referencia-invalida",
                "O projeto de referência incluído está corrompido ou não pode ser lido.",
            ) from e
        os.replace(tmp, destino)
    finally:
        tmp.unlink(missing_ok=True)


# ---- operações públicas ------------------------------------------------
def gerar_projeto_oficial(printer: str, process: str, filaments: list[str], overrides: dict | None = None,
                          modelo: str | Path | None = None, output_dir: str | Path | None = None,
                          output_name: str = "referencia", timeout_s: int = 240,
                          perfil_dir: str | None = None, filament_colours: list[str] | None = None,
                          marca: str | None = None) -> dict:
    m = marca_de_impressora(printer, marca)
    store = _novo_store(m.id)
    if not filaments:
        raise ErroPreparacao("sem-filamentos", "É necessário pelo menos um filamento para gerar o projeto.")
    overrides = overrides or {}
    out = Path(output_dir).expanduser().resolve() if output_dir else (dados_dir() / "cache" / "projeto" / _sha_curto()).resolve()
    out.mkdir(parents=True, exist_ok=True)
    stem = _project_stem(output_name)
    modelo_path = Path(modelo).expanduser().resolve() if modelo else None
    cores = [c for c in (filament_colours or []) if _HEX.fullmatch(str(c))]
    if not cores:
        cores = [normalizar_cor(fc) or "#f2754e" for fc in (["#f2754e"] * len(filaments))]
    # Os nomes/valores são validados antes de qualquer chamada ao CLI.
    try:
        configs, fil_cfgs = _preset_configs(store, printer, process, filaments)
        placed = apply_overrides(configs, overrides, fil_cfgs[1:]) if overrides else {}
        _apply_colours(fil_cfgs, cores)
    except (LookupError, ValueError) as e:
        raise ErroPreparacao("perfil-oficial-indisponivel", f"Não foi possível preparar os perfis oficiais: {e}") from e
    if store.exe is None:
        if m.id != "anycubic":
            raise ErroPreparacao(
                "slicer-ausente",
                f"O {m.slicer_nome} não está instalado: não é possível preparar o projeto {m.nome} com os perfis oficiais.",
            )
        modelo_stl = modelo_path if modelo_path is not None else None
        if modelo_stl is not None and modelo_stl.suffix.lower() != ".stl":
            raise ErroPreparacao("modelo-invalido", "A geração sem Slicer aceita STL (ou o modelo de referência).")
        config = _config_projeto(store, printer, process, filaments, overrides, cores)
        for i, nome in enumerate(filaments):
            if i < len(config.get("filament_colour", [])):
                config["filament_colour"][i] = cores[i] if i < len(cores) else config["filament_colour"][i]
        if "filament_colour_info" in config:
            config["filament_colour_info"] = list(config["filament_colour"])
        editavel = out / f"{stem}_project.3mf"
        _escrever_projeto_puro_sem_cli(editavel, modelo_stl, config)
        return {
            "ok": True, "elapsed_s": None, "printer": printer, "process": process, "filaments": filaments,
            "plates": [], "editable_3mf": str(editavel), "project_3mf": None,
            "sem_slicer": True, "avisos": ["Sem Slicer Next instalado: o projeto foi preparado com os perfis incluídos, mas não houve fatiamento de teste."],
            "fonte_perfis": _fonte_perfis(store), "overrides_aplicados": placed,
            "marca": m.id, "marca_nome": m.nome, "backend": m.backend, "slicer_nome": m.slicer_nome,
        }
    # Com Slicer: cópia controlada + CLI local (nunca imprime/envia).
    work = (dados_dir() / "cache" / "trabalho" / _sha_curto()).resolve()
    work.mkdir(parents=True, exist_ok=True)
    try:
        work_out = work / "out"
        work_out.mkdir()
        if modelo_path is None:
            ref = recursos_dir() / _REFERENCIA_STL
            if not ref.is_file():
                raise ErroPreparacao("modelo-referencia-ausente", "O modelo de referência não existe no pacote.")
            modelo_path = ref
        if not modelo_path.is_file():
            raise ErroPreparacao("modelo-ausente", f"O modelo não existe: {modelo_path}")
        if modelo_path.suffix.lower() != ".stl":
            raise ErroPreparacao("modelo-invalido", "A geração de projeto oficial aceita modelos STL.")
        if modelo_path.name.startswith("-"):
            raise ErroPreparacao("modelo-invalido", "Nomes de ficheiro iniciados por '-' não são aceites.")
        local = work / modelo_path.name
        shutil.copy2(modelo_path, local)
        settings = _write_settings(work, configs, fil_cfgs)
        started = time.time()
        code, log = _run_cli(store.exe, ["--slice", "0", "--outputdir", "out", *settings,
                                        "--export-3mf", f"{stem}.gcode.3mf",
                                        "--arrange", "1", "--orient", "0", "--ensure-on-bed", local.name],
                             work, timeout_s, marca=m.id)
        elapsed = round(time.time() - started, 1)
        gcodes = sorted(work_out.glob("plate_*.gcode"))
        projeto = work_out / f"{stem}.gcode.3mf"
        if code != 0 or not gcodes or not projeto.is_file():
            detalhe = " | ".join(_erros_log(log))
            extra = _detalhe_result_json(work_out)
            if extra:
                detalhe = (detalhe + " | " + extra).strip(" |")
            _crash = _eh_codigo_crash(code) or any("crash" in str(x).lower() for x in detalhe.split("|"))
            if _crash:
                raise ErroPreparacao(
                    "slicer-crash",
                    f"O {m.slicer_nome} fechou inesperadamente durante o fatiamento (código {code}). "
                    "Nada foi impresso nem enviado para a impressora; o original não foi alterado. "
                    "Podes tentar outra vez ou confirmar o perfil no próprio slicer. Detalhe técnico: " + detalhe[:800],
                    {"exit_code": code, "crash": True, "detalhe_tecnico": detalhe[:1500]})
            raise ErroPreparacao("slicer-cli-falhou",
                f"O {m.slicer_nome} não conseguiu gerar o projeto oficial. Havia de estar instalado e os perfis da impressora selecionada disponíveis. Nada do original foi alterado. Detalhe: "
                + detalhe[:1000], {"exit_code": code})
        plates = [{"gcode": str(g), **gcode_stats(g), "suporte": gcode_suporte_stats(g)} for g in gcodes]
        editavel = out / f"{stem}_project.3mf"
        _strip_gcode(projeto, editavel)
        copia_projeto = out / f"{stem}.gcode.3mf"
        shutil.copy2(projeto, copia_projeto)
        warnings = []
        cfg_g = _ler_config_gcode(gcodes[0])
        for key, val in (overrides or {}).items():
            if key in cfg_g:
                atual = cfg_g[key].split(",")[0].strip().strip('"')
                try:
                    igual = abs(float(atual.rstrip("%")) - float(str(val).rstrip("%"))) <= 1e-6
                except ValueError:
                    igual = atual.lower() == str(val).lower()
                if not igual:
                    warnings.append(f"{key}: pedido {val!r}, mas o G-code tem {atual!r}.")
        return {
            "ok": True, "elapsed_s": elapsed, "printer": printer, "process": process,
            "filaments": filaments, "plates": plates, "editable_3mf": str(editavel),
            "project_3mf": str(copia_projeto), "warnings": warnings,
            "overrides_aplicados": placed, "fonte_perfis": _fonte_perfis(store),
            "marca": m.id, "marca_nome": m.nome, "backend": m.backend, "slicer_nome": m.slicer_nome,
        }
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _marca_do_3mf(path: Path) -> str | None:
    """Descobre a marca a partir das identidades embutidas num 3MF (só leitura)."""
    try:
        with zipfile.ZipFile(path) as z:
            nomes = set(z.namelist())
            if "Metadata/project_settings.config" not in nomes:
                return None
            cfg = json.loads(z.read("Metadata/project_settings.config").decode("utf-8-sig"))
            if not isinstance(cfg, dict):
                return None
            for chave in ("printer_settings_id", "printer_model", "printer_vendor"):
                valor = cfg.get(chave)
                valores = valor if isinstance(valor, list) else [valor]
                for item in valores:
                    texto = str(item or "").strip()
                    if not texto:
                        continue
                    mid = normalizar_marca(texto) or marca_id_do_nome(texto)
                    if mid:
                        return mid
    except (OSError, ValueError, KeyError, RuntimeError, zipfile.BadZipFile):
        return None
    return None


def _exigir_marca_determinada(path: Path, marca):
    """Sem marca explícita, o 3MF tem de identificar uma marca conhecida."""
    if marca is not None and str(marca).strip():
        return marca
    if path.is_file() and path.suffix.lower() == ".3mf":
        detectada = _marca_do_3mf(path)
        if detectada is None:
            raise ErroPreparacao(
                "marca-indeterminada",
                "Não foi possível determinar a marca do 3MF. Indica a marca explicitamente; "
                "nada foi fatiado nem aberto por omissão.",
            )
        return detectada
    return None


def fatiar_teste(caminho_3mf: str | Path, output_dir: str | Path, output_name: str = "validacao",
                 timeout_s: int = 240, perfil_dir: str | None = None,
                 marca: str | None = None, impressora: str | None = None) -> dict:
    src = Path(caminho_3mf).expanduser().resolve()
    marca = _exigir_marca_determinada(src, marca)
    m = marca_de_impressora(impressora or (src.name if src.is_file() else ""), marca)
    store = _novo_store(m.id)
    if store.exe is None:
        raise ErroPreparacao(
            "slicer-ausente",
            f"O {m.slicer_nome} não está instalado: o projeto foi preparado, mas não houve fatiamento de teste.",
        )
    if not src.is_file() or src.suffix.lower() != ".3mf":
        raise ErroPreparacao("fatiamento-ficheiro-invalido", "O fatiamento de teste precisa de um 3MF existente.")
    garantir_sem_scripts(src)
    # Guarda contra crash do slicer em 3MF reconstruídos com muitos
    # tabuleiros/instâncias de outra marca (calc_exclude_triangles/Crashreporter).
    try:
        from motor.analisar import info_fatiamento_3mf

        _guarda = info_fatiamento_3mf(src)
    except Exception:
        _guarda = None
    if isinstance(_guarda, dict) and _guarda.get("seguro_para_cli") is False:
        raise ErroPreparacao(
            "slicer-crash-prevenido",
            "O fatiamento de teste não foi executado para evitar um fecho inesperado do "
            f"{m.slicer_nome}. " + str(_guarda.get("motivo") or "")
            + " Podes abrir o 3MF manualmente no slicer para confirmar; nada foi impresso nem enviado para a impressora.",
            {"multi_placa": bool(_guarda.get("multi_placa")), "total_placas": _guarda.get("total_placas"),
             "total_instancias": _guarda.get("total_instancias"),
             "triangulos_instanciados": _guarda.get("triangulos_instanciados")},
        )
    out = Path(output_dir).expanduser().resolve()
    out.mkdir(parents=True, exist_ok=True)
    work = (dados_dir() / "cache" / "trabalho" / _sha_curto()).resolve()
    work.mkdir(parents=True, exist_ok=True)
    try:
        local = work / "entrada.3mf"
        shutil.copy2(src, local)
        work_out = work / "out"
        work_out.mkdir()
        stem = _project_stem(output_name)
        sha_antes = _hash(local)
        code, log = _run_cli(store.exe, ["--slice", "0", "--outputdir", "out",
                                        "--export-3mf", f"{stem}.gcode.3mf",
                                        "--arrange", "0", "--orient", "0", "entrada.3mf"],
                             work, timeout_s, marca=m.id)
        gcodes = sorted(work_out.glob("plate_*.gcode"))
        if code != 0 or not gcodes:
            detalhe = " | ".join(_erros_log(log))
            extra = _detalhe_result_json(work_out)
            if extra:
                detalhe = (detalhe + " | " + extra).strip(" |")
            _crash = _eh_codigo_crash(code) or any("crash" in str(x).lower() for x in detalhe.split("|"))
            if _crash:
                raise ErroPreparacao(
                    "slicer-crash",
                    f"O {m.slicer_nome} fechou inesperadamente enquanto fatiava a cópia de teste (código {code}). "
                    "O 3MF preparado não foi alterado, o original fica intacto e nada foi impresso nem enviado "
                    "para a impressora. Costuma acontecer em 3MF com vários tabuleiros/peças de outra marca; "
                    "abre o ficheiro manualmente no slicer para confirmar. Detalhe técnico: " + detalhe[:800],
                    {"exit_code": code, "crash": True, "detalhe_tecnico": detalhe[:1500]})
            raise ErroPreparacao("fatiamento-falhou",
                f"O fatiamento local de teste não concluiu. O 3MF pode estar estruturalmente válido mas com definições que o {m.slicer_nome} rejeita. Nada foi enviado para a impressora. Detalhe: "
                + detalhe[:1000], {"exit_code": code})
        if _hash(local) != sha_antes:
            raise ErroPreparacao("fatiamento-alterou-copia", "O Slicer alterou a cópia usada no fatiamento de teste; a validação não é aceite.")
        plates = []
        for i, g in enumerate(gcodes, 1):
            target = out / (f"{stem}_{i}.gcode" if len(gcodes) > 1 else f"{stem}.gcode")
            shutil.copy2(g, target)
            plates.append({"gcode": str(target), **gcode_stats(target), "suporte": gcode_suporte_stats(target)})
        projeto = work_out / f"{stem}.gcode.3mf"
        if projeto.is_file():
            shutil.copy2(projeto, out / f"{stem}.gcode.3mf")
        cfg = _ler_config_gcode(out / (f"{stem}.gcode" if len(gcodes) == 1 else f"{stem}_1.gcode"))
        return {
            "ok": True, "printer": cfg.get("printer_settings_id", ""), "process": cfg.get("print_settings_id", ""),
            "filaments": cfg.get("filament_settings_id", ""), "plates": plates, "warnings": [],
            "sem_alteracao_da_copia": True, "fonte_perfis": _fonte_perfis(store),
            "marca": m.id, "marca_nome": m.nome, "backend": m.backend, "slicer_nome": m.slicer_nome,
        }
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _hash(path: Path) -> str:
    return sha256_ficheiro(path)


def abrir_no_slicer(caminho_3mf: str | Path, perfil_dir: str | None = None, marca: str | None = None) -> dict:
    alvo = Path(caminho_3mf).expanduser().resolve()
    marca = _exigir_marca_determinada(alvo, marca)
    m = marca_de_impressora(alvo.name if alvo.is_file() else "", marca)
    store = _novo_store(m.id)
    if store.exe is None:
        raise ErroPreparacao("slicer-ausente", f"O {m.slicer_nome} não está instalado nesta máquina.")
    if alvo.suffix.lower() != ".3mf" or not alvo.is_file():
        raise ErroPreparacao("abertura-ficheiro-invalido", "Só é possível abrir no Slicer um ficheiro .3mf preparado que exista.")
    garantir_sem_scripts(alvo)
    try:
        subprocess.Popen([str(store.exe), str(alvo)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, close_fds=True, cwd=str(alvo.parent))
    except OSError as e:
        raise ErroPreparacao("slicer-abrir-falhou", f"Não foi possível abrir o {m.slicer_nome}: {e}") from e
    return {"caminho": str(alvo), "mensagem": f"Pedido de abertura enviado ao {m.slicer_nome} (só a janela; não fatia nem imprime).",
            "slicer_versao": slicker_status(store).get("versao", ""), "slicer_exe": str(store.exe),
            "origem_ponte": "direta", "nunca_impresso": True, "nao_fatiado_ao_abrir": True,
            "marca": m.id, "marca_id": m.id, "marca_nome": m.nome, "backend": m.backend, "slicer_nome": m.slicer_nome}
