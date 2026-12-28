# Third-party notices

**English** | [Português](THIRD_PARTY_NOTICES.pt.md)

The GNU Affero General Public License v3.0 (AGPL-3.0) in this repository covers
the original Preparar 3MF code and documentation. The following material is
third-party or derived from third-party software and is **not** relicensed by
AGPL-3.0.

## Anycubic Slicer Next profiles and reference projects

- `portatil/fonte/recursos/perfis-slicer/` contains printer, process and
  filament profile JSON files originating from **Anycubic Slicer Next**
  (version family 1.3.x; the delivery was tested with Slicer Next 2.0.0.7).
- `portatil/fonte/recursos/referencia-anycubic-0.4-pla.3mf` and
  `portatil/fonte/recursos/projetos-referencia/referencia-anycubic-0.4-pla.3mf`
  are reference projects generated with those profiles.
- Test fixtures under `portatil/fonte/amostras/` and
  `portatil/fonte/testes/fixtures/` may contain embedded copies of those
  profiles for interoperability testing.

These files are included so that the source can run and be tested when Slicer
Next is not installed. They remain subject to the upstream licence and terms
of Anycubic Slicer Next and its components, including their attribution
requirements. The application can also read profiles from a local Anycubic
Slicer Next installation, so the bundled copies are optional at runtime. This
project is not affiliated with or endorsed by Anycubic.

## Bambu Studio profiles and installation

- Preparar 3MF does **not** bundle Bambu Lab/Bambu Studio printer, process or
  filament profile JSON files. The Bambu adapter reads the official profiles
  from the Bambu Studio installation already present on the user's computer
  (typically `resources/profiles/BBL/` and the user's `system/BBL/` folder);
  it only reads them.
- `bambu-studio.exe` and `BambuStudio.dll` are not distributed with this
  project. When the user asks for slicing or opening, the application calls the
  locally installed executable; it never sends a file to a printer.
- The `bambu-multicor-pintado.3mf` sample under `amostras/` and any test
  fixtures that carry embedded settings are interoperability test material.
  They are not relicensed by AGPL-3.0 and remain subject to the terms of the
  tools that produced them.

Bambu Lab, Bambu Studio and related names are trademarks of their respective
owners. This project is not affiliated with or endorsed by Bambu Lab. Redistributing
Bambu Studio profiles in a package requires checking the upstream licence and
permission; until that is confirmed, the application deliberately relies on the
user's local installation.

## OrcaSlicer profiles and installation

- Preparar 3MF does **not** bundle OrcaSlicer printer, process or filament
  profiles, `*.opc` packages, vendor assets or the OrcaSlicer executable. The
  Creality, Prusa, Elegoo and Voron adapters read the official profiles from the
  OrcaSlicer installation already present on the user's computer (typically
  `resources/profiles/<Vendor>.opc` and `OrcaFilamentLibrary.opc`); they only
  read them. Temporary JSON files derived from those profiles are created only
  in the application's working folder for local slicing.
- OrcaSlicer is distributed under the GNU Affero General Public License v3.0
  (see its `LICENSE.txt`). Its names, profiles and related material remain
  subject to the upstream licence, attribution requirements and trademark
  rights of their respective owners. This project is not affiliated with or
  endorsed by OrcaSlicer or the printer brands.
- Redistributing OrcaSlicer or bundled official profiles/packages requires
  checking the upstream licences and permissions. Until that is confirmed, the
  application deliberately relies on the user's local installation.

## Python packages

The source uses the Python `mcp` SDK (`mcp==2.3.0`) for the stdio MCP server.
Builds use PyInstaller (`pyinstaller==6.22.3`) and its hooks. Each package is
distributed under its own licence; see the package metadata installed by pip
(`pip show mcp pyinstaller`) and the upstream projects for the full texts.
Optional validation and acceptance tools use PyYAML and Selenium; they are not
required to run the application or the core test suite.

## earcut (polygon triangulation)

`portatil/fonte/motor/earcut.py` is a compact, dependency-free Python port of
the ear-clipping algorithm from **Mapbox earcut**
(<https://github.com/mapbox/earcut>). It is used only to triangulate planar
cut caps and connector openings. Mapbox earcut is distributed under the ISC
License:

> Copyright (c) 2016, Mapbox
>
> Permission to use, copy, modify, and/or distribute this software for any
> purpose with or without fee is hereby granted, provided that the above
> copyright notice and this permission notice appear in all copies.
>
> THE SOFTWARE IS PROVIDED "AS IS" AND THE AUTHOR DISCLAIMS ALL WARRANTIES
> WITH REGARD TO THIS SOFTWARE INCLUDING ALL IMPLIED WARRANTIES OF
> MERCHANTABILITY AND FITNESS. IN NO EVENT SHALL THE AUTHOR BE LIABLE FOR
> ANY SPECIAL, DIRECT, INDIRECT, OR CONSEQUENTIAL DAMAGES OR ANY DAMAGES
> WHATSOEVER RESULTING FROM LOSS OF USE, DATA OR PROFITS, WHETHER IN AN
> ACTION OF CONTRACT, NEGLIGENCE OR OTHER TORTIOUS ACTION, ARISING OUT OF
> OR IN CONNECTION WITH THE USE OR PERFORMANCE OF THIS SOFTWARE.

The port itself is licensed with the rest of this repository under AGPL-3.0;
the ISC notice above is retained for the upstream algorithm.

## Build and packaging tools

The Linux AppImage build uses `appimagetool` and an AppImage type-2 runtime.
They are not included in this repository and remain under their own licences.

## Artificial-intelligence providers

The optional AI integration talks to the public APIs of OpenAI, Anthropic,
Google Gemini, DeepSeek and OpenRouter when the user supplies a key. Provider
names and APIs belong to their respective owners. No provider SDK or key is
bundled.

## Harnesses

DeepSeek Harness, Claude Code and Antigravity are optional external clients.
The `plugin/` directory contains only configuration for a DeepSeek Harness MCP
connection. Those products and their names belong to their respective owners;
this project is not affiliated with or endorsed by them.

## Test fixtures

Some test fixtures contain placeholder keys such as `sk-teste-...`. They are not
real credentials and cannot be used to access any service.
