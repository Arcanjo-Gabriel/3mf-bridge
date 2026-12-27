# Preparar 3MF

Preparar 3MF is a local tool for getting `.3mf` and `.stl` files ready for Anycubic printers. It works
from the official profiles installed with Anycubic Slicer Next: it examines the model, maps colours
and materials to filament slots, and proposes a plan you can review. Plans come from local rules, an
optional AI provider, or both, and take accepted calibrations into account. Applying a plan writes a
new 3MF file and leaves the original untouched. Before the app opens that file in Slicer Next, it
checks the exact output with a local slicing test.

It runs as a portable Windows app, a Linux AppImage, a stdio MCP server and a configuration-only
DeepSeek Harness bundle; the desktop version is a local web app in your system browser. The interface
is available in Portuguese, English and French and can be changed from the selector in the header.
Preparar 3MF never prints or sends a file to a printer, and there is no printer-control API in the
project. Slicing the final job and printing are actions you take in Anycubic Slicer Next.

## What it does

- **Printers and profiles.** Printer and nozzle lists come from the official Slicer Next profiles on
  your machine. On the machine used for the release, the list holds nine Anycubic models — Kobra S1
  Max, S1, 3, 3 Max, 3 Max V2, 4, X, 2 Plus and 2 Pro — with the nozzles that have complete
  profiles. The default remains the Anycubic Kobra S1 Max Combo with ACE 2 Pro.
- **Files and plans.** For 3MF and STL input, the app analyses geometry, colour, materials, painting,
  supports and custom G-code, matches colours with CIEDE2000, maps materials to filament slots and
  selects official process and filament profiles. Each plan reports current value → proposed → reason.
- **Rules and calibrations.** You can edit rules for objectives and conservative safety limits.
  Accepted calibrations (temperature, flow ratio, volumetric flow, pressure advance) are kept per
  spool and apply to the selected printer, material and nozzle; older calibrations without a printer
  are treated as S1 Max calibrations.
- **Optional AI.** OpenAI, Anthropic, Google Gemini, DeepSeek and OpenRouter are supported. Without a
  key the app uses local rules only and makes no network request. With a key, the provider gets a
  compact summary, not the model file or its path, and answers must pass strict schema and limit
  checks before use.
- **Validation.** A 3MF is sliced in a temporary local copy with the Slicer Next CLI, then checked for
  structure, geometry, painting, custom G-code and SHA-256. The app opens a file in Slicer Next only
  after that exact file has passed.
- **MCP server.** Eight tools are exposed over stdio: `estado`, `propor_slots`, `alterar_slots`,
  `analisar`, `propor_definicoes`, `aplicar`, `validar` and `abrir`. Slot changes and applying a plan
  require your confirmation in the app window; tool output is sanitised.
- **Harness links.** The app can set up connections for DeepSeek Harness (profile `cad3d`), Claude
  Code and Antigravity, back up the client files it changes and run a connection probe. The DeepSeek
  Harness bundle in [`plugin/`](plugin) is configuration only.

## Requirements

| Component | Requirement |
|---|---|
| Operating system | Windows 10/11 x64 with Microsoft Edge, or a modern x64 Linux distribution with Firefox or Chromium (the app opens the system browser) |
| Anycubic Slicer Next | **2.0.0.7** is the version used for validation; other versions may expose different profiles |
| Python and Node.js (source only) | Python 3.12+; Node.js 20+ only for `node --check` on the web UI; no npm runtime dependencies. Packaged builds need neither. |
| Python packages | `mcp==2.3.0` for the MCP server; `pyinstaller==6.22.3` and `mcp==2.3.0` for builds; see [`portatil/fonte/requirements-build.txt`](portatil/fonte/requirements-build.txt) and [`requirements-test.txt`](portatil/fonte/requirements-test.txt) |
| Linux build tools | `appimagetool` and an AppImage type-2 runtime (or paths supplied via environment variables) |

## Repository layout

The Python source, web UI, tests and resources are under `portatil/fonte/`; `plugin/` is the DeepSeek
Harness bundle; `requirements.txt`, `Makefile` and `.github/` hold dependencies, shortcuts and CI.

## Getting started from source

```bash
git clone <repository-url>
cd <repository-directory>
python -m pip install -r requirements.txt
cd portatil/fonte
python principal.py
```

On Windows, use `py -3.12` in place of `python` if needed. The app serves on `127.0.0.1`, opens the
system browser and stores its data in `dados/` next to the program (next to the AppImage on Linux).
The first run shows a short setup wizard.

The MCP server uses the same dependency. From `portatil/fonte`, run `python mcp_principal.py --versao`;
`--dados /path/to/data` selects a data directory. The process talks to a harness over stdio and can
open the app window for confirmations.

## Using the app

1. Start the app and finish the setup wizard. It detects Slicer Next, lists the Anycubic printers
   with complete official profiles and asks for your usual nozzle.
2. Drop a `.3mf` or `.stl` file into the window, or choose one with the file picker. Select an
   objective and review the analysis.
3. Click **Review summary**. The plan shows the current value → proposed value → reason for every
   change, plus warnings and anything that blocks it.
4. If the plan looks right, click **Confirm and open in Slicer Next**. The app writes a new 3MF to a
   fresh output directory and validates that exact output by slicing a temporary local copy.
5. The file opens in Slicer Next only if validation passes. If the 3MF was created earlier, the
   action is labelled **Validate and open in Slicer Next**.

The language selector in the header switches the interface immediately and remembers the choice on
the next visit. The three available languages are Portuguese, English and French.

### Printer selection

Open **Advanced > Machine** to change the printer or nozzle; the list comes from the Slicer Next
profiles installed on that machine. Other printers get a warning that the local rule preset was tuned
for the S1 Max. Only the S1 Max configuration is confirmed with the ACE 2 Pro; multi-colour jobs on
other models may need manual filament changes.

### AI providers

Open **Advanced > AI**, pick a provider, enter a model and a valid API key, then click **Test** and
**Save**. OpenRouter models use `provider/model` (default `openai/gpt-4o-mini`); requests go to
`https://openrouter.ai/api/v1/chat/completions`, with no custom base URL option.

API keys live only in the local vault: DPAPI on Windows; on Linux, encryption derived from the
machine ID and user ID, not a graphical keyring. Keys are never returned by the API, shown in the UI,
written to plans or logs, or sent to a harness. Without a key, rule-based planning works as usual.

### Building packages

Install the build requirements with `python -m pip install -r requirements-build.txt`, then run one
of these from `portatil/fonte`:

```bash
# Windows
python ferramentas/empacotar.py
# Linux/AppImage
export APPIMAGETOOL=/path/to/appimagetool-x86_64.AppImage
export APPIMAGE_RUNTIME=/path/to/runtime-x86_64
python ferramentas/empacotar.py
```

The build writes the Windows folder and zip to `portatil/Windows/` and the Linux AppImage, MCP and
tar to `portatil/Linux/`. Profiles come from the local Slicer Next installation or the bundled
copies. The build machine needs PyInstaller and `mcp`; the packaged GUI and MCP are self-contained.

## Configuration

| Variable | Purpose |
|---|---|
| `PREPARAR3MF_DADOS` (`DSH_3MF_DADOS` is a legacy alias) | Override the data directory (default: `dados/` next to the executable or AppImage) |
| `APPIMAGE` | Set by the AppImage runtime; the app uses the AppImage's directory for data/tmp |
| `PREPARAR3MF_SLICER_EXE` | Explicit Slicer Next executable path |
| `PREPARAR3MF_SLICER_DATA` / `ANYCUBIC_SLICER_DATA` | Explicit Slicer Next profile-data directory |
| `PREPARAR3MF_IGNORAR_SLICER=1` | Do not detect/use the Slicer CLI (structural-only mode; useful for unit tests) |
| `APPIMAGETOOL`, `APPIMAGE_RUNTIME` | Build-time paths for AppImage packaging |
| `PREPARAR3MF_PLUGIN_DIR` | Optional explicit DSH plugin directory |

All of the app's own data — `slots.json`, `regras.yaml`, `calibracoes.json`, plans, outputs, logs,
linking backups and the browser profile — is stored under the data directory.

## Testing

```bash
python -m pip install -r portatil/fonte/requirements-test.txt
cd portatil/fonte
python -m unittest discover -s testes
```

The full suite was verified on Windows with Python 3.12.10 and Anycubic Slicer Next 2.0.0.7. Its
headless Slicer tests need Slicer Next plus the bundled profile and reference resources.

For a fast, Slicer-free run:

```bash
cd portatil/fonte
PREPARAR3MF_IGNORAR_SLICER=1 python -m unittest discover -s testes -p test_ia.py
PREPARAR3MF_IGNORAR_SLICER=1 python -m unittest discover -s testes -p test_motor.py
PREPARAR3MF_IGNORAR_SLICER=1 python -m unittest discover -s testes -p test_mcp.py
PREPARAR3MF_IGNORAR_SLICER=1 python -m unittest discover -s testes -p test_portatil.py
PREPARAR3MF_IGNORAR_SLICER=1 python -m unittest discover -s testes -p test_idiomas.py
```

GitHub Actions runs the static checks and this Slicer-free subset on Ubuntu. The slicing integration
tests are not part of CI because GitHub-hosted runners do not have Anycubic Slicer Next installed.

Static checks:

```bash
python -m compileall -q portatil/fonte/motor portatil/fonte/servidor portatil/fonte/ia portatil/fonte/ponte_slicer portatil/fonte/ferramentas portatil/fonte/testes portatil/fonte/principal.py portatil/fonte/mcp_principal.py portatil/fonte/mcp_servidor.py portatil/fonte/mcp_janela.py
node --check portatil/fonte/recursos/web/idiomas.js
node --check portatil/fonte/recursos/web/app.js
```

## Privacy and security

Preparar 3MF runs on your machine. It never uploads 3MF or STL geometry; with AI enabled, the provider
receives only a compact JSON summary of measurements and selected rules. File names and metadata are
treated as untrusted data, and AI answers are validated before they can affect a plan.

Preparar 3MF is not affiliated with or endorsed by Anycubic. Anycubic Slicer Next, its profiles and
related names are the property of their respective owners; see
[`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md).

## Known limitations

The AI integration has only been exercised against simulated HTTP responses and deliberately invalid
credentials. To try it for real, add your own provider key in **Advanced > AI** and review the result
before applying a plan.

The last check happens in Slicer Next. Before printing, look over the printer, nozzle, build plate,
colours, purge tower, supports and first layer yourself; the app does not automate that visual
acceptance.

Profiles for printers other than the S1 Max are official, but their hardware behaviour and
multi-colour support have not been tested on physical machines. Only the default S1 Max Combo
configuration is confirmed with the ACE 2 Pro.

Linux builds have run under WSL and Fedora. Testing on physical Fedora or Nobara hardware with Slicer
Next installed is still something the community can help with.

## Credits and contributing

Preparar 3MF is written and maintained by [Arcanjo-Gabriel](https://github.com/Arcanjo-Gabriel). The
Slicer profiles and reference material are third-party content from Anycubic Slicer Next 2.0.0.7 (see
[`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md)). The MCP server uses the Python `mcp` SDK; packages
are built with PyInstaller, `appimagetool` and the AppImage runtime. DeepSeek Harness, Claude Code
and Antigravity are optional clients, not affiliated with this project.

Contributions are welcome. The interface is available in Portuguese, English and French; source
comments and internal identifiers are mostly in Portuguese. Read [`CONTRIBUTING.md`](CONTRIBUTING.md)
and [`CODE_OF_CONDUCT.md`](CODE_OF_CONDUCT.md) before opening an issue or pull request.

## License

Original code and documentation are licensed under the GNU Affero General Public License v3.0
(AGPL-3.0); see [`LICENSE`](LICENSE) and [`COPYRIGHT`](COPYRIGHT). If you modify the app and offer it
over a network, AGPL section 13 requires you to offer users the Corresponding Source of your version.

Bundled third-party profile data and test fixtures derived from Anycubic Slicer Next remain subject
to their respective upstream terms and are not relicensed by AGPL-3.0; see
[`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md).
