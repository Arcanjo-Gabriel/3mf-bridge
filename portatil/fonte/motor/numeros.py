"""Conversão numérica conservadora usada por perfis e esquema IA (D5)."""

from __future__ import annotations


def num_percentual(v, padrao=None):
    """Primeiro item de lista, float sem '%'; mantém a ausência de vírgula decimal."""
    if isinstance(v, list):
        v = v[0] if v else None
    try:
        return float(str(v).strip().rstrip("%"))
    except (TypeError, ValueError):
        return padrao
