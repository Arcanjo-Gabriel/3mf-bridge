"""Guarda a chave da API protegida no PC do utilizador.

Windows: DPAPI do utilizador (CryptProtectData), associada à conta Windows.
Linux: ficheiro cifrado com chave derivada de /etc/machine-id + UID
(scrypt), autenticado com HMAC-SHA256 e permissões 0600.

A chave nunca é escrita em logs, planos, relatórios ou no pacote. Esta camada
não é uma garantia contra malware com os mesmos privilégios do utilizador.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import platform
import secrets
from pathlib import Path

from motor.caminhos import dados_dir
from motor.ficheiro import escrever_bytes_atomico


def _pasta() -> Path:
    p = dados_dir() / "segredos"
    p.mkdir(parents=True, exist_ok=True)
    if os.name != "nt":
        try:
            os.chmod(p, 0o700)
        except OSError:
            pass
    return p


def _fich_win() -> Path:
    return _pasta() / "ia_chave.dpapi"


def _fich_posix() -> Path:
    return _pasta() / "ia_chave.posix"


def _escrever(path: Path, data: bytes) -> None:
    escrever_bytes_atomico(path, data, modo=0o600)


# ---- Windows DPAPI ------------------------------------------------------
def _dpapi_encrypt(data: bytes) -> bytes:
    import ctypes
    from ctypes import wintypes

    class DATA_BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    bufs = []
    def blob(d: bytes):
        b = ctypes.create_string_buffer(d, len(d))
        bufs.append(b)
        return DATA_BLOB(len(d), ctypes.cast(b, ctypes.POINTER(ctypes.c_char)))

    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    crypt32.CryptProtectData.argtypes = [ctypes.POINTER(DATA_BLOB), wintypes.LPCWSTR, ctypes.POINTER(DATA_BLOB),
                                         ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(DATA_BLOB)]
    crypt32.CryptProtectData.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    inp = blob(data)
    # O contexto é o identificador do formato do cofre, não a versão da app.
    # Mantém-se para que chaves guardadas pela 0.4.0 continuem legíveis depois
    # da migração dos dados para a 0.5.0.
    ent = blob(b"Preparar3MF/0.4.0/chave-ia")
    out = DATA_BLOB()
    ok = crypt32.CryptProtectData(ctypes.byref(inp), "Preparar 3MF - chave IA", ctypes.byref(ent),
                                  None, None, 0x1, ctypes.byref(out))
    if not ok:
        raise OSError("Não foi possível proteger a chave com o DPAPI do Windows.")
    try:
        return b"DPAPI1" + ctypes.string_at(out.pbData, out.cbData)
    finally:
        kernel32.LocalFree(out.pbData)


def _dpapi_decrypt(data: bytes) -> bytes:
    import ctypes
    from ctypes import wintypes

    class DATA_BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    if not data.startswith(b"DPAPI1"):
        raise ValueError("Formato de segredo inválido.")
    bufs = []
    def blob(d: bytes):
        b = ctypes.create_string_buffer(d, len(d))
        bufs.append(b)
        return DATA_BLOB(len(d), ctypes.cast(b, ctypes.POINTER(ctypes.c_char)))

    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    crypt32.CryptUnprotectData.argtypes = [ctypes.POINTER(DATA_BLOB), ctypes.c_void_p, ctypes.POINTER(DATA_BLOB),
                                           ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(DATA_BLOB)]
    crypt32.CryptUnprotectData.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    inp = blob(data[6:])
    ent = blob(b"Preparar3MF/0.4.0/chave-ia")
    out = DATA_BLOB()
    ok = crypt32.CryptUnprotectData(ctypes.byref(inp), None, ctypes.byref(ent), None, None, 0x1, ctypes.byref(out))
    if not ok:
        raise OSError("O DPAPI não conseguiu abrir a chave guardada (outro utilizador/computador?).")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        kernel32.LocalFree(out.pbData)


# ---- POSIX: scrypt + HMAC-SHA256 (keystream com k_enc) + HMAC (k_mac) ----
def _machine_id() -> bytes:
    for p in ("/etc/machine-id", "/var/lib/dbus/machine-id"):
        try:
            v = Path(p).read_text(encoding="utf-8").strip()
            if v:
                return v.encode()
        except OSError:
            pass
    return (platform.node() + "|" + platform.machine()).encode()


def _derivar(salt: bytes) -> tuple[bytes, bytes]:
    # Formato compatível com a 0.4.0 (ver nota acima).
    material = _machine_id() + b"|" + str(os.getuid()).encode() + b"|Preparar3MF|0.4.0|chave-ia"
    chave = hashlib.scrypt(material, salt=salt, n=2 ** 14, r=8, p=1, dklen=64)
    return chave[:32], chave[32:]


def _fluxo(chave_mac: bytes, nonce: bytes, n: int) -> bytes:
    out = bytearray()
    contador = 0
    while len(out) < n:
        out.extend(hmac.new(chave_mac, nonce + contador.to_bytes(4, "big"), hashlib.sha256).digest())
        contador += 1
    return bytes(out[:n])


def _posix_encrypt(data: bytes) -> bytes:
    salt = secrets.token_bytes(16)
    nonce = secrets.token_bytes(16)
    k_enc, k_mac = _derivar(salt)
    # k_enc gera o fluxo de cifragem; k_mac autentica (nunca se reutilizam).
    cifra = bytes(a ^ b for a, b in zip(data, _fluxo(k_enc, nonce, len(data))))
    tag = hmac.new(k_mac, b"P3MF1|" + salt + nonce + cifra, hashlib.sha256).digest()
    return b"P3MF2" + salt + nonce + tag + cifra


def _posix_decrypt(data: bytes) -> bytes:
    if len(data) < 5 + 16 + 16 + 32:
        raise ValueError("Formato de segredo inválido.")
    if data.startswith(b"P3MF2"):
        versao, prefixo, chave_fluxo = 2, b"P3MF1|", "enc"
    elif data.startswith(b"P3MF1"):
        # Compatibilidade de leitura com o formato anterior (escrito até à
        # 0.7.4): nesse formato k_mac era reutilizado no fluxo. Só se lê.
        versao, prefixo, chave_fluxo = 1, b"P3MF1|", "mac"
    else:
        raise ValueError("Formato de segredo inválido.")
    salt, nonce, tag, cifra = data[5:21], data[21:37], data[37:69], data[69:]
    k_enc, k_mac = _derivar(salt)
    esperado = hmac.new(k_mac, prefixo + salt + nonce + cifra, hashlib.sha256).digest()
    if not hmac.compare_digest(tag, esperado):
        raise ValueError("A chave guardada não pertence a este PC/conta ou foi alterada.")
    chave = k_enc if chave_fluxo == "enc" else k_mac
    return bytes(a ^ b for a, b in zip(cifra, _fluxo(chave, nonce, len(cifra))))


def guardar_chave(chave: str) -> None:
    chave = (chave or "").strip()
    if not chave:
        raise ValueError("Chave vazia.")
    if "\n" in chave or "\r" in chave:
        raise ValueError("A chave contém caracteres de controlo.")
    if os.name == "nt":
        _escrever(_fich_win(), _dpapi_encrypt(chave.encode("utf-8")))
        _fich_posix().unlink(missing_ok=True)
    else:
        _escrever(_fich_posix(), _posix_encrypt(chave.encode("utf-8")))
        _fich_win().unlink(missing_ok=True)


def ler_chave() -> str:
    try:
        if os.name == "nt":
            p = _fich_win()
            if not p.is_file():
                return ""
            return _dpapi_decrypt(p.read_bytes()).decode("utf-8")
        p = _fich_posix()
        if not p.is_file():
            return ""
        return _posix_decrypt(p.read_bytes()).decode("utf-8")
    except (OSError, ValueError, UnicodeDecodeError):
        return ""


def tem_chave() -> bool:
    return bool(ler_chave())


def apagar_chave() -> None:
    _fich_win().unlink(missing_ok=True)
    _fich_posix().unlink(missing_ok=True)


def descricao_protecao() -> str:
    return "DPAPI do utilizador Windows" if os.name == "nt" else "scrypt (machine-id + UID) + HMAC-SHA256, ficheiro 0600"
