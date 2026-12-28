"""Serviço da aplicação: planos, slots, calibrações, IA, aplicar/validar/abrir.

É a única camada que grava planos/saídas. O motor continua a ser quem decide
bloqueios, confirmação, preservação e abertura; aqui só se guardam os
resultados e se preparam os caminhos ao lado do executável.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path

from ia.aplicacao import aplicar_ia_ao_plano
from ia.cliente import config_publica, guardar_config, ler_config, pedir_ia, testar_conexao
from ia.seguranca_chave import tem_chave
from motor import VERSAO
from motor.analisar import analisar
from motor.caminhos import app_dir, backups_dir, cache_dir, logs_dir, temp_dir
from motor.calibracoes import (
    estado_calibracao_slot, guardar_calibracao, listar_calibracoes, remover_calibracao,
    valores_perfil_oficial,
)
from motor.impressoras import marcas_disponiveis
from motor.caminhos import dados_dir, dados_base_dir, dados_base_dir as _db
from motor.comparacao import comparar_plano
from motor.cores import normalizar_cor
from motor.erros import ErroPreparacao
from motor.abrir import abrir_plano
from motor.preparar import _sha_file, _escrever_json, _relatorio_plano, aplicar, propor, validar
from motor.regras import _validar as validar_regras, caminho_regras, ler_yaml, limpar_cache as limpar_cache_regras, resumo_regras, obter_regras
from ponte_slicer import cli
from ponte_slicer.marcas import marca_de_impressora
from . import assistente, escritas
from .migracao import normalizar_slots

BICOS = ("0.25", "0.4", "0.6")
MATERIAIS = ("", "PLA", "PLA+", "PETG")
_ID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


def _agora() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _id() -> str:
    return str(uuid.uuid4())


def _validar_id(valor: str, nome: str = "id") -> str:
    if not isinstance(valor, str) or not _ID.fullmatch(valor.strip()):
        raise ErroPreparacao("id-invalido", f"Identificador inválido ({nome}).")
    return valor.strip()


def _escrita_atomica(path: Path, texto: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(texto)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _json(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, indent=2) + "\n"


# ---- trabalhos carregados -------------------------------------------------
def novo_trabalho_dir() -> tuple[str, Path]:
    tid = _id()
    p = (dados_dir() / "trabalhos" / tid).resolve()
    p.mkdir(parents=True, exist_ok=False)
    return tid, p


def nome_ficheiro_seguro(nome: str) -> str:
    nome = str(nome or "").replace("\\", "/")
    nome = nome.split("/")[-1]
    nome = "".join(ch for ch in nome if ch >= " " and ch != "\x7f").strip(" .")
    nome = re.sub(r'[<>:"|?*]', "_", nome)[:150]
    if not nome:
        raise ErroPreparacao("nome-invalido", "Nome de ficheiro inválido.")
    if Path(nome).suffix.lower() not in (".3mf", ".stl"):
        raise ErroPreparacao("extensao-nao-suportada", "Só são aceites ficheiros .3mf ou .stl.")
    return nome


def _pasta_trabalho(tid: str) -> Path:
    tid = _validar_id(tid, "trabalho")
    p = (dados_dir() / "trabalhos" / tid).resolve()
    if not p.is_dir():
        raise ErroPreparacao("trabalho-inexistente", "O ficheiro carregado já não está disponível; carrega-o de novo.")
    return p


def obter_trabalho(tid: str) -> dict:
    p = _pasta_trabalho(tid)
    ficheiros = [f for f in p.iterdir() if f.is_file() and f.suffix.lower() in (".3mf", ".stl")]
    if not ficheiros:
        raise ErroPreparacao("trabalho-inexistente", "O ficheiro carregado já não está disponível; carrega-o de novo.")
    f = ficheiros[0]
    return {"trabalho_id": tid, "nome": f.name, "caminho": str(f.resolve()), "tamanho_bytes": f.stat().st_size}


def listar_trabalhos(limite: int = 50) -> list[dict]:
    """Ficheiros já carregados (para o modo lote e o histórico de trabalhos)."""
    raiz = dados_dir() / "trabalhos"
    if not raiz.is_dir():
        return []
    itens: list[dict] = []
    try:
        pastas = sorted((p for p in raiz.iterdir() if p.is_dir()),
                        key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        return []
    for pasta in pastas[:max(1, min(200, int(limite or 50)))]:
        try:
            ficheiros = [f for f in pasta.iterdir() if f.is_file() and f.suffix.lower() in (".3mf", ".stl")]
            if not ficheiros:
                continue
            f = ficheiros[0]
            itens.append({
                "trabalho_id": pasta.name, "nome": f.name, "tamanho_bytes": f.stat().st_size,
                "carregado_em": datetime.fromtimestamp(f.stat().st_mtime, timezone.utc).isoformat(timespec="seconds"),
            })
        except OSError:
            continue
    return itens


# ---- slots e regras -------------------------------------------------------
def ler_slots() -> list[dict]:
    p = dados_dir() / "slots.json"
    try:
        bruto = json.loads(p.read_text(encoding="utf-8-sig")) if p.is_file() else []
    except (OSError, ValueError):
        bruto = []
    return normalizar_slots(bruto)


def guardar_slots(dados) -> list[dict]:
    if isinstance(dados, dict) and "slots" in dados:
        dados = dados.get("slots")
    if not isinstance(dados, list):
        raise ErroPreparacao("slots-invalidos", "Os slots têm de ser uma lista.")
    slots = normalizar_slots(dados)
    for s in slots:
        mat = str(s.get("material") or "").strip().upper()
        if mat not in MATERIAIS:
            raise ErroPreparacao("material-invalido", f"Material inválido no slot {s['indice']}: usa PLA, PLA+ ou PETG.")
        s["material"] = mat
        s["marca"] = str(s.get("marca") or "").strip()[:80]
        s["nome"] = str(s.get("nome") or "").strip()[:80]
        cor = str(s.get("cor") or "").strip()
        if cor:
            s["cor"] = normalizar_cor(cor) or cor[:32]
        else:
            s["cor"] = ""
    _escrita_atomica(dados_dir() / "slots.json", _json(slots))
    return slots


def ler_regras_texto() -> dict:
    p = caminho_regras()
    if not p.is_file():
        raise ErroPreparacao("regras-ausentes", "O ficheiro de regras não existe.")
    texto = p.read_text(encoding="utf-8-sig")
    return {"texto": texto, "resumo": resumo_regras(obter_regras())}


def guardar_regras_texto(texto: str) -> dict:
    if not isinstance(texto, str) or not texto.strip():
        raise ErroPreparacao("regras-invalidas", "O texto das regras está vazio.")
    normal = validar_regras(ler_yaml(texto))
    _escrita_atomica(caminho_regras(), texto)
    limpar_cache_regras()
    return {"texto": texto, "resumo": resumo_regras(normal)}


def _slots_estado() -> list[dict]:
    return ler_slots()


def _impressora_atual() -> str:
    try:
        cfg = assistente.ler()
        return str(cfg.get("impressora_id") or cfg.get("impressora") or "")
    except Exception:
        return ""


def calibracoes_resumo() -> dict:
    slots = _slots_estado()
    cals = listar_calibracoes()
    estados = []
    for s in slots:
        mat = str(s.get("material") or "").strip().upper()
        if not mat:
            continue
        for bico in BICOS:
            e = estado_calibracao_slot(s, mat, bico, impressora=_impressora_atual())
            if e.get("estado") != "nenhuma":
                estados.append({"slot": s["indice"], "material": mat, "bico_mm": bico, **e})
    return {"slots": slots, "calibracoes": cals, "estados": estados, "regras": resumo_regras(obter_regras())}


def perfil_oficial_calibracao(material: str, bico_mm: str, impressora: str | None = None) -> dict:
    """Valores de referência do perfil oficial do slicer (leitura apenas)."""
    return valores_perfil_oficial(material, bico_mm, impressora or _impressora_atual())


def guardar_calibracao_api(dados: dict) -> dict:
    campos = dict(dados or {})
    campos.pop("id", None) if campos.get("novo") else None
    if not campos.get("id"):
        campos.setdefault("impressora", _impressora_atual())
    return guardar_calibracao(campos, slots=ler_slots())


# ---- planos ---------------------------------------------------------------
def _caminho_plano(pid: str) -> Path:
    return (dados_dir() / "planos" / (_validar_id(pid, "plano") + ".json")).resolve()


def carregar_plano(pid: str) -> dict:
    p = _caminho_plano(pid)
    try:
        plano = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise ErroPreparacao("plano-inexistente", "O plano já não existe ou não é legível. Propõe de novo.") from e
    if not isinstance(plano, dict) or plano.get("plano_id") != pid:
        raise ErroPreparacao("plano-invalido", "O ficheiro de plano não é válido.")
    # Planos antigos não traziam marca/backend; a omissão histórica é Anycubic.
    op = plano.get("opcoes")
    if isinstance(op, dict):
        m = marca_de_impressora(op.get("impressora"), op.get("marca_id") or op.get("marca"))
        op.setdefault("marca", m.nome)
        op.setdefault("marca_id", m.id)
        op.setdefault("backend", m.backend)
        op.setdefault("slicer", m.slicer_nome)
        op.setdefault("perfil_id", op.get("impressora") or "")
    fonte = plano.get("fonte")
    if isinstance(fonte, dict):
        m2 = marca_de_impressora(op.get("impressora") if isinstance(op, dict) else None,
                                 (op or {}).get("marca_id") if isinstance(op, dict) else None)
        fonte.setdefault("marca", m2.nome)
        fonte.setdefault("marca_id", m2.id)
        fonte.setdefault("backend", m2.backend)
        fonte.setdefault("slicer_nome", m2.slicer_nome)
    return plano


def salvar_plano(plano: dict) -> tuple[Path, str]:
    pid = _validar_id(str(plano.get("plano_id") or ""), "plano")
    plano["atualizado_em"] = _agora()
    plano["requer_confirmacao"] = True
    p = _caminho_plano(pid)
    _escrita_atomica(p, _json(plano))
    return p, _sha_file(p)


def plano_publico(plano: dict) -> dict:
    pub = {k: v for k, v in plano.items() if k != "_interno"}
    pub["requer_confirmacao"] = True
    return pub


def _anexar_sha(plano: dict, p: Path) -> dict:
    pub = plano_publico(plano)
    pub["sha256_plano"] = _sha_file(p)
    return pub


def estado() -> dict:
    marcas = []
    try:
        marcas = marcas_disponiveis()
    except Exception:
        marcas = []
    slicers = {m.get("marca_id"): m for m in marcas if isinstance(m, dict)}
    slicer_padrao = cli.slicker_status()
    slicer_actual = slicers.get(assistente.ler().get("marca_id")) or slicer_padrao
    return {
        "versao": VERSAO, "dados_dir": str(dados_dir()), "dados_base_dir": str(dados_base_dir()),
        "programa_dir": str(app_dir()), "cache_dir": str(cache_dir()), "tmp_dir": str(temp_dir()),
        "logs_dir": str(logs_dir()), "backups_dir": str(backups_dir()),
        "appimage": bool(os.environ.get("APPIMAGE")),
        "modo": "appimage" if os.environ.get("APPIMAGE") else ("portatil" if getattr(sys, "frozen", False) else "fonte"),
        "slicer": cli.slicker_status(), "ia": config_publica(),
        "marcas": marcas, "slicers": slicers, "slicer_atual": slicer_actual,
        "calibracoes_total": len(listar_calibracoes()),
        "assistente_concluido": bool(assistente.ler().get("concluido")),
        "nunca_imprime": True, "nunca_altera_original": True, "nunca_escreve_no_slicer": True,
        "avisos": [
            "O programa nunca envia para a impressora nem inicia impressões; a ordem de impressão é dada por ti no slicer.",
            "O original nunca é alterado; cada Aplicar cria uma nova pasta de saída.",
            "Os slicers suportados são lidos e chamados diretamente; os perfis oficiais instalados são usados sem escrita.",
        ],
    }


def assistente_publico() -> dict:
    return assistente.publico()


def guardar_assistente(dados: dict) -> dict:
    return assistente.guardar(dados)


def migracao_info() -> dict:
    p = dados_dir() / "migracao.json"
    try:
        obj = json.loads(p.read_text(encoding="utf-8-sig"))
        return obj if isinstance(obj, dict) else {}
    except (OSError, ValueError):
        return {}


def escritas_manifesto() -> dict:
    return escritas.manifesto()


def testar_ia(dados: dict) -> dict:
    """Testa a ligação à IA sem gravar a chave. Devolve sempre um resultado simples."""
    if not isinstance(dados, dict):
        raise ErroPreparacao("ia-config-invalida", "Configuração de IA inválida.")
    provedor = str(dados.get("provider") or "").strip() or None
    modelo = str(dados.get("model") or "").strip() or None
    chave = dados.get("api_key")
    if not isinstance(chave, str) or not chave.strip():
        chave = None
    return testar_conexao(provedor=provedor, modelo=modelo, chave=chave)


def abrir_pasta_api(dados: dict) -> dict:
    if not isinstance(dados, dict):
        raise ErroPreparacao("pedido-invalido", "Pedido inválido.")
    tipo = str(dados.get("tipo") or "dados")
    if tipo == "saida":
        return escritas.abrir_pasta_saida(str(dados.get("plano_id") or ""))
    if tipo == "dados":
        return escritas.abrir_pasta_dados()
    if tipo == "backups":
        p = backups_dir()
        p.mkdir(parents=True, exist_ok=True)
        return escritas.abrir_no_explorador(p)
    raise ErroPreparacao("pasta-invalida", "Tipo de pasta desconhecido.")


def listar_planos(limite: int = 30, q: str | None = None) -> list[dict]:
    d = dados_dir() / "planos"
    if not d.is_dir():
        return []
    limite = max(1, min(100, int(limite or 30)))
    consulta = str(q or "").strip().casefold()
    itens = []
    for p in sorted(d.glob("*.json"), key=lambda x: x.stat().st_mtime, reverse=True):
        try:
            pl = json.loads(p.read_text(encoding="utf-8"))
            if not isinstance(pl, dict) or not pl.get("plano_id"):
                continue
            item = {
                "plano_id": pl["plano_id"], "criado_em": pl.get("criado_em"), "atualizado_em": pl.get("atualizado_em"),
                "tipo": pl.get("tipo"), "objetivo": (pl.get("opcoes") or {}).get("objetivo"),
                "bico_mm": (pl.get("opcoes") or {}).get("bico_mm"),
                "marca": (pl.get("opcoes") or {}).get("marca") or (pl.get("fonte") or {}).get("marca") or "Anycubic",
                "marca_id": (pl.get("opcoes") or {}).get("marca_id") or (pl.get("fonte") or {}).get("marca_id") or "anycubic",
                "nome_ficheiro": ((pl.get("analise") or {}).get("ficheiro") or {}).get("nome", ""),
                "pode_aplicar": bool(pl.get("pode_aplicar")), "ia": (pl.get("ia") or {}).get("estado"),
                "aplicado": bool(pl.get("aplicado_em")), "validado": bool((pl.get("validacao") or {}).get("valido")),
                "aberto": bool(pl.get("aberto_em")),
            }
            if consulta:
                alvo = " ".join(str(item.get(k) or "") for k in (
                    "nome_ficheiro", "plano_id", "marca", "objetivo", "bico_mm", "tipo", "ia", "criado_em")).casefold()
                if consulta not in alvo:
                    continue
            itens.append(item)
            if len(itens) >= limite:
                break
        except (OSError, ValueError):
            continue
    return itens


def obter_plano_publico(pid: str) -> dict:
    plano = carregar_plano(pid)
    p = _caminho_plano(pid)
    return _anexar_sha(plano, p)


def relatorio_plano(pid: str, formato: str = "html"):
    """Relatório HTML/PDF imprimível de um plano de preparação normal."""
    from motor.malha import caixa, ler_malha, validar_malha
    from motor.relatorio_prep import agora_iso, html_relatorio, pdf_relatorio, preview_dados

    plano = carregar_plano(pid)
    sha_plano = _sha_file(_caminho_plano(pid))
    op = plano.get("opcoes") or {}
    fonte = plano.get("fonte") or {}
    rel = None
    if plano.get("relatorio") and Path(plano["relatorio"]).is_file():
        try:
            rel = json.loads(Path(plano["relatorio"]).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            rel = None
    validacao = plano.get("validacao") or {}
    hashes = [("SHA-256 do ficheiro original", plano.get("sha256_original")),
              ("SHA-256 do plano", sha_plano)]
    if plano.get("saida_3mf_sha256"):
        hashes.append(("SHA-256 do 3MF preparado", plano["saida_3mf_sha256"]))
    if rel and isinstance(rel.get("hashes"), dict):
        for k, v in rel["hashes"].items():
            hashes.append((f"Relatório de aplicação — {k}", v))
    identificacao = [
        ("Plano", plano.get("plano_id")), ("Tipo", plano.get("tipo")),
        ("Trabalho / ficheiro", (plano.get("ficheiro_original") or {}).get("nome")
         or Path(str(plano.get("caminho_entrada") or "")).name),
        ("Criado em", plano.get("criado_em")), ("Aplicado em", plano.get("aplicado_em") or "—"),
        ("Pasta de saída", plano.get("pasta_saida") or "—"),
    ]
    pintura = (plano.get("analise") or {}).get("pintura") or {}
    parametros = [
        ("Marca", op.get("marca")), ("Impressora", op.get("impressora_rotulo") or op.get("impressora")),
        ("Bico", f"{op.get('bico_mm')} mm"), ("Objetivo", op.get("objetivo")),
        ("Suporte candidato", op.get("suporte_variante") or "—"),
        ("Estado IA", (plano.get("ia") or {}).get("estado") if isinstance(plano.get("ia"), dict) else None),
        ("Pintura/cores no original", f"{pintura.get('atributos', 0)} atributo(s)" if pintura else "—"),
        ("Ligação à impressora", "nenhuma — nunca imprime nem envia para a impressora"),
    ]
    perfis = [
        ("Tipo de perfis", fonte.get("tipo")), ("Slicer", fonte.get("slicer") or op.get("slicer")),
        ("Origem dos perfis", fonte.get("fonte_perfis") or "—"),
        ("Máquina", fonte.get("maquina") or op.get("impressora")),
        ("Processo", fonte.get("processo") or "—"),
        ("Filamentos", ", ".join(fonte.get("filamentos") or []) or "—"),
    ]
    avisos = []
    for a in list(plano.get("avisos") or []):
        if isinstance(a, dict) and a.get("mensagem") and a["mensagem"] not in avisos:
            avisos.append(a["mensagem"])
    if rel and isinstance(rel.get("avisos"), list):
        for a in rel["avisos"]:
            msg = a.get("mensagem") if isinstance(a, dict) else a
            if isinstance(msg, str) and msg not in avisos:
                avisos.append(msg)
    preview = None
    alvo = None
    if plano.get("saida_3mf") and Path(plano["saida_3mf"]).is_file():
        alvo = Path(plano["saida_3mf"])
    elif str(plano.get("caminho_entrada") or "").lower().endswith(".stl") and Path(str(plano["caminho_entrada"])).is_file():
        alvo = Path(plano["caminho_entrada"])
    if alvo is not None:
        try:
            malha, _meta = ler_malha(alvo)
            val = validar_malha(malha)
            (x0, y0, z0), (x1, y1, z1) = caixa(malha)
            preview = preview_dados({
                "partes": [{
                    "dimensoes_mm": {"x": round(x1 - x0, 3), "y": round(y1 - y0, 3), "z": round(z1 - z0, 3)},
                    "volume_mm3": round(val["volume_mm3"], 2), "papel_conectores": "modelo único",
                }],
            }, [malha], largura=640, altura=440)
        except Exception:
            preview = None
    checklist = [
        "Confirmar que o ficheiro original não foi alterado (SHA-256 acima).",
        "Abrir o 3MF preparado no slicer da marca e confirmar a máquina, o bico, o processo e os filamentos.",
        "Confirmar a orientação, a primeira camada, o brim e eventuais suportes.",
        "Em 3MF pintado/multicor, confirmar as cores dos objetos pintados.",
        "Em 3MF com G-code personalizado, confirmar pausas/trocas de cor e instruções personalizadas.",
        "Confirmar que nada foi impresso nem enviado para a impressora por esta aplicação.",
    ]
    ctx = {
        "titulo": "Relatório de preparação",
        "subtitulo": f"{(plano.get('ficheiro_original') or {}).get('nome') or Path(str(plano.get('caminho_entrada') or '')).name} · plano {str(pid)[:8]}",
        "gerado_em": agora_iso(), "versao_app": VERSAO,
        "identificacao": identificacao, "parametros": parametros, "perfis": perfis,
        "cortes": [], "partes": [{
            "indice": 1, "papel": "3MF" if plano.get("tipo") == "3mf" else "STL",
            "dimensoes_mm": (preview["partes"][0].get("dimensoes_mm") if preview else None),
            "volume_mm3": (preview["partes"][0].get("volume_mm3") if preview else None),
            "validado": validacao.get("valido") is True,
            "tempo_s": None, "material_g": None,
            "arquivo_3mf": Path(plano["saida_3mf"]).name if plano.get("saida_3mf") else None,
        }],
        "hashes": hashes, "avisos": avisos, "checklist": checklist,
    }
    if str(formato).lower() == "pdf":
        return pdf_relatorio(ctx, preview), "application/pdf", f"relatorio_{str(pid)[:8]}.pdf"
    return html_relatorio(ctx, preview), "text/html; charset=utf-8", f"relatorio_{str(pid)[:8]}.html"


# ---- presets de trabalho, lote, comparação, IA controlada e migração ------

CAMPOS_PRESET_TRABALHO = ("bico_mm", "objetivo", "impressora", "marca_id", "suporte_variante", "usar_ia")


def _caminho_presets_trabalho() -> Path:
    return dados_dir() / "presets_trabalho.json"


def listar_presets_trabalho() -> list[dict]:
    p = _caminho_presets_trabalho()
    try:
        obj = json.loads(p.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return []
    lista = obj.get("presets") if isinstance(obj, dict) else None
    if not isinstance(lista, list):
        return []
    return [x for x in lista if isinstance(x, dict) and x.get("id") and x.get("nome")]


def _gravar_presets_trabalho(lista: list[dict]) -> None:
    _escrita_atomica(_caminho_presets_trabalho(),
                     _json({"schema": 1, "presets": lista, "atualizado_em": _agora()}))


def guardar_preset_trabalho(dados: dict) -> dict:
    if not isinstance(dados, dict):
        raise ErroPreparacao("pedido-invalido", "Pedido de preset inválido.")
    nome = str(dados.get("nome") or "").strip()
    if not (1 <= len(nome) <= 80):
        raise ErroPreparacao("preset-invalido", "Indica um nome para o preset (1 a 80 caracteres).")
    opcoes = dados.get("opcoes") if isinstance(dados.get("opcoes"), dict) else {}
    limpo: dict = {}
    for k in CAMPOS_PRESET_TRABALHO:
        if k not in opcoes or opcoes[k] is None:
            continue
        v = opcoes[k]
        if k == "bico_mm":
            v = str(v).replace(",", ".").strip()
            if v not in BICOS:
                raise ErroPreparacao("preset-invalido", "Bico inválido no preset (0.25, 0.4 ou 0.6).")
        elif k == "usar_ia":
            v = bool(v)
        else:
            v = str(v).strip()
            if len(v) > 200:
                raise ErroPreparacao("preset-invalido", "Um valor do preset é demasiado longo.")
        limpo[k] = v
    if not limpo:
        raise ErroPreparacao("preset-invalido", "O preset não tem opções de trabalho válidas.")
    lista = listar_presets_trabalho()
    pid = str(dados.get("id") or "").strip()
    if pid and len(pid) > 64:
        raise ErroPreparacao("preset-invalido", "Identificador de preset inválido.")
    existente = next((p for p in lista if p.get("id") == pid), None) if pid else None
    if existente is None:
        if any(str(p.get("nome") or "").casefold() == nome.casefold() for p in lista):
            raise ErroPreparacao("preset-duplicado", "Já existe um preset de trabalho com esse nome.")
        pid = pid or uuid.uuid4().hex[:12]
    agora = _agora()
    item = {
        "id": pid, "nome": nome, "opcoes": limpo,
        "criado_em": (existente or {}).get("criado_em") or agora, "atualizado_em": agora,
    }
    if existente is not None:
        lista[lista.index(existente)] = item
    else:
        lista.append(item)
    _gravar_presets_trabalho(lista)
    return {"preset": item, "presets": lista}


def remover_preset_trabalho(pid: str) -> dict:
    lista = listar_presets_trabalho()
    novos = [p for p in lista if p.get("id") != str(pid or "")]
    if len(novos) == len(lista):
        raise ErroPreparacao("preset-inexistente", "O preset de trabalho indicado não existe.")
    _gravar_presets_trabalho(novos)
    return {"removidos": len(lista) - len(novos), "presets": novos}


def propor_lote(trabalho_ids, bico: str = "0.4", objetivo: str = "equilibrado",
                usar_ia: bool = False, impressora: str | None = None) -> dict:
    """Modo lote: propõe (sem aplicar) um plano por trabalho, com o mesmo bico/objetivo.

    Cada item é independente: uma falha num trabalho não impede os restantes.
    Nunca aplica, imprime, envia ou altera o original; a confirmação + SHA
    continua a ser exigida por plano no fluxo normal.
    """
    if not isinstance(trabalho_ids, list) or not trabalho_ids:
        raise ErroPreparacao("lote-invalido", "Indica pelo menos um trabalho para o modo lote.")
    if len(trabalho_ids) > 20:
        raise ErroPreparacao("lote-invalido", "O modo lote aceita no máximo 20 trabalhos por pedido.")
    itens: list[dict] = []
    for tid in trabalho_ids:
        tid_s = str(tid or "")
        try:
            t = obter_trabalho(tid_s)
            plano = propor_trabalho(tid_s, str(bico or "0.4"), str(objetivo or "equilibrado"), bool(usar_ia))
            itens.append({
                "trabalho_id": tid_s, "nome": t["nome"], "ok": True,
                "plano_id": plano.get("plano_id"), "pode_aplicar": bool(plano.get("pode_aplicar")),
                "bloqueios": [b.get("codigo") for b in (plano.get("bloqueios") or []) if isinstance(b, dict)],
                "ia": (plano.get("ia") or {}).get("estado"),
            })
        except ErroPreparacao as e:
            itens.append({"trabalho_id": tid_s, "ok": False, "erro": {"codigo": e.codigo, "mensagem": e.mensagem}})
        except Exception as e:  # nunca deixar um item rebentar o lote inteiro
            itens.append({"trabalho_id": tid_s, "ok": False,
                          "erro": {"codigo": "erro-interno", "mensagem": f"Falha inesperada ({type(e).__name__})."}})
    return {
        "itens": itens, "total": len(itens), "ok": sum(1 for i in itens if i["ok"]),
        "falhas": sum(1 for i in itens if not i["ok"]),
        "nunca_aplicou": True,
        "nota": "Modo lote só propõe planos; cada plano tem de ser revisto e confirmado individualmente com o SHA.",
    }


def comparar_planos_lado_a_lado(pid_a: str, pid_b: str) -> dict:
    """Comparação lado a lado de dois planos (parâmetros, estado e configuração)."""
    from motor.preparar import _BOOKKEEPING

    a = carregar_plano(pid_a)
    b = carregar_plano(pid_b)

    def resumo(pl: dict) -> dict:
        op = pl.get("opcoes") or {}
        return {
            "plano_id": pl.get("plano_id"), "tipo": pl.get("tipo"), "criado_em": pl.get("criado_em"),
            "impressora": op.get("impressora"), "marca": op.get("marca"), "bico_mm": op.get("bico_mm"),
            "objetivo": op.get("objetivo"), "suporte_variante": op.get("suporte_variante"),
            "ia": (pl.get("ia") or {}).get("estado"), "pode_aplicar": bool(pl.get("pode_aplicar")),
            "aplicado": bool(pl.get("aplicado_em")), "validado": bool((pl.get("validacao") or {}).get("valido")),
            "bloqueios": [x.get("codigo") for x in (pl.get("bloqueios") or []) if isinstance(x, dict)],
            "n_avisos": len(pl.get("avisos") or []),
            "original_sha256": pl.get("sha256_original"),
            "saida_3mf_sha256": pl.get("saida_3mf_sha256"),
        }

    def config(pl: dict) -> dict:
        if pl.get("tipo") == "3mf":
            cfg = (pl.get("_interno") or {}).get("config_final")
            if isinstance(cfg, dict):
                return {k: v for k, v in cfg.items() if k not in _BOOKKEEPING and k != "different_settings_to_system"}
        ov = (pl.get("_interno") or {}).get("overrides")
        return dict(ov) if isinstance(ov, dict) else {}

    ca, cb = config(a), config(b)
    difs = []
    for k in sorted(set(ca) | set(cb)):
        va, vb = ca.get(k), cb.get(k)
        if va != vb:
            difs.append({"chave": k, "a": va, "b": vb})
    iguais = {
        "tipo": a.get("tipo") == b.get("tipo"),
        "impressora": (a.get("opcoes") or {}).get("impressora") == (b.get("opcoes") or {}).get("impressora"),
        "bico_mm": (a.get("opcoes") or {}).get("bico_mm") == (b.get("opcoes") or {}).get("bico_mm"),
        "objetivo": (a.get("opcoes") or {}).get("objetivo") == (b.get("opcoes") or {}).get("objetivo"),
        "original_sha256": a.get("sha256_original") == b.get("sha256_original"),
    }
    return {"a": resumo(a), "b": resumo(b), "iguais": iguais,
            "config_diferencas": difs[:300], "config_diferencas_total": len(difs)}


def rejeitar_sugestoes_ia(pid: str, chaves=None) -> dict:
    """Recalcula o plano de origem sem as sugestões da IA indicadas (ou sem nenhuma)."""
    plano = carregar_plano(pid)
    sugestoes = plano.get("ia_sugestoes")
    if not isinstance(sugestoes, dict) or not sugestoes:
        raise ErroPreparacao("ia-sem-sugestoes", "Este plano não tem sugestões de IA guardadas para rejeitar.")
    if chaves is None:
        restantes: dict = {}
    elif isinstance(chaves, (list, tuple, set)):
        rejeitar = {str(x) for x in chaves}
        restantes = {k: v for k, v in sugestoes.items() if k not in rejeitar}
    else:
        raise ErroPreparacao("pedido-invalido", "As chaves a rejeitar têm de ser uma lista de nomes.")
    fid = str((plano.get("ficheiro_original") or {}).get("trabalho_id") or "")
    if not fid:
        raise ErroPreparacao("ia-origem-desconhecida",
                             "O plano não guarda o trabalho de origem para recalcular sem as sugestões rejeitadas.")
    t = obter_trabalho(fid)
    op = plano.get("opcoes") or {}
    base = propor(t["caminho"], ler_slots(), str(op.get("bico_mm") or "0.4"),
                  str(op.get("objetivo") or "equilibrado"),
                  impressora=op.get("impressora") or _impressora_atual())
    motivos = plano.get("ia_motivos") if isinstance(plano.get("ia_motivos"), dict) else {}
    ia = {
        "estado": "ok" if restantes else "rejeitada",
        "ajustes": restantes,
        "motivos": {k: v for k, v in motivos.items() if k in restantes},
        "avisos": [], "consumo": None,
    }
    novo = aplicar_ia_ao_plano(base, ia)
    novo["plano_id"] = plano["plano_id"]
    novo["ficheiro_original"] = plano.get("ficheiro_original") or {"nome": t["nome"], "trabalho_id": fid}
    novo["rejeicao_ia"] = {
        "em": _agora(), "rejeitadas": sorted(set(sugestoes) - set(restantes)),
        "restantes": sorted(restantes),
    }
    p, _sha = salvar_plano(novo)
    return {"plano": _anexar_sha(novo, p), "rejeicao_ia": novo["rejeicao_ia"]}


def backup_migracao(motivo: str = "manual") -> dict:
    from . import migracao
    return migracao.criar_backup_migracao(dados_dir(), str(motivo or "manual"))


def rollback_migracao(confirmado: bool = False, backup: str | None = None) -> dict:
    from . import migracao
    return migracao.rollback_migracao(backup, confirmar=confirmado is True, destino=dados_dir())


def analisar_trabalho(tid: str, bico: str, objetivo: str) -> dict:
    t = obter_trabalho(tid)
    slots = ler_slots()
    res = analisar(t["caminho"], slots, str(bico or "0.4"), str(objetivo or "equilibrado"),
                   impressora=_impressora_atual())
    res["trabalho"] = {"trabalho_id": t["trabalho_id"], "nome": t["nome"]}
    return res


def _ia_fallback(codigo: str, mensagem: str) -> dict:
    cfg = ler_config()
    return {"estado": "fallback", "codigo": codigo, "mensagem": mensagem, "ajustes": {}, "motivos": {}, "avisos": [],
            "consumo": None, "fornecedor": cfg.get("provider"), "modelo": cfg.get("model"), "obtido_em": _agora()}


def propor_trabalho(tid: str, bico: str, objetivo: str, usar_ia: bool = True) -> dict:
    t = obter_trabalho(tid)
    slots = ler_slots()
    base = propor(t["caminho"], slots, str(bico or "0.4"), str(objetivo or "equilibrado"),
                  impressora=_impressora_atual())
    usar_ia = bool(usar_ia)
    if usar_ia and base.get("pode_aplicar"):
        try:
            ia = pedir_ia(base)
        except Exception as e:  # nunca deixar a IA impedir o plano por regras
            ia = _ia_fallback("ia-erro", f"A chamada à IA falhou ({type(e).__name__}); continuo só com as regras.")
        plano = aplicar_ia_ao_plano(base, ia)
    else:
        plano = base
        if not usar_ia:
            plano["ia"] = {"estado": "nao_solicitada", "codigo": "ia-nao-solicitada", "mensagem": "A IA não foi usada neste plano."}
        else:
            plano["ia"] = {"estado": "nao_executada", "codigo": "ia-plano-bloqueado", "mensagem": "O plano tem bloqueios; a IA não foi chamada."}
    try:
        comp = comparar_plano(plano)
    except Exception as e:
        comp = {"disponivel": False, "executado": False, "motivo": f"A comparação de fatiamento falhou ({type(e).__name__}); o plano por regras mantém-se.", "antes": None, "depois": None, "diferenca": None}
    plano["comparacao"] = comp
    if not comp.get("disponivel") and ("Sem Slicer" in str(comp.get("motivo") or "") or "Sem Bambu Studio" in str(comp.get("motivo") or "")):
        m = marca_de_impressora((plano.get("opcoes") or {}).get("impressora"), (plano.get("opcoes") or {}).get("marca_id"))
        codigo_aviso = "sem-slicer-next" if m.id == "anycubic" else "sem-slicer"
        if not any(a.get("codigo") == codigo_aviso for a in plano.get("avisos", []) if isinstance(a, dict)):
            texto = ("Sem Slicer Next instalado: o ficheiro foi preparado com os perfis incluídos, mas não houve fatiamento de teste nem comparação antes/depois."
                     if m.id == "anycubic" else
                     f"Sem {m.slicer_nome} instalado: o ficheiro foi preparado com os perfis oficiais, mas não houve fatiamento de teste nem comparação antes/depois.")
            plano.setdefault("avisos", []).append({
                "codigo": codigo_aviso, "nivel": "aviso", "mensagem": texto,
            })
    plano["ficheiro_original"] = {"nome": t["nome"], "trabalho_id": t["trabalho_id"]}
    p, sha = salvar_plano(plano)
    pub = _anexar_sha(plano, p)
    return pub


def aplicar_plano(pid: str, confirmado: bool, sha256_plano: str) -> dict:
    plano = carregar_plano(pid)
    p = _caminho_plano(pid)
    sha_atual = _sha_file(p)
    if confirmado is not True:
        raise ErroPreparacao("confirmacao-em-falta", "Marca a confirmação depois de reveres o plano. Nada foi alterado.")
    if sha256_plano != sha_atual:
        raise ErroPreparacao("confirmacao-desatualizada", "O plano mudou depois de ter sido mostrado. Atualiza e revê antes de aplicar; nada foi alterado.")
    run = datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
    saida_dir = (dados_dir() / "saidas" / pid / run).resolve()
    confirmacao = {"aplicar": True, "plano_id": pid, "sha256_plano": sha_atual}
    res = aplicar(str(p), str(saida_dir), confirmacao=confirmacao)
    # Guardar cópia do plano confirmado na pasta de saída (sem _interno).
    try:
        _escrever_json(saida_dir / "plano_confirmado.json", plano_publico(plano))
    except OSError:
        pass
    plano["aplicado_em"] = _agora()
    plano["saida_3mf"] = res["arquivo_saida"]
    plano["saida_3mf_sha256"] = res["arquivo_saida_sha256"]
    plano["pasta_saida"] = res["pasta_saida"]
    plano["perfis_dir"] = res.get("perfis_dir")
    plano["relatorio"] = res.get("relatorio")
    plano["aplicacoes"] = list(plano.get("aplicacoes") or []) + [{
        "aplicado_em": plano["aplicado_em"], "saida_3mf": res["arquivo_saida"], "pasta_saida": res["pasta_saida"],
        "sha256": res["arquivo_saida_sha256"],
    }]
    for k in ("validacao", "validado_em", "aberto_em"):
        plano.pop(k, None)
    p, _ = salvar_plano(plano)
    pub = _anexar_sha(plano, p)
    return {"resultado": res, "plano": pub}


def validar_plano(pid: str) -> dict:
    plano = carregar_plano(pid)
    p = _caminho_plano(pid)
    saida = plano.get("saida_3mf")
    if not saida or not Path(saida).is_file():
        raise ErroPreparacao("nao-aplicado", "Aplica primeiro o plano; ainda não há um ficheiro preparado para validar.")
    vdir = (dados_dir() / "validacoes" / pid / (datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6])).resolve()
    vdir.parent.mkdir(parents=True, exist_ok=True)
    res = validar(str(p), saida, str(vdir))
    plano["validacao"] = res
    plano["validado_em"] = _agora()
    plano.pop("aberto_em", None)
    p, _ = salvar_plano(plano)
    return {"validacao": res, "plano": _anexar_sha(plano, p)}


def abrir_plano_api(pid: str) -> dict:
    plano = carregar_plano(pid)
    p = _caminho_plano(pid)
    res = abrir_plano(str(p))
    plano["aberto_em"] = res.get("aberto_em") or _agora()
    plano["abertura"] = res
    p, _ = salvar_plano(plano)
    return {"abertura": res, "plano": _anexar_sha(plano, p)}
