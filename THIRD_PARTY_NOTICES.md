# Third-party notices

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

## Bambu Studio profiles and instalment

- Preparar 3MF does **not** bundle Bambu Lab/Bambu Studio printer, process or
  filament profile JSON files. The Bambu adapter reads the official profiles
  from the Bambu Studio installation already present on the user's computer
  (typically `resources/profiles/BBL/` and the user's `system/BBL/` folder) and
  only reads them.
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

## Python packages

The source uses the Python `mcp` SDK (`mcp==2.3.0`) for the stdio MCP server.
Builds use PyInstaller (`pyinstaller==6.22.3`) and its hooks. Each package is
distributed under its own licence; see the package metadata installed by pip
(`pip show mcp pyinstaller`) and the upstream projects for the full texts.
Optional validation and acceptance tools use PyYAML and Selenium; they are not
required to run the application or the core test suite.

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
