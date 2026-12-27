"""Normalização de cores para comparação com as bobinas da ACE.

Aceita #RGB, #RRGGBB, #RRGGBBAA, hexadecimal sem # e nomes comuns em
português ou inglês. Os nomes são apenas aproximações: a cor real da bobina
deve ser confirmada visualmente.
"""

from __future__ import annotations

import re
import unicodedata

_HEX = re.compile(r"^#?([0-9a-fA-F]{3}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$")

NOMES_CORES = {
    "preto": "#000000", "black": "#000000",
    "branco": "#ffffff", "white": "#ffffff",
    "vermelho": "#ff0000", "red": "#ff0000",
    "verde": "#008000", "green": "#008000",
    "azul": "#0000ff", "blue": "#0000ff",
    "amarelo": "#ffff00", "yellow": "#ffff00",
    "dourado": "#ffd700", "ouro": "#ffd700", "gold": "#ffd700",
    "laranja": "#ffa500", "orange": "#ffa500",
    "roxo": "#800080", "purple": "#800080",
    "violeta": "#ee82ee", "violet": "#ee82ee",
    "rosa": "#ffc0cb", "pink": "#ffc0cb",
    "cinza": "#808080", "cinzento": "#808080", "gray": "#808080", "grey": "#808080",
    "prateado": "#c0c0c0", "prata": "#c0c0c0", "silver": "#c0c0c0",
    "castanho": "#8b4513", "marrom": "#8b4513", "brown": "#8b4513",
    "bege": "#f5f5dc", "beige": "#f5f5dc",
    "ciano": "#00ffff", "cyan": "#00ffff",
    "turquesa": "#40e0d0", "turquoise": "#40e0d0",
    "verde-escuro": "#006400", "darkgreen": "#006400",
    "azul-claro": "#add8e6", "lightblue": "#add8e6",
    "azul-escuro": "#00008b", "darkblue": "#00008b",
    "vermelho-escuro": "#8b0000", "darkred": "#8b0000",
    "creme": "#fffdd0", "cream": "#fffdd0",
    "transparente": "#ffffff",
}


def _sem_acentos(texto: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", texto) if unicodedata.category(c) != "Mn")


def normalizar_cor(valor) -> str | None:
    """Devolver #rrggbb canónico, ou None se não for reconhecida."""
    if valor is None:
        return None
    raw = _sem_acentos(str(valor).strip().lower())
    raw = re.sub(r"\s+", " ", raw)
    if not raw:
        return None
    m = _HEX.fullmatch(raw)
    if m:
        h = m.group(1).lower()
        if len(h) == 3:
            h = "".join(c * 2 for c in h)
        if len(h) == 8:
            h = h[:6]
        return "#" + h
    return NOMES_CORES.get(raw) or NOMES_CORES.get(raw.replace(" ", "-"))


def cor_por_nome_aproximada(nome) -> str | None:
    """Só para recuperar a configuração antiga em que a cor foi descartada."""
    raw = _sem_acentos(str(nome or "").strip().lower())
    return NOMES_CORES.get(raw)
