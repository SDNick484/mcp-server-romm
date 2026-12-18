# Changelog

This project is built on [sharkusmanch/romm-mcp](https://github.com/sharkusmanch/romm-mcp), imported
at its version 0.3.0 with its full history (see [docs/UPSTREAM.md](docs/UPSTREAM.md)). Upstream's
own releases are on its repository; this file starts at the import. Nothing has been published to
PyPI as `mcp-server-romm` yet.

## [Unreleased]

### Added

- Packaged as `mcp-server-romm`, with the `mcp-server-romm` command (`serve`, the default, and
  `--version`) and `python -m romm_mcp`. Upstream's `romm-mcp` command still works. The version
  lives in `src/romm_mcp/__init__.py`.
- Joined [mcp-server-shared](https://github.com/SDNick484/mcp-server-shared): `scripts/sync_shared.py`,
  `shared.lock`, and the shared `remote`, `logsafe`, and `tasks` modules with their tests. They are
  not wired into the server yet.
- `CLAUDE.md` (the verification gate, the files not to edit by hand, and what changes together
  with a new tool), `CONTRIBUTING.md`, and this changelog.
- CI: a Python 3.12, 3.13, and 3.14 test matrix that adds strict mypy (upstream's modules excepted),
  an `audit` job (pip-audit on the locked runtime dependencies), the `shared-drift` job, and a weekly
  run. `tests/test_tool_names.py` pins the advertised tool names.
- RomM 5.5.2 compatibility tests (`tests/test_compat55.py`) against its full OpenAPI document
  (`tests/fixtures/romm-5.5.2-openapi.json`, with `components.schemas`), and `tests/romm_schema.py`,
  which builds example bodies that validate against it for later tests' mock responses.

### Changed

- Releases publish to PyPI through trusted publishing and create a GitHub release, on a pushed
  `v*` tag only. Upstream's container image publishing to GHCR is not carried over.
- Dependabot replaces Renovate for GitHub Actions, Python dependencies (`uv.lock`), and the
  Dockerfile.
- `uv.lock` moves aiohttp to 3.14.5, certifi to 2026.11.20, and opentelemetry-api to 1.46.2, past
  published advisories.
