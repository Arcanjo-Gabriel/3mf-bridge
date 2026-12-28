"""Constantes imutáveis de domínio partilhadas pelos módulos do motor (D9)."""

from __future__ import annotations

BICOS = ("0.25", "0.4", "0.6")
MATERIAIS = ("PLA", "PLA+", "PETG")
BED_KEYS = {
    "Cool Plate": "cool_plate_temp",
    "Engineering Plate": "eng_plate_temp",
    "High Temp Plate": "hot_plate_temp",
    "Textured PEI Plate": "textured_plate_temp",
    "Textured Cool Plate": "textured_cool_plate_temp",
    "Supertack Plate": "supertack_plate_temp",
}
