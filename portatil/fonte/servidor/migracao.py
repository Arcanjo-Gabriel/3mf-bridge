"""Migração segura de dados para a pasta portátil 0.7.1.

O que é migrado, por esta ordem de preferência:

1. Uma pasta indicada explicitamente (``PREPARAR3MF_DADOS_ANTIGOS`` ou
   ``migrar_dados(origem)``).
2. A pasta de dados da 0.4.0 ao lado do programa/na hierarquia próxima
   (``preparar3mf-0.4.0/dados``).
3. Outra pasta ``preparar3mf-*/dados`` próxima.
4. A pasta ``dados`` da 0.3.0, se for a única encontrada.
5. A cópia de configuração incluída (``dados-base``).

Configurações migradas: slots, regras, calibrações, configuração de IA (sem
URL personalizada nem fornecedor sem chave) e o cofre da chave, se existir.
Nunca são copiados logs, tokens, cache, evidências ou as duas pastas de
perfis do Slicer.

Se a origem for uma pasta de dados 0.4.0, o histórico de planos/saídas/
validações/relatórios existente é copiado e os caminhos absolutos dentro dos
planos são reescritos para a pasta nova. Numa origem 0.3.0 migram-se apenas as
configurações (como na 0.4.0); o histórico antigo fica intacto na pasta de
origem.

A origem nunca é alterada. Se a pasta nova já tiver dados, nada é substituído
sem ``forcar=True``; a migração é idempotente.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from motor.caminhos import app_dir, dados_base_dir, dados_dir, garantir_dados
from motor.cores import normalizar_cor
from motor.erros import ErroPreparacao
from ponte_slicer.marcas import marca_de_impressora, obter_marca

FICHEIROS = ("slots.json", "regras.yaml", "calibracoes.json")
FICHEIROS_IA = ("ia_config.json",)
FICHEIROS_BACKUP = ("slots.json", "regras.yaml", "calibracoes.json", "ia_config.json",
                    "assistente.json", "ligacoes.json", "presets_trabalho.json")
SCHEMA_MIGRACAO = 3
SEGREDOS = ("ia_chave.dpapi", "ia_chave.posix")
HISTORICO_DIRS = ("planos", "saidas", "validacoes", "relatorios")
PROVEDORES_VALIDOS = ("openai", "anthropic", "gemini", "deepseek")


def _agora() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _ler_json(p: Path, padrao):
    try:
        return json.loads(p.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return padrao


def _escrever_atomico(p: Path, texto: str) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=p.name + ".", suffix=".tmp", dir=str(p.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(texto)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, p)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def normalizar_slots(slots) -> list[dict]:
    saida = []
    for i, s in enumerate((slots if isinstance(slots, list) else [])[:4], 1):
        s = s if isinstance(s, dict) else {}
        cor = str(s.get("cor", "")).strip()
        cor = normalizar_cor(cor) or cor
        saida.append({
            "indice": i,
            "nome": str(s.get("nome", ""))[:80],
            "marca": str(s.get("marca", ""))[:80],
            "cor": cor[:32],
            "material": str(s.get("material", "")).strip().upper()[:40],
        })
    while len(saida) < 4:
        i = len(saida) + 1
        saida.append({"indice": i, "nome": "", "marca": "", "cor": "", "material": ""})
    return saida


def normalizar_calibracoes(calibracoes, slots: list[dict], origem: str) -> tuple[list[dict], int]:
    saida, migradas = [], 0
    for c in calibracoes if isinstance(calibracoes, list) else []:
        if not isinstance(c, dict):
            continue
        item = dict(c)
        origem_cal = str(item.get("origem") or "medicao").strip().lower()
        item["origem"] = origem_cal if origem_cal in ("medicao", "referencia_oficial") else "medicao"
        if item["origem"] != "referencia_oficial":
            item.pop("perfil_oficial", None)
        if not str(item.get("impressora") or "").strip():
            item["impressora"] = "Anycubic Kobra S1 Max"
        m = marca_de_impressora(item.get("impressora"), item.get("marca") or item.get("marca_id"))
        if item.get("marca") != m.id or item.get("backend") != m.backend:
            item.setdefault("migrada_de", origem)
            item.setdefault("migrada_em", _agora())
        item["marca"] = m.id
        item["marca_nome"] = m.nome
        item["backend"] = m.backend
        item["slicer"] = m.slicer_nome
        slot_i = item.get("slot")
        try:
            slot_i = int(slot_i)
        except (TypeError, ValueError):
            slot_i = 0
        slot = next((s for s in slots if int(s.get("indice", 0)) == slot_i), None)
        if "bobina_marca" not in item or "bobina_cor" not in item:
            migradas += 1
            item["bobina_marca"] = str((slot or {}).get("marca", ""))[:80]
            item["bobina_cor"] = str((slot or {}).get("cor", ""))[:32]
            item["bobina_nome"] = str((slot or {}).get("nome", ""))[:80]
            item["migrada_de"] = origem
            item["migrada_em"] = _agora()
        saida.append(item)
    return saida, migradas


def _resolve(p: str | Path) -> Path:
    return Path(p).expanduser().resolve()


def _candidatos_antigos() -> list[Path]:
    """Localiza dados antigos sem entrar em perfis do Slicer ou no plugin antigo."""
    cands: list[Path] = []
    env = (os.environ.get("PREPARAR3MF_DADOS_ANTIGOS") or "").strip()
    if env:
        cands.append(_resolve(env))
    base = app_dir()
    pais: list[Path] = []
    for pai in [base, *base.parents[:4]]:
        if pai not in pais:
            pais.append(pai)
    # 1) A pasta da 0.4.0 tem prioridade sobre qualquer outra.
    for pai in pais:
        cand = pai / "preparar3mf-0.4.0" / "dados"
        if cand.is_dir() and _tem_config(cand):
            cands.append(cand)
    # 2) Outras versões preparar3mf-*/dados, da mais recente para a mais antiga.
    outras: list[Path] = []
    for pai in pais:
        try:
            for filho in pai.iterdir():
                if filho.is_dir() and filho.name.startswith("preparar3mf-") and filho.name != "preparar3mf-0.4.0":
                    cand = filho / "dados"
                    if cand.is_dir() and _tem_config(cand):
                        outras.append(cand)
        except OSError:
            continue
    for cand in sorted(set(outras), key=lambda p: p.stat().st_mtime, reverse=True):
        cands.append(cand)
    # 3) A pasta dados/ da 0.3.0 (ou de uma instalação vizinha).
    for pai in pais:
        cand = pai / "dados"
        if cand.is_dir() and _tem_config(cand):
            cands.append(cand)
    # Nunca migrar para dentro de si próprio e remover duplicados.
    alvo = dados_dir().resolve()
    saida: list[Path] = []
    for c in cands:
        try:
            r = c.resolve()
        except OSError:
            continue
        if r == alvo or r in saida:
            continue
        saida.append(r)
    return saida


def _tem_config(c: Path) -> bool:
    return any((c / n).is_file() for n in FICHEIROS)


def _origem_auto() -> Path | None:
    for c in _candidatos_antigos():
        if _tem_config(c):
            return c
    base = dados_base_dir()
    if _tem_config(base):
        return base
    return None


def _tipo_origem(origem: Path) -> str:
    r = origem.resolve()
    if r == dados_base_dir().resolve():
        return "0.5.0-base"
    nome_pai = r.parent.name.lower()
    if nome_pai.startswith("preparar3mf-0.4.0") or (r / "migracao.json").is_file() or (r / "ia_config.json").is_file():
        return "0.4.0"
    return "0.3.0"


def _migrar_ia(origem: Path, destino: Path) -> dict:
    """Copia configuração de IA e cofre, sem nunca copiar URL personalizada.

    O fornecedor público sem chave (``compativel``) deixa de existir na 0.5.0.
    Se uma configuração antiga o usar, é convertida para o padrão (OpenAI) e a
    chave antiga, se existir, continua disponível para o utilizador testar.
    """
    info = {"config": False, "chave": False, "fornecedor_convertido": None}
    p_ia = origem / "ia_config.json"
    if p_ia.is_file():
        bruto = _ler_json(p_ia, {})
        cfg = dict(bruto) if isinstance(bruto, dict) else {}
        antigo = str(cfg.get("provider") or "")
        if antigo not in PROVEDORES_VALIDOS:
            info["fornecedor_convertido"] = antigo or "(vazio)"
            from ia.cliente import PROVEDORES
            cfg["provider"] = "openai"
            cfg["model"] = PROVEDORES["openai"]["modelo"]
        # A 0.5.0 só fala com os endpoints oficiais dos fornecedores suportados.
        cfg.pop("base_url", None)
        _escrever_atomico(destino / "ia_config.json", json.dumps(cfg, ensure_ascii=False, indent=2) + "\n")
        info["config"] = True
    seg_origem = origem / "segredos"
    for nome in SEGREDOS:
        p = seg_origem / nome
        if p.is_file():
            seg_destino = destino / "segredos"
            seg_destino.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, seg_destino / nome)
            try:
                os.chmod(seg_destino / nome, 0o600)
            except OSError:
                pass
            info["chave"] = True
    return info


def _reescrever_caminhos(obj, antigos, novo: str):
    if isinstance(antigos, str):
        antigos = (antigos,)
    if isinstance(obj, str):
        for antigo in antigos:
            if antigo:
                obj = obj.replace(antigo, novo)
        return obj
    if isinstance(obj, list):
        return [_reescrever_caminhos(v, antigos, novo) for v in obj]
    if isinstance(obj, dict):
        return {k: _reescrever_caminhos(v, antigos, novo) for k, v in obj.items()}
    return obj


def _aliases_origem(origem: Path, origem_bruta: Path | str | None) -> list[str]:
    """Formas do caminho antigo que podem aparecer gravadas no histórico.

    No Windows, um caminho temporário pode chegar como alias curto (8.3,
    ex.: ``RUNNER~1``) e resolver para o nome longo. O histórico pode ter sido
    gravado com qualquer das formas; todas têm de ser reescritas.
    """
    formas: set[str] = set()
    valores = [origem]
    if origem_bruta is not None:
        valores.append(origem_bruta)
    for valor in valores:
        p = Path(valor).expanduser()
        for forma in (str(p), str(p.absolute()), str(p.resolve())):
            if forma:
                formas.add(forma)
                if "\\" in forma:
                    formas.add(forma.replace("\\", "/"))
        if isinstance(valor, str) and valor:
            formas.add(valor)
    return sorted(formas, key=len, reverse=True)


def _migrar_historico(origem: Path, destino: Path, origem_bruta: Path | str | None = None) -> dict:
    """Só para origem 0.4.0: copia histórico e reescreve caminhos absolutos."""
    info = {"copiado": False, "pastas": [], "planos": 0}
    for nome in HISTORICO_DIRS:
        src = origem / nome
        if not src.is_dir():
            continue
        dst = destino / nome
        shutil.copytree(src, dst, dirs_exist_ok=True)
        info["pastas"].append(nome)
        info["copiado"] = True
    pdir = destino / "planos"
    if pdir.is_dir():
        antigos = _aliases_origem(origem, origem_bruta)
        novo = str(destino.resolve())
        for p in sorted(pdir.glob("*.json")):
            try:
                obj = json.loads(p.read_text(encoding="utf-8-sig"))
                obj = _reescrever_caminhos(obj, antigos, novo)
                p.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                info["planos"] += 1
            except (OSError, ValueError):
                continue
    return info


def _migrar_de(origem: Path, destino: Path, tipo: str, origem_bruta: Path | str | None = None) -> dict:
    slots = normalizar_slots(_ler_json(origem / "slots.json", []))
    cal_bruto = _ler_json(origem / "calibracoes.json", {"schema": 1, "calibracoes": []})
    cals = cal_bruto.get("calibracoes", []) if isinstance(cal_bruto, dict) else []
    cals, migradas = normalizar_calibracoes(cals, slots, tipo)
    regras = origem / "regras.yaml"
    destino.mkdir(parents=True, exist_ok=True)
    _escrever_atomico(destino / "slots.json", json.dumps(slots, ensure_ascii=False, indent=2) + "\n")
    if regras.is_file():
        _escrever_atomico(destino / "regras.yaml", regras.read_text(encoding="utf-8-sig"))
    else:
        base = dados_base_dir() / "regras.yaml"
        if base.is_file():
            _escrever_atomico(destino / "regras.yaml", base.read_text(encoding="utf-8-sig"))
    _escrever_atomico(destino / "calibracoes.json", json.dumps(
        {"schema": 3, "calibracoes": cals, "atualizado_em": _agora()}, ensure_ascii=False, indent=2) + "\n")
    ia = _migrar_ia(origem, destino)
    historico = {"copiado": False, "pastas": [], "planos": 0}
    if tipo == "0.4.0":
        historico = _migrar_historico(origem, destino, origem_bruta)
    return {"origem": str(origem), "destino": str(destino), "origem_tipo": tipo, "slots": len(slots),
            "calibracoes": len(cals), "calibracoes_ligadas_a_bobina": migradas, "regras_copiadas": regras.is_file(),
            "ia": ia, "historico": historico}


def _atualizar_calibracoes_no_local(destino: Path) -> dict | None:
    """Converte um calibracoes.json antigo no sítio sem tocar nos restantes ficheiros."""
    p = destino / "calibracoes.json"
    if not p.is_file():
        return None
    bruto = _ler_json(p, None)
    if not isinstance(bruto, dict) or not isinstance(bruto.get("calibracoes"), list):
        return None
    precisa = bruto.get("schema") != 3 or any(
        isinstance(c, dict) and ("bobina_marca" not in c or "bobina_cor" not in c or "marca" not in c
                                 or c.get("origem") not in ("medicao", "referencia_oficial"))
        for c in bruto["calibracoes"])
    if not precisa:
        return None
    slots = normalizar_slots(_ler_json(destino / "slots.json", []))
    cals, migradas = normalizar_calibracoes(bruto["calibracoes"], slots, "0.3.0")
    _escrever_atomico(p, json.dumps({"schema": 3, "calibracoes": cals, "atualizado_em": _agora()},
                                    ensure_ascii=False, indent=2) + "\n")
    return {"schema": 3, "calibracoes": len(cals), "calibracoes_ligadas_a_bobina": migradas}


def _atualizar_assistente_no_local(destino: Path) -> dict | None:
    """Acrescenta marca/backend/slicer ao assistente antigo sem perder campos."""
    p = destino / "assistente.json"
    if not p.is_file():
        return None
    bruto = _ler_json(p, None)
    if not isinstance(bruto, dict):
        return None
    from motor.impressoras import base_slicer

    base = base_slicer(bruto.get("impressora")) or base_slicer(bruto.get("impressora_id")) or "Anycubic Kobra S1 Max"
    m = marca_de_impressora(base, bruto.get("marca") or bruto.get("marca_id"))
    novo = dict(bruto)
    novo["impressora_id"] = base
    novo["marca"] = m.nome
    novo["marca_id"] = m.id
    novo["backend"] = m.backend
    novo["slicer"] = m.slicer_nome
    novo.setdefault("perfil_id", base)
    exes = novo.get("slicers_exe") if isinstance(novo.get("slicers_exe"), dict) else {}
    from ponte_slicer.marcas import lista_marcas
    exes = {
        marca.id: str(exes.get(marca.id) or (novo.get("slicer_exe") if marca.id == "anycubic" else "") or "")
        for marca in lista_marcas()
    }
    novo["slicers_exe"] = exes
    mudou = novo != bruto
    if mudou:
        _escrever_atomico(p, json.dumps(novo, ensure_ascii=False, indent=2) + "\n")
    return {"atualizado": mudou, "marca_id": m.id, "impressora_id": base}


def _relatorio(destino: Path, rel: dict) -> dict:
    _escrever_atomico(destino / "migracao.json", json.dumps(rel, ensure_ascii=False, indent=2) + "\n")
    return rel


def criar_backup_migracao(destino: str | Path | None = None, motivo: str = "migracao") -> dict:
    """Copia (só) os ficheiros de configuração para ``dados/backups/migracao/<ts>/``.

    Nunca copia trabalhos, saídas, segredos, navegador, cache ou logs. Se não
    houver nada para copiar devolve ``pasta=None`` sem criar diretórios.
    """
    destino = Path(destino) if destino is not None else dados_dir()
    conteudos: dict[str, bytes] = {}
    for nome in FICHEIROS_BACKUP:
        p = destino / nome
        try:
            if p.is_file():
                conteudos[nome] = p.read_bytes()
        except OSError:
            continue
    if not conteudos:
        return {"pasta": None, "ficheiros": {}, "manifesto": None}
    ts = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
    pasta = destino / "backups" / "migracao" / ts
    pasta.mkdir(parents=True, exist_ok=False)
    ficheiros: dict[str, str] = {}
    for nome, dados in conteudos.items():
        (pasta / nome).write_bytes(dados)
        ficheiros[nome] = hashlib.sha256(dados).hexdigest()
    manifest = {"schema": SCHEMA_MIGRACAO, "criado_em": _agora(), "motivo": str(motivo)[:120],
                "ficheiros": ficheiros}
    _escrever_atomico(pasta / "manifesto.json", json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
    return {"pasta": str(pasta), "ficheiros": ficheiros, "manifesto": str(pasta / "manifesto.json"),
            "criado_em": manifest["criado_em"]}


def rollback_migracao(backup: str | Path | None = None, confirmar: bool = False,
                      destino: str | Path | None = None) -> dict:
    """Restaura um backup de configuração criado por ``criar_backup_migracao``.

    Exige ``confirmar=True``; valida o manifesto e os SHA-256 antes de tocar
    em qualquer ficheiro; guarda primeiro um backup do estado atual.
    """
    if confirmar is not True:
        raise ErroPreparacao("confirmacao-em-falta",
                             "O rollback da migração exige confirmação explícita (confirmar=True); nada foi alterado.")
    destino = Path(destino) if destino is not None else dados_dir()
    if backup is None:
        rel = _ler_json(destino / "migracao.json", {})
        backup = rel.get("backup") if isinstance(rel, dict) else None
    if not backup:
        raiz_b = destino / "backups" / "migracao"
        candidatos = sorted(raiz_b.glob("*/manifesto.json")) if raiz_b.is_dir() else []
        if not candidatos:
            raise ErroPreparacao("backup-migracao-inexistente", "Não há nenhum backup de migração para restaurar.")
        backup = candidatos[-1].parent
    pasta = Path(backup)
    raiz_b = (destino / "backups" / "migracao").resolve()
    try:
        pasta.resolve().relative_to(raiz_b)
    except ValueError as e:
        raise ErroPreparacao("backup-migracao-invalido",
                             "O backup indicado não está na pasta de backups de migração.") from e
    manifest_path = pasta / "manifesto.json"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise ErroPreparacao("backup-migracao-invalido", "O manifesto do backup de migração não é legível.") from e
    if (not isinstance(manifest, dict) or manifest.get("schema") != SCHEMA_MIGRACAO
            or not isinstance(manifest.get("ficheiros"), dict)):
        raise ErroPreparacao("backup-migracao-invalido", "O manifesto do backup de migração é inválido.")
    dados: dict[str, bytes] = {}
    for nome, sha in manifest["ficheiros"].items():
        if nome not in FICHEIROS_BACKUP:
            raise ErroPreparacao("backup-migracao-invalido",
                                 f"O backup contém um ficheiro não previsto: {nome}.")
        p = pasta / nome
        try:
            raw = p.read_bytes()
        except OSError as e:
            raise ErroPreparacao("backup-migracao-invalido", f"Ficheiro do backup em falta: {nome}.") from e
        if hashlib.sha256(raw).hexdigest() != sha:
            raise ErroPreparacao("backup-migracao-corrompido",
                                 f"O ficheiro {nome} do backup não corresponde ao manifesto; rollback cancelado.")
        dados[nome] = raw
    antes = criar_backup_migracao(destino, "antes_rollback")
    for nome, raw in dados.items():
        p = destino / nome
        tmp = p.with_name(p.name + ".rollback.tmp")
        tmp.write_bytes(raw)
        os.replace(tmp, p)
    rel_path = destino / "migracao.json"
    rel = _ler_json(rel_path, {}) if rel_path.is_file() else {}
    if not isinstance(rel, dict):
        rel = {}
    rel.setdefault("schema", SCHEMA_MIGRACAO)
    rel["rollback_em"] = _agora()
    rel["rollback_backup"] = str(pasta)
    rel["rollback_ficheiros"] = sorted(dados)
    if antes.get("pasta"):
        rel["backup_antes_rollback"] = antes["pasta"]
    _relatorio(destino, rel)
    return {"restaurados": sorted(dados), "pasta_backup": str(pasta),
            "backup_antes_rollback": antes.get("pasta"), "migracao": rel}


def migrar_dados(origem: str | Path | None = None, forcar: bool = False) -> dict:
    """Garante a pasta de dados e migra os dados antigos uma única vez.

    - Se já existirem dados novos e não for pedida substituição, não toca em
      nada (só atualiza o esquema de calibrações antigo) e preserva o
      relatório de migração existente.
    - Se a pasta estiver vazia, importa da origem indicada, ou deteta uma
      instalação 0.4.0/0.3.0 próxima, ou usa a cópia de configuração incluída.
    """
    destino = garantir_dados()
    existentes = [n for n in FICHEIROS if (destino / n).is_file()]
    if existentes and not forcar:
        rel_path = destino / "migracao.json"
        anterior = _ler_json(rel_path, {}) if rel_path.is_file() else {}
        schema_antigo = (not isinstance(anterior, dict)) or anterior.get("schema") != SCHEMA_MIGRACAO
        backup = criar_backup_migracao(destino, "atualizacao-esquema") if schema_antigo else None
        atual = _atualizar_calibracoes_no_local(destino)
        assist = _atualizar_assistente_no_local(destino)
        rel = {"schema": SCHEMA_MIGRACAO, "versao": SCHEMA_MIGRACAO, "atualizado_em": _agora(), "modo": "dados-existentes",
               "ficheiros": existentes, "atualizacao_calibracoes": atual, "atualizacao_assistente": assist}
        if isinstance(anterior, dict) and anterior:
            rel["migracao_original"] = anterior
            rel["historico"] = (list(anterior.get("historico") or []) + [anterior])[-20:]
            for k in ("backup", "backup_ficheiros", "rollback_em", "rollback_backup",
                      "rollback_ficheiros", "backup_antes_rollback"):
                if k in anterior and k not in rel:
                    rel[k] = anterior[k]
        if backup and backup.get("pasta"):
            rel["backup"] = backup["pasta"]
            rel["backup_ficheiros"] = backup["ficheiros"]
        # Preserva o relatório original (mostra de onde vieram os dados) e
        # devolve o estado atual para quem arranca a aplicação.
        if schema_antigo or not rel_path.is_file():
            _relatorio(destino, rel)
        return rel
    src = _resolve(origem) if origem else _origem_auto()
    if src is None or not src.is_dir():
        rel = {"schema": SCHEMA_MIGRACAO, "versao": SCHEMA_MIGRACAO, "atualizado_em": _agora(), "modo": "vazio",
               "ficheiros": existentes, "erro": "Não foi encontrada uma pasta de dados antiga nem a cópia incluída."}
        return _relatorio(destino, rel)
    backup = criar_backup_migracao(destino, "migracao")
    tipo = _tipo_origem(src)
    dados = _migrar_de(src, destino, tipo, origem)
    _atualizar_assistente_no_local(destino)
    rel = {"schema": SCHEMA_MIGRACAO, "versao": SCHEMA_MIGRACAO, "atualizado_em": _agora(), "modo": "migracao", **dados}
    if backup.get("pasta"):
        rel["backup"] = backup["pasta"]
        rel["backup_ficheiros"] = backup["ficheiros"]
    return _relatorio(destino, rel)


def copiar_amostras_para_trabalho() -> None:
    """Mantida por compatibilidade: as amostras são lidas do pacote, não copiadas em dados."""
    return None
