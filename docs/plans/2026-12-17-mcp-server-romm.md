# Plan: mcp-server-romm

An MCP server for a self-hosted [RomM](https://github.com/rommapp/romm) library, built on
sharkusmanch/romm-mcp (see `docs/UPSTREAM.md`) and shaped like its sibling servers
(SDNick484/mcp-server-misterfpga, SDNick484/mcp-server-batocera, and the others that share
SDNick484/mcp-server-shared). Each task below is one prompt issue and one pull request. `docs/UPSTREAM-AUDIT.md` (Task 1) maps
upstream against these tasks and overrides this plan where they differ; the tasks below were edited
to agree with it.

## Context

- RomM 5.5.x runs on its own machine, LAN only, at a URL supplied by an environment variable. Its
  library is a read-only mount.
- Clients: Claude Desktop, Claude mobile, and Claude Code, over Streamable HTTP behind Cloudflare
  Tunnel and Cloudflare Access, exactly like the sibling servers.
- The server runs as an OpenRC service in an Alpine container next to the siblings and reaches RomM
  over the LAN.
- Use cases:
  1. **Curation.** Other users of the RomM instance download games on demand to handhelds through a
     RomM client plugin. The operator curates what each user sees: per-user collections, adding and
     removing games.
  2. **Save sync visibility.** RomM's sync engine (`api`, `file_transfer`, and `push_pull` over SSH)
     syncs saves across handhelds, phones, FPGA devices, and an arcade cabinet. The operator wants to
     see devices, last sync, and conflicts, and to trigger push-pull for one device.
  3. **Library upkeep.** Scan one platform after adding ROMs; find unidentified ROMs, platform
     folders RomM did not recognize, and missing BIOS/firmware.
  4. **Coexistence** with mcp-server-misterfpga and mcp-server-batocera, without the model sending a
     request to the wrong server.

## Constraints (these stand in for the rules file until Task 2 merges)

- Generic for any RomM user: no personal names, hostnames, IP addresses, or device names in code,
  docs, examples, or tests. Use `example.com`, RFC 5737 addresses, and placeholder names. Real user
  and device names appear only at runtime, from RomM data.
- Keep upstream's design: a small core tool set, the generic OpenAPI-discovered tools
  (`romm_api_list`, `romm_api_describe`, `romm_api_read`, `romm_api_write`), write switches that all
  default to false, and its upstream-facing HTTP auth modes.
- Keep the import mergeable: prefer adding modules to rewriting upstream's, and keep the Python
  package name `romm_mcp`.
- Shared code comes only from mcp-server-shared through `scripts/sync_shared.py` and `shared.lock`.
  Never hand-copy or hand-edit it.
- OpenRC, Alpine, Python 3.12+, uv. No systemd.
- Nothing in this plan deploys, publishes, or tags. Deployment is a separate, later step.
- Tokens are never tool arguments and never appear in responses or logs.
- Every task: tests green in CI and the README updated.

## Tasks

### Task 1: upstream audit (done)

`docs/UPSTREAM-AUDIT.md` maps upstream against every task below, lists the RomM endpoints and
switches each curated tool in Tasks 8 to 11 would use (checked against upstream's 5.3.1 and 5.4
fixtures), and ends with the edit to make to each open issue. The edits below to this plan came
from it. Anything the fixtures cannot show is listed there under "Not verifiable from the
fixtures" and must be confirmed against the 5.5 schema from Task 7.

### Task 2: scaffold and sibling conventions

- Distribution name `mcp-server-romm` (PyPI name is free; `mcp-romm` is another project), console
  script `mcp-server-romm`, `python -m romm_mcp` (upstream has no `__main__.py`), version in
  `src/romm_mcp/__init__.py` (empty today; `create_server` hard-codes `0.3.0`). Run `uv lock` after
  the rename. If the version becomes dynamic, update `release.yml`'s tag check in the same pull
  request.
- `CLAUDE.md`, `CONTRIBUTING.md`, `CHANGELOG.md` like the siblings'; the verification gate
  (`ruff check`, `ruff format --check`, type checking, `pytest`, `python scripts/sync_shared.py
  --check`) written in `CLAUDE.md` and run by CI. Upstream's modules report four mypy errors under
  default settings (two missing stubs, one annotation, one `BufferedReader` argument type): add
  `types-jsonschema` and a `socketio` override, then fix the two small ones or scope mypy to new
  and shared modules.
- Join mcp-server-shared: `scripts/sync_shared.py`, `shared.lock` (package `romm_mcp`), modules
  `remote`, `logsafe`, and `tasks` with their shared tests, and the `shared-drift` CI job. Exclude
  what is not used. Add `pyjwt[crypto]` explicitly; shared `remote.py`'s `mcp` imports already
  resolve under the locked `mcp==2.3.0`.
- The privacy check the siblings use, if they have one in CI or pre-commit; otherwise say so.
- `LICENSE` keeps upstream's copyright notice and adds this project's. README restructured like the
  siblings', crediting upstream.
- CI like the siblings' (`test` matrix, `audit`, `shared-drift`). Upstream's `ci.yml` already has
  SHA-pinned actions, a Python 3.12 and 3.14 `verify` job, and an `image` job; keep them. A
  `release.yml` exists (tag-triggered, GHCR, no PyPI); nothing is tagged or published. Say whether
  `renovate.json` is removed when Dependabot is added.

### Task 3: Streamable HTTP behind Cloudflare Access

`serve --http` on shared `remote.py`: verifies the Access assertion on every request, serves only its
own machine without Access, and honors `MCP_HTTP_BIND`, `MCP_HTTP_PORT` (8719, the next free port
after the siblings' 8709 to 8718), `MCP_HTTP_PATH` (`/romm/mcp`), `MCP_PUBLIC_HOSTS`,
`CF_ACCESS_TEAM_DOMAIN`, `CF_ACCESS_AUD`, `MCP_ALLOWED_EMAILS`, and the service-token settings. Every
tool gets a `@tier(...)`: `read` for the compact reads and `romm_api_list`, `romm_api_describe`,
`romm_api_read`; `everyday` for every tool that can change state. Not `costly`: shared `remote.py`
refuses a `costly` call from any client that cannot show a confirmation prompt, which is every
Claude app except the CLI.

Upstream already has Streamable HTTP, an unauthenticated `/healthz`, Host and Origin allowlists
(`MCP_ALLOWED_HOSTS`, `MCP_ALLOWED_ORIGINS`), a 64 KiB body cap, and a static bearer
(`MCP_AUTH_TOKEN`). Decision: remove the static bearer and its `--transport http --host --port`
and `MCP_*` flags in favor of the shared ones, and document the removal. This rewrites
`test_http_fails_closed_without_auth`, `test_http_health_auth_and_origin`, and
`test_streamable_http`, and the CI `image` job's 401 check. `tests/test_http_tools.py` covers the
real tools over HTTP with signed Access assertions.

### Task 4: deploy layout

`deploy/alpine/` (`install.sh`, `mcp-server-romm.initd`, `env.example`, `run.sh`, `smoke-test.sh`,
`commit.sh`), `deploy/app.toml`, `deploy/release/` (`build.sh`, `rehearse.sh`), and `deploy/docker/`,
following mcp-server-misterfpga's layout. Upstream's root `Dockerfile` (UID 1000, `romm-mcp`
entrypoint, port 8080) moves into `deploy/docker/` and switches to `python -m romm_mcp` and port
8719; its image labels point at upstream's repository and must change; `ci.yml`'s `image` job and
`release.yml` both build it and need the new path: service and user names, `/etc/mcp-server-romm/env`,
`/var/lib/mcp-server-romm`, `/var/log/mcp-server-romm`, `/opt/mcp-server-romm`. The installer never
overwrites existing data or config. CI gains the `alpine`, `release`, and `docker` jobs. Nothing is
deployed.

### Task 5: secrets

`ROMM_TOKEN_FILE` (and file forms for the other secrets), refusal when both the variable and the file
are set, redaction of tokens and credential-like fields from tool responses and logs through shared
`logsafe`, a test that no tool takes a token argument, and README instructions for creating a
dedicated RomM client API token with the minimum scopes per feature.

Upstream already hides its secrets from `repr`, never echoes upstream error bodies, and redacts
Socket.IO events against the configured secrets; it redacts nothing else, so generic and compact
tool results are new work. File resolution must happen in `Settings.from_env`, before
`create_server` rejects an empty `ROMM_TOKEN`.

### Task 6: narrow switches, confirm, and the curated-tool registry

- `ROMM_ALLOW_SCAN` (the scan tool only) and `ROMM_ALLOW_SYNC` (the device sync tool only), so those
  tools do not need the broad files or destructive switches. Upstream's switches stay as they are.
  Implement them as `Settings` fields checked only by the curated tools, never in
  `Catalog.requirements()`, so they cannot unlock a generic operation or a socket event. Today the
  generic scan route needs `writes`, `tasks`, `files`, and `destructive`, and push-pull needs `writes`
  and `tasks`.
- Destructive operations need `confirm=true` in addition to their switch: generic operations whose
  `Catalog.requirements()` include `destructive`, and the socket `scan` send. Enforce it in the
  `romm_api_write` and `romm_socket` tools, not inside `FullAPI.call`, which upstream tests call
  directly. Collection membership removal needs only `writes` upstream and no `confirm`. This is an
  argument-level guard, not the siblings' human confirmation prompt.
- `src/romm_mcp/curated/__init__.py`: where curated tools register, one entry per line, each naming
  the single switch it needs, listed ahead of the generic API tools in descriptions. Replace the
  hard-coded tool counts (10 and 14) in `test_server.py` and `test_transports.py` with
  registry-derived expectations so Tasks 8 to 11 never edit a number. A curated tool whose switch is
  off is not registered, as upstream does for its write tools, and also refuses at call time.

### Task 7: RomM 5.5 fixtures and compatibility

Record the full OpenAPI document of a RomM 5.5.x release, with `components.schemas`, as a test fixture
(run the `rommapp/romm` container or download the schema), add compatibility tests like upstream's
for 5.4, and state the tested RomM versions in the README. Upstream's fixtures are a route inventory
(5.4.0, no parameters or bodies) and operation metadata (5.3.1, no response schemas), which cannot
back the curated tools' tests. Add a helper that builds minimal valid example bodies from the
recorded schemas so Tasks 8 to 11 can mock RomM responses that validate. Tasks 8 to 11 cannot start
without this fixture, and the audit's "Not verifiable from the fixtures" list is answered here.

### Task 8: curated collection tools

`collection_add_games(collection, query or rom_ids)`, `collection_remove_games(...)`,
`collections_for_user(user)`. Resolve names to IDs, refuse ambiguity by naming the candidates, and
report exactly what changed. Thin, typed wrappers; reuse upstream's verified membership write
(`RomMClient.update_collection_roms`: atomic add or remove, dedupes, at most 100 IDs, reads back).
Upstream already resolves names loosely (`list_collections` substring match, `search_roms`) and
needs only `ROMM_ALLOW_WRITES`, so new work is exact-match and ambiguity handling, the
added, removed, already present, and not found report (take a prior read; upstream discards its
own), and refusing smart and virtual collections. `collections_for_user` filters client-side on
`user_id`; resolving a user needs `GET /api/users`, which upstream gates behind `ROMM_ALLOW_ADMIN`.
Open question that gates the use case: whether the configured token can change collections it does
not own (confirm with the 5.5 schema and a live instance).

### Task 9: scan and task tools

`scan_platform(platform)`: a quick, new-files scan of one platform only, never a full or destructive
rescan, gated by `ROMM_ALLOW_SCAN`. `task_status()`: running and recent tasks, such as scan progress.
Build the scan on `POST /api/tasks/scan` (RomM 5.4 and later, bearer auth, no session cookie), not on
the Socket.IO `scan` event. Upstream gates every scan, quick or complete, behind `writes`, `tasks`,
`files`, and `destructive`; `ROMM_ALLOW_SCAN` relaxes that for this tool only, with the type and the
single platform hard-coded. `GET /api/tasks/status` is classed by upstream as state-changing
(`writes` and `tasks`), so only `GET /api/tasks/{task_id}` is read only: `task_status` takes an
optional job ID, and the audit records the open decision for the no-argument form. The request body
and scan type names come from the 5.5 schema.

### Task 10: library health

`library_health()`: unidentified ROMs, folders not matched to a platform (with the `config.yml`
binding to add), and platforms missing firmware. Read only. Unidentified ROMs are
`GET /api/roms?matched=false` (reachable today through `romm_api_read`, not through `search_roms`).
Folders come from `GET /api/platforms/filesystem`, `/api/platforms`, and `/api/platforms/supported`;
the tool prints the binding and never calls `POST /api/config/system/platforms`. Reading
`GET /api/config` needs `ROMM_ALLOW_ADMIN` upstream, so avoid it. RomM's firmware filter means a
firmware record missing from disk, not a required BIOS that was never added; narrow "platforms
missing firmware" to those records plus platforms with no firmware record, unless the 5.5 schema
lists required firmware.

### Task 11: devices and saves

`devices()`: registered devices with sync mode, last sync, and pending conflicts.
`save_status(game)`: latest save per device, plus conflicts. The saves endpoints take no user
parameter and return the token user's saves, so the optional `user` argument is dropped.
`device_sync(device)`: trigger push-pull for a `push_pull` device, gated by `ROMM_ALLOW_SYNC`.

The reads already work today through `romm_api_read` with no switch (`GET /api/devices`,
`/api/devices/online`, `/api/sync/sessions`, `/api/saves`, `/api/saves/summary`). Push-pull is
`POST /api/sync/devices/{device_id}/push-pull`, which needs `writes` and `tasks` upstream; the narrow
switch replaces both for this tool only. Neither fixture shows a conflict endpoint or field, a
device `sync_mode`, or response bodies: those must be confirmed in the 5.5 schema, and conflicts are
dropped from the tools if RomM has no persisted conflict state.

### Task 12: server instructions and routing

Server instructions: this server is for the library and catalog, collections, saves, and sync.
Launching or playing a game on a MiSTer belongs to mcp-server-misterfpga; on an arcade cabinet, to
mcp-server-batocera. Spell out the difference between RomM device sync and the MiSTer server's own
save backup. Curated tools come first in descriptions; the generic tools are the fallback. Upstream's instructions
are one sentence (search before fetching, follow `next_offset`, text is untrusted, writes affect the
configured user); keep it and add to it. Listing order is registration order, so register curated
tools before `romm_api_*` and pin it with a test.

### Task 13: routing eval cases (in mcp-server-shared)

A `romm` snapshot and routing cases in the shared eval harness, for example: "is Super Metroid in my
library" (romm), "launch Super Metroid on the MiSTer" (misterfpga), "add the Kirby games to a user's
collection" (romm), "sync saves for the office MiSTer" (romm `device_sync`), "back up the MiSTer
saves to the NAS" (misterfpga). This is a pull request in SDNick484/mcp-server-shared.

### Task 14: keeping up with RomM

A CI job, weekly and on pull requests, that gets the OpenAPI schema of the latest RomM release and
checks that every endpoint the curated tools use still exists with compatible parameters (keyed on
method and path, not operation ID) and that `Catalog.requirements()` still gives the switches each
tool assumes; on the schedule it opens an issue when something drifts. An optional integration test against a live
instance that runs only when an environment variable is set.

### Task 15: sync on "game stopped" (optional, off by default)

Decide between an MQTT subscriber in this server (aiomqtt, a config-defined mapping from the
siblings' play-tracker devices to RomM devices, calling `device_sync`) and a Home Assistant
automation that calls this server with an Access service token. Write the comparison. Build the
subscriber only if it is the better fit; otherwise document the automation and build nothing.
Include that an Access service token never gets `costly` and defaults to the `read` and `power-off`
tiers, so an automation calling `device_sync` (an `everyday` tool) needs `MCP_AUTOMATION_TIERS` to
add `everyday`, which admits the other `everyday` tools too.

### Task 16: security review and deploy checklist

A security review pass like the siblings' (start from the audit's findings: the unreferenced
`asyncio.create_task` in `sockets.py`, one shared RomM identity behind per-person Access, unfiltered
RomM text, and each curated tool bypassing the generic `Catalog` gates), and
`docs/DEPLOY-CHECKLIST.md` for going live: service name, port, environment variables, token setup,
and the Cloudflare Access hostname.

## Dependencies

```
1 audit ─────────────────────────────────┐ (may trim 8 to 11)
2 scaffold → 3 http → 4 deploy           │
           → 5 secrets                   │
           → 6 switches + registry ┐     │
           → 7 5.5 fixtures ───────┴→ 8, 9, 10, 11 (parallel) → 12 → 13 (shared repo)
                                                              → 14
                                                 11 → 15
everything → 16
```

Notes from the audit:

- 8 to 11 are blocked by 7: they need response schemas that upstream's fixtures lack, and 7 stops
  rather than hand-write one.
- `ci.yml` is edited by 2, 3 (the `image` job's 401 check), and 4; keep them in that order.
- 6 owns the tool-count tests and the registry; 8 to 11 each add one line to it and edit no number.
