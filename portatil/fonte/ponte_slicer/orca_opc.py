"""Leitura só de leitura dos pacotes de perfis ``*.opc`` do OrcaSlicer.

O OrcaSlicer 2.5.x guarda os perfis oficiais em pacotes binários por
fabricante. Este módulo lê esses pacotes em memória e devolve configurações no
mesmo formato textual usado pelos perfis JSON do Slicer/Bambu Studio. Nunca
escreve na instalação do OrcaSlicer, na pasta do utilizador ou nos pacotes.

O formato é versionado. Uma versão desconhecida, um registo corrompido ou uma
herança em falta fazem o carregamento falhar de forma explícita; o catálogo
nunca inventa um perfil parcial.
"""

from __future__ import annotations

import re
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Any

MAGIC = b"ZCRO"
VERSAO_FORMATO = 2
_RE_CAMINHO = re.compile(rb"(process|filament|machine)/[ -~]{1,260}?\.json")
_OMITIR = object()


class ErroOPC(ValueError):
    """Pacote OPC inválido, versão não suportada ou perfil incompleto."""


def _num(valor: float) -> str:
    return f"{float(valor):g}"


def _texto_lista(valor: Any) -> str:
    if isinstance(valor, list):
        return str(valor[0]) if valor else ""
    if isinstance(valor, bool):
        return "1" if valor else "0"
    if valor is None:
        return ""
    return str(valor)


@dataclass(frozen=True)
class RegistoOPC:
    kind: str
    nome: str
    caminho: str
    opcoes: dict[str, Any]
    inherits: str
    visivel: bool


def _ler_string(b: bytes, pos: int) -> tuple[str, int]:
    if pos < 0 or pos + 8 > len(b):
        raise ErroOPC("registo OPC truncado numa string.")
    n = struct.unpack_from("<Q", b, pos)[0]
    pos += 8
    if n > 10_000_000 or pos + n > len(b):
        raise ErroOPC("comprimento de string inválido no pacote OPC.")
    return b[pos:pos + n].decode("utf-8", errors="replace"), pos + n


def _ler_valor(b: bytes, pos: int, codigo: int, etiquetas: list[str]) -> tuple[Any, int]:
    """Lê um valor e devolve (valor_json_ou__OMITIR, nova_posição)."""
    if codigo == 1:
        return _num(struct.unpack_from("<d", b, pos)[0]), pos + 8
    if codigo == 2:
        return str(struct.unpack_from("<i", b, pos)[0]), pos + 4
    if codigo == 3:
        return _ler_string(b, pos)
    if codigo == 4:
        return f"{_num(struct.unpack_from('<d', b, pos)[0])}%", pos + 8
    if codigo == 5:
        valor = struct.unpack_from("<d", b, pos)[0]
        percentagem = bool(b[pos + 8])
        return (f"{_num(valor)}%" if percentagem else _num(valor)), pos + 9
    if codigo == 6:
        x, y = struct.unpack_from("<2d", b, pos)
        return f"{_num(x)},{_num(y)}", pos + 16
    if codigo == 8:
        return ("1" if b[pos] else "0"), pos + 1
    if codigo == 9:
        n = struct.unpack_from("<I", b, pos)[0]
        pos += 4
        if n > 1024 or pos + n * 2 > len(b):
            raise ErroOPC("enumeração OPC inválida.")
        ids = struct.unpack_from("<" + "H" * n, b, pos)
        pos += n * 2
        if n != 1 or ids[0] <= 0 or ids[0] >= len(etiquetas):
            return _OMITIR, pos
        return etiquetas[ids[0]], pos
    if codigo == 0x4009:
        n = struct.unpack_from("<I", b, pos)[0]
        pos += 4
        if n > 1024:
            raise ErroOPC("lista de enumerações OPC inválida.")
        ids = []
        omitir = False
        for _ in range(n):
            if pos + 2 > len(b):
                raise ErroOPC("lista de enumerações OPC truncada.")
            ident = struct.unpack_from("<H", b, pos)[0]
            pos += 2
            ids.append(ident)
            # O OrcaSlicer marca o valor "automático" com 0 + INT32_MAX.
            if ident == 0 and b[pos:pos + 4] == b"\xff\xff\xff\x7f":
                omitir = True
                pos += 4
        if omitir or any(ident <= 0 or ident >= len(etiquetas) for ident in ids):
            return _OMITIR, pos
        return [etiquetas[ident] for ident in ids], pos
    if codigo == 0x4006:
        n = struct.unpack_from("<Q", b, pos)[0]
        pos += 8
        if n > 10000 or pos + n * 16 > len(b):
            raise ErroOPC("lista de pontos OPC inválida.")
        pontos = [struct.unpack_from("<2d", b, pos + i * 16) for i in range(n)]
        return [f"{_num(x)}x{_num(y)}" for x, y in pontos], pos + n * 16
    if codigo == 0x4008:
        n = struct.unpack_from("<Q", b, pos)[0]
        pos += 8
        if n > 100000 or pos + n > len(b):
            raise ErroOPC("lista de booleanos OPC inválida.")
        return [("1" if b[pos + i] else "0") for i in range(n)], pos + n
    if codigo == 0x4005:
        n = struct.unpack_from("<Q", b, pos)[0]
        pos += 8
        if n > 10000 or pos + n * 9 > len(b):
            raise ErroOPC("lista de percentagens OPC inválida.")
        valores = []
        for _ in range(n):
            valor = struct.unpack_from("<d", b, pos)[0]
            percentagem = bool(b[pos + 8])
            pos += 9
            valores.append(f"{_num(valor)}%" if percentagem else _num(valor))
        return valores, pos
    if codigo & 0x4000:
        base = codigo & 0x3FFF
        n = struct.unpack_from("<Q", b, pos)[0]
        pos += 8
        if n > 20000:
            raise ErroOPC("lista OPC com tamanho excessivo.")
        valores = []
        for _ in range(n):
            valor, pos = _ler_valor(b, pos, base, etiquetas)
            if valor is not _OMITIR:
                valores.append(valor)
        return valores, pos
    raise ErroOPC(f"tipo de opção OPC desconhecido: {codigo:#x}.")


class PacoteOPC:
    """Um pacote ``<fabricante>.opc`` lido em memória."""

    def __init__(self, caminho: str | Path) -> None:
        self.caminho = Path(caminho)
        try:
            self._b = self.caminho.read_bytes()
        except OSError as exc:
            raise ErroOPC(f"Não foi possível ler o pacote OPC {self.caminho}: {exc}.") from exc
        b = self._b
        if len(b) < 64:
            raise ErroOPC("Pacote OPC demasiado curto.")
        if b[:4] != MAGIC:
            raise ErroOPC("Assinatura OPC inválida.")
        versao = struct.unpack_from("<I", b, 4)[0]
        if versao != VERSAO_FORMATO:
            raise ErroOPC(f"Versão de OPC não suportada: {versao}.")
        o = 20
        n_cabecalho = struct.unpack_from("<I", b, o)[0]
        o += 4
        if n_cabecalho > 32:
            raise ErroOPC("Cabeçalho OPC inválido.")
        cabecalho = []
        for _ in range(n_cabecalho):
            texto, o = _ler_string(b, o)
            cabecalho.append(texto)
        self.fabricante = cabecalho[0] if cabecalho else ""
        self.versao_perfis = cabecalho[-1] if len(cabecalho) > 1 else ""
        n_chaves = struct.unpack_from("<Q", b, o)[0]
        o += 8
        if n_chaves > 10000:
            raise ErroOPC("Dicionário de chaves OPC inválido.")
        self.chaves = []
        for _ in range(n_chaves):
            chave, o = _ler_string(b, o)
            self.chaves.append(chave)
        n_chaves_2 = struct.unpack_from("<Q", b, o)[0]
        o += 8
        if n_chaves_2 != n_chaves:
            raise ErroOPC("Tabela de tipos OPC inconsistente.")
        if o + n_chaves * 2 > len(b):
            raise ErroOPC("Tabela de tipos OPC truncada.")
        self.codigos = list(struct.unpack_from("<" + "H" * n_chaves, b, o))
        o += n_chaves * 2
        n_etiquetas = struct.unpack_from("<Q", b, o)[0]
        o += 8
        if n_etiquetas > 10000:
            raise ErroOPC("Tabela de enumerações OPC inválida.")
        self.etiquetas = []
        for _ in range(n_etiquetas):
            texto, o = _ler_string(b, o)
            self.etiquetas.append(texto)
        self.registos = self._ler_registos()

    def _nome_antes_do_caminho(self, inicio: int) -> str:
        """O nome do preset está imediatamente antes do caminho no registo.

        O caminho substitui ``/`` por espaço, pelo que não serve para recuperar
        nomes como ``Bambu Support For PA/PET @base``.
        """
        b = self._b
        for tamanho in range(1, min(512, inicio - 16) + 1):
            pos_len = inicio - 16 - tamanho
            if pos_len < 0 or struct.unpack_from("<Q", b, pos_len)[0] != tamanho:
                continue
            bruto = b[pos_len + 8:pos_len + 8 + tamanho]
            try:
                texto = bruto.decode("utf-8")
            except UnicodeDecodeError:
                continue
            if texto and all(ch.isprintable() for ch in texto):
                return texto
        return ""

    def _ler_registos(self) -> list[RegistoOPC]:
        b = self._b
        saida: list[RegistoOPC] = []
        vistos: set[tuple[str, str]] = set()
        for encontro in _RE_CAMINHO.finditer(b):
            caminho_bytes = encontro.group(0)
            caminho = caminho_bytes.decode("utf-8", errors="replace")
            fim = encontro.end()
            inicio_caminho = fim - len(caminho_bytes)
            pos_tamanho = fim - len(caminho_bytes) - 8
            if pos_tamanho < 0 or struct.unpack_from("<Q", b, pos_tamanho)[0] != len(caminho_bytes):
                continue
            chave_vista = (encontro.group(1).decode("ascii"), caminho)
            if chave_vista in vistos:
                continue
            try:
                n_opcoes = struct.unpack_from("<I", b, fim)[0]
                if n_opcoes > 5000:
                    continue
                pos = fim + 4
                opcoes: dict[str, Any] = {}
                for _ in range(n_opcoes):
                    if pos + 2 > len(b):
                        raise ErroOPC("registo OPC truncado.")
                    ident = struct.unpack_from("<H", b, pos)[0]
                    pos += 2
                    if ident >= len(self.chaves):
                        raise ErroOPC(f"chave OPC inválida ({ident}) em {caminho}.")
                    valor, pos = _ler_valor(b, pos, self.codigos[ident], self.etiquetas)
                    if valor is not _OMITIR:
                        opcoes[self.chaves[ident]] = valor
                inherits, pos = _ler_string(b, pos)
                # Lista de nomes alternativos/índices de template (normalmente vazia).
                n_extra = struct.unpack_from("<Q", b, pos)[0]
                pos += 8
                if n_extra > 128:
                    raise ErroOPC(f"lista de metadados OPC inválida em {caminho}.")
                for _ in range(n_extra):
                    _, pos = _ler_string(b, pos)
                _, pos = _ler_string(b, pos)
                instantiation, pos = _ler_string(b, pos)
                nome = self._nome_antes_do_caminho(inicio_caminho)
                if not nome:
                    nome = caminho.rsplit("/", 1)[-1][:-5]
                saida.append(RegistoOPC(
                    kind=encontro.group(1).decode("ascii"),
                    nome=nome,
                    caminho=caminho,
                    opcoes=opcoes,
                    inherits=inherits,
                    visivel=instantiation == "true",
                ))
            except (ErroOPC, struct.error) as exc:
                vistos.add(chave_vista)
                # Um caminho que coincida por acaso com dados internos não é um registo.
                if pos_tamanho < 0 or struct.unpack_from("<Q", b, pos_tamanho)[0] != len(caminho_bytes):
                    continue
                raise ErroOPC(f"Registo OPC inválido em {caminho}: {exc}") from exc
            vistos.add(chave_vista)
        if not saida:
            raise ErroOPC("O pacote OPC não contém registos de perfis utilizáveis.")
        return saida


def _texto_notas(valor: Any) -> str:
    return _texto_lista(valor)


def _termo_condicao(termo: str, maquina: dict[str, Any]) -> tuple[bool, bool]:
    """Avalia um termo conhecido; devolve (resultado, termo_reconhecido)."""
    termo = termo.strip()
    if not termo:
        return True, True
    if termo == "single_extruder_multi_material":
        return bool(str(_texto_lista(maquina.get("single_extruder_multi_material", ""))).lower()
                    not in ("", "0", "false")), True
    m = re.fullmatch(r"printer_notes(!)?=~/(.*)/", termo)
    if m:
        notas = _texto_notas(maquina.get("printer_notes", ""))
        try:
            achou = bool(re.search(m.group(2), notas))
        except re.error:
            return False, False
        return ((not achou) if m.group(1) else achou), True
    m = re.fullmatch(r"nozzle_diameter\[0\](==|!=)([0-9.]+)", termo)
    if m:
        try:
            diametro = float(str(_texto_lista(maquina.get("nozzle_diameter", ""))).replace(",", "."))
            alvo = float(m.group(2))
        except (TypeError, ValueError):
            return False, True
        iguais = abs(diametro - alvo) < 1e-6
        return (iguais if m.group(1) == "==" else not iguais), True
    m = re.fullmatch(r"(printer_model|printer_variant|printer_structure|bed_model)(!)?=~/(.*)/", termo)
    if m:
        valor = _texto_notas(maquina.get(m.group(1), ""))
        try:
            achou = bool(re.search(m.group(3), valor))
        except re.error:
            return False, False
        return ((not achou) if m.group(2) else achou), True
    m = re.fullmatch(r"(printer_model|printer_variant|printer_structure|bed_model)\s*(==|!=)\s*(.+)", termo)
    if m:
        valor = _texto_notas(maquina.get(m.group(1), "")).strip()
        alvo = m.group(3).strip().strip('"')
        return ((valor == alvo) if m.group(2) == "==" else (valor != alvo)), True
    return False, False


def condicao_compativel(condicao: str, maquina: dict[str, Any]) -> tuple[bool, bool]:
    """Avalia condições simples do OrcaSlicer; desconhecidas falham fechadas."""
    if not condicao or not condicao.strip():
        return True, True
    if re.search(r"\bor\b|[()]", condicao):
        return False, False
    for termo in re.split(r"\s+and\s+", condicao):
        resultado, reconhecido = _termo_condicao(termo, maquina)
        if not reconhecido:
            return False, False
        if not resultado:
            return False, True
    return True, True


def _resolver_registos(registos: list[RegistoOPC]) -> dict[str, dict[str, dict[str, Any]]]:
    por_nome: dict[str, dict[str, RegistoOPC]] = {"machine": {}, "process": {}, "filament": {}}
    for registo in registos:
        por_nome[registo.kind].setdefault(registo.nome, registo)
    cache: dict[tuple[str, str], dict[str, Any]] = {}

    def resolver(kind: str, nome: str, pilha: tuple[str, ...] = ()) -> dict[str, Any]:
        chave = (kind, nome)
        if chave in cache:
            return dict(cache[chave])
        registo = por_nome[kind].get(nome)
        if registo is None:
            raise ErroOPC(f"Perfil {kind} '{nome}' referenciado em herança não existe.")
        if nome in pilha:
            raise ErroOPC(f"Ciclo de herança OPC em {kind} '{nome}'.")
        base: dict[str, Any] = {}
        if registo.inherits and registo.inherits != nome:
            pai = por_nome[kind].get(registo.inherits)
            if pai is None:
                raise ErroOPC(f"{kind} '{nome}' herda de '{registo.inherits}', que não existe.")
            base.update(resolver(kind, pai.nome, (*pilha, nome)))
        base.update(registo.opcoes)
        cache[chave] = dict(base)
        return base

    out: dict[str, dict[str, dict[str, Any]]] = {"machine": {}, "process": {}, "filament": {}}
    for registo in registos:
        cfg = resolver(registo.kind, registo.nome)
        cfg["name"] = registo.nome
        cfg["type"] = registo.kind
        cfg["from"] = "system"
        cfg["instantiation"] = "true" if registo.visivel else "false"
        cfg.pop("inherits", None)
        out[registo.kind][registo.nome] = cfg
    return out


def _aplicar_condicoes(perfis: dict[str, dict[str, dict[str, Any]]]) -> None:
    maquinas = perfis["machine"]
    for kind in ("process", "filament"):
        for nome, cfg in perfis[kind].items():
            diretos = cfg.get("compatible_printers") or []
            if isinstance(diretos, str):
                diretos = [diretos]
            condicao = str(cfg.get("compatible_printers_condition") or "").strip()
            if not diretos and not condicao:
                continue
            candidatos = [n for n in maquinas if not diretos or n in diretos]
            compativeis = []
            desconhecida = False
            for nome_maquina in candidatos:
                ok, reconhecida = condicao_compativel(condicao, maquinas[nome_maquina])
                if not reconhecida:
                    desconhecida = True
                    break
                if ok:
                    compativeis.append(nome_maquina)
            if desconhecida:
                # Não adivinhar compatibilidade: o perfil fica fora do catálogo.
                cfg["instantiation"] = "false"
                cfg["compatible_printers"] = []
                cfg["_opc_condicao_desconhecida"] = True
            else:
                cfg["compatible_printers"] = compativeis
            cfg["compatible_printers_condition"] = ""


def perfis_orca(profiles_dir: str | Path, vendor: str) -> dict[str, dict[str, dict[str, Any]]]:
    """Lê um fabricante e a biblioteca global de filamentos, resolvidos em JSON."""
    raiz = Path(profiles_dir)
    caminho = raiz / f"{vendor}.opc"
    if not caminho.is_file():
        raise ErroOPC(f"Pacote de perfis do OrcaSlicer não encontrado: {caminho}.")
    registos = list(PacoteOPC(caminho).registos)
    biblioteca = raiz / "OrcaFilamentLibrary.opc"
    if biblioteca.is_file():
        registos_biblioteca = list(PacoteOPC(biblioteca).registos)
        if not any(r.kind == "filament" for r in registos_biblioteca):
            raise ErroOPC("A biblioteca OPC de filamentos não contém filamentos utilizáveis.")
        registos += [r for r in registos_biblioteca if r.kind == "filament"]
    perfis = _resolver_registos(registos)
    _aplicar_condicoes(perfis)
    if not all(perfis.get(kind) for kind in ("machine", "process", "filament")):
        raise ErroOPC(
            "O catálogo OPC não produziu perfis utilizáveis de impressoras, processos e filamentos."
        )
    return perfis


_CACHE: dict[tuple[str, str, int, int, int, int], dict[str, dict[str, dict[str, Any]]]] = {}


def perfis_orca_em_cache(profiles_dir: str | Path, vendor: str) -> dict[str, dict[str, dict[str, Any]]]:
    """Como :func:`perfis_orca`, mas reutiliza a leitura enquanto os pacotes não mudarem."""
    raiz = Path(profiles_dir)
    fabricante = raiz / f"{vendor}.opc"
    biblioteca = raiz / "OrcaFilamentLibrary.opc"
    try:
        st1 = fabricante.stat()
        st2 = biblioteca.stat() if biblioteca.is_file() else None
    except OSError:
        return perfis_orca(profiles_dir, vendor)
    chave = (
        str(raiz.resolve()), vendor, st1.st_mtime_ns, st1.st_size,
        st2.st_mtime_ns if st2 else 0, st2.st_size if st2 else 0,
    )
    if chave not in _CACHE:
        _CACHE[chave] = perfis_orca(profiles_dir, vendor)
    return _CACHE[chave]
