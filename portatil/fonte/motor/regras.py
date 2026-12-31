"""Regras editáveis do preparador (YAML simples, sem dependências externas).

O motor é stdlib. Este módulo lê ``dados/regras.yaml`` (ou o caminho indicado
em ``DSH_3MF_REGRAS``) e valida os valores antes de qualquer análise. O
subconjunto YAML aceite é deliberadamente pequeno: mapas por indentação,
listas com ``-``, escalares, listas/mapas inline e comentários com ``#``.

Nada aqui altera o ficheiro original nem o Slicer. As regras oficiais dos
perfis continuam a vir do Slicer Next; este ficheiro só guarda os limites e
ajustes explícitos do preparador.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

from .caminhos import dados_dir
from .dominio import BICOS as _BICOS
from .erros import ErroPreparacao

_CACHE: dict[str, tuple[tuple[int, int], dict]] = {}
_INT_RE = re.compile(r"^[+-]?\d+$")
_FLOAT_RE = re.compile(r"^[+-]?(?:\d+\.\d*|\.\d+|\d+[eE][+-]?\d+|\d+\.\d*[eE][+-]?\d+)$")
_ID_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_-]*$")


def _erro(mensagem: str, detalhes: dict | None = None) -> ErroPreparacao:
    return ErroPreparacao("regras-invalidas", f"Regras inválidas: {mensagem}", detalhes)


def _sem_comentario(linha: str) -> str:
    aspas = ""
    escape = False
    for i, c in enumerate(linha):
        if escape:
            escape = False
            continue
        if aspas == '"' and c == "\\":
            escape = True
            continue
        if c in ("'", '"'):
            if not aspas:
                aspas = c
            elif aspas == c:
                aspas = ""
            continue
        if c == "#" and not aspas and (i == 0 or linha[i - 1].isspace()):
            return linha[:i]
    return linha


def _dividir_top(valor: str, separador: str = ",") -> list[str]:
    partes, atual = [], []
    aspas = ""
    escape = False
    nivel = 0
    for c in valor:
        if escape:
            atual.append(c)
            escape = False
            continue
        if aspas == '"' and c == "\\":
            atual.append(c)
            escape = True
            continue
        if c in ("'", '"'):
            if not aspas:
                aspas = c
            elif aspas == c:
                aspas = ""
            atual.append(c)
            continue
        if not aspas and c in "[{(":
            nivel += 1
        elif not aspas and c in "]})":
            nivel -= 1
            if nivel < 0:
                raise _erro("fecho inesperado numa lista/mapa inline.")
        if c == separador and not aspas and nivel == 0:
            partes.append("".join(atual).strip())
            atual = []
        else:
            atual.append(c)
    if aspas or nivel != 0:
        raise _erro("aspas ou parênteses por fechar numa linha.")
    partes.append("".join(atual).strip())
    return partes


def _quando_aspas(valor: str):
    if len(valor) >= 2 and valor[0] == valor[-1] and valor[0] in ("'", '"'):
        if valor[0] == '"':
            try:
                return json.loads(valor)
            except ValueError as e:
                raise _erro(f"texto entre aspas inválido: {valor[:60]!r}.") from e
        interior = valor[1:-1]
        if "'" in interior.replace("''", ""):
            raise _erro(f"texto entre aspas simples inválido: {valor[:60]!r}.")
        return interior.replace("''", "'")
    return None


def _escalar(valor: str):
    valor = valor.strip()
    if valor == "":
        return None
    citado = _quando_aspas(valor)
    if citado is not None:
        return citado
    if valor[:1] in ("'", '"'):
        raise _erro(f"texto entre aspas inválido ou por fechar: {valor[:60]!r}.")
    baixo = valor.lower()
    if baixo in ("true", "sim", "yes", "on"):
        return True
    if baixo in ("false", "nao", "não", "no", "off"):
        return False
    if baixo in ("null", "~"):
        return None
    if _INT_RE.fullmatch(valor):
        return int(valor)
    if _FLOAT_RE.fullmatch(valor):
        return float(valor)
    if valor[:1] in ("[", "{", "&", "*", "!", "|", ">"):
        raise _erro(f"valor YAML não suportado: {valor[:80]!r}. Usa escalares, listas inline ou mapas por indentação.")
    return valor


def _inline(valor: str):
    valor = valor.strip()
    if valor.startswith("["):
        if not valor.endswith("]"):
            raise _erro("lista inline sem ']'.")
        interior = valor[1:-1].strip()
        return [] if not interior else [_inline(x) for x in _dividir_top(interior)]
    if valor.startswith("{"):
        if not valor.endswith("}"):
            raise _erro("mapa inline sem '}'.")
        interior = valor[1:-1].strip()
        if not interior:
            return {}
        out = {}
        for par in _dividir_top(interior):
            if ":" not in par:
                raise _erro(f"par sem ':' num mapa inline: {par!r}.")
            k, v = par.split(":", 1)
            chave = _escalar(k.strip())
            if not isinstance(chave, (str, int, float)) or str(chave) in out:
                raise _erro(f"chave inválida ou repetida: {k.strip()!r}.")
            out[str(chave)] = _inline(v.strip())
        return out
    return _escalar(valor)


def _chave(resto: str) -> tuple[str, str]:
    aspas = ""
    escape = False
    nivel = 0
    for i, c in enumerate(resto):
        if escape:
            escape = False
            continue
        if aspas == '"' and c == "\\":
            escape = True
            continue
        if c in ("'", '"'):
            if not aspas:
                aspas = c
            elif aspas == c:
                aspas = ""
            continue
        if not aspas and c in "[{(":
            nivel += 1
        elif not aspas and c in "]})":
            nivel -= 1
        elif c == ":" and not aspas and nivel == 0:
            chave_bruta = resto[:i].strip()
            chave = _escalar(chave_bruta)
            if not isinstance(chave, (str, int, float)) or isinstance(chave, bool):
                raise _erro(f"chave inválida: {chave_bruta[:80]!r}.")
            return str(chave), resto[i + 1 :].strip()
    raise _erro(f"linha sem ':' de mapa: {resto[:100]!r}.")


def _linhas(texto: str) -> list[tuple[int, str, int]]:
    linhas = []
    for n, bruta in enumerate(texto.replace("\r\n", "\n").replace("\r", "\n").split("\n"), 1):
        limpa = _sem_comentario(bruta).rstrip()
        if not limpa.strip() or limpa.strip() in ("---", "..."):
            continue
        if "\t" in limpa[: len(limpa) - len(limpa.lstrip(" \t"))]:
            raise _erro(f"linha {n}: usa espaços, não tabulações, na indentação.")
        indent = len(limpa) - len(limpa.lstrip(" "))
        conteudo = limpa[indent:]
        if conteudo.startswith("?"):
            raise _erro(f"linha {n}: chaves complexas '?' não são suportadas.")
        linhas.append((indent, conteudo, n))
    return linhas


def _bloco(linhas, i: int, indent: int):
    if i >= len(linhas) or linhas[i][0] < indent:
        return None, i
    if linhas[i][0] != indent:
        raise _erro(f"linha {linhas[i][2]}: indentação inesperada ({linhas[i][0]} em vez de {indent}).")
    if linhas[i][1] == "-" or linhas[i][1].startswith("- "):
        return _sequencia(linhas, i, indent)
    return _mapa(linhas, i, indent)


def _mapa(linhas, i: int, indent: int):
    out: dict = {}
    while i < len(linhas):
        ind, conteudo, n = linhas[i]
        if ind < indent:
            break
        if ind > indent:
            raise _erro(f"linha {n}: indentação inesperada.")
        if conteudo == "-" or conteudo.startswith("- "):
            if not out:
                return _sequencia(linhas, i, indent)
            break
        chave, resto = _chave(conteudo)
        if chave in out:
            raise _erro(f"linha {n}: chave repetida {chave!r}.")
        i += 1
        if resto == "":
            if i < len(linhas) and linhas[i][0] > indent:
                valor, i = _bloco(linhas, i, linhas[i][0])
            elif i < len(linhas) and linhas[i][0] == indent and (linhas[i][1] == "-" or linhas[i][1].startswith("- ")):
                valor, i = _sequencia(linhas, i, indent)
            else:
                valor = None
        else:
            valor = _inline(resto)
            if i < len(linhas) and linhas[i][0] > indent:
                raise _erro(f"linha {linhas[i][2]}: bloco inesperado depois de um valor na linha {n}.")
        out[chave] = valor
    return out, i


def _sequencia(linhas, i: int, indent: int):
    out: list = []
    while i < len(linhas):
        ind, conteudo, n = linhas[i]
        if ind != indent or not (conteudo == "-" or conteudo.startswith("- ")):
            break
        resto = "" if conteudo == "-" else conteudo[2:].strip()
        i += 1
        if resto == "":
            if i < len(linhas) and linhas[i][0] > indent:
                valor, i = _bloco(linhas, i, linhas[i][0])
            else:
                valor = None
        elif resto.startswith("[") or resto.startswith("{") or _quando_aspas(resto) is not None or ":" not in resto:
            valor = _inline(resto)
            if i < len(linhas) and linhas[i][0] > indent:
                raise _erro(f"linha {linhas[i][2]}: bloco inesperado depois de um item de lista com valor.")
        else:
            # ``- chave: valor`` (e linhas seguintes do mesmo mapa, indentadas).
            chave, valor_bruto = _chave(resto)
            item: dict = {}
            if valor_bruto == "":
                if i < len(linhas) and linhas[i][0] > indent + 2:
                    item[chave], i = _bloco(linhas, i, linhas[i][0])
                elif i < len(linhas) and linhas[i][0] > indent:
                    item[chave], i = _bloco(linhas, i, indent + 2)
                else:
                    item[chave] = None
            else:
                item[chave] = _inline(valor_bruto)
            if i < len(linhas) and linhas[i][0] > indent:
                continua, i = _mapa(linhas, i, linhas[i][0])
                if not isinstance(continua, dict):
                    numero_linha = linhas[i][2] if i < len(linhas) else linhas[-1][2]
                    raise _erro(f"linha {numero_linha}: não foi possível ler o mapa da lista.")
                for k, v in continua.items():
                    if k in item:
                        raise _erro(f"chave repetida {k!r} num item de lista.")
                    item[k] = v
            valor = item
        out.append(valor)
    return out, i


def ler_yaml(texto: str) -> dict:
    """Lê o subconjunto YAML usado por ``dados/regras.yaml``."""
    if not isinstance(texto, str):
        raise _erro("o conteúdo não é texto.")
    linhas = _linhas(texto.lstrip("\ufeff"))
    if not linhas:
        raise _erro("o ficheiro está vazio.")
    resultado, i = _bloco(linhas, 0, linhas[0][0])
    if i != len(linhas):
        raise _erro(f"linha {linhas[i][2]}: conteúdo inesperado depois do bloco principal.")
    if not isinstance(resultado, dict):
        raise _erro("a raiz tem de ser um mapa.")
    return resultado


def _m(mapa: dict, chave: str, onde: str) -> dict:
    valor = mapa.get(chave)
    if not isinstance(valor, dict):
        raise _erro(f"{onde}.{chave} tem de ser um mapa.")
    return valor


def _numero(valor, onde: str, *, minimo: float | None = None, maximo: float | None = None) -> float:
    if isinstance(valor, bool) or not isinstance(valor, (int, float)):
        raise _erro(f"{onde} tem de ser numérico (recebido {valor!r}).")
    n = float(valor)
    if minimo is not None and n < minimo:
        raise _erro(f"{onde} tem de ser >= {minimo:g} (recebido {n:g}).")
    if maximo is not None and n > maximo:
        raise _erro(f"{onde} tem de ser <= {maximo:g} (recebido {n:g}).")
    return n


def _texto(valor, onde: str) -> str:
    if not isinstance(valor, str) or not valor.strip():
        raise _erro(f"{onde} tem de ser texto não vazio.")
    return valor.strip()


def _validar(bruto: dict) -> dict:
    if bruto.get("schema") != 1:
        raise _erro("schema tem de ser 1 (versão desta configuração).")
    if not isinstance(bruto.get("versao"), int) or isinstance(bruto.get("versao"), bool) or bruto["versao"] < 1:
        raise _erro("versao tem de ser um inteiro positivo.")
    cor = _m(bruto, "cor", "regras")
    delta = _numero(cor.get("delta_e_maximo"), "cor.delta_e_maximo", minimo=0, maximo=100)
    materiais = _m(bruto, "materiais", "regras")
    comp = _m(materiais, "compatibilidade", "materiais")
    compat: dict[str, list[str]] = {}
    for material, lista in comp.items():
        if not isinstance(material, str) or not material.strip():
            raise _erro("materiais.compatibilidade tem uma chave de material inválida.")
        if not isinstance(lista, list) or not lista or not all(isinstance(x, str) and x.strip() for x in lista):
            raise _erro(f"materiais.compatibilidade.{material} tem de ser uma lista de materiais.")
        compat[material.upper()] = [x.strip().upper() for x in lista]
    for obrigatorio in ("PLA", "PLA+", "PETG"):
        if obrigatorio not in compat:
            raise _erro(f"materiais.compatibilidade tem de definir {obrigatorio}.")
    stl = _m(bruto, "stl", "regras")
    ajustes = _m(stl, "ajustes", "stl")
    fluxo = _m(ajustes, "teto_fluxo_mm3_s", "stl.ajustes")
    teto = {str(k).upper(): _numero(v, f"stl.ajustes.teto_fluxo_mm3_s.{k}", minimo=0.1, maximo=200) for k, v in fluxo.items()}
    for material in compat:
        if material not in teto:
            raise _erro(f"stl.ajustes.teto_fluxo_mm3_s tem de definir {material}.")
    impressoras_ajustes = ajustes.get("impressoras")
    if impressoras_ajustes is None:
        impressoras_ajustes = ["Anycubic Kobra S1 Max"]
    if not isinstance(impressoras_ajustes, list) or not all(
            isinstance(x, str) and x.strip() for x in impressoras_ajustes):
        raise _erro("stl.ajustes.impressoras tem de ser uma lista de nomes de impressora.")
    ajustes_norm = {
        "impressoras": [x.strip() for x in impressoras_ajustes],
        "acrescimo_mesa_c": _numero(ajustes.get("acrescimo_mesa_c"), "stl.ajustes.acrescimo_mesa_c", minimo=0, maximo=50),
        "mesa_maxima_c": _numero(ajustes.get("mesa_maxima_c"), "stl.ajustes.mesa_maxima_c", minimo=0, maximo=200),
        "brim_minimo_mm": _numero(ajustes.get("brim_minimo_mm"), "stl.ajustes.brim_minimo_mm", minimo=0, maximo=100),
        "teto_fluxo_mm3_s": teto,
    }
    objetivos_brutos = _m(stl, "objetivos", "stl")
    objetivos: dict[str, dict] = {}
    for nome, obj in objetivos_brutos.items():
        if not isinstance(obj, dict):
            raise _erro(f"stl.objetivos.{nome} tem de ser um mapa.")
        rotulo = _texto(obj.get("rotulo"), f"stl.objetivos.{nome}.rotulo")
        nota = _texto(obj.get("nota"), f"stl.objetivos.{nome}.nota")
        camadas_brutas = _m(obj, "camadas", f"stl.objetivos.{nome}")
        camadas = {}
        for bico in _BICOS:
            if bico not in camadas_brutas and float(bico) in camadas_brutas:
                camadas_brutas[bico] = camadas_brutas.pop(float(bico))
            camadas[bico] = _numero(camadas_brutas.get(bico), f"stl.objetivos.{nome}.camadas.{bico}", minimo=0.01, maximo=2.0)
        normalizado = {"rotulo": rotulo, "nota": nota, "camadas": camadas}
        for campo in ("paredes_min", "camadas_superiores_min", "camadas_inferiores_min", "preenchimento_min_pct"):
            if campo in obj and obj[campo] is not None:
                maximo = 100 if campo == "preenchimento_min_pct" else 1000
                normalizado[campo] = _numero(obj[campo], f"stl.objetivos.{nome}.{campo}", minimo=0, maximo=maximo)
        objetivos[nome] = normalizado
    if not objetivos:
        raise _erro("stl.objetivos tem de ter pelo menos um objetivo.")
    prioridades = bruto.get("prioridades")
    if not isinstance(prioridades, list) or not prioridades or not all(isinstance(x, str) and x.strip() for x in prioridades):
        raise _erro("prioridades tem de ser uma lista não vazia de nomes de fontes.")
    if len({x.strip().lower() for x in prioridades}) != len(prioridades):
        raise _erro("prioridades contém fontes repetidas.")
    ia_bruto = bruto.get("ia") if isinstance(bruto.get("ia"), dict) else {}
    ia_norm = {
        "temperatura_bico_min_c": _numero(ia_bruto.get("temperatura_bico_min_c", 150), "ia.temperatura_bico_min_c", minimo=100, maximo=400),
        "temperatura_bico_max_c": _numero(ia_bruto.get("temperatura_bico_max_c", 320), "ia.temperatura_bico_max_c", minimo=100, maximo=450),
        "temperatura_mesa_max_c": _numero(ia_bruto.get("temperatura_mesa_max_c", 100), "ia.temperatura_mesa_max_c", minimo=0, maximo=200),
        "velocidade_max_mm_s": _numero(ia_bruto.get("velocidade_max_mm_s", 400), "ia.velocidade_max_mm_s", minimo=10, maximo=1000),
        "velocidade_primeira_camada_max_mm_s": _numero(ia_bruto.get("velocidade_primeira_camada_max_mm_s", 120), "ia.velocidade_primeira_camada_max_mm_s", minimo=10, maximo=500),
        "paredes_max": _numero(ia_bruto.get("paredes_max", 10), "ia.paredes_max", minimo=1, maximo=30),
        "camadas_max": _numero(ia_bruto.get("camadas_max", 15), "ia.camadas_max", minimo=1, maximo=50),
        "enchimento_min_pct": _numero(ia_bruto.get("enchimento_min_pct", 5), "ia.enchimento_min_pct", minimo=0, maximo=100),
        "enchimento_max_pct": _numero(ia_bruto.get("enchimento_max_pct", 60), "ia.enchimento_max_pct", minimo=0, maximo=100),
        "brim_max_mm": _numero(ia_bruto.get("brim_max_mm", 20), "ia.brim_max_mm", minimo=0, maximo=100),
    }
    if ia_norm["temperatura_bico_min_c"] >= ia_norm["temperatura_bico_max_c"]:
        raise _erro("ia.temperatura_bico_min_c tem de ser menor do que ia.temperatura_bico_max_c.")
    if ia_norm["enchimento_min_pct"] > ia_norm["enchimento_max_pct"]:
        raise _erro("ia.enchimento_min_pct não pode ser maior do que ia.enchimento_max_pct.")
    receitas_norm = _validar_receitas(bruto.get("receitas"))
    return {
        "schema": 1,
        "versao": bruto["versao"],
        "cor": {"delta_e_maximo": delta},
        "materiais": {"compatibilidade": compat},
        "stl": {"ajustes": ajustes_norm, "objetivos": objetivos},
        "receitas": receitas_norm,
        "prioridades": [x.strip().lower() for x in prioridades],
        "ia": ia_norm,
    }


_RECEITAS_TIPOS = ("escultura", "vaso", "caixa", "funcional", "articulada")
_RECEITAS_LISTAS = ("padrao_preenchimento", "costura", "suportes")
_RECEITAS_MAPAS = ("camada_mm",)


def _validar_receitas(bruto) -> dict:
    """Valida o bloco ``receitas`` (valores podem ser ajustados pelo utilizador).

    Aceita um subconjunto dos tipos/chaves para retrocompatibilidade com
    ficheiros de regras personalizados. Os números são apenas normalizados
    para float; a validação de aplicabilidade a cada slicer é feita em
    ``motor.receitas`` contra o perfil oficial resolvido.
    """
    if bruto is None:
        return {}
    if not isinstance(bruto, dict):
        raise _erro("receitas tem de ser um mapa.")
    saida: dict = {}
    for tipo, obj in bruto.items():
        if not isinstance(obj, dict):
            raise _erro(f"receitas.{tipo} tem de ser um mapa.")
        norm: dict = {}
        for chave, valor in obj.items():
            onde = f"receitas.{tipo}.{chave}"
            if isinstance(valor, bool):
                raise _erro(f"{onde} tem de ser texto, número ou lista, não booleano.")
            if isinstance(valor, str):
                if not valor.strip():
                    raise _erro(f"{onde} tem de ser texto não vazio.")
                norm[str(chave)] = valor.strip()
            elif isinstance(valor, (int, float)):
                norm[str(chave)] = _numero(valor, onde, minimo=0, maximo=100000)
            elif isinstance(valor, list):
                if not valor or not all(isinstance(x, (str, int, float)) and not isinstance(x, bool) for x in valor):
                    raise _erro(f"{onde} tem de ser uma lista não vazia de valores simples.")
                norm[str(chave)] = [x.strip() if isinstance(x, str) else x for x in valor]
            elif isinstance(valor, dict):
                if chave == "camada_mm":
                    mapa: dict = {}
                    for bico, v in valor.items():
                        b = str(bico).strip()
                        if b not in _BICOS:
                            raise _erro(f"{onde} tem um bico desconhecido: {bico!r}.")
                        mapa[b] = _numero(v, f"{onde}.{bico}", minimo=0.01, maximo=2.0)
                    norm[chave] = mapa
                else:
                    mapa = {}
                    for k, v in valor.items():
                        if not isinstance(v, (str, int, float)) or isinstance(v, bool):
                            raise _erro(f"{onde}.{k} tem de ser um valor simples.")
                        mapa[str(k)] = v.strip() if isinstance(v, str) else float(v)
                    norm[chave] = mapa
            else:
                raise _erro(f"{onde} tem um valor não suportado.")
        saida[str(tipo)] = norm
    return saida


def caminho_regras() -> Path:
    personalizado = (os.environ.get("PREPARAR3MF_REGRAS") or os.environ.get("DSH_3MF_REGRAS") or "").strip()
    return Path(personalizado).expanduser().resolve() if personalizado else (dados_dir() / "regras.yaml")


def carregar_regras(caminho: str | Path | None = None) -> dict:
    """Lê e valida as regras; o resultado fica em cache por caminho/mtime."""
    p = Path(caminho).expanduser().resolve() if caminho else caminho_regras()
    try:
        st = p.stat()
    except OSError as e:
        raise ErroPreparacao("regras-ausentes", f"Não foi possível ler o ficheiro de regras: {p}") from e
    chave = str(p)
    assinatura = (st.st_mtime_ns, st.st_size)
    anterior = _CACHE.get(chave)
    if anterior and anterior[0] == assinatura:
        return anterior[1]
    try:
        bruto = ler_yaml(p.read_text(encoding="utf-8-sig"))
        normal = _validar(bruto)
    except UnicodeDecodeError as e:
        raise _erro(f"o ficheiro {p} não está em UTF-8.") from e
    _CACHE[chave] = (assinatura, normal)
    return normal


_CACHE_INCLUIDAS: dict = {}


def regras_incluidas() -> dict:
    """Regras de referência incluídas no pacote (``dados-base/regras.yaml``).

    Servem de fallback quando um ``regras.yaml`` antigo do utilizador não tem
    o bloco ``receitas`` (acrescentado no Lote 2). Nunca substituem nem
    escrevem o ficheiro do utilizador.
    """
    from .caminhos import dados_base_dir

    p = dados_base_dir() / "regras.yaml"
    try:
        st = p.stat()
    except OSError:
        return {}
    chave = str(p)
    assinatura = (st.st_mtime_ns, st.st_size)
    anterior = _CACHE_INCLUIDAS.get(chave)
    if anterior and anterior[0] == assinatura:
        return anterior[1]
    try:
        bruto = ler_yaml(p.read_text(encoding="utf-8-sig"))
        normal = _validar(bruto)
    except (OSError, UnicodeDecodeError):
        return {}
    _CACHE_INCLUIDAS[chave] = (assinatura, normal)
    return normal


def obter_regras() -> dict:
    return carregar_regras()


def limpar_cache() -> None:
    _CACHE.clear()


def resumo_regras(regras: dict | None = None) -> dict:
    """Resumo curto para a API/UI, sem expor o ficheiro inteiro."""
    r = regras or obter_regras()
    return {
        "schema": r["schema"], "versao": r["versao"], "caminho": str(caminho_regras()),
        "delta_e_maximo": r["cor"]["delta_e_maximo"],
        "materiais_compativeis": r["materiais"]["compatibilidade"],
        "objetivos": {k: {"rotulo": v["rotulo"], "camadas": v["camadas"]} for k, v in r["stl"]["objetivos"].items()},
        "ajustes_stl": r["stl"]["ajustes"], "prioridades": r["prioridades"],
    }
