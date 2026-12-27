# Preparar 3MF

[![Tests](https://img.shields.io/badge/tests-165%20OK-brightgreen)](#testing)
[![License: AGPL-3.0](https://img.shields.io/badge/license-AGPL--3.0-blue.svg)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.12%2B-blue.svg)](https://www.python.org/)

**Preparar 3MF** is a local-first tool that prepares `.3mf` and `.stl` files for
Anycubic printers using the official profiles installed with **Anycubic Slicer
Next**. It analyses a model, maps its colours and materials to filament slots,
proposes a reproducible plan (rules, optional AI, accepted calibrations), creates
a **new** 3MF file, validates that exact file with a local slicing test, and only
then can open the Slicer UI.

It is available as a portable Windows application, a Linux AppImage, a stdio
**MCP server**, and a configuration-only **DeepSeek Harness** bundle. The
desktop experience is a small local web application opened in the system
browser.

> **Safety model:** the program never prints, never sends a file to a printer,
> and never modifies the input file. There is no printer-control API in this
> project. Slicing and printing are always explicit actions in Anycubic Slicer
> Next.

## Features

- **Anycubic printer catalogue** — the available models and nozzles are derived
  from the official Slicer Next profiles. On the release machine this gives
  nine Anycubic models (Kobra S1 Max, S1, 3, 3 Max, 3 Max V2, 4, X, 2 Plus,
  2 Pro) with the nozzles that have complete profiles. The default remains
  **Anycubic Kobra S1 Max Combo + ACE 2 Pro**.
- **3MF and STL preparation** — analysis of geometry, colour, materials,
  painting, supports and custom G-code; colour matching with CIEDE2000; slot
  mapping; official process/filament selection; a visible change report
  (before → proposed → reason).
- **Rules and calibrations** — editable rules for objectives and conservative
  safety limits; accepted per-spool calibrations (temperature, flow ratio,
  volumetric flow, pressure advance). Calibrations are scoped to the selected
  printer, material and nozzle; older calibrations without a printer are treated
  as S1 Max calibrations.
- **Optional AI assistance** — OpenAI, Anthropic, Google Gemini, DeepSeek and
  **OpenRouter**. A valid API key is required; without a key only local rules are
  used and no network request is made. The AI receives a compact summary, never
  the model file or its local path; every AI answer is validated against strict
  schemas and limits before it can become a proposal.
- **Local validation** — a 3MF is sliced in a temporary local copy with the
  Slicer Next CLI, then its structure, geometry, painting, custom G-code and
  SHA-256 are checked. “Open in Slicer” is guarded by a successful validation of
  the same file.
- **MCP server** — eight tools over stdio: `estado`, `propor_slots`,
  `alterar_slots`, `analisar`, `propor_definicoes`, `aplicar`, `validar`,
  `abrir`. Slot changes and applying a plan require human confirmation in the
  app window; tool output is sanitised.
- **Harness links** — one-click configuration helpers for DeepSeek Harness
  (profile `cad3d`), Claude Code and Antigravity, with backups and a connection
  probe. Configuration-only DSH bundle in [`plugin/`](plugin).
- **Portable packaging** — PyInstaller-based Windows EXE and Linux AppImage
  builds, with no Python required on the target machine for the packaged
  releases.

## Requirements

| Component | Requirement |
|---|---|
| Operating system | Windows 10/11 x64 or a modern x64 Linux distribution |
| Anycubic Slicer Next | **2.0.0.7** is the version used for validation; other versions may expose different profiles |
| Browser | Microsoft Edge on Windows; Firefox or Chromium on Linux (the app opens the system browser) |
| Python (source only) | 3.12+ |
| Python packages | `mcp==2.3.0` for the MCP server; `pyinstaller==6.22.3` and `mcp==2.3.0` for builds; see [`portatil/fonte/requirements-build.txt`](portatil/fonte/requirements-build.txt) and [`requirements-test.txt`](portatil/fonte/requirements-test.txt) |
| Node.js (optional) | 20+ only for `node --check` on the web UI; there are no npm runtime dependencies |
| Linux build tools | `appimagetool` and an AppImage type-2 runtime (or paths supplied via environment variables) |

The packaged EXEs are self-contained. System Python is only needed to run or
build from source.

## Repository layout

```text
.
├── portatil/fonte/          Python source, web UI, tests and resources
│   ├── motor/               analysis, rules, calibration, plan and apply logic
│   ├── servidor/            local HTTP service and harness linking
│   ├── ia/                  AI providers, schema validation and key vault
│   ├── ponte_slicer/        Anycubic Slicer Next profile/CLI bridge
│   ├── mcp_servidor.py      MCP stdio server (8 tools)
│   ├── principal.py         GUI/local-server entry point
│   ├── recursos/            web assets, icons, Slicer profiles and references
│   ├── testes/              unittest suite and fixtures
│   └── ferramentas/         packaging and acceptance tools
├── plugin/                  configuration-only DeepSeek Harness bundle
├── requirements.txt         runtime dependency for running the MCP from source
├── Makefile                 static checks, tests and packaging shortcuts
├── CONTRIBUTING.md
├── CODE_OF_CONDUCT.md
├── THIRD_PARTY_NOTICES.md
└── .github/                 issue/PR templates and CI workflow
```

## Getting started from source

```bash
git clone <repository-url>
cd <repository-directory>
python -m pip install -r requirements.txt
cd portatil/fonte
python principal.py
```

On Windows, replace `python` with `py -3.12` if needed. The app starts a local
HTTP server on `127.0.0.1`, opens the system browser and stores user data in
`dados/` next to the program (or next to the AppImage on Linux). The first run
shows a short setup wizard.

To use the MCP server from source:

```bash
python -m pip install -r requirements.txt
cd portatil/fonte
python mcp_principal.py --versao
python mcp_principal.py --dados /path/to/data
```

The MCP process talks stdio to a harness and can open the GUI window when a
human confirmation is needed.

## Using the app

1. Start the app and complete the wizard. It detects Slicer Next, offers the
   Anycubic printers with complete official profiles, and asks for the nozzle
   you normally use.
2. Drop a `.3mf` or `.stl` file into the window (or choose it with the file
   picker), select an objective, and review the analysis.
3. Click **Propor** / **Rever resumo**. The plan shows current → proposed →
   reason for every change, plus warnings and blocks.
4. Confirm **Aplicar**. A new 3MF is written to a fresh output directory; the
   input file is untouched.
5. Click **Validar**. The exact output file is checked and sliced locally in a
   temporary copy.
6. Only after successful validation, **Abrir no Slicer Next** is allowed. The
   app opens the file; slicing the final job and printing remain your actions in
   Slicer Next.

### Printer selection

Open **Avançado > Máquina** (Advanced > Machine) to change printer or nozzle.
The list is computed from the profiles visible to the local Slicer Next
installation. For printers other than the S1 Max, the plan shows an
`impressora-nao-padrao` warning because the rule preset was tuned for the S1
Max. Only the S1 Max configuration is confirmed with the ACE 2 Pro; multi-colour
jobs on other models may require manual filament changes.

### AI providers

Open **Avançado > IA** (Advanced > AI). Pick a provider, enter a model and a
valid API key, then **Testar** and **Guardar**. For OpenRouter, the model field
uses OpenRouter's `provider/model` format, for example
`openai/gpt-4o-mini` (the default). The OpenRouter request goes to the official
`https://openrouter.ai/api/v1/chat/completions` endpoint. There is no custom
base URL option.

API keys are stored only in the local vault (DPAPI on Windows; on Linux a
machine-id + UID derived encryption, not a graphical keyring). Keys are never
returned by the API, shown back in the UI, written to plans/logs, or sent to a
harness. If no key is configured, rule-based planning works normally.

### Building packages

From `portatil/fonte`:

```bash
# Windows (run on Windows)
python -m pip install -r requirements-build.txt
python ferramentas/empacotar.py

# Linux/AppImage (run on Linux)
python -m pip install -r requirements-build.txt
export APPIMAGETOOL=/path/to/appimagetool-x86_64.AppImage
export APPIMAGE_RUNTIME=/path/to/runtime-x86_64
python ferramentas/empacotar.py
```

The build writes the Windows folder/zip under `portatil/Windows/` and the
Linux AppImage/MCP/tar under `portatil/Linux/`. Anycubic Slicer Next profiles
are read from the local installation (or the bundled resource copy). The
packaged GUI and MCP are self-contained; the build machine needs PyInstaller
and `mcp`.

## Configuration

| Variable | Purpose |
|---|---|
| `PREPARAR3MF_DADOS` | Override the data directory (default: `dados/` next to the executable or AppImage) |
| `DSH_3MF_DADOS` | Legacy alias for the data directory |
| `APPIMAGE` | Set by the AppImage runtime; the app uses the AppImage's directory for data/tmp |
| `PREPARAR3MF_SLICER_EXE` | Explicit Slicer Next executable path |
| `PREPARAR3MF_SLICER_DATA` / `ANYCUBIC_SLICER_DATA` | Explicit Slicer Next profile-data directory |
| `PREPARAR3MF_IGNORAR_SLICER=1` | Do not detect/use the Slicer CLI (structural-only mode; useful for unit tests) |
| `APPIMAGETOOL`, `APPIMAGE_RUNTIME` | Build-time paths for AppImage packaging |
| `PREPARAR3MF_PLUGIN_DIR` | Optional explicit DSH plugin directory |

User data (`slots.json`, `regras.yaml`, `calibracoes.json`, plans, outputs,
logs, linking backups, browser profile) is written only under the data
directory. Those files are intentionally ignored by Git.

## Testing

```bash
python -m pip install -r portatil/fonte/requirements-test.txt
cd portatil/fonte
python -m unittest discover -s testes
```

The **full** suite was verified on Windows with Python 3.12.10 and Anycubic
Slicer Next 2.0.0.7: **165 tests, OK, 0 failed, 0 skipped**. It includes
integration tests that call the Slicer Next CLI headlessly; they need Slicer
Next installed and the bundled profile/reference resources.

For a fast, Slicer-free run:

```bash
cd portatil/fonte
PREPARAR3MF_IGNORAR_SLICER=1 python -m unittest discover -s testes -p test_ia.py
PREPARAR3MF_IGNORAR_SLICER=1 python -m unittest discover -s testes -p test_motor.py
PREPARAR3MF_IGNORAR_SLICER=1 python -m unittest discover -s testes -p test_mcp.py
PREPARAR3MF_IGNORAR_SLICER=1 python -m unittest discover -s testes -p test_portatil.py
```

The GitHub Actions workflow runs the static checks and this Slicer-free
subset on Ubuntu. It does not run the slicing integration tests because a
GitHub-hosted runner does not have Anycubic Slicer Next installed.

Static checks:

```bash
python -m compileall -q portatil/fonte/motor portatil/fonte/servidor \
  portatil/fonte/ia portatil/fonte/ponte_slicer portatil/fonte/ferramentas \
  portatil/fonte/testes portatil/fonte/principal.py portatil/fonte/mcp_principal.py \
  portatil/fonte/mcp_servidor.py portatil/fonte/mcp_janela.py
node --check portatil/fonte/recursos/web/app.js
```

## Privacy and security

- Do not commit `dados/`, `segredos/`, API keys, `.env` files, generated
  packages, logs, or harness backups. The provided `.gitignore` excludes them.
- The linking feature can create backups of harness configuration files under
  `dados/backups/ligacoes/`; those backups may contain credentials for other
  services. Keep them local.
- The app never uploads 3MF/STL geometry to an AI provider. It sends a compact
  JSON summary of measurements and selected rules; file names and metadata are
  treated as untrusted data.
- The built-in AI test keys in `testes/` (for example `sk-teste-...`) are
  deliberately fake test strings, not credentials.
- This project is not affiliated with or endorsed by Anycubic. Anycubic Slicer
  Next, its profiles and related names remain the property of their respective
  owners; see [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md).

## Known limitations

- The AI integration has been tested with simulated transports and invalid-key
  error paths. A real proposal requires a valid key supplied by the user; no
  key is included.
- The Slicer Next visual checklist (printer, nozzle, build plate, colours,
  purges, supports, first layer) is a human acceptance step, not automated.
- Printers other than the S1 Max use their official profiles, but hardware
  behaviour and multi-colour support were not physically validated. The ACE 2
  Pro is confirmed only on the default S1 Max configuration.
- Linux was built/tested in WSL and Fedora; physical Fedora/Nobara hardware
  with Slicer Next installed is still a community testing target.
- The web UI and source comments are currently in Portuguese; an English
  translation of the UI is a welcome contribution.

## Credits

- **Author and maintainer:** [Arcanjo-Gabriel](https://github.com/Arcanjo-Gabriel)
- **Slicer profiles and reference material:** Anycubic Slicer Next 2.0.0.7
  (third-party; see `THIRD_PARTY_NOTICES.md`)
- **MCP runtime:** the Python `mcp` SDK and its dependencies
- **Packaging:** PyInstaller, `appimagetool` and the AppImage runtime
- **Harnesses:** DeepSeek Harness, Claude Code and Antigravity are optional
  clients; this project is not affiliated with them.

Contributions are welcome. Read
[`CONTRIBUTING.md`](CONTRIBUTING.md) and
[`CODE_OF_CONDUCT.md`](CODE_OF_CONDUCT.md) before opening an issue or pull
request.

## License

Original code and documentation are released under the **GNU Affero General
Public License v3.0 (AGPL-3.0)**; see [`LICENSE`](LICENSE) and
[`COPYRIGHT`](COPYRIGHT). If you modify the application and make it available
to users over a network, section 13 of the AGPL requires you to offer those
users the Corresponding Source of your modified version. Bundled third-party
profile data and test fixtures derived from Anycubic Slicer Next remain subject
to their respective upstream terms and are **not** relicensed by AGPL-3.0; see
[`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md).
