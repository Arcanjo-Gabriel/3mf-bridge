"""Leitores seguros comuns para ZIP/3MF, XML e STL.

Concentra as proteções contra ZIP bomba, caminhos/entradas perigosas, DTD e
entidades XML, excesso de nós e STL ASCII gigante. Os módulos de análise,
divisão e diagnóstico usam este módulo para não divergirem nos limites.
"""

from __future__ import annotations

import codecs
import math
import re
import stat
import struct
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET
from xml.parsers import expat

from . import limites
from .erros import ErroPreparacao

_MAGIC_DRIVE = re.compile(r"^[A-Za-z]:")
_MAGIC_ENTIDADE = re.compile(r"<!\s*(?:DOCTYPE|ENTITY)\b", re.IGNORECASE)
_VERTICE_STL = re.compile(r"^\s*vertex\s+(\S+)\s+(\S+)\s+(\S+)\s*$", re.IGNORECASE)


class _ArvoreContada(ET.TreeBuilder):
    """Conta elementos durante o parse e aborta antes de construir uma árvore enorme."""

    def __init__(self, max_nos: int):
        super().__init__()
        self._nos = 0
        self._max_nos = max_nos

    def start(self, tag, attrs):
        self._nos += 1
        if self._nos > self._max_nos:
            raise ErroPreparacao(
                "xml-demasiados-nos",
                f"O XML interno excede o limite de {self._max_nos} elementos.",
            )
        return super().start(tag, attrs)


def _rejeitar_entidade(*_args):
    raise ErroPreparacao(
        "xml-entidades",
        "O XML contém declarações DOCTYPE/ENTITY, que são tratadas como dados não confiáveis e recusadas.",
    )


def _rejeitar_entidade_externa(*_args):
    raise ErroPreparacao(
        "xml-entidades",
        "O XML tenta referenciar uma entidade externa; isso não é permitido e o ficheiro foi recusado.",
    )


class _ParserXML:
    """Parser Expat mínimo com os handlers de DTD/ENTIDADE instalados.

    O ``XMLParser`` do ElementTree pode ser o acelerador C, que não expõe o
    parser Expat interno para instalar handlers. Usamos o Expat diretamente e
    construímos a árvore com o mesmo ``TreeBuilder`` contado, para que a
    política de DTD/ENTIDADE seja aplicada pelo próprio parser.
    """

    def __init__(self, target):
        self._target = target
        self._names: dict[str, str] = {}
        parser = expat.ParserCreate(None, "}")
        parser.StartElementHandler = self._start
        parser.EndElementHandler = self._end
        parser.CharacterDataHandler = target.data
        parser.buffer_text = 1
        parser.ordered_attributes = 1
        parser.StartDoctypeDeclHandler = _rejeitar_entidade
        parser.EntityDeclHandler = _rejeitar_entidade
        parser.UnparsedEntityDeclHandler = _rejeitar_entidade
        parser.NotationDeclHandler = _rejeitar_entidade
        parser.ExternalEntityRefHandler = _rejeitar_entidade_externa
        self._parser = parser

    def _nome(self, chave: str) -> str:
        nome = self._names.get(chave)
        if nome is None:
            nome = "{" + chave if "}" in chave else chave
            self._names[chave] = nome
        return nome

    def _start(self, tag, attr_list):
        atributos = {}
        if attr_list:
            for i in range(0, len(attr_list), 2):
                atributos[self._nome(attr_list[i])] = attr_list[i + 1]
        self._target.start(self._nome(tag), atributos)

    def _end(self, tag):
        self._target.end(self._nome(tag))

    def parse(self, dados: bytes) -> None:
        self._parser.Parse(dados, True)


def _codificacao_xml(dados: bytes) -> str | None:
    """Deteta BOM/UTF-16/UTF-32 para a inspeção textual completa do XML."""
    if dados.startswith(codecs.BOM_UTF32_LE):
        return "utf-32"
    if dados.startswith(codecs.BOM_UTF32_BE):
        return "utf-32"
    if dados.startswith(codecs.BOM_UTF8):
        return "utf-8-sig"
    if dados.startswith(codecs.BOM_UTF16_LE) or dados.startswith(codecs.BOM_UTF16_BE):
        return "utf-16"
    if len(dados) >= 4:
        inicio = dados[:4]
        if inicio[1:4] == b"\x00\x00\x00" and inicio[0]:
            return "utf-32-le"
        if inicio[0:3] == b"\x00\x00\x00" and inicio[3]:
            return "utf-32-be"
        if inicio[1] == 0 and inicio[2] and inicio[3] == 0:
            return "utf-16-le"
        if inicio[0] == 0 and inicio[1] and inicio[2] == 0 and inicio[3]:
            return "utf-16-be"
    return None


def validar_xml(dados: bytes, nome: str = "") -> ET.Element:
    """Analisa XML com DTD/ENTITY proibidos e limite de nós durante o parse."""
    if len(dados) > limites.MAX_MEMBRO_XML:
        raise ErroPreparacao(
            "xml-gigante",
            f"O ficheiro XML interno tem {len(dados)} bytes e excede o limite.",
        )
    codificacao = _codificacao_xml(dados)
    texto = None
    if codificacao:
        try:
            texto = dados.decode(codificacao)
        except UnicodeDecodeError:
            texto = None
    else:
        for tentativa in ("utf-8-sig", "latin-1"):
            try:
                texto = dados.decode(tentativa)
                break
            except UnicodeDecodeError:
                continue
    if texto is not None and _MAGIC_ENTIDADE.search(texto):
        raise ErroPreparacao(
            "xml-entidades",
            "O XML contém declarações DOCTYPE/ENTITY, que são tratadas como dados não confiáveis e recusadas.",
        )
    alvo = _ArvoreContada(limites.MAX_NOs_XML)
    try:
        _ParserXML(alvo).parse(dados)
        return alvo.close()
    except ErroPreparacao:
        raise
    except expat.ExpatError as e:
        raise ErroPreparacao(
            "xml-invalido",
            "O 3MF contém XML inválido ou corrompido.",
            {"membro": nome} if nome else None,
        ) from e


def ler_zip(path: str | Path) -> tuple[zipfile.ZipFile, dict[str, zipfile.ZipInfo]]:
    """Abre um ZIP/3MF e valida entradas, caminhos, tamanhos e taxa de compressão."""
    path = Path(path)
    try:
        tamanho = path.stat().st_size
    except OSError as e:
        raise ErroPreparacao("ficheiro-inexistente", f"Não foi possível abrir o ficheiro: {path}") from e
    if tamanho > limites.MAX_FICHEIRO:
        raise ErroPreparacao(
            "ficheiro-gigante",
            f"O ficheiro tem {tamanho} bytes e excede o limite de {limites.MAX_FICHEIRO} bytes.",
        )
    try:
        z = zipfile.ZipFile(path, "r")
    except (zipfile.BadZipFile, OSError) as e:
        raise ErroPreparacao(
            "zip-invalido",
            "O ficheiro não é um 3MF/ZIP válido ou está corrompido. Nada foi alterado.",
        ) from e
    try:
        infos = z.infolist()
        if len(infos) > limites.MAX_ENTRADAS_ZIP:
            raise ErroPreparacao(
                "zip-demasiadas-entradas",
                f"O arquivo tem {len(infos)} entradas; o limite é {limites.MAX_ENTRADAS_ZIP}.",
            )
        vistos: set[str] = set()
        total = 0
        for info in infos:
            nome = info.filename
            if not nome or "\x00" in nome:
                raise ErroPreparacao("zip-nome-invalido", "O arquivo contém um nome de membro inválido.")
            if "\\" in nome:
                raise ErroPreparacao(
                    "zip-caminho-invalido",
                    "O arquivo contém caminhos com barras invertidas; isso não é permitido por segurança.",
                )
            partes = nome.rstrip("/").split("/")
            if nome.startswith("/") or _MAGIC_DRIVE.match(nome) or any(p in ("..", "") for p in partes):
                raise ErroPreparacao(
                    "zip-slip",
                    "O arquivo contém um caminho que tentaria sair da pasta de destino. Foi recusado sem extrair nada.",
                    {"membro": nome[:160]},
                )
            chave = nome.casefold()
            if chave in vistos:
                raise ErroPreparacao(
                    "zip-membro-duplicado",
                    "O arquivo contém membros duplicados e não é seguro de interpretar.",
                    {"membro": nome[:160]},
                )
            vistos.add(chave)
            if info.flag_bits & 1:
                raise ErroPreparacao(
                    "zip-cifrado",
                    "O arquivo está cifrado ou protegido por palavra-passe; não é possível analisar sem o abrir primeiro.",
                    {"membro": nome[:160]},
                )
            modo = (info.external_attr >> 16) & 0xFFFF
            if modo and stat.S_ISLNK(modo):
                raise ErroPreparacao(
                    "zip-ligacao-simbolica",
                    "O arquivo contém uma ligação simbólica; foi recusado por segurança.",
                    {"membro": nome[:160]},
                )
            limite = _limite_membro(nome)
            if info.file_size > limite:
                raise ErroPreparacao(
                    "zip-membro-gigante",
                    f"O membro {nome[:100]!r} tem {info.file_size} bytes e excede o limite de {limite} bytes.",
                )
            total += info.file_size
            if total > limites.MAX_DESCOMPRIMIDO_TOTAL:
                raise ErroPreparacao("zip-gigante", "O conteúdo descomprimido do 3MF excede o limite de 768 MiB.")
            if (
                info.file_size >= limites.MIN_TAMANHO_PARA_TAXA
                and info.file_size > max(info.compress_size, 1) * limites.MAX_TAXA_COMPRESSAO
            ):
                raise ErroPreparacao(
                    "zip-bomba",
                    "O arquivo tem uma taxa de compressão anormalmente alta e foi recusado como possível ZIP bomba.",
                    {"membro": nome[:160]},
                )
        return z, {i.filename: i for i in infos}
    except Exception:
        z.close()
        raise


def _limite_membro(nome: str) -> int:
    if nome.lower().endswith((".xml", ".rels", ".model", ".config")):
        return limites.MAX_MEMBRO_XML
    return limites.MAX_MEMBRO_OUTRO


def ler_bytes_membro(z: zipfile.ZipFile, alvo, maximo: int | None = None) -> bytes:
    """Lê um membro já validado, respeitando o tamanho declarado e o limite."""
    try:
        info = alvo if isinstance(alvo, zipfile.ZipInfo) else z.getinfo(str(alvo).lstrip("/"))
    except KeyError as e:
        raise ErroPreparacao("3mf-invalido", f"O 3MF não contém o membro obrigatório: {alvo}.") from e
    limite = maximo if maximo is not None else _limite_membro(info.filename)
    if info.file_size > limite or limite > limites.MAX_MEMBRO_OUTRO:
        raise ErroPreparacao(
            "zip-membro-gigante",
            f"O membro {info.filename[:100]!r} tem {info.file_size} bytes e excede o limite de {limite} bytes.",
        )
    try:
        with z.open(info) as f:
            dados = f.read(limite + 1)
    except (OSError, zipfile.BadZipFile, RuntimeError) as e:
        raise ErroPreparacao("3mf-invalido", f"Não foi possível ler o membro {info.filename} do 3MF.") from e
    if len(dados) > limite or len(dados) != info.file_size:
        raise ErroPreparacao(
            "3mf-invalido",
            f"O membro {info.filename} está truncado ou é maior do que o declarado.",
            {"membro": info.filename[:160]},
        )
    return dados


def ler_xml_membro(z: zipfile.ZipFile, alvo) -> ET.Element:
    """Lê e analisa um membro XML do ZIP com a política comum."""
    try:
        info = alvo if isinstance(alvo, zipfile.ZipInfo) else z.getinfo(str(alvo).lstrip("/"))
    except KeyError as e:
        raise ErroPreparacao("3mf-invalido", f"O 3MF não contém o membro XML obrigatório: {alvo}.") from e
    if info.file_size > limites.MAX_MEMBRO_XML:
        raise ErroPreparacao(
            "xml-gigante",
            f"O ficheiro XML interno tem {info.file_size} bytes e excede o limite.",
        )
    dados = ler_bytes_membro(z, info, limites.MAX_MEMBRO_XML)
    return validar_xml(dados, info.filename)


def _codificacao_stl_ascii(path: Path) -> str:
    try:
        with path.open("rb") as fh:
            amostra = fh.read(65536)
    except OSError as e:
        raise ErroPreparacao("ficheiro-inexistente", f"Não foi possível ler o STL: {path}") from e
    if amostra.startswith(codecs.BOM_UTF16_LE) or amostra.startswith(codecs.BOM_UTF16_BE):
        return "utf-16"
    if amostra.startswith(codecs.BOM_UTF32_LE) or amostra.startswith(codecs.BOM_UTF32_BE):
        return "utf-32"
    try:
        amostra.decode("utf-8-sig")
        return "utf-8-sig"
    except UnicodeDecodeError:
        return "latin-1"


def detectar_formato_stl(path: str | Path) -> tuple[str, int]:
    """Devolve ("binario", n) ou ("ascii", 0), sem materializar triângulos."""
    path = Path(path)
    try:
        tamanho = path.stat().st_size
        with path.open("rb") as fh:
            cabecalho = fh.read(84)
    except OSError as e:
        raise ErroPreparacao("ficheiro-inexistente", f"Não foi possível ler o STL: {path}") from e
    if not cabecalho:
        raise ErroPreparacao("ficheiro-vazio", "O STL está vazio.")
    if tamanho >= 84:
        n = struct.unpack_from("<I", cabecalho, 80)[0]
        if 84 + 50 * n == tamanho:
            return "binario", int(n)
    return "ascii", 0


def iterar_triangulos_stl(path: str | Path, formato: tuple[str, int] | None = None,
                          limite_triangulos: int | None = None, exigir_solid: bool = False):
    """Gera triângulos de STL binário ou ASCII com limite aplicado durante a leitura."""
    path = Path(path)
    limite = limites.MAX_TRIANGULOS_STL if limite_triangulos is None else int(limite_triangulos)
    formato = formato or detectar_formato_stl(path)
    tipo, n = formato
    if tipo == "binario":
        if n > limite:
            raise ErroPreparacao(
                "stl-gigante",
                f"O STL tem {n} triângulos, acima do limite de {limite}.",
            )
        if n == 0:
            raise ErroPreparacao("stl-vazio", "O STL não contém triângulos.")
        try:
            with path.open("rb") as fh:
                fh.seek(84)
                for i in range(n):
                    bloco = fh.read(50)
                    if len(bloco) != 50:
                        raise ErroPreparacao("stl-invalido", "O STL binário está truncado.")
                    vals = struct.unpack("<12fH", bloco)
                    pa = (float(vals[3]), float(vals[4]), float(vals[5]))
                    pb = (float(vals[6]), float(vals[7]), float(vals[8]))
                    pc = (float(vals[9]), float(vals[10]), float(vals[11]))
                    if not all(math.isfinite(v) for p in (pa, pb, pc) for v in p):
                        raise ErroPreparacao(
                            "stl-nao-finito",
                            f"O triângulo {i + 1} contém coordenadas não finitas (NaN/infinito).",
                        )
                    yield pa, pb, pc
        except OSError as e:
            raise ErroPreparacao("ficheiro-inexistente", f"Não foi possível ler o STL: {path}") from e
        return

    codificacao = _codificacao_stl_ascii(path)
    buffer: list[tuple[float, float, float]] = []
    contagem = 0
    primeira_linha = True
    try:
        with path.open("r", encoding=codificacao, newline=None) as fh:
            for numero_linha, linha in enumerate(fh, 1):
                if primeira_linha and linha.strip():
                    primeira_linha = False
                    if exigir_solid and not linha.lstrip().lower().startswith("solid"):
                        raise ErroPreparacao(
                            "stl-invalido",
                            "O ficheiro não parece ser um STL válido (cabeçalho nem binário nem ASCII).",
                        )
                m = _VERTICE_STL.match(linha.rstrip("\r\n"))
                if not m:
                    continue
                try:
                    p = (float(m.group(1)), float(m.group(2)), float(m.group(3)))
                except ValueError as e:
                    raise ErroPreparacao(
                        "stl-invalido",
                        f"O triângulo {contagem + 1} do STL ASCII tem coordenadas inválidas.",
                    ) from e
                if not all(math.isfinite(v) for v in p):
                    raise ErroPreparacao(
                        "stl-nao-finito",
                        f"O triângulo {contagem + 1} contém coordenadas não finitas.",
                    )
                buffer.append(p)
                if len(buffer) == 3:
                    contagem += 1
                    if contagem > limite:
                        raise ErroPreparacao(
                            "stl-gigante",
                            f"O STL ASCII tem mais de {limite} triângulos; o limite é {limite}.",
                        )
                    tri = (buffer[0], buffer[1], buffer[2])
                    buffer = []
                    yield tri
    except UnicodeDecodeError as e:
        raise ErroPreparacao("stl-invalido", "O STL ASCII não está numa codificação suportada.") from e
    except OSError as e:
        raise ErroPreparacao("ficheiro-inexistente", f"Não foi possível ler o STL: {path}") from e
    if contagem == 0 and not buffer:
        raise ErroPreparacao("stl-invalido", "O STL ASCII não contém vértices de triângulos reconhecíveis.")
    if buffer:
        raise ErroPreparacao("stl-invalido", "O STL ASCII tem um número de vértices que não forma triângulos completos.")
