# Contributing to Preparar 3MF

**English** | [Português](CONTRIBUTING.pt.md)

Thanks for taking the time to improve Preparar 3MF. Bug reports, documentation
fixes, tests, translations and focused code changes are all welcome.

English is the canonical language for issues, pull requests, documentation and
release notes. Portuguese contributions are welcome too; maintainers may
translate or align them before merging.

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
Anycubic Slicer Next 2.0.0.7 for the Anycubic integration tests, Bambu Studio
02.09.02.65 (optional) for the Bambu integration tests, and optionally a C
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

The full suite takes about two minutes on the reference Windows machine and
contains integration tests that call Anycubic Slicer Next and Bambu Studio in
headless mode. Bambu tests skip when Bambu Studio or its official BBL profiles
are absent; the adapter logic is still covered by synthetic-fixture tests. A
failure on a new machine is more likely to come from a different slicer version
or missing profiles than from a missing slicer, because the integration tests
skip when the required slicer is absent.

One legacy migration test runs only when the historical
`programa/plugins/dsh-3mf-prep` directory exists; that directory is not included
in this repository.

Fast, Slicer-free subset (also used by CI):

```bash
cd portatil/fonte
PREPARAR3MF_IGNORAR_SLICER=1 python -m unittest discover -s testes -p test_ia.py
PREPARAR3MF_IGNORAR_SLICER=1 python -m unittest discover -s testes -p test_motor.py
PREPARAR3MF_IGNORAR_SLICER=1 python -m unittest discover -s testes -p test_mcp.py
PREPARAR3MF_IGNORAR_SLICER=1 python -m unittest discover -s testes -p test_portatil.py
PREPARAR3MF_IGNORAR_SLICER=1 python -m unittest discover -s testes -p test_idiomas.py
PREPARAR3MF_IGNORAR_SLICER=1 python -m unittest discover -s testes -p test_marcas.py
PREPARAR3MF_IGNORAR_SLICER=1 python -m unittest discover -s testes -p test_divisao_suportes.py
```

Static checks:

```bash
python -m compileall -q portatil/fonte/motor portatil/fonte/servidor \
  portatil/fonte/ia portatil/fonte/ponte_slicer portatil/fonte/ferramentas \
  portatil/fonte/testes portatil/fonte/principal.py portatil/fonte/mcp_principal.py \
  portatil/fonte/mcp_servidor.py portatil/fonte/mcp_janela.py
node --check portatil/fonte/recursos/web/idiomas.js
node --check portatil/fonte/recursos/web/app.js
```

The test suite uses temporary data directories (`PREPARAR3MF_DADOS`) and does
not touch real user data, the Slicer profile store or a printer. New tests
should follow the same pattern.

## Code style and project conventions

- **Python:** Python 3.12, standard library first, explicit imports, type hints
  where they clarify the public contract. Keep functions small and keep error
  messages actionable. Internal identifiers, MCP tool names and source comments
  are mostly in Portuguese; keep new code consistent with the file you are
  changing.
- **Web UI:** plain JavaScript, no framework, no CDN and no dynamic HTML
  injection. Reuse the `h(...)` helper and existing error/status patterns.
  User-facing strings are maintained in Portuguese, English and French in
  `recursos/web/idiomas.js`. When you change an interface string, update the
  matching translations or note missing ones in the pull request.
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
   compatibility impact in the pull request. When the technical content of an
   English document changes, update its Portuguese mirror in the same pull
   request.
4. Leave `dados/`, `.env`, keys, logs, caches and generated output out of the
   commit; `.gitignore` covers the usual paths.
5. Open a pull request using the template and describe:
   - what changed and why;
   - how it was tested and on which OS/Python/Slicer version;
   - any known limitations or follow-up work.

## Pull request checklist

- [ ] Tests added/updated where appropriate.
- [ ] `python -m compileall` and `node --check` pass.
- [ ] No real secrets, personal paths or user data are included.
- [ ] User-facing text and docs are updated.
- [ ] The Portuguese documentation mirrors are updated when their English
      source changed.
- [ ] The change preserves the “never print / never modify the original”
      safety guarantees and the confirmation guards for MCP actions.
- [ ] Third-party licence obligations are respected (see `THIRD_PARTY_NOTICES.md`).

## Documentation and language

English is the canonical language for the README, contributing guide, code of
conduct, third-party notices, issue and pull request templates, and release
notes. Complete Portuguese versions of the main documents are linked at the top
of each English file. Keep those translations technically equivalent to the
English source. The packaged user guides (`LEIA-ME.txt` and
`LEIA-ME-Linux.txt`) may remain in Portuguese.

## Release notes

The project follows a pragmatic semantic versioning approach. Describe
user-visible features and fixes in the pull request; maintainers update the
English release notes (with an optional Portuguese section at the end), keep
asset names and SHA-256 hashes exact, and rebuild the Windows and Linux packages
on a machine with Anycubic Slicer Next 2.0.0.7 (and, for the Bambu validation,
Bambu Studio 02.09.02.65).

By contributing, you agree that your contribution is licensed under the GNU
Affero General Public License v3.0 (AGPL-3.0) unless a file explicitly states
otherwise. Third-party assets remain under their own licences; see
`THIRD_PARTY_NOTICES.md`.
