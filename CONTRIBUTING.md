# Contributing to Preparar 3MF

Thanks for taking the time to improve Preparar 3MF. Bug reports, documentation
fixes, tests, translations and focused code changes are all welcome.

## Before you start

- Search existing issues and pull requests first.
- For a large behavioural change, open an issue or a draft pull request before
  writing a lot of code so the approach can be discussed.
- Never include real API keys, credentials, personal data, user 3MF/STL files,
  generated packages or `dados/` contents in an issue, commit or pull request.
- Report security problems privately through GitHub's security advisory flow
  rather than in a public issue.

## Development setup

Requirements: Python 3.12+, Node.js 20+ (only for the JavaScript syntax check),
Anycubic Slicer Next 2.0.0.7 for the full integration suite, and optionally a C
compiler/toolchain only if your platform needs one for wheels.

```bash
git clone <your-fork-url>
cd <repository-directory>
python -m venv .venv
# Windows: .venv\Scripts\activate
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m pip install -r portatil/fonte/requirements-test.txt
# For packaging changes:
python -m pip install -r portatil/fonte/requirements-build.txt
```

The web UI is plain JavaScript in `portatil/fonte/recursos/web/`; it has no npm
runtime dependencies. There is no `package.json` to install.

## Running the tests

From `portatil/fonte`:

```bash
python -m unittest discover -s testes
```

The full suite takes about a minute on the reference Windows machine and
contains integration tests that call Anycubic Slicer Next in headless mode.
Most failures on a new machine are because Slicer Next is missing or is a
different version.

One legacy migration test (DeepSeek Harness profile upgrade from 0.3.0) is
skipped when the historical `programa/plugins/dsh-3mf-prep` directory is not
present. That historical directory is intentionally not part of this
repository.

Fast, Slicer-free subset (also used by CI):

```bash
cd portatil/fonte
PREPARAR3MF_IGNORAR_SLICER=1 python -m unittest discover -s testes -p test_ia.py
PREPARAR3MF_IGNORAR_SLICER=1 python -m unittest discover -s testes -p test_motor.py
PREPARAR3MF_IGNORAR_SLICER=1 python -m unittest discover -s testes -p test_mcp.py
PREPARAR3MF_IGNORAR_SLICER=1 python -m unittest discover -s testes -p test_portatil.py
```

Static checks:

```bash
python -m compileall -q portatil/fonte/motor portatil/fonte/servidor \
  portatil/fonte/ia portatil/fonte/ponte_slicer portatil/fonte/ferramentas \
  portatil/fonte/testes portatil/fonte/principal.py portatil/fonte/mcp_principal.py \
  portatil/fonte/mcp_servidor.py portatil/fonte/mcp_janela.py
node --check portatil/fonte/recursos/web/app.js
```

Tests must use temporary data directories (`PREPARAR3MF_DADOS`) and must not
touch real user data, the Slicer profile store, or a printer. The existing
tests set up temporary environments; follow that pattern for new tests.

## Code style and project conventions

- **Python:** Python 3.12, standard library first, explicit imports, type hints
  where they clarify the public contract. Keep functions small and keep error
  messages actionable. The project currently uses Portuguese identifiers and
  messages in product code; follow the surrounding file rather than mixing
  languages in one module.
- **Web UI:** plain JavaScript, no framework, no CDN and no dynamic HTML
  injection. Reuse the `h(...)` helper and existing error/status patterns.
  Keep UI text in Portuguese unless the change is specifically a translation.
- **Security:** never log, return or persist API keys in plans, reports, logs or
  test output. Keep the validation of AI responses and the SHA-256 guards when
  changing plan/apply/open behaviour. Nothing in this project may print or send
  files to a printer.
- **Paths and resources:** never hardcode a developer's home directory or lab
  path. Use environment variables or the existing `motor.caminhos` helpers.
- **Third-party material:** do not add bundled Slicer profiles, fonts, model
  files or other third-party assets without checking their licence and updating
  `THIRD_PARTY_NOTICES.md`.

## Adding a bug fix or feature

1. Create a focused branch from the default branch.
2. Add or update tests in `portatil/fonte/testes/`. Run the relevant tests and
   the static checks.
3. Update the affected documentation (README, source guide, or docstring).
   If the change affects plans, validation or the MCP contract, explain the
   compatibility impact in the pull request.
4. Do not commit `dados/`, `.env`, keys, logs, `__pycache__/`, `build/`,
   `dist/`, `portatil/Windows/` or `portatil/Linux/`.
5. Open a pull request using the template and describe:
   - what changed and why;
   - how it was tested and on which OS/Python/Slicer version;
   - any known limitations or follow-up work.

## Pull request checklist

- [ ] Tests added/updated where appropriate.
- [ ] `python -m compileall` and `node --check` pass.
- [ ] No real secrets, personal paths or user data are included.
- [ ] User-facing text and docs are updated.
- [ ] The change preserves the “never print / never modify the original”
      safety guarantees and the confirmation guards for MCP actions.
- [ ] Third-party licence obligations are respected (see `THIRD_PARTY_NOTICES.md`).

## Release notes

The project follows a pragmatic semantic versioning approach. User-visible
features and fixes should be described in the pull request; maintainers update
the handoff/release notes and rebuild the Windows/Linux packages on a machine
with Anycubic Slicer Next 2.0.0.7.

By contributing, you agree that your contribution is licensed under the GNU
Affero General Public License v3.0 (AGPL-3.0) unless a file explicitly states
otherwise. Third-party assets remain under their own licences; see
`THIRD_PARTY_NOTICES.md`.
