# Changelog

This project is built on [sharkusmanch/romm-mcp](https://github.com/sharkusmanch/romm-mcp), imported
at its version 0.3.0 with its full history (see [docs/UPSTREAM.md](docs/UPSTREAM.md)). Upstream's
own releases are on its repository; this file starts at the import. 0.4.0 is the first release
published to PyPI as `mcp-server-romm`.

## [Unreleased]

### Changed

- The minimum `mcp` is now 2.4 (was 2.3), the release the tests run on, so an upgrade of an existing install moves to it. The minimum PyJWT is now 2.15 (was 2.10): older versions can raise a `RecursionError` in the key lookup of the Cloudflare Access check (GHSA-42vr-xj54-vc7v).

## [0.4.0] - 2026-12-22

### Added

- Smart and virtual collections, read only. `collections_for_user` gains `kind` (`regular`, the default and
  unchanged; `smart`, with each row's `filter_summary`; `virtual`; or `all`) and a virtual `type`, and the new
  `collection_games` pages the games of a collection of any kind, by name or ID, in `search_roms`' compact rows,
  refusing an ambiguous name with the candidates and their kinds. `collection_add_games` and
  `collection_remove_games` still refuse smart and virtual collections.
- Curated `play_history` (`src/romm_mcp/curated/play.py`): what was played, on which device, and for
  how long, from RomM's play sessions. Filters by game, device, and an ISO 8601 `since`/`until`; returns
  game, platform, device, start, end, and minutes per row, with the page's total and minutes per game,
  bounded at 100 rows with `next_offset`. Reads only.
- `docs/SYNC-ON-STOP.md`: the decision on syncing when a game stops (a Home Assistant automation
  calling `device_sync`, not an MQTT subscriber here), with the service-token tier cost and a
  generic example.
- Drift check against RomM: `src/romm_mcp/curated/endpoints.py` declares each curated tool's endpoints
  (method, path, query parameters, body properties, and `Catalog.requirements()`), `tests/test_endpoint_manifest.py`
  fails on an undeclared call or a manifest the recorded 5.5.2 document contradicts, and
  `scripts/check_romm_api.py` with the `romm-drift` workflow checks the latest release on pull
  requests and weekly (one issue). `tests/test_live.py` is an opt-in, read-only test against your
  own RomM (`ROMM_LIVE_URL`, `ROMM_LIVE_TOKEN`).
- Server instructions that say what this server is for (the library, catalog, collections, saves, and
  sync), hand launching and playing to the MiSTer FPGA and Batocera servers, and explain RomM device
  sync versus a MiSTer server's save backup. The generic `romm_api_*` and `romm_socket` tools say they
  are the fallback. A test pins that curated tools list before the generic ones. README "Works with".
- The OpenRC deploy layout of the sibling servers, in `deploy/`: `alpine/install.sh` (service user
  `mcp-romm`, code in `/opt/mcp-server-romm`, settings in `/etc/mcp-server-romm/env`, data in
  `/var/lib/mcp-server-romm`; a rerun upgrades and keeps both), the init script, `run.sh`,
  `env.example` (every `ROMM_*`, `MCP_*`, and `CF_ACCESS_*` variable, every switch off), the shared
  `commit.sh`, `app.toml` and `release/` for ha-deploy, and `docker/`. The README gains the install
  section. CI adds the `alpine`, `release`, and `docker` jobs.
- `library_health`: one read-only report of unidentified ROMs (counts per platform and a sample),
  platform folders RomM has not matched (with the `config.yml` binding to add), firmware records
  missing from disk, and platforms with no firmware added. Bounded, needs no switch.
- Packaged as `mcp-server-romm`, with the `mcp-server-romm` command (`serve`, the default, and
  `--version`) and `python -m romm_mcp`. Upstream's `romm-mcp` command still works. The version
  lives in `src/romm_mcp/__init__.py`.
- Joined [mcp-server-shared](https://github.com/SDNick484/mcp-server-shared): `scripts/sync_shared.py`,
  `shared.lock`, and the shared `remote`, `logsafe`, and `tasks` modules with their tests. `remote`
  serves HTTP and `logsafe` formats the logs (below); `tasks` is not wired into the server yet.
- `CLAUDE.md` (the verification gate, the files not to edit by hand, and what changes together
  with a new tool), `CONTRIBUTING.md`, and this changelog.
- CI: a Python 3.12, 3.13, and 3.14 test matrix that adds strict mypy (upstream's modules excepted),
  an `audit` job (pip-audit on the locked runtime dependencies), the `shared-drift` job, and a weekly
  run. `tests/test_tool_names.py` pins the advertised tool names.
- RomM 5.5.2 compatibility tests (`tests/test_compat55.py`) against its full OpenAPI document
  (`tests/fixtures/romm-5.5.2-openapi.json`, with `components.schemas`), and `tests/romm_schema.py`,
  which builds example bodies that validate against it for later tests' mock responses.
- Secrets: `ROMM_TOKEN_FILE`, `ROMM_PASSWORD_FILE`, `ROMM_SESSION_COOKIE_FILE`, and
  `ROMM_DEVICE_TOKEN_FILE` read a secret from a file (refused when group or others can read it, or
  when the variable is also set). Every tool result, tool error, and log
  line is redacted against the configured secrets and credential-like fields
  (`src/romm_mcp/secrets.py`, with the shared `logsafe`). A test fails if a tool takes a token
  argument. README: creating a dedicated RomM API token and the minimum scopes per feature.
- `serve --http`: Streamable HTTP on `127.0.0.1:8719/romm/mcp` through the shared `remote.py`, like
  the sibling servers. With Cloudflare Access configured (`CF_ACCESS_TEAM_DOMAIN`, `CF_ACCESS_AUD`)
  every request needs a valid Access assertion; without it the server serves only its own machine.
  Settings: `--bind`, `--port`, `--path`, `--public-host`, `--insecure-no-auth`, `MCP_HTTP_*`,
  `MCP_PUBLIC_HOSTS`, `MCP_ALLOWED_EMAILS`, `MCP_ALLOWED_SERVICE_TOKENS`, and `MCP_AUTOMATION_TIERS`.
  Health answers on `/healthz` and `/romm/mcp/healthz`.
- Every tool has a shared `@tier`: `read` for the compact reads and `romm_api_list`,
  `romm_api_describe`, and `romm_api_read`; `everyday` for the write tools, `romm_artifact`, and
  `romm_socket`. An Access service token gets only the tiers in `MCP_AUTOMATION_TIERS` (read by
  default). `romm_mcp.server.mcp` is the server with every tool registered, which the shared tier
  checks read.

- Curated collection tools `collection_add_games`, `collection_remove_games` (both need `ROMM_ALLOW_WRITES`), and
  `collections_for_user`: games and collections by name, ambiguity refused with the candidates, and
  the result says what was added, removed, already present, or not found. RomM lets a token change only
  its own user's collections.
- Narrow switches `ROMM_ALLOW_SCAN` and `ROMM_ALLOW_SYNC`, each for one curated tool; neither
  unlocks a generic operation or socket event. Destructive operations need `confirm=true` on top of
  their switches: `romm_api_write` for operations that need `ROMM_ALLOW_DESTRUCTIVE`, and
  `romm_socket` for the `scan` event (`romm_api_read` refuses destructive operations). The
  curated-tool registry, `src/romm_mcp/curated/__init__.py`: one line per tool naming its switch;
  a tool whose switch is off is not listed and refuses at call time. Tool-list tests derive from it.
- Curated tools `scan_platform` (a quick scan of one platform through `POST /api/tasks/scan`, RomM
  5.4 or later; the scan type and the one platform are fixed, so no argument selects a full,
  complete, or hash rescan) and `task_status` (one task by job ID, read only), both behind
  `ROMM_ALLOW_SCAN`.
- Curated `devices`, `save_status`, and `device_sync` (`src/romm_mcp/curated/sync.py`): devices with
  sync mode, last seen, online, and latest sync session; one game's latest saves per device and slot;
  and push-pull for one `push_pull` device behind `ROMM_ALLOW_SYNC`, reporting RomM's answer without
  claiming the sync finished. The reads use only state-neutral `GET`s; RomM exposes no pending conflicts.
- Curated `library_filters` and `find_games` (`src/romm_mcp/curated/browse.py`): the filter values a
  library offers (`GET /api/roms/filter-values`, RomM 5.5 or later, each list capped at 100) and
  filtered browsing through `GET /api/roms` (platforms or all but, genres, regions, languages,
  player counts, tags, favorite, playable, played, saves, release years, `match` any or all), in
  `search_roms`' compact rows. A parameter is sent only when the loaded OpenAPI document declares
  it, and an argument the running RomM cannot honor is refused instead of dropped. Both read only.

### Changed

- `library_health` and `save_status`'s game lookup no longer send `with_filter_values`, which RomM
  5.5 removed from `GET /api/roms`. The drift manifest already left it out.
- Logs go through the shared redacting stderr handler (`logsafe.setup_logging`) instead of
  `logging.basicConfig`, and an unusable secret file at startup is a usage error, not a traceback.
- Releases publish to PyPI through trusted publishing and create a GitHub release, on a pushed
  `v*` tag only. Upstream's container image publishing to GHCR is not carried over.
- Dependabot replaces Renovate for GitHub Actions, Python dependencies (`uv.lock`), and the
  Dockerfile.
- The hidden RetroArch WebDAV operations follow RomM 5.5: `romm_webdav_copy` (the backup of the
  file an upload would overwrite) exists on 5.5 and later, gated like PUT (files, writes, and
  destructive) and reachable only through `romm_api_write` with `confirm=true`. MOVE is described as
  a backup into `deleted/` then removal on 5.5 and as permanent deletion on 5.4. A `423 Locked`
  (a save snapshot holds the file) is reported as unchanged, not as an uncertain write.
- The container image serves `--http --bind 0.0.0.0` on port 8719 and refuses to start without
  Cloudflare Access settings. Run it as a stdio server with `--entrypoint romm-mcp`.
- HTTP uses the MCP SDK's transport defaults (sessions, event-stream responses, a 4 MiB request cap)
  instead of upstream's stateless JSON responses and 64 KiB cap.
- `uv.lock` moves aiohttp to 3.14.5, certifi to 2026.11.20, and opentelemetry-api to 1.46.2, past
  published advisories.
- `mcp` is bounded `>=2.3,<3`, as in the sibling servers, instead of pinned to `==2.3.0`; `uv.lock`
  locks 2.4.0. Two visible effects: tool results carry compact JSON text (no indentation), and tool
  schemas omit the generated `title` fields.

### Removed

- Upstream's static-bearer HTTP mode: `MCP_AUTH_TOKEN` (and its file form, `MCP_AUTH_TOKEN_FILE`),
  `--transport`, `--host`, `MCP_TRANSPORT`, `MCP_HOST`, `MCP_PORT`, `MCP_ALLOWED_HOSTS`, and
  `MCP_ALLOWED_ORIGINS`. Cloudflare Access and the shared settings replace them (README, "Upstream's
  HTTP mode, removed"); setting any of them now refuses startup instead of being ignored. The MCP endpoint moves from `/mcp` to `/romm/mcp`.

### Security

- `docs/SECURITY-REVIEW.md`: the server read as attack surface, with each finding's severity and
  scenario, what this release fixes, and what is left for the owner to accept or schedule.
  `docs/DEPLOY-CHECKLIST.md`: the ordered steps to take the service live. `tests/test_security_review.py`
  holds one test per fix and pins the curated tools' documented narrowings of the generic gates.
- RomM 5.5 snapshot reads that record sync state now need `romm_api_write` and `ROMM_ALLOW_WRITES`:
  `GET /api/snapshots`, `GET /api/channels`, and `GET /api/snapshots/{id}` with `hold`. Through
  `romm_api_read` they could mark a snapshot as the one a device knows, with no switch on.
- An expiring Socket.IO session is closed by a task the shared `spawn_task` keeps alive, not an
  unreferenced `asyncio.create_task`.
- An unusable `ROMM_MAX_TRANSFER_BYTES` (not a number, zero, or negative) is a startup error that
  names the variable.
- Result redaction also hides strings under `credential` and `private key` fields, such as the TURN
  credential in RomM's netplay ICE servers (`GET /api/config`, behind `ROMM_ALLOW_ADMIN`).
- `library_health` quotes a folder name in its suggested `config.yml` binding unless it is plain
  text, so a name with `:`, `#`, or a line break cannot change the lines the owner pastes.
