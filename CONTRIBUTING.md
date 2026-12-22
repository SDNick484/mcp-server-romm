# Contributing

The most useful contribution right now is a **report from a real RomM**: try the tools against
your library and [tell us what happened](https://github.com/SDNick484/mcp-server-romm/issues/new),
with the RomM version. The tests run against recorded RomM 5.3.1 and 5.4.0 inventories, the 5.5.2
OpenAPI document (the main fixture), and fake servers, not a live instance.

## Working on the code

You need Python 3.12 or newer and [uv](https://docs.astral.sh/uv/).

```sh
git clone https://github.com/SDNick484/mcp-server-romm.git && cd mcp-server-romm
uv sync --locked
uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run pytest
uv run python scripts/sync_shared.py --check
```

That is the whole verification gate (CLAUDE.md); CI runs the same commands. ruff and mypy are
pinned to exact versions in the `dev` dependency group, so a new linter release never fails an
unrelated pull request; Dependabot opens its own pull request to move each pin. After changing a
dependency in `pyproject.toml`, run `uv lock` and commit `uv.lock` with it.

The rules the code follows (generic for any RomM user, write switches off by default, tokens never
in arguments, responses, or logs, upstream kept mergeable) are in [CLAUDE.md](CLAUDE.md), with the
files that change together when a tool is added.

`scripts/sync_shared.py`, `src/romm_mcp/remote.py`, `logsafe.py`, `tasks.py`, and their tests are
shared with the sibling servers and come from
[mcp-server-shared](https://github.com/SDNick484/mcp-server-shared); change them there, then run
`uv run python scripts/sync_shared.py --update` here. The package carries its own copies, so it
doesn't depend on mcp-server-shared at runtime.

Fixes that belong to the original server are welcome upstream too, at
[sharkusmanch/romm-mcp](https://github.com/sharkusmanch/romm-mcp); `docs/UPSTREAM.md` says how
upstream changes are merged here.

## Releasing

1. Bump `__version__` in `src/romm_mcp/__init__.py` (`pyproject.toml` reads it from there) and
   add a `## [x.y.z] - YYYY-MM-DD` section to [CHANGELOG.md](CHANGELOG.md). Merge that to `main`.
2. Tag the merge commit (the one whose `__version__` matches the tag) and push the tag:

   ```sh
   git switch main && git pull
   git tag -a v0.4.0 -m v0.4.0 && git push origin v0.4.0
   ```

3. `.github/workflows/release.yml` checks the tag against the version and the changelog, runs the
   gate, builds, checks the wheel installs and runs on its own, publishes to PyPI, and creates the
   GitHub release with the changelog section as its notes.

### One-time setup for PyPI (trusted publishing, no token)

1. Make a [PyPI](https://pypi.org/account/register/) account with two-factor authentication.
2. Account, Publishing, **Add a new pending publisher** (GitHub): project `mcp-server-romm`, owner
   `SDNick484`, repository `mcp-server-romm`, workflow `release.yml`, environment `pypi`. "Pending"
   means the project is created by its first upload.
3. In the GitHub repo: Settings, Environments, **New environment** `pypi`. Optionally add yourself
   as a required reviewer, so every publish waits for your click.

To rehearse first, do the same on [TestPyPI](https://test.pypi.org) and point a copy of the
publish step at it with `repository-url: https://test.pypi.org/legacy/`.
