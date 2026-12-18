# mcp-server-romm

An [MCP](https://modelcontextprotocol.io) server for a self-hosted [RomM](https://github.com/rommapp/romm)
library: find platforms and games, read and curate collections, track play progress, and reach the
rest of RomM's API, from Claude Code, Claude Desktop, or any MCP client. It runs locally over
**stdio** or as an authenticated **Streamable HTTP** service. It covers the complete OpenAPI HTTP
surface of RomM **5.3.1, 5.4.0, and 5.5.2**, plus the hidden **5.4 WebDAV routes** and **13 callable
Socket.IO events**, with explicit operator switches for writes, files, administration,
authentication, tasks, and realtime connections. All switches default to **false**.

It is built on [romm-mcp](https://github.com/sharkusmanch/romm-mcp) by its contributors (MIT),
imported with its full history so upstream fixes can be merged later; see [Upstream](#upstream).
It is also a sibling of [mcp-server-misterfpga](https://github.com/SDNick484/mcp-server-misterfpga)
and [mcp-server-batocera](https://github.com/SDNick484/mcp-server-batocera), with the same
conventions, sharing code with them through
[mcp-server-shared](https://github.com/SDNick484/mcp-server-shared).

**Status:** not yet published to PyPI. Tested against recorded RomM 5.3.1, 5.4.0, and 5.5.2 schemas
(5.5.2 as its full OpenAPI document) and fake servers, not a live instance. HTTP still uses upstream's static bearer token; the siblings'
Cloudflare Access transport is planned.

## Install

Python 3.12 or newer and [uv](https://docs.astral.sh/uv/):

```sh
git clone https://github.com/SDNick484/mcp-server-romm.git && cd mcp-server-romm
uv sync --locked --no-dev
export ROMM_URL=https://romm.example.com
export ROMM_TOKEN=YOUR_ROMM_CLIENT_TOKEN
uv run --no-sync mcp-server-romm --version
```

`mcp-server-romm` with no command is `mcp-server-romm serve` (stdio); `python -m romm_mcp` runs
the same command line, and upstream's `romm-mcp` command still works. To enable compact
mutations, add `ROMM_ALLOW_WRITES=true`. Enable additional category switches only for the
operations you intend to use ([Environment and authorization](#environment-and-authorization)).

## Use it from Claude

```sh
claude mcp add romm -e ROMM_URL=https://romm.example.com -e ROMM_TOKEN=YOUR_ROMM_CLIENT_TOKEN \
  -- /path/to/mcp-server-romm/.venv/bin/mcp-server-romm serve      # Claude Code, stdio
```

For Claude Desktop, add it to `claude_desktop_config.json` under `mcpServers` with the same
command and environment. Credentials belong in a secret manager or protected environment, never
in committed client configuration.

For upstream's HTTP mode, Claude Code supports a project-local HTTP server with a `headersHelper`
returning an Authorization JSON object; Codex supports project `.codex/config.toml` with
`http_headers_helper`. Use a helper reading a protected token file, or the clients'
environment-backed header options. See [Claude MCP configuration](https://code.claude.com/docs/en/mcp)
and [Codex MCP configuration](https://learn.chatgpt.com/docs/extend/mcp?surface=cli).

## Tools

The server advertises **10 tools by default**, or **14 with writes enabled**.
HTTP operations are discovered on demand from the configured RomM OpenAPI schema,
so hundreds of endpoint schemas do not inflate every MCP tool listing.

| Tool | Purpose |
|---|---|
| `list_platforms` | Find platform IDs and library counts |
| `search_roms` | Search title, platform, collection, and RetroAchievements availability |
| `get_rom` | Bounded synopsis; opt into metadata, files, or personal progress |
| `list_collections` | Find regular collections by name |
| `get_collection` | Collection details and paginated contents |
| `create_collection` | Create a private collection, verified by readback; requires writes |
| `update_collection_roms` | Atomically add/remove membership, verified by readback; requires writes |
| `update_rom_progress` | Change supplied progress fields, verified by readback; requires writes |
| `romm_api_list` | Search all HTTP operations, scopes, required switches, and enabled status |
| `romm_api_describe` | Inspect one operation and resolve component schemas on demand |
| `romm_api_read` | Invoke an enabled HTTP read by its discovered operation ID |
| `romm_api_write` | Invoke an enabled HTTP operation that changes state; requires writes |
| `romm_artifact` | Stage uploads or retrieve downloads using bounded temporary handles |
| `romm_socket` | Discover, open, send, listen, and close main/netplay/device Socket.IO sessions |

Disabled operations remain discoverable. Start with `romm_api_list`, then
`romm_api_describe`, then call the appropriate read/write tool using the returned
`operation_id`. Requests support `path`, `query` (including repeated values), declared
`headers`, JSON `body`, `form`, multipart `files`, `raw_artifact_id`, or DAV `xml_body`. Known gaps in
RomM's upload schemas have explicit corrections in operation descriptions. Callers
cannot supply arbitrary destinations, URL paths, or upstream authorization headers.

For example, `romm_api_read` can retrieve a ROM through the generic interface:

```json
{
  "operation_id": "get_rom_simple_api_roms__id__simple_get",
  "request": {"path": {"id": 123}, "response_pointer": "/name"}
}
```

All clients share the configured RomM identity, artifacts, and sessions. This is a
single-user gateway. API coverage does not grant missing upstream permissions or
replace external provider, emulator, browser-login, or streaming prerequisites.

## Environment and authorization

| Variable | Default | Effect |
|---|---|---|
| `ROMM_URL` | Required | RomM base URL without `/api`; use its nginx front door for file downloads |
| `ROMM_TOKEN` | Required | Upstream RomM bearer/client token |
| `ROMM_ALLOW_WRITES` | `false` | Master switch for state changes; registers four write tools |
| `ROMM_ALLOW_DESTRUCTIVE` | `false` | Deletions, replacement-capable uploads, regeneration, and destructive task paths |
| `ROMM_ALLOW_ADMIN` | `false` | Administrative configuration, users, permissions, logs, and management endpoints |
| `ROMM_ALLOW_AUTH` | `false` | Authentication/token workflows and nondefault HTTP authentication modes |
| `ROMM_ALLOW_FILES` | `false` | Binary transfers and file-affecting operations; permits artifact read/delete |
| `ROMM_ALLOW_TASKS` | `false` | Task endpoints, exports, streaming mutations, refresh/redownload actions, and socket sends |
| `ROMM_ALLOW_REALTIME` | `false` | Main/netplay/device Socket.IO connections |
| `ROMM_USERNAME`, `ROMM_PASSWORD` | Empty | Optional configured credentials for HTTP `auth_mode=basic` |
| `ROMM_SESSION_COOKIE` | Empty | Value only of the `romm_session` browser cookie, required for main Socket.IO and authenticated 5.4 netplay |
| `ROMM_DEVICE_TOKEN` | Empty | Separate device-bound client token for `/devices` Socket.IO and HTTP `auth_mode=device` |
| `ROMM_TOKEN_FILE`, `ROMM_PASSWORD_FILE`, `ROMM_SESSION_COOKIE_FILE`, `ROMM_DEVICE_TOKEN_FILE`, `MCP_AUTH_TOKEN_FILE` | Empty | Path to a file holding that secret, instead of the variable; see [Secrets](#secrets) |
| `ROMM_TRANSFER_DIRECTORY` | System temporary directory | Existing parent for private temporary artifact storage |
| `ROMM_MAX_TRANSFER_BYTES` | `67108864` | Aggregate artifact storage cap in bytes, across all clients |

Switches are **additive**, checked on every invocation, and enabled by the value
`true` (case-insensitive). For example, a replacement-capable upload needs writes,
files, and destructive access; administrative mutation also needs admin access.
The operation catalog reports the required switches. Token scopes and the upstream
user's role remain separate requirements; a switch cannot override a RomM denial.

Read-only mode means upstream mutations are blocked, not that every GET is safe.
RomM's OpenID GETs, memory-card version listing, and task-status GET change state.
Reading save content also changes sync state when `session_id` is supplied, or when
`device_id` is supplied without `optimistic=false`. These calls require
`romm_api_write` and the applicable switches. Some file, admin, and auth reads need
their category switch even without writes enabled. Artifact creation/append requires
both files and writes; deleting a local artifact requires only files.

Create a scoped RomM client token as the user whose library state you want to manage.
The compact read tools need `me.read`, `roms.read`, `platforms.read`,
`collections.read`, and `roms.user.read`; compact writes additionally need
`collections.write` and `roms.user.write`. The bootstrap identity needs `me.write`
to create a client token; notification writes in 5.4 also need `me.write`. For other HTTP endpoints,
use the scopes returned by discovery and grant only the capabilities you enable.
Service accounts have their own collections and progress.

HTTP defaults to bearer authentication. With auth enabled, a request may choose
`auth_mode=basic`, `session`, `device`, or `none`. Basic mode uses configured credentials.
Device mode uses only `ROMM_DEVICE_TOKEN`, cannot mix with an auth session, and
is required for install claim/report when the main token is not device-bound.
Use `auth_session="new"` to start an isolated cookie jar and reuse the returned
opaque handle for a multi-step login flow; `session` mode requires such a handle.
At most eight HTTP auth sessions are retained, expiring after ten minutes of
inactivity. `ROMM_SESSION_COOKIE` is for main/netplay Socket.IO, not an implicit HTTP cookie.
Credentials belong in a secret manager or protected environment, never committed
client configuration. Treat auth endpoint outputs as sensitive.

## Bounded responses and files

Compact searches default to 20 results (maximum 100). Follow `next_offset` until
null; `get_collection` uses `roms.next_offset`. Platform and collection filtering
is local because those upstream endpoints return full arrays. Search suppresses
RomM's full-library character, filter, and ROM-ID indexes. Compact synopses cap at
1,500 characters and optional file lists at 50 entries; `truncated_fields` reports
those limits. Summary names cap at 200 characters, regions/languages at ten values.

Generic responses support JSON Pointer selection with `response_pointer` and local
`offset`/`limit` pagination. Follow `next_offset` and inspect truncation markers;
select a nested field when its value was omitted. Local response pagination does
not advance the upstream query: use RomM's declared query pagination to retrieve
additional server-side pages. Non-download HTTP responses and OpenAPI loading are
bounded at 16 MiB. Only the OpenAPI schema is cached for the process.

For uploads, create an artifact with `romm_artifact`, then append strict base64
chunks of at most **32,768 decoded bytes**, supplying the exact current byte offset.
Stale offsets reject retries. Pass its handle in a multipart `files` entry
(`field`, `artifact_id`, `filename`, optional `content_type`) or the ROM chunk
endpoint's `raw_artifact_id`. For downloads, set `request.download=true`, then
read the returned artifact in chunks; reads default to 4,096 bytes, maximum 32,768.

Artifacts use opaque handles, never caller-chosen filesystem paths. At most
**16 artifacts** share the configured byte cap (default **64 MiB**). They expire
**3,600 seconds after creation**; this TTL has no environment setting. Expiry is
checked on operations, and shutdown cleans storage. Open uploads keep their quota
and artifact slot until their last read handle closes, and cannot be appended or
deleted while in use. Failed writes retain reserved capacity until cleanup succeeds.
Delete artifacts when finished; failed streamed downloads are cleaned up. Size the
container's temporary filesystem to accommodate the configured transfer cap.

## Realtime API

`romm_socket(action="catalog")` describes all 13 callable main/netplay events and
captured response events without opening a connection. Use `open`, then `send` and
`listen` with the same session handle, then `close`. Opening requires realtime;
sending additionally requires writes and tasks. Starting a scan also requires files
and destructive access. Capturing `logs:entry` needs admin.

Main events cover scan start/stop and activity start/heartbeat/stop. Netplay events
cover room open/join/leave, WebRTC signaling/error, data messages, snapshots, and
inputs. Main Socket.IO and authenticated 5.4 netplay require `ROMM_SESSION_COOKIE`.
Hosting needs a valid ROM ID in `extra.game_id`; passwords belong in top-level
`password`. Legacy `extra.room_password` is rejected to prevent silently creating
an unprotected room. Password hosting targets RomM 5.4; do not use it on 5.3.
Guest password joins can omit the cookie. Main sessions also capture notification,
activity refresh, and install updates. `service="devices"` listens on `/devices`
using only `ROMM_DEVICE_TOKEN`, without the general bearer or session cookie;
it captures install queue/cancellation events and accepts no send events.
Binary event values use
`{"$binary_base64":"..."}` within the payload limit.

There are at most four sessions, each lasting 300 seconds, with bounded queues of
20 events, 16 KiB JSON payload limits, and listen waits of at most ten seconds.
Truncation is explicit. Disconnect clears activity and leaves netplay rooms;
background scans continue. A successful send confirms transport acceptance only;
inspect received events and HTTP state to verify its effects.

## RomM 5.4 HTTP behavior

New REST endpoints are discovered from the running server; restart MCP after an
upstream upgrade to refresh its cached schema. Device install mutations require
tasks and files. Scans require tasks, files, and destructive access. Save/state
file renames require files. Audit history and notification-channel mutations
require admin: an administrator-owned token can otherwise reach broader data or
private-network notification destinations despite narrow declared scopes.
Sending a notification to explicit recipients also requires admin.

A ROM download GET with `query.format` can start a background conversion and must
use `romm_api_write` with writes, tasks, and files enabled. HTTP 202 returns a
pending result and `retry-after`, without a download artifact or automatic retry.
Check status and retry deliberately; a subsequent completed download yields an artifact.

The synthetic `romm_webdav_*` operations expose `/api/sync/retroarch/` on 5.4+.
Supply a relative `path.file_path` (empty for root), with literal slash-separated
segments. Encoded traversal, URL destinations, and caller authorization headers
are rejected. PUT uses `raw_artifact_id`; PROPFIND and LOCK may use a bounded
`xml_body`. XML responses use normal bounded text output or download artifacts.
All DAV operations require files; GET/HEAD also require writes because upstream
can update device/asset records. PUT, DELETE and MOVE require destructive access.
**RomM 5.4 implements MOVE as deletion and ignores Destination**: it is not a rename.
ROM-library GET redirects are returned without following them; use the regular
ROM content endpoint to retrieve those bytes. Upstream user roles and scopes still apply.

## Writes and errors

The three compact mutation tools independently read back their writes. Membership
changes use atomic endpoints and preserve other members; progress changes include
only supplied fields. Progress statuses are `incomplete`, `finished`,
`completed_100`, `retired`, or `never_playing`; `backlogged` and `now_playing` are
separate flags. `status: null` clears status. Ratings/difficulty range 0 to 10;
completion ranges 0 to 100. Private collection names are checked per owner to reduce
accidental duplicates.

Removing collection membership requires writes; deleting the collection itself also
requires destructive access. Generic tools return structured MCP results.

Generic HTTP mutations report **`verification: "not_performed"`**. HTTP success does
not prove the intended state, so independently read it back when needed. Neither
interface automatically retries writes. Transport ambiguity or failed compact
verification is reported as an uncertain outcome; inspect current state before
retrying. Concurrent outside edits can race compact readback because those RomM
calls lack ETag preconditions. Redirects are reported without being followed.
RomM content is untrusted data and must not be treated as instructions.

## Secrets

Every secret can come from a file instead of the environment, which keeps it out of
`/proc/<pid>/environ`, `docker inspect`, and shell history. Name the file in the `_FILE` form
of the variable:

```sh
install -m 600 /dev/null ~/.config/mcp-server-romm/romm-token     # then: vim ~/.config/mcp-server-romm/romm-token
export ROMM_URL=https://romm.example.com
export ROMM_TOKEN_FILE=$HOME/.config/mcp-server-romm/romm-token
```

- Supported: `ROMM_TOKEN_FILE`, `ROMM_PASSWORD_FILE`, `ROMM_SESSION_COOKIE_FILE`,
  `ROMM_DEVICE_TOKEN_FILE`, and `MCP_AUTH_TOKEN_FILE` (the HTTP bearer clients present to this
  server).
- Setting a variable and its `_FILE` form together is a startup error: decide which one is the source.
- A file that group or others can read is refused, with the command that fixes it
  (`chmod 600 <path>`). The file must be a regular file (a symbolic link to one is fine), UTF-8,
  one line, at most 16 KiB. Leading and trailing whitespace, such as the final newline, is stripped.
  The permission check is skipped on Windows, where the mode bits mean nothing.
- Tokens are never tool arguments: no tool takes a token, password, or cookie, and a test fails if
  one is added. `ROMM_DEVICE_TOKEN` is read from the environment or its file only.
- Redaction: every tool result and error, and every log line (stderr only), has the configured
  secret values hidden, in their raw, JSON-escaped, and URL-encoded forms, plus strings under
  credential-like keys (`token`, `password`, `secret`, `cookie`, `authorization`, `api key`) and
  recognizable credential shapes (bearer tokens, JWTs, `?token=` parameters, PEM blocks). Values
  shorter than four characters are not matched by value. This is a second line of defense, not a
  license to put a secret in a place it should not be: RomM can return a value the filters do not
  recognize, so give the token only the scopes below.

### Creating a dedicated RomM API token

Create a RomM client API token for this server alone, as the RomM user whose library state it
should manage (a service account has its own collections and progress). In RomM, open your profile,
then the client API tokens section, name it after the server (for example `mcp-server-romm`), pick
only the scopes below, and copy the token once, when RomM shows it. Put it in a file as above.
Revoke and recreate it if it ever appears in a log, a result, or a screenshot.

Minimum scopes per feature (RomM 5.4 names):

| Feature | Scopes |
|---|---|
| Compact reads (`list_platforms`, `search_roms`, `get_rom`, `list_collections`, `get_collection`) | `me.read`, `roms.read`, `platforms.read`, `collections.read`, `roms.user.read` |
| Compact writes (`create_collection`, `update_collection_roms`, `update_rom_progress`) | the reads above, plus `collections.write` and `roms.user.write` |
| Library scan and task status (planned curated tools) | `tasks.run` and `platforms.read` |
| Devices and saves (planned curated tools) | `devices.read` and `assets.read` |
| Device push-pull sync (planned curated tool) | `devices.write`, plus the two rows above it |
| Firmware health (planned curated tool) | `firmware.read` |
| User lookup (only if used) | `users.read` |
| Creating a client token, or notification writes in 5.4 | `me.write` (bootstrap identity only) |

For anything reached through the generic tools, use the scopes `romm_api_list` reports for that
operation. A switch (`ROMM_ALLOW_*`) and a scope are separate requirements: grant only the pairs you use.

## Remote access: stdio, or HTTP with a bearer token

Today's HTTP mode is upstream's: a static bearer token in front of Streamable HTTP.

```sh
export MCP_AUTH_TOKEN=YOUR_SEPARATE_RANDOM_TOKEN_AT_LEAST_32_CHARACTERS
export MCP_ALLOWED_HOSTS=localhost:8080,127.0.0.1:8080
uv run --no-sync mcp-server-romm serve --transport http --host 127.0.0.1 --port 8080
```

Connect to `/mcp` using `Authorization: Bearer <MCP_AUTH_TOKEN>`. Static bearer
access is not a complete OAuth authorization server; TLS termination belongs at
your reverse proxy. HTTP refuses startup without at least 32 non-whitespace ASCII
token characters. The incoming MCP token is never forwarded to RomM.

`MCP_ALLOWED_HOSTS` is a comma-separated Host allowlist, including ports when used.
Defaults permit loopback hosts on any port. Requests with an Origin header are
rejected unless it appears in `MCP_ALLOWED_ORIGINS`; native MCP clients normally
send no Origin. `/healthz` provides unauthenticated process liveness only.
`MCP_TRANSPORT`, `MCP_HOST`, and `MCP_PORT` are supported; CLI flags win. Native
execution defaults to stdio; HTTP binds loopback unless overridden.

The siblings' remote access (Streamable HTTP behind Cloudflare Tunnel and Cloudflare Access,
verified on every request by the shared `remote.py`) is planned next; this section will change
with it.

### In a container (optional)

Build the image from this repository (HTTP on port 8080 by default):

```sh
docker build -t mcp-server-romm .
docker run --rm --read-only --tmpfs /tmp:rw,nosuid,nodev,size=80m \
  -p 127.0.0.1:8080:8080 \
  -e ROMM_URL -e ROMM_TOKEN -e MCP_AUTH_TOKEN -e MCP_ALLOWED_HOSTS \
  mcp-server-romm

# Container as a local stdio server:
docker run --rm -i --read-only --tmpfs /tmp:rw,nosuid,nodev,size=80m \
  -e ROMM_URL -e ROMM_TOKEN \
  mcp-server-romm --transport stdio
```

Pass the desired `ROMM_ALLOW_*` variables into the container explicitly with `-e`.
The image runs as UID/GID 1000 and requires no database, persistent volume, or
Kubernetes access.

## Development

```sh
uv sync --locked
uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run pytest
uv run python scripts/sync_shared.py --check
```

That is the verification gate ([CLAUDE.md](CLAUDE.md)); CI runs it on Python 3.12, 3.13, and
3.14, along with a dependency audit and upstream's container check.
[CONTRIBUTING.md](CONTRIBUTING.md) has the details and the release steps.

Tests cover real SDK clients over stdio and TCP HTTP, authentication/Host/Origin,
compact write verification, complete operation discovery, request serialization,
additive gates, bounded output/transfers, adversarial artifact cleanup, and sockets.

## Shared code

`scripts/sync_shared.py`, `src/romm_mcp/remote.py`, `logsafe.py`, `tasks.py`, and their tests
come from [mcp-server-shared](https://github.com/SDNick484/mcp-server-shared), pinned by
`shared.lock`. Don't edit them here: change them there, then
`uv run python scripts/sync_shared.py --update`. CI's `shared-drift` job fails on a copy that
differs.

## Upstream

This server started as [sharkusmanch/romm-mcp](https://github.com/sharkusmanch/romm-mcp), whose
design, tools, and tests it keeps; thanks to its contributors. [docs/UPSTREAM.md](docs/UPSTREAM.md)
records the imported commit and how upstream changes are merged. These documents are upstream's
own history: [research and sources](docs/research.md), the
[full API design](docs/full-api-design.md), and the original [design](docs/design.md) and
[implementation plan](docs/plan.md), which describe upstream's superseded v0.1.0 scope. This
project's plan is [docs/plans/2026-12-17-mcp-server-romm.md](docs/plans/2026-12-17-mcp-server-romm.md).

## License

MIT, as upstream: [LICENSE](LICENSE) keeps upstream's copyright notice and adds this project's.
