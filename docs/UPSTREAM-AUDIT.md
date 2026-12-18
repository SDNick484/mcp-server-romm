# Upstream audit

An audit of the imported upstream code (sharkusmanch/romm-mcp 0.3.0, commit `2b2eebc`, see
`docs/UPSTREAM.md`) against `docs/plans/2026-12-17-mcp-server-romm.md`. This is Task 1. Where this
document and the plan differ, this document wins; the plan was edited in the same pull request to
agree with it.

Everything below was read from the code and the two fixtures in `tests/fixtures/`. Nothing was run
against a RomM server. Claims that the fixtures cannot support are listed in
[Not verifiable from the fixtures](#not-verifiable-from-the-fixtures) and must be confirmed against
a 5.5 schema (Task 7) before the issue that depends on them is built.

## 1. What upstream is

### Tools (10 by default, 14 with `ROMM_ALLOW_WRITES`)

| Tool | Where | Notes |
|---|---|---|
| `list_platforms`, `search_roms`, `get_rom`, `list_collections`, `get_collection` | `server.py` on `RomMClient` in `client.py` | Compact, typed (`models.py`), bounded to 100 per page. Always registered. |
| `create_collection`, `update_collection_roms`, `update_rom_progress` | `server.py` on `RomMClient` | Registered only when `allow_writes`. Each reads the result back (`verified`). |
| `romm_api_list`, `romm_api_describe`, `romm_api_read` | `server.py` on `FullAPI` and `Catalog` | Always registered. Operations come from the live `openapi.json`. |
| `romm_api_write` | `server.py` | Registered only when `allow_writes`. |
| `romm_artifact` | `server.py` on `artifacts.py` | Always registered; refuses unless `allow_files`. |
| `romm_socket` | `server.py` on `sockets.py` | Always registered; refuses unless `allow_realtime`. |

`GET /healthz` is a custom route. Server name `romm-mcp`, version string `0.3.0` hard-coded in
`create_server`, instructions are one sentence (`server.py`, `MCPServer(... instructions=...)`).

### Modules

| Module | Role |
|---|---|
| `server.py` | `Settings` (env), `BearerGuard`, `create_server`, `create_http_app`, `main` (`--transport stdio\|http`, `--host`, `--port`). Uses `mcp.server.MCPServer`, the same class shared `remote.py` builds on. |
| `client.py` | `RomMClient`: fixed routes under `api/`, 16 MiB cap, sanitized errors, no retries, `write_outcome` wrapper that reports uncertain writes. |
| `api.py` | `FullAPI`: schema-validated generic calls, header and path hygiene, auth modes (`bearer`, `device`, `basic`, `session`, `none`), uploads, downloads, redirect refusal, `bounded()` pagination. |
| `catalog.py` | `Catalog`: parses OpenAPI, adds the 10 hidden WebDAV operations on version 5.4 and later, and computes `requirements()` (the switch gates) and `is_write()` per operation. |
| `webdav.py`, `artifacts.py`, `sockets.py`, `models.py` | DAV supplement, temporary file handles, Socket.IO sessions, response models. |

### Switches (`Settings`, `ROMM_ALLOW_<NAME>`, all default false)

`writes`, `destructive`, `admin`, `auth`, `files`, `tasks`, `realtime`. There is no `scan`, no
`sync`, and no `confirm` anywhere in `src/`. Gating lives in exactly two places: `Catalog.check()`
(generic HTTP, called from `FullAPI._call`) and `SocketAPI._gate()` (sockets). The compact tools
call `policy.check()` only for three hard-coded routes inside `invoke()` in `server.py`
(`POST /api/collections`, `POST|DELETE /api/collections/{id}/roms`, `PUT /api/roms/{id}/props`).
All other compact methods, including every compact read, bypass `Catalog` entirely.

### Tests (all must keep passing)

`test_api.py`, `test_artifacts.py`, `test_catalog.py`, `test_client.py`, `test_compat54.py`,
`test_server.py`, `test_sockets.py`, `test_transports.py`, `test_webdav.py`. Facts the new issues
trip over:

- `test_server.py` asserts `len(tools) == 10` and `len(rw) == 14`; `test_transports.py::verify`
  asserts 14. Every curated tool changes these numbers, so parallel issues #8 to #11 would conflict
  on them (see section 5, finding F1).
- `test_server.py::test_http_fails_closed_without_auth`, `test_http_health_auth_and_origin` and
  `test_transports.py::test_streamable_http` exercise `MCP_AUTH_TOKEN`, `BearerGuard`, `/mcp` and
  `/healthz`. They must be rewritten, not skipped, when #3 replaces the bearer mode.
- `test_catalog.py` pins `len(c.operations) == 246` (5.3.1), `test_compat54.py` pins 280 routes and
  290 operations (5.4.0 plus 10 DAV).

## 2. What the fixtures contain

| Fixture | Content | Missing |
|---|---|---|
| `romm-5.3.1-operations.json` | 246 operations from the RomM 5.3.1 OpenAPI document: `path`, `method`, `operationId`, `tags`, `summary`, `security` scopes, `parameters`, `requestBody` (with `$ref` names only). | Response schemas. `components.schemas` is empty in the tests (`inventory()` builds `"components": {"schemas": {}}`), so request and response bodies are not recorded. |
| `romm-5.4.0-routes.json` | 280 routes extracted from the 5.4.0 Python source: `path`, `method`, `operationId`, `tags`, `security` scopes, `summary`. | Parameters, request bodies, response schemas. |
| 5.5.x | Nothing. | Everything. Task 7 (#7) records it. |

Consequence for #8 to #11: the issues say tests "replay the recorded 5.5 fixture". An OpenAPI
schema is not a set of recorded responses. #7 must record the full OpenAPI document (with
`components.schemas`), and #8 to #11 must build response bodies for their mocks that validate
against those schemas (`jsonschema` is already a dependency). If #7 cannot obtain a schema it stops
by its own rule ("do not hand-write a schema"), which blocks #8 to #11; they are not independent of
it despite "Runs after: none".

Version handling already exists: `Catalog` adds the WebDAV supplement for versions `>= 5.4`
(`test_compat54.py` parametrizes 5.4.0, 5.5.0, 6.0.0), so a 5.5 document loads without code change.

## 3. Task by task

Status key: **Covered** (upstream already does it), **Partly**, **New**.

| Task | Status | What upstream already has, and what remains |
|---|---|---|
| 1 audit | This document. | |
| 2 scaffold | Partly | Has: `pyproject.toml` (hatchling, `uv`, ruff `E,F,I,UP`, line length 100, `requires-python >=3.12`), `uv.lock`, tests, `Dockerfile`, `renovate.json`, `ci.yml` (`verify` on 3.12 and 3.14, `image`), `release.yml` (tag, GHCR image, provenance, GitHub release; no PyPI publish), actions already pinned to commit SHAs. Missing: `CLAUDE.md`, `CONTRIBUTING.md`, `CHANGELOG.md`, `__main__.py` (`python -m romm_mcp` fails today; tests use `-m romm_mcp.server`), `cli.py`, `shared.lock`, `scripts/sync_shared.py`, version in `__init__.py` (file is empty; version lives in `pyproject.toml` and as a string in `create_server`), type checking, privacy check. |
| 3 HTTP behind Access | Partly | Has: Streamable HTTP, `/healthz` unauthenticated, DNS rebinding protection (`MCP_ALLOWED_HOSTS`, `MCP_ALLOWED_ORIGINS`), stateless JSON responses, 64 KiB request cap, a static bearer (`MCP_AUTH_TOKEN`, `hmac.compare_digest`) that refuses startup under 32 characters. Path is the SDK default `/mcp`, port default 8080 (`MCP_PORT`), host `MCP_HOST` default 127.0.0.1. Missing: everything in shared `remote.py` (Access JWT, `MCP_HTTP_*`, `MCP_PUBLIC_HOSTS`, service tokens, tiers, `/romm/mcp`, port 8719). Compatibility is not a risk: the shared module's `mcp` imports (`MCPServer`, `Resolve`, `Elicit`, `AESGCMRequestStateCodec`, `is_version_at_least`) all resolve under the locked `mcp==2.3.0`, and `jwt` is already installed transitively. Add `pyjwt[crypto]` as an explicit dependency. |
| 4 deploy layout | Partly | Has a top-level `Dockerfile` (UID 1000, `EXPOSE 8080`, `ENTRYPOINT romm-mcp`, `CMD --transport http --host 0.0.0.0 --port 8080`) and a CI `image` job that builds it and asserts `POST /mcp` returns 401 with `MCP_AUTH_TOKEN`. Missing: all of `deploy/`. Warning: once #3 swaps the auth, the `image` job's 401 check and `MCP_AUTH_TOKEN` env fail (shared `remote.py` answers 403 and has no bearer); see F3. |
| 5 secrets | Partly | Has: `Settings.romm_token`, `romm_password`, `romm_session_cookie`, `romm_device_token`, `auth_token` as `field(repr=False)` (tested for the device token); error bodies never echoed (`client.py`, `api.py`); Socket.IO events redacted against the configured secrets (`SocketAPI._safe`); `ROMM_TOKEN` required at startup (`create_server`). New: every `_FILE` form, both-set error, permission check, `logsafe`, redaction of generic and compact tool results (nothing redacts `romm_api_read` output today), the no-token-parameter schema test. Today no tool has a token-like parameter and `APIRequest.headers` rejects `authorization`, `cookie`, and `proxy-authorization`. |
| 6 switches, confirm, registry | New (with one reuse) | Has the switch plumbing (`Settings.from_env` loop over seven names) and the gate functions to imitate. `confirm` does not exist. The registry does not exist: tools are registered inline in `create_server`, conditionally with `if settings.allow_writes:`. Design guidance in section 6. |
| 7 5.5 fixtures | New | Pattern exists (`test_compat54.py`). Upstream's 5.4 fixture is a route inventory, not a schema; #7 needs a real OpenAPI document. |
| 8 collections | Mostly covered | `update_collection_roms` is the verified, atomic, dedupe-and-readback membership write; `list_collections`, `search_roms`, `get_collection` resolve names and IDs. See section 4.1. |
| 9 scan and task | Partly | Scan: HTTP `POST /api/tasks/scan` (5.4 and later) and socket event `scan` are both reachable through `romm_api_write` and `romm_socket`, gated by four or five broad switches. Task status: reachable through `romm_api_write` only (task status is classed as a write). See section 4.2. |
| 10 library_health | Partly | Unidentified ROMs: `romm_api_read` on `get_roms_api_roms_get` with `matched=false` already works, no switch. No compact tool. See section 4.3. |
| 11 devices and saves | Partly | All device, sync-session, and save reads exist through `romm_api_read` with no switch; push-pull exists through `romm_api_write` with `WRITES` and `TASKS`. No compact tool, no name resolution. See section 4.4. |
| 12 instructions | New | One sentence today (`Search before fetching details...`). Tool order in the listing is registration order. |
| 13 routing evals | New | Nothing in this repository. Depends on #12. |
| 14 drift check | New | Nothing in CI. The route inventories and `Catalog` can serve as the manifest mechanism. |
| 15 sync on stop | New | No MQTT, no `aiomqtt`. Upstream does have RomM play-activity heartbeats (`POST` and `DELETE /api/activity/heartbeat`) and the `devices` Socket.IO service, neither of which is a sync trigger. |
| 16 security review | New | Upstream observations to carry into it are in section 5. |

## 4. The curated tools in Tasks 8 to 11

Operation IDs and scopes below are quoted from `tests/fixtures/romm-5.4.0-routes.json`. Parameters
are quoted from `romm-5.3.1-operations.json`; the 5.4 fixture has none, so a parameter that
exists in 5.3.1 is assumed to persist in 5.4 and 5.5 and is marked for confirmation. "Gates" is
what `Catalog.requirements()` returns today for the operation, computed by loading the 5.4 fixture
into `Catalog` (the same call `test_compat54.py` makes). "Upstream switch" means the generic path
(`romm_api_read` or `romm_api_write`); compact tools bypass `Catalog` unless added to `invoke()`.

### 4.1 Task 8: collections

| Need | Endpoint, operation ID, scope | Gates today | Already done by |
|---|---|---|---|
| List collections | `GET /api/collections`, `get_collections_api_collections_get`, `collections.read` | none | `list_collections` (substring match, regular collections only; the `Collection` model drops `user_id`) |
| Read one, with member IDs | `GET /api/collections/{id}`, `get_collection_api_collections__id__get`, `collections.read` | none | `get_collection`; `RomMClient.update_collection_roms` reads `rom_ids` from it |
| Add members | `POST /api/collections/{id}/roms`, `add_roms_to_collection_api_collections__id__roms_post`, `collections.write` | `writes` | `update_collection_roms(operation="add")` |
| Remove members | `DELETE /api/collections/{id}/roms`, `remove_roms_from_collection_api_collections__id__roms_delete`, `collections.write` | `writes` only (`catalog.py` exempts this path from the `delete` rule; `test_collection_membership_removal_requires_only_writes`) | `update_collection_roms(operation="remove")` |
| Find games | `GET /api/roms`, `get_roms_api_roms_get`, `roms.read`; 5.3.1 parameters `search_term`, `platform_ids`, `collection_id`, `limit` (max 10000), `offset`, `with_total` | none | `search_roms` (limit capped at 100, forwards `search_term`, `platform_ids`, `collection_id`, `has_ra`) |
| Resolve a user | `GET /api/users`, `get_users_api_users_get`, `users.read`; `GET /api/users/me`, `get_current_user_api_users_me_get`, `me.read` | `/api/users` needs `admin`; `/api/users/me` none | `create_collection` already calls `users/me` to scope duplicate-name checks |
| Smart and virtual collections (to refuse) | `GET /api/collections/smart`, `GET /api/collections/virtual` | none | not listed by `list_collections` |

Upstream's membership write is correct for #8 and should be reused as is: it posts `{"rom_ids":
[...]}` (dedupes with `dict.fromkeys`, at most 100 per call), does not replace the member list,
reads the collection back, and fails the call if membership does not match. Its direct callers
need only `ROMM_ALLOW_WRITES`; `invoke()` in `server.py` enforces that through `policy.check()`.

What #8 must add on top:

- Name resolution with ambiguity refusal. `list_collections(query)` is a case-insensitive
  substring filter with no exact-match preference and no candidate list in errors.
- The "added, removed, already present, not found" report. `update_collection_roms` returns only
  `CollectionWrite(collection, verified)`. Its first `GET collections/{id}` already fetches the
  prior `rom_ids` but discards them. The wrapper must take its own read before calling the write
  (new module, not a rewrite of `client.py`, to keep the import mergeable).
- Refusal of smart and virtual collections: they are separate ID spaces (`/api/collections/smart`,
  `/api/collections/virtual`) and membership endpoints do not apply.
- A decision for `collections_for_user`. RomM's collection list has no user filter in 5.3.1 (`GET
  /api/collections` takes only `updated_after`), so this must be a client-side filter on a
  `user_id` field (present in raw collection JSON: `RomMClient.create_collection` reads
  `x["user_id"]`) after resolving the user through `GET /api/users`, which upstream gates behind
  `ROMM_ALLOW_ADMIN` and which needs the `users.read` scope and an administrator role. Either gate
  the user lookup on `ROMM_ALLOW_ADMIN` (consistent with upstream's meaning) or avoid `/api/users`
  by matching an owner field on the collection if the 5.5 schema has one (unconfirmed).

Biggest unverified assumption of this task: whether the one configured token can change another
user's collection. Upstream's client hints that a 403 means "check token scopes and collection
ownership" (`RomMClient.request`), and `create_collection` always creates private collections
owned by the token's user. Per-user curation as the plan describes it works only if RomM lets the
operator's token modify collections it does not own, or if the operator curates by creating
collections under the token's own user and making them public. Confirm against the 5.5 schema and
a live instance before building the "other users' collections" behaviour; until then,
`collection_add_games` and `collection_remove_games` are safe for the token owner's collections and
for nothing more.

### 4.2 Task 9: scan and task status

| Need | Endpoint or event | Gates today | Notes |
|---|---|---|---|
| Resolve one platform | `GET /api/platforms`, `get_platforms_api_platforms_get`, `platforms.read` | none | `list_platforms` returns `id`, `name`, `slug`, `rom_count`; the model drops `fs_slug` |
| Platform folders on disk | `GET /api/platforms/filesystem`, `get_filesystem_platforms_endpoint_api_platforms_filesystem_get`, `platforms.read` | none | Needed to scan a folder RomM has not created a platform for yet (response shape unconfirmed) |
| Start a scan over bearer auth | `POST /api/tasks/scan`, `start_scan_api_tasks_scan_post`, `tasks.run` | `writes`, `tasks`, `files`, `destructive` (`catalog.py`: `if p == "/api/tasks/scan"`) | Present in 5.4.0 (summary: "Queue a scan, for clients that authenticate without a session cookie"), absent from the 5.3.1 fixture. Request body schema is not in either fixture. |
| Start a scan over Socket.IO | `romm_socket` event `scan` on service `main` | `realtime`, `writes`, `tasks`, `files`, `destructive` plus `ROMM_SESSION_COOKIE` (`SocketAPI.send`) | Payload keys documented in `sockets.py`: `platforms`, `platform_fs_slugs`, `type`, `roms_ids`, `apis`, `launchbox_remote_enabled`. Tests use `type` values `quick` and `complete`. |
| Task list | `GET /api/tasks`, `list_tasks_api_tasks_get`, `tasks.run` | `tasks` | Lists task definitions |
| Status of all tasks | `GET /api/tasks/status`, `get_tasks_status_api_tasks_status_get`, `tasks.run` | `writes`, `tasks`, and only through `romm_api_write` (`is_write` lists this path explicitly; `test_adversarial_source_semantics_require_all_gates`) | Upstream treats this GET as a state change (`docs/full-api-design.md`, README). |
| Status of one task | `GET /api/tasks/{task_id}`, `get_task_by_id_api_tasks__task_id__get`, `tasks.run` | `tasks` | The one read-only status call; needs a job ID from the scan response |
| Run a named task | `POST /api/tasks/run/{task_name}`, `run_single_task_api_tasks_run__task_name__post` | `writes`, `tasks`, `files`, `destructive` | Out of scope for #9 |

Where upstream already does the job. Scan gating exists and is deliberately broad: upstream's
`SocketAPI.send` demands `FILES` and `DESTRUCTIVE` for every scan, quick or complete, with the
comment "Complete scans can remove stale game assets; all scan modes share one safe gate"
(`test_all_scans_require_file_and_destructive_gates`). `ROMM_ALLOW_SCAN` therefore knowingly relaxes
an upstream stance, and it is safe only if the curated tool hard-codes the scan type and one
platform, and the generic `/api/tasks/scan` and socket `scan` keep their four and five gates. Upstream
evidence names only `quick` and `complete` as scan types. Whether `quick` is the "new files only"
type, whether it can flag missing ROMs as missing from disk, and the exact request body for
`POST /api/tasks/scan` are not in the fixtures; confirm against the 5.5 schema.

Recommendation for #9: use `POST /api/tasks/scan` (bearer-friendly, no session cookie, no
Socket.IO session) and require RomM 5.4 or later; refuse older versions rather than fall back to the
socket. `task_status` takes an optional job ID: with one, call `GET /api/tasks/{task_id}`; without
one, call `GET /api/tasks/status` and say in the tool description that upstream classes that GET as
state-changing, so the plan's "read only" claim holds only for the by-ID form. Decide explicitly
whether the no-argument form is allowed under `ROMM_ALLOW_SCAN` alone, with `ROMM_ALLOW_TASKS`, or
dropped.

### 4.3 Task 10: library health

| Need | Endpoint, operation ID, scope | Gates today | Notes |
|---|---|---|---|
| Unidentified ROMs | `GET /api/roms`, `get_roms_api_roms_get`, `roms.read`, with query `matched=false` (description: "Whether the rom matched at least one metadata source."), `platform_ids`, `limit`, `with_total` | none | Works today through `romm_api_read` (query pass-through). `search_roms` does not expose `matched`; a new client method in a new module is needed. Counts per platform need one call per platform (`limit=1`, read `total`) or `GET /api/stats?include_platform_stats=true` if its shape allows (`stats_api_stats_get`, unconfirmed). |
| ROMs recorded but gone from disk | same endpoint, `missing=true` | none | Param exists in the 5.3.1 fixture |
| Folders on disk | `GET /api/platforms/filesystem` | none | See 4.2 |
| Platforms RomM knows | `GET /api/platforms` | none | |
| Platforms RomM supports | `GET /api/platforms/supported`, `get_supported_platforms_endpoint_api_platforms_supported_get`, `platforms.read` | none | Candidate slugs for a binding |
| Firmware records | `GET /api/firmware`, `get_platform_firmware_api_firmware_get`, `firmware.read`, query `platform_id`, `missing` ("Whether the firmware is missing from the filesystem.") | none | See the firmware caveat below |
| Existing bindings | `GET /api/config`, `get_config_api_config_get`, no scope listed | `admin` (`catalog.py` classes everything under `/api/config`) | See below |
| The binding to add | `POST /api/config/system/platforms`, `add_platform_binding_api_config_system_platforms_post`, `platforms.write`, body `PlatformBindingPayload` | `admin`, `writes` | The tool must only print the binding, never call this |

Two scope problems:

- "Platforms missing firmware" is not something these endpoints can answer. The only firmware
  filter in the fixtures is `missing`, which means a firmware record whose file is missing from disk.
  Nothing in the fixtures says which BIOS files a platform requires. The achievable reports are
  (a) firmware records with `missing=true` and (b) platforms with no firmware record at all
  (platforms joined to `GET /api/firmware` by `platform_id`), which over-reports for platforms that
  need no BIOS. Either narrow the plan to that, with the caveat stated in the tool output, or
  confirm in the 5.5 schema that RomM exposes a required-firmware list.
- Reading `GET /api/config` for existing bindings needs `ROMM_ALLOW_ADMIN` under upstream's rules,
  but #10 says "needs no switch". Prefer deriving a bound folder from `GET /api/platforms` (a
  platform whose folder name differs from its slug) and use `/api/config` only if the 5.5 schema
  shows no other way and the tool then states the `admin` requirement. Response field names
  (`fs_slug`, folder names) are not in the fixtures.

### 4.4 Task 11: devices and saves

| Need | Endpoint, operation ID, scope | Gates today | Notes |
|---|---|---|---|
| List devices | `GET /api/devices`, `get_devices_api_devices_get`, `devices.read` | none | |
| One device | `GET /api/devices/{device_id}`, `get_device_api_devices__device_id__get`, `devices.read` | none | `device_id` is a string |
| Devices online | `GET /api/devices/online`, `get_online_devices_api_devices_online_get`, `devices.read` | none | New in 5.4 |
| Sync history | `GET /api/sync/sessions`, `get_sync_sessions_api_sync_sessions_get`, `devices.read`; query `device_id`, `limit` (default 50); `GET /api/sync/sessions/{session_id}`, `get_sync_session_api_sync_sessions__session_id__get` | none | The only recorded source for "last sync" |
| Saves for a game | `GET /api/saves`, `get_saves_api_saves_get`, `assets.read`; query `rom_id`, `rom_ids` (max 500), `platform_id`, `device_id`, `slot`; `GET /api/saves/summary`, `get_saves_summary_api_saves_summary_get` (query `rom_id`, required); `GET /api/saves/{id}`, `get_save_api_saves__id__get` (query `device_id`) | none | Saves belong to the token's user. There is no user parameter. |
| Find the game | `GET /api/roms` with `search_term` | none | `search_roms` |
| Trigger push-pull | `POST /api/sync/devices/{device_id}/push-pull`, `trigger_push_pull_api_sync_devices__device_id__push_pull_post`, `devices.write` | `writes`, `tasks` (`/push-pull` is in the `tasks` suffix list; no `files`, no `destructive`) | Summary: "Manually trigger a push-pull sync for a specific device." Response body unknown. |
| Do not use | `POST /api/sync/negotiate` (`writes`), `POST /api/sync/sessions/{session_id}/complete`, `GET /api/saves/{id}/content` | | Client-protocol or state-changing; the last one marks sync state when `device_id` is given without `optimistic=false` or when `session_id` is given (`Catalog.is_write`) |

What this means for #11:

- Reads already work with no switch through `romm_api_read` and are state-neutral as recorded
  (`/api/devices*`, `/api/sync/sessions*`, `/api/saves`, `/api/saves/summary`). The only read
  hazard upstream documents is `GET /api/saves/{id}/content`. Whether `GET /api/saves?device_id=`
  or `GET /api/saves/{id}?device_id=` touches sync state is not in the fixtures (they carry no
  descriptions); upstream does not classify them as writes. Check the 5.5 operation descriptions
  before relying on them, and pass `device_id` only if needed.
- `ROMM_ALLOW_SYNC` replaces exactly `ROMM_ALLOW_WRITES` plus `ROMM_ALLOW_TASKS` for one endpoint.
  It must not appear in `Catalog.requirements()`, or it would unlock generic
  `romm_api_write` on push-pull and, depending on implementation, other `/api/sync/*` paths.
- Pending conflicts: no endpoint in either fixture is named for conflicts. The only conflict signal
  upstream knows is the Socket.IO event `sync:conflict` (`LISTEN_EVENTS["main"]` in `sockets.py`),
  which needs `ROMM_ALLOW_REALTIME` and `ROMM_SESSION_COOKIE` and is transient. Conflicts may live
  in sync-session or save objects (unconfirmed). If the 5.5 schema has no persisted conflict field,
  drop "pending conflicts" from `devices` and `save_status`, or report it only as "see
  `sync:conflict` events".
- `sync_mode` and `push_pull` as a device property: the string `push_pull` appears in the
  fixtures only inside the endpoint path and its operation ID. `sync_mode`, `api`, and `file_transfer`
  do not appear anywhere in either fixture or in upstream's code. Confirm the device schema before
  writing "refuses a device whose sync mode is not `push_pull`".
- `save_status(game, user optional)`: the saves endpoints take no user parameter and return the
  token user's saves. Drop `user`, or accept it only when it equals the token's own user.

## 5. Findings that affect more than one issue

**F1. Hard-coded tool counts will collide.** `test_server.py` (10 and 14) and
`test_transports.py::verify` (14) hard-code totals. #6 should replace them with a set of expected
tool names derived from the registry, so #8 to #11 each add one registry line and one name and never
edit a number. Decide in #6 whether a curated tool whose switch is off is absent (upstream's
pattern for write tools, and what the README says: "registers four write tools") or present and
refusing; the plan's "the switch being off" test works either way. Recommended: absent, plus a
call-time check.

**F2. `confirm=true` against the siblings' `@tier(..., confirm=...)`.** Shared `remote.py` already
gives every tool a tier, and `costly` asks the person through an MCP elicitation, and in an app that
cannot show the prompt (today everything but the Claude Code CLI) the call is refused. #6's
`confirm=true` argument is a different mechanism: a model-supplied flag the model can set itself. If
#3 marks `romm_api_write` `costly`, every generic write from Claude Desktop and the mobile app is
refused, which breaks the stated clients. Recommendation: keep `confirm=true` as the argument #6
specifies, give the generic and curated tools `everyday` (or `read`) tiers in #3, and say in
`CLAUDE.md` that `confirm` is an argument-level guard, not a human prompt. Reserve `costly` for a
later decision.

**F3. CI `image` job breaks at #3 and moves at #4.** It runs the root `Dockerfile` with
`MCP_AUTH_TOKEN` and `MCP_ALLOWED_HOSTS` and expects HTTP 401 from `POST /mcp`. Shared `remote.py`
answers 403 for a request without an Access assertion. #3 must update the job (or #3 and #4 must be
serialized and #3 must keep CI green by editing it), and #4 moves the `Dockerfile`.

**F4. `ci.yml` is edited by #2, #3 (F3), #4 and #14 (a new workflow file).** Serialize them or
expect merge conflicts. #2, #3 and #4 already chain through "Builds on".

**F5. The `Catalog` heuristics are path-based.** `requirements()` and `is_write()` hard-code paths
(`/api/tasks/status`, `/push-pull` suffix, `/api/tasks/scan`, the `/api/config` prefix). #14's drift
check should assert `Catalog.requirements()` for each endpoint a curated tool depends on (for
example, that `POST /api/tasks/scan` still needs the four gates), not only that the endpoint exists.

**F6. Where `confirm` can live without rewriting upstream tests.** Several upstream tests call
`FullAPI.call(..., write=True)` on destructive operations and expect success
(`test_api.py::test_json_delete_body_and_empty_success_unverified`,
`test_webdav.py::test_supplemented_catalog_dispatches_each_hidden_dav_method` for PUT, DELETE,
MOVE). Adding a required `confirm` inside `FullAPI.call` would force editing them. Enforce it in the
`romm_api_write` tool in `server.py` (look up `catalog.get(operation_id)` and `requirements()`) and
for the socket `scan` send in the `romm_socket` tool, and leave `FullAPI` and `SocketAPI` as they
are. New tests cover the tool layer.

**F7. Upstream details worth the security review (#16).** One unreferenced task: `sockets.py`
schedules `asyncio.create_task(self.close(identifier))` from `call_later` with no stored reference,
which is the garbage-collection hazard shared `tasks.py` (`spawn_task`) exists for; switching to it
is a one-line change but edits an upstream file, so decide in #2 or #16 and note it. All MCP callers
share one RomM identity (README says so); with Access in front, that is a multi-person gateway on
one token, which matters for per-user curation (4.1). `romm_api_read` and compact reads return
RomM-authored text unfiltered (the server instructions call it untrusted data). `Settings.from_env`
raises a bare `ValueError` on a non-integer `ROMM_MAX_TRANSFER_BYTES`. `/healthz` is unauthenticated
by design.

**F8. Type checking.** `uv run --with mypy mypy src/romm_mcp` with default settings reports four
errors in three files: `artifacts.py:30` (`BufferedReader` argument type), `sockets.py:14` (no stubs
for `socketio`), `sockets.py:390` (`events` needs an annotation), `api.py:13` (no stubs for
`jsonschema`; `types-jsonschema` exists). Bodies of untyped functions are not checked by default.
Passing needs two ignores for missing stubs plus two small edits in upstream files. Recommendation
for #2: add `mypy`, `types-jsonschema`, and an override ignoring `socketio` stubs, and either fix the
two lines (small, but touches upstream) or scope mypy to new and shared modules first and widen it
later. The siblings' mypy settings were not compared here.

**F9. Version and packaging details that break quietly.** `release.yml` reads
`pyproject.toml["project"]["version"]` statically; a dynamic version (as in the siblings'
`setuptools` setup) breaks its tag check unless updated in the same pull request. Renaming the
distribution requires `uv lock` or `uv sync --locked` fails. `Dockerfile`, the CI image tag
`romm-mcp:ci`, `org.opencontainers.image.source` (upstream's URL), and README commands all name
`romm-mcp`.

## 6. Design guidance for #6 (derived from the code)

- Do not add `scan` or `sync` to `Catalog.requirements()`. The narrow switches should be
  `Settings` fields checked only by the curated tools, which call `RomMClient`-style methods
  directly (as the compact tools do). Then, by construction, nothing generic is unlocked, and
  `romm_api_list` keeps reporting the upstream switches. Add a test that, with only `ROMM_ALLOW_SCAN`
  or only `ROMM_ALLOW_SYNC` on, `romm_api_write` on `/api/tasks/scan` and on the push-pull endpoint
  is still refused, and that `romm_socket` `scan` is still refused.
- The destructive set for `confirm`: any operation whose `requirements()` includes `destructive`
  (generic), and the socket `scan` send. Membership removal in a collection is not destructive in
  upstream's model (`writes` only; README: "Removing collection membership requires writes") and
  should not need `confirm`. `update_collection_roms` carries `destructive_hint=True` as an MCP
  annotation, which is separate from the switch.
- Registry entries: tool name, module, required switch, one line each. The tool-name test should
  compare the registry's names with `list_tools()` for both switch states.
- Curated tools list before generic ones by registering them before `romm_api_*`. The existing
  compact tools register first today; decide whether they stay ahead of curated ones (they are also
  curated in spirit) and say so in the registry's docstring.

## Not verifiable from the fixtures

Confirm each against a RomM 5.5 OpenAPI document (Task 7) before the issue that depends on it. None
of these appear in `romm-5.3.1-operations.json` or `romm-5.4.0-routes.json`.

1. Response schemas for every endpoint in section 4 (no responses are recorded anywhere).
2. Request body of `POST /api/tasks/scan`; which scan types exist and which one scans only new
   files; whether any scan type flags ROMs as missing from disk (#9).
3. Whether a single token may modify another user's collection; an owner field on collections;
   whether `GET /api/users` needs more than `users.read` (#8).
4. Device schema: `sync_mode`, its values (`api`, `file_transfer`, `push_pull` are the plan's words),
   last-sync time, name field; push-pull response body (#11).
5. Any persisted conflict state, and where it lives (#11).
6. Whether `GET /api/saves` and `GET /api/saves/{id}` with `device_id` change sync state (#11).
7. Any endpoint listing required firmware per platform; `fs_slug` fields on platforms and the
   filesystem-platforms response; the shape of `/api/stats` (#10).
8. That 5.5 keeps every operation ID, path, and parameter named here (the 5.4 fixture lists no
   parameters, so even 5.4 parameters are inferred from 5.3.1).

## 7. Recommended edits per issue

Paste each block into the issue body. "Add" extends the issue, "Change" replaces a sentence,
"Drop" removes scope, "Confirm" is an open question the issue's worker must resolve or report.

### #2 scaffold, packaging, and shared conventions

- Add: replace the hard-coded `version="0.3.0"` in `create_server` (`src/romm_mcp/server.py`) with
  `romm_mcp.__version__`, and put the version in `src/romm_mcp/__init__.py` (the file is empty today).
  Keep `pyproject.toml` version static, or, if it becomes dynamic, update the tag check in
  `release.yml` in the same pull request (it reads `project.version` with `tomllib`).
- Add: after renaming the distribution to `mcp-server-romm`, run `uv lock`; `uv sync --locked`
  fails otherwise. Add the `mcp-server-romm` console script (`romm_mcp.cli:main`) next to the old
  `romm-mcp` one (one line); add `__main__.py` (there is none: `python -m romm_mcp` fails today).
  Keep `server.main` working, because `tests/test_transports.py` launches `-m romm_mcp.server`.
- Add: `pyjwt[crypto]` as an explicit dependency (needed by shared `remote.py`; present only
  transitively today). The shared module's `mcp` imports already resolve under `mcp==2.3.0`.
- Add: mypy with `types-jsonschema` and an override for `socketio` stubs. Default-config mypy on
  upstream reports four errors (`artifacts.py:30`, `sockets.py:14`, `sockets.py:390`, `api.py:13`);
  fix the two small ones or scope mypy to new and shared modules and say which.
- Add: keep `ci.yml`'s SHA-pinned actions and the `verify` (3.12 and 3.14) and `image` jobs; add
  `audit`, `shared-drift`, and the mypy step. State whether `renovate.json` is removed when
  `dependabot.yml` is added.
- Add to `CLAUDE.md`: the registry rule from #6 (one line per tool, one README row, one CHANGELOG
  bullet, one registry test name), and that `confirm=true` is an argument guard.
- Change: "Exclude what is not used" is easy for `tasks.py` only if `sockets.py` stays untouched;
  say whether `sockets.py` adopts `spawn_task` (it schedules an unreferenced
  `asyncio.create_task` at `sockets.py:296`) or the exclusion stands.
- Confirm: the siblings' mypy and privacy-check settings (the audit did not compare them).

### #3 Streamable HTTP behind Cloudflare Access

- Change: "Decide static bearer" becomes a recommendation: remove `BearerGuard`, `MCP_AUTH_TOKEN`,
  and `create_http_app`'s bearer branch. Shared `remote.py` has `--insecure-no-auth` for loopback
  tests and refuses forwarded requests without Access, which is the safe replacement. Document the
  removal in the README and CHANGELOG.
- Add: rewrite, do not delete, `tests/test_server.py::test_http_fails_closed_without_auth`,
  `test_http_health_auth_and_origin`, and `tests/test_transports.py::test_streamable_http` (they
  encode the bearer, `/mcp`, and `/healthz` behavior). Keep stdio coverage in `test_stdio`.
- Add: update the CI `image` job's check (`POST /mcp` returns 401, `MCP_AUTH_TOKEN`,
  `MCP_ALLOWED_HOSTS`, port 8080) in the same pull request, or CI goes red when this lands.
- Add: tiers for all current tools: `list_platforms`, `search_roms`, `get_rom`, `list_collections`,
  `get_collection`, `romm_api_list`, `romm_api_describe`, `romm_api_read` are `read`;
  `create_collection`, `update_collection_roms`, `update_rom_progress`, `romm_api_write`,
  `romm_artifact`, `romm_socket` are `everyday`. Do not use `costly` (shared `remote.py` refuses a
  `costly` call from any client that cannot show an elicitation prompt, which is every Claude app but
  the CLI; see F2). `romm_artifact` and `romm_socket` mix reads and writes under one name, so
  `everyday` is the honest tier.
- Add: upstream's default CLI is `--transport http --host --port` with `MCP_TRANSPORT`, `MCP_HOST`,
  `MCP_PORT`, and `MCP_ALLOWED_HOSTS`/`MCP_ALLOWED_ORIGINS`. Say which are kept (recommended:
  none; the shared `--http`, `MCP_HTTP_*`, and `MCP_PUBLIC_HOSTS` replace them) so #4's
  `env.example` is correct.

### #4 deploy layout

- Add: the root `Dockerfile` currently sets `ENTRYPOINT ["romm-mcp"]` and `CMD ... --host 0.0.0.0
  --port 8080`; the moved file must use `python -m romm_mcp`, port 8719, and the shared flags from
  #3. Upstream's `org.opencontainers.image.source` label points at the upstream repository; change it.
- Add: update `.github/workflows/ci.yml` `image` job paths and tag for the moved Dockerfile, and
  `release.yml` if it builds the root Dockerfile (it does: `context: .`).
- Add: `env.example` must list the seven upstream `ROMM_ALLOW_*` switches, `ROMM_USERNAME`,
  `ROMM_PASSWORD`, `ROMM_SESSION_COOKIE`, `ROMM_DEVICE_TOKEN`, `ROMM_TRANSFER_DIRECTORY`,
  `ROMM_MAX_TRANSFER_BYTES`, plus `ROMM_ALLOW_SCAN` and `ROMM_ALLOW_SYNC` after #6, all with
  safe placeholders and every switch `false`. Say in the file that `ROMM_TRANSFER_DIRECTORY` needs
  an existing, writable directory (upstream's artifact store fails at startup otherwise; the
  `/var/lib/mcp-server-romm` layout should supply one).

### #5 token files and redaction

- Add: `create_server` raises `ValueError` when `ROMM_URL` or `ROMM_TOKEN` is empty, so file
  resolution must happen inside `Settings.from_env` before that check; `Settings.from_env` is the
  single place all secrets enter.
- Add: today nothing redacts `romm_api_read` or compact tool output; only Socket.IO events are
  redacted (`SocketAPI._safe`). Redaction must wrap `bounded()` results and the compact tools'
  returns, including `ToolError` text. Do not rely on the `field(repr=False)` fields alone.
- Add: the no-token-parameter test should assert over `list_tools()` for every tool including
  curated ones from #8 to #11, and should name and allow the legitimate non-secret parameters
  (`ROMM_DEVICE_TOKEN` is read from the environment only; `APIRequest.auth_mode` is a mode, not a
  credential).
- Add: README scope text. Upstream already documents compact-read scopes (`me.read`, `roms.read`,
  `platforms.read`, `collections.read`, `roms.user.read`) and writes (`collections.write`,
  `roms.user.write`). From the 5.4 fixture, the new curated tools need: `tasks.run` and
  `platforms.read` (scan, task status), `devices.read` and `assets.read` (devices, saves),
  `devices.write` (push-pull), `firmware.read` (health), `users.read` (only if user lookup is used).

### #6 narrow switches, confirm, registry

- Change: implement `ROMM_ALLOW_SCAN` and `ROMM_ALLOW_SYNC` as `Settings` fields checked only by
  the curated tools; do not add them to `Catalog.requirements()` (section 6). Remove
  `catalog.py` and `api.py` from the "Edits" list unless `confirm` needs them; recommended
  placement is the `romm_api_write` and `romm_socket` tool bodies in `server.py` (F6).
- Add: `confirm` applies to any generic operation with `destructive` in `Catalog.requirements()`,
  to the socket `scan` send, and to no curated tool in #8 to #11 (membership removal needs `writes`
  only; scan is hard-coded quick and one platform; push-pull is not destructive). If a worker
  disagrees, say so in the PR.
- Add: replace the hard-coded `len(tools) == 10` and `== 14` in `tests/test_server.py` and
  `tests/test_transports.py` with registry-derived expectations so #8 to #11 each add one line and
  never edit a number (F1).
- Add: decide whether a curated tool with its switch off is absent or present and refusing;
  recommended absent (upstream's pattern), with a call-time check as well.
- Add tests: with only `ROMM_ALLOW_SCAN=true`, `romm_api_write` on `start_scan_api_tasks_scan_post`
  and the socket `scan` send are refused; with only `ROMM_ALLOW_SYNC=true`,
  `romm_api_write` on `trigger_push_pull_api_sync_devices__device_id__push_pull_post` is refused.
- Add: README switch table gains two rows (`ROMM_ALLOW_SCAN`, `ROMM_ALLOW_SYNC`); upstream's
  seven keep their rows and meaning.

### #7 RomM 5.5 schema fixture

- Change: record the full OpenAPI document (including `components.schemas`), not a route
  inventory. Upstream's 5.4 fixture lacks parameters and bodies and its 5.3.1 fixture lacks
  responses; #8 to #11 need response schemas.
- Add: a small test helper that builds a minimal valid example body for a named schema from the
  recorded document, used by #8 to #11 to produce mock responses that validate. Record sample
  `info.version`, and keep names and values generic.
- Add: `tests/test_compat55.py` should repeat `test_compat54.py`'s checks (every operation
  describable and enabled with all switches on, counts pinned) and add assertions that the
  endpoints listed in `docs/UPSTREAM-AUDIT.md` section 4 exist, with the parameters named there.
- Add: say in the fixtures README which items in section "Not verifiable from the fixtures" the 5.5
  document answered, with schema names, so #8 to #11 can cite them.
- Add: "Runs after: none" is misleading for #8 to #11. They cannot start without this fixture.

### #8 curated collection tools

- Change: "Thin wrappers over upstream's verified membership write" is right. Reuse
  `RomMClient.update_collection_roms` (one call per batch of at most 100 ROM IDs; it already
  dedupes and reads back) rather than writing a new membership call.
- Add: take your own `GET /api/collections/{id}` read before the write to compute "already present";
  `update_collection_roms` discards its prior read. Put this in `curated/collections.py`; do not
  edit `client.py`.
- Add: name resolution may reuse `list_collections` but must prefer an exact case-insensitive
  match and refuse when several remain, naming each candidate with its ID. Refuse smart and
  virtual collections (`/api/collections/smart`, `/api/collections/virtual` are separate ID spaces).
- Add: game queries resolve through `search_roms`; ask for candidates, not the first page. Cap the
  resolved set (suggest 100, upstream's per-call limit) and refuse larger ones with the count.
- Change: `collections_for_user`: RomM's collection list has no user filter; filter on the
  `user_id` field client-side. Resolving a user needs `GET /api/users`, which upstream gates behind
  `ROMM_ALLOW_ADMIN` and needs `users.read` plus an administrator. Either require
  `ROMM_ALLOW_ADMIN` for the user lookup, or match an owner field if the 5.5 schema has one.
  Return only ID and username, never email.
- Confirm (blocks the headline use case): can the configured token modify a collection it does not
  own? Upstream's client hints at an ownership check (403 "collection ownership"). If not, state
  in the README that collection writes apply to the token owner's collections, and reduce
  `collections_for_user` to the token's own collections plus public ones.
- Drop: nothing else. Do not add a switch; `ROMM_ALLOW_WRITES` only, and no `confirm` (membership
  removal is not destructive upstream).

### #9 scan_platform and task_status

- Change: build `scan_platform` on `POST /api/tasks/scan` (`start_scan_api_tasks_scan_post`, scope
  `tasks.run`), not on the Socket.IO `scan` event, because the socket needs `ROMM_SESSION_COOKIE` and
  `ROMM_ALLOW_REALTIME`. The REST route exists in RomM 5.4 and later only; refuse on older versions.
- Add: the generic path keeps its four gates (`writes`, `tasks`, `files`, `destructive`) and upstream
  deliberately applies `files` and `destructive` to every scan type. `ROMM_ALLOW_SCAN` relaxes that
  for the curated tool only; hard-code the scan type to the quick value and the platform list to one
  ID, with no parameter that can change either. Test that the request body names one platform and the
  quick type, and that the generic call is still refused with only `ROMM_ALLOW_SCAN`.
- Add: platform resolution through `GET /api/platforms` (reuse `list_platforms` data); to scan a
  folder with no platform yet, `GET /api/platforms/filesystem` (confirm shape). Refuse zero or several.
- Change: `task_status` "read only": `GET /api/tasks/{task_id}` is read only (gate `tasks`);
  `GET /api/tasks/status` is classed by upstream as state-changing (gates `writes` and `tasks`,
  `romm_api_write` only). Give `task_status` an optional job ID; the by-ID form is the read-only one.
  Decide, and document, what the no-argument form requires.
- Confirm: the 5.5 request body for `POST /api/tasks/scan`; the set of scan type values and which
  scans only new files; whether the quick type can mark ROMs missing from disk; the response shape
  (job ID field name).

### #10 library_health

- Change: "needs no switch" holds for unidentified ROMs, folders, and firmware records; it does not
  hold for reading `GET /api/config`, which upstream gates behind `ROMM_ALLOW_ADMIN`. Avoid that
  endpoint (derive bound folders from `GET /api/platforms`), or state the requirement.
- Change: unidentified ROMs: `GET /api/roms` with `matched=false` (and `missing=true` for ROMs gone
  from disk), `platform_ids`, `limit`, `with_total`; read `total` for per-platform counts (one call
  per platform with `limit=1`, bounded by platform count). `search_roms` does not expose `matched`,
  so add a method in the new module.
- Change: folders not matched: join `GET /api/platforms/filesystem` with `GET /api/platforms` and
  `GET /api/platforms/supported`, and print the suggested `config.yml` binding as text. The tool
  must never call `POST /api/config/system/platforms` (`admin` plus `writes`).
- Change: "platforms missing firmware" cannot be derived from the 5.3.1 or 5.4 inventories: the
  firmware filter `missing` means "firmware record missing from disk". Narrow it to
  (a) `GET /api/firmware?missing=true` and (b) platforms with no firmware record, with the caveat
  stated in the output. If the 5.5 schema has a required-firmware list, use it instead.
- Add: bounded output (cap lists, return counts and a `truncated` flag), consistent with
  `models.page()`.

### #11 devices, save_status, device_sync

- Change: `devices` reads `GET /api/devices` (`get_devices_api_devices_get`) and
  `GET /api/devices/online` (5.4 and later), plus `GET /api/sync/sessions?device_id=...&limit=...`
  for last sync. All need no switch today.
- Drop: the `user` parameter of `save_status`. The saves endpoints take no user parameter and return
  the token user's saves. Accept it only if it equals the token's own user.
- Confirm (blocks "pending conflicts" in `devices` and `save_status`): no endpoint or field in the
  fixtures is named for conflicts. The only known signal is the transient `sync:conflict` Socket.IO
  event. If the 5.5 schema has no persisted conflict state, drop conflicts from both tools.
- Confirm: the device schema fields for sync mode and its values, last sync, and name; whether
  `GET /api/saves` and `GET /api/saves/{id}` with `device_id` change sync state (the fixtures have no
  descriptions, and upstream classes only `GET /api/saves/{id}/content` as state-changing). Never call
  `/api/saves/{id}/content`, `/api/sync/negotiate`, or `/api/sync/sessions/{id}/complete` from the
  read tools.
- Add: `device_sync` calls `GET /api/devices/{device_id}` first to check the mode, then
  `POST /api/sync/devices/{device_id}/push-pull`. Today that endpoint needs `ROMM_ALLOW_WRITES` and
  `ROMM_ALLOW_TASKS` on the generic path; `ROMM_ALLOW_SYNC` replaces both for the curated tool only.
  `device_id` is a string.
- Add: report what RomM answered (status, body fields) and, per the issue, never claim completion;
  suggest `GET /api/sync/sessions?device_id=...` to check afterwards.

### #12 server instructions and routing

- Add: the instructions today are one sentence at `MCPServer(... instructions=...)` in
  `server.py` (search before fetching, follow `next_offset`, untrusted text, writes affect the
  configured user). Keep those sentences and add the routing text after them.
- Add: tool order in `list_tools()` is registration order, so "curated before generic" is satisfied
  by registering curated tools before `romm_api_*`. Pin it with a test that compares the index of
  the first `romm_api_*` tool with every curated name. Say whether upstream's compact tools
  (`search_roms` and friends) count as curated; recommended yes.
- Add: tool descriptions are the functions' docstrings; the generic tools' docstrings should gain a
  one-line "fallback when no curated tool fits".
- Note: README "Works with" belongs next to the README rewrite from #2.

### #13 routing eval cases (mcp-server-shared)

- Add: the snapshot comes from the merged tool list, which is not final until #8 to #12 merge. Say
  so in "Runs after".
- No upstream coverage to reuse.

### #14 drift check

- Change: key the endpoint manifest on `(method, path)` and parameter names, not on operation IDs;
  they are FastAPI-generated (for example `add_roms_to_collection_api_collections__id__roms_post`)
  and change when a function is renamed.
- Add: the manifest test should also assert `Catalog.requirements()` for each endpoint a curated
  tool uses, so a change in upstream's path-based gating (F5) fails CI, not just a removed route.
- Add: upstream's 5.4 fixture has no parameters, so parameter checks need #7's document.
- Add: upstream has no scheduled job and no live test; nothing to preserve.

### #15 sync on game stopped

- Add: RomM has its own activity endpoints (`POST` and `DELETE /api/activity/heartbeat`, "Immediately
  clear an active session for a device (e.g. on graceful exit)") and the `devices` Socket.IO service.
  Neither triggers a sync; mention them in the comparison so they are not rediscovered.
- Add: an Access service token cannot use `costly` and defaults to the `read` and `power-off`
  tiers (`MCP_AUTOMATION_TIERS`). `device_sync` would be `everyday` (F2), so the automation path
  needs `MCP_AUTOMATION_TIERS` to include `everyday`, which also lets that token call the other
  `everyday` tools (collection writes, scan). Weigh that in the decision; one mitigation is the
  `ROMM_ALLOW_SCAN` and `ROMM_ALLOW_SYNC` switches, which can stay off on the deployment that does
  not need them.
- No code exists upstream to reuse; no `aiomqtt` dependency.

### #16 security review and deploy checklist

- Add: carry the upstream findings in F7 (unreferenced `create_task` in `sockets.py:296`, one shared
  RomM identity behind multi-person Access, unfiltered RomM text, unvalidated integer env) and
  F2 (`confirm` is an argument guard, not a human prompt).
- Add: the review should check that no curated tool bypasses a gate that the generic path enforces
  (the compact tools skip `Catalog` by design; each curated tool is a new such bypass), and that
  `GET /api/users` and `GET /api/config` reads stay gated or return minimal fields.
- Add: deploy checklist must state which `ROMM_ALLOW_*` switches stay false by default (all nine)
  and `ROMM_TRANSFER_DIRECTORY` and `ROMM_MAX_TRANSFER_BYTES` for artifact storage.
