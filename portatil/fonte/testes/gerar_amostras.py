"""Gera amostras pequenas para testar por cliques (Fase 2).

A amostra multicor válida parte do projeto oficial de referência da S1 Max
(`recursos/referencia-anycubic-0.4-pla.3mf`) e acrescenta paint_color,
identidade Bambu e G-code personalizado no formato real do Slicer. O cubo é
o cubo de calibração XYZ de 20 mm, com 136 triângulos.
"""

from __future__ import annotations

import json
import re
import shutil
import zipfile
from pathlib import Path

from test_motor import escrever_3mf

RAIZ = Path(__file__).resolve().parent.parent
AMOSTRAS = RAIZ / "amostras"
RECURSOS = RAIZ / "recursos"
AMOSTRAS.mkdir(exist_ok=True)

escrever_3mf(AMOSTRAS / "so-malha.3mf", {})
(AMOSTRAS / "corrompido.3mf").write_bytes(b"isto nao e um zip valido")
shutil.copy2(RECURSOS / "cubo-referencia.stl", AMOSTRAS / "cubo.stl")

with zipfile.ZipFile(RECURSOS / "referencia-anycubic-0.4-pla.3mf") as zi, \
        zipfile.ZipFile(AMOSTRAS / "bambu-multicor-pintado.3mf", "w", zipfile.ZIP_DEFLATED) as zo:
    for info in zi.infolist():
        data = zi.read(info)
        n = info.filename
        if n == "Metadata/project_settings.config":
            c = json.loads(data.decode("utf-8-sig"))
            c.update({
                "printer_settings_id": "Bambu Lab P1S 0.4 nozzle",
                "print_settings_id": "0.20mm Standard @BBL P1S 0.4 nozzle",
                "filament_settings_id": ["Bambu PLA Basic", "Bambu PETG Basic"],
                "filament_colour": ["#C83232", "#2855D8"],
                "filament_colour_info": ["#C83232", "#2855D8"],
                "filament_type": ["PLA", "PETG"],
                "filament_vendor": ["Bambu Lab", "Bambu Lab"],
                "post_process": [],
            })
            data = json.dumps(c, ensure_ascii=False, indent=4).encode("utf-8")
        elif n.startswith("3D/Objects/") and n.endswith(".model"):
            contador = [0]

            def pintar(m):
                attr = ' paint_color="4"' if contador[0] % 2 == 0 else ""
                contador[0] += 1
                return m.group(1) + attr + "/>"

            data = re.sub(r"(<triangle\b[^>]*?)/>", pintar, data.decode("utf-8")).encode("utf-8")
        elif n == "Metadata/custom_gcode_per_layer.xml":
            continue
        zo.writestr(info, data)
    zo.writestr("Metadata/custom_gcode_per_layer.xml", '<?xml version="1.0" encoding="utf-8"?>\n<custom_gcodes_per_layer>\n<plate>\n<plate_info id="1"/>\n<layer top_z="0.2" type="4" extruder="-858993460" color="" extra="G92 E0"/>\n<layer top_z="1.2" type="4" extruder="-858993460" color="" extra="G92 E1"/>\n<layer top_z="2.2" type="4" extruder="-858993460" color="" extra="G92 E2"/>\n<mode value="SingleExtruder"/>\n</plate>\n</custom_gcodes_per_layer>')

print(f"Amostras criadas em {AMOSTRAS}")
