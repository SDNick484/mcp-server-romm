# mcp-server-romm

An [MCP](https://modelcontextprotocol.io) server for a self-hosted [RomM](https://github.com/rommapp/romm)
library: find platforms and games, read and curate collections, track play progress, and reach the
rest of RomM's API, from Claude Code, Claude Desktop, or any MCP client. It runs locally over
**stdio** or as a **Streamable HTTP** service behind Cloudflare Access. It covers the complete
OpenAPI HTTP surface of RomM **5.3.1, 5.4.0, and 5.5.2**, plus the hidden **5.4 WebDAV routes** and
**13 callable Socket.IO events**, with explicit operator switches for writes, files, administration,
authentication, tasks, and realtime connections. All switches default to **false**.

It is built on [romm-mcp](https://github.com/sharkusmanch/romm-mcp) by its contributors (MIT),
imported with its full history so upstream fixes can be merged later; see [Upstream](#upstream).
It is also a sibling of [mcp-server-misterfpga](https://github.com/SDNick484/mcp-server-misterfpga)
and [mcp-server-batocera](https://github.com/SDNick484/mcp-server-batocera), with the same
conventions, sharing code with them through
[mcp-server-shared](https://github.com/SDNick484/mcp-server-shared).

**Status:** on PyPI as `mcp-server-romm`. Tested against recorded RomM 5.3.1, 5.4.0, and 5.5.2 schemas
(5.5.2 as its full OpenAPI document) and fake servers, not a live instance. HTTP runs behind
Cloudflare Access like the siblings', and secrets can come from files and are redacted from results
and logs, and the OpenRC service layout is in `deploy/` ([Run it as a service](#run-it-as-a-service-alpine-openrc)).

## Install

Python 3.12 or newer. From PyPI:

```sh
pip install mcp-server-romm        # or run it without installing: uvx mcp-server-romm
```

From source, with [uv](https://docs.astral.sh/uv/):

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

## Run it as a service (Alpine, OpenRC)

`deploy/alpine/install.sh` installs the HTTP server as an OpenRC service on Alpine (for example a
Proxmox LXC), the same way as its siblings. As root, from a checkout (or with no argument, from
`git+https://github.com/SDNick484/mcp-server-romm` pinned to main's current commit):

```sh
sh deploy/alpine/install.sh              # or: sh deploy/alpine/install.sh /path/to/checkout
vim /etc/mcp-server-romm/env             # set ROMM_URL and ROMM_TOKEN (or ROMM_TOKEN_FILE)
rc-update add mcp-server-romm default && rc-service mcp-server-romm start
curl -fsS http://127.0.0.1:8719/healthz
```

It never asks a question, so the same command is the upgrade: re-running it replaces the code and
the init script and **keeps** `/etc/mcp-server-romm/env` and everything under
`/var/lib/mcp-server-romm`.

| Path | What | Owner and mode |
|---|---|---|
| `/opt/mcp-server-romm/venv`, `run.sh`, `COMMIT` | the code, the service command, the installed commit | `root`, 0755 / 0755 / 0644 |
| `/etc/mcp-server-romm/env` | every `ROMM_*`, `MCP_*`, and `CF_ACCESS_*` setting (from `deploy/alpine/env.example`) | `root:mcp-romm`, 0640 |
| `/var/lib/mcp-server-romm/` | the service user's home; `transfer/` is `ROMM_TRANSFER_DIRECTORY` | `mcp-romm`, 0700 |
| `/var/log/mcp-server-romm/server.log` | the service log | `mcp-romm`, 0750 |
| `/etc/init.d/mcp-server-romm` | the OpenRC script, supervised and respawned | `root`, 0755 |

The service runs as `mcp-romm`, never as root, with every `ROMM_ALLOW_*` switch off until you turn
one on in the env file. `run.sh` starts `python -m romm_mcp serve --http`, never the venv's console
script, so a release built in one place runs from another. It listens on `127.0.0.1:8719/romm/mcp`;
to publish it, set `MCP_PUBLIC_HOSTS`, `CF_ACCESS_TEAM_DOMAIN`, `CF_ACCESS_AUD`, and
`MCP_ALLOWED_EMAILS` in the env file as in [Remote access](#remote-access-stdio-or-http-behind-cloudflare-access).
`/healthz` and `/romm/mcp/healthz` report the installed commit. `ROMM_TRANSFER_DIRECTORY` must be an
existing directory the service user can write, which this layout supplies.

`deploy/app.toml` and `deploy/release/` let [ha-deploy](https://github.com/SDNick484/ha-deploy)
deploy every green merge to main; CI rehearses that, and the install, in throwaway Alpine containers.

## Use it from Claude

```sh
claude mcp add romm -e ROMM_URL=https://romm.example.com -e ROMM_TOKEN=YOUR_ROMM_CLIENT_TOKEN \
  -- /path/to/mcp-server-romm/.venv/bin/mcp-server-romm serve      # Claude Code, stdio
```

For Claude Desktop, add it to `claude_desktop_config.json` under `mcpServers` with the same
command and environment. Credentials belong in a secret manager or protected environment, never
in committed client configuration.

For one URL that Claude Code, Claude Desktop, and the mobile app all use, run it as an HTTP service
behind Cloudflare Access and add it as a connector: see [Remote access](#remote-access-stdio-or-http-behind-cloudflare-access).

## Works with

This server answers questions about the library and keeps its records: finding games, collections,
play progress, saves, device sync, and scans. It does not play anything. The server's instructions
tell the model where the hand-off is.

| To do this | Use |
|---|---|
| Find a game, manage collections, check library health, scan, read save or sync status | this server |
| Launch or play a game on a MiSTer FPGA | a MiSTer FPGA server such as [mcp-server-misterfpga](https://github.com/SDNick484/mcp-server-misterfpga) |
| Launch or play on a Batocera machine such as an arcade cabinet | a Batocera server such as [mcp-server-batocera](https://github.com/SDNick484/mcp-server-batocera) |
| Back up a MiSTer's save files | the MiSTer FPGA server |
| Sync saves between devices registered with RomM | this server (`device_sync`) |

RomM device sync and the MiSTer server's save backup are separate: RomM syncs the devices it knows
about, and the MiSTer server copies the files on the MiSTer. One does not stand in for the other.

## Tools

With no switch on, the server advertises only the tools below whose row names no switch.
`ROMM_ALLOW_WRITES` adds upstream's four write tools, and a curated tool is listed only while the
switch its row names is on. Curated tools list after the compact tools and before the generic
`romm_api_*` ones, here and in the server's tool list. HTTP operations are discovered on demand
from the configured RomM OpenAPI schema, so hundreds of endpoint schemas do not inflate every MCP
tool listing.

| Tool | Purpose |
|---|---|
| `list_platforms` | Find platform IDs and library counts |
| `search_roms` | Search title, platform, collection, and RetroAchievements availability |
| `get_rom` | Bounded synopsis; opt into metadata, files, or personal progress |
| `list_collections` | Find regular collections by name |
| `get_collection` | Collection details and paginated contents |
| `create_collection` | Create a private collection, verified by readback; requires writes |
| `update_collection_roms` | Atomically add/remove membership, verified by readback; requires writes |
| `collection_add_games` | Add games, by title, to a collection you own, by name (RomM lets a token change only its own user's collections); requires writes |
| `collection_remove_games` | Remove games, by title, from one of your own collections; requires writes |
| `collections_for_user` | List a user's collections this token can see (their public ones; your own, all); `kind` adds smart and virtual collections |
| `collection_games` | Page the games in a regular, smart, or virtual collection, by name or ID; a smart one carries its filter summary |
| `update_rom_progress` | Change supplied progress fields, verified by readback; requires writes |
| `library_health` | Read-only report: unidentified ROMs, unmatched folders with the config.yml binding to add, firmware gaps |
| `scan_platform` | Quick-scan one platform for new files, never a full rescan; requires scan |
| `task_status` | Read one task by job ID (a scan's progress and counters); requires scan |
| `devices` | Sync devices: sync mode, last seen, online, latest sync session; reads only (RomM exposes no pending conflicts) |
| `save_status` | One game's saves for the token's user, latest per uploading device and per slot; reads only |
| `device_sync` | Ask RomM to push-pull one `push_pull` device now and report its answer; requires `ROMM_ALLOW_SYNC` Sync when a game stops: [docs/SYNC-ON-STOP.md](docs/SYNC-ON-STOP.md) |
| `play_history` | What was played, on which device, and for how long, from RomM's play sessions: names, minutes, and the page's totals; reads only |
| `library_filters` | The values the library can be filtered by (genres, regions, languages, player counts, tags, and more), optionally for one platform or search; reads only; needs RomM 5.5 or later |
| `find_games` | Find games with RomM's filters: platforms (or all but), genres, regions, languages, player counts, tags, favorites, playable, played, saves, release years; reads only |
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
| `ROMM_ALLOW_SCAN` | `false` | Narrow: registers the curated scan tool (one platform, new files) and nothing else; unlocks no generic operation or socket event |
| `ROMM_ALLOW_SYNC` | `false` | Narrow: registers the curated device sync tool (push-pull for one device) and nothing else; unlocks no generic operation |
| `ROMM_USERNAME`, `ROMM_PASSWORD` | Empty | Optional configured credentials for HTTP `auth_mode=basic` |
| `ROMM_SESSION_COOKIE` | Empty | Value only of the `romm_session` browser cookie, required for main Socket.IO and authenticated 5.4 netplay |
| `ROMM_DEVICE_TOKEN` | Empty | Separate device-bound client token for `/devices` Socket.IO and HTTP `auth_mode=device` |
| `ROMM_TOKEN_FILE`, `ROMM_PASSWORD_FILE`, `ROMM_SESSION_COOKIE_FILE`, `ROMM_DEVICE_TOKEN_FILE` | Empty | Path to a file holding that secret, instead of the variable; see [Secrets](#secrets) |
| `ROMM_TRANSFER_DIRECTORY` | System temporary directory | Existing parent for private temporary artifact storage |
| `ROMM_MAX_TRANSFER_BYTES` | `67108864` | Aggregate artifact storage cap in bytes, across all clients |

Switches are **additive**, checked on every invocation, and enabled by the value
`true` (case-insensitive). For example, a replacement-capable upload needs writes,
files, and destructive access; administrative mutation also needs admin access.
The operation catalog reports the required switches. Token scopes and the upstream
user's role remain separate requirements; a switch cannot override a RomM denial.

`ROMM_ALLOW_SCAN` and `ROMM_ALLOW_SYNC` are **narrow**: each registers one curated tool, which
does one fixed thing, instead of opening a category. They never count toward a generic operation
or socket event: the generic scan (`POST /api/tasks/scan`, or the socket `scan` event) still needs
writes, tasks, files, and destructive access, and the generic push-pull still needs writes and
tasks, whichever narrow switch is on. A curated tool whose switch is off is not listed, and refuses
if called anyway. `ROMM_ALLOW_SCAN` registers `scan_platform` and `task_status`; `ROMM_ALLOW_SYNC` registers `device_sync`.

**Destructive operations also need `confirm=true`**, on top of their switches: every generic
operation whose required switches include `ROMM_ALLOW_DESTRUCTIVE` (through `romm_api_write`;
`romm_api_read` refuses them), and the socket `scan` event. Without it the call is refused and
says so. `confirm` is an argument the model sets, so it guards against a destructive call made by
mistake, not against a determined caller: ask the person before setting it. It is not the shared
`costly` tier's confirmation prompt (below), and the switches remain the real gate.

Read-only mode means upstream mutations are blocked, not that every GET is safe.
RomM's OpenID GETs, memory-card version listing, and task-status GET change state.
Reading save content also changes sync state when `session_id` is supplied, or when
`device_id` is supplied without `optimistic=false`. In RomM 5.5, listing snapshots or channels
(`GET /api/snapshots`, `GET /api/channels`) records the channel's current snapshot as the one the
device knows, and `GET /api/snapshots/{id}` with `hold=true` records a held snapshot, so a "read"
could hide a save conflict from the device's next push. These calls require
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
and destructive access, and `confirm=true`. Capturing `logs:entry` needs admin.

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
tasks and files. Scans require tasks, files, and destructive access, and `confirm=true`
(`ROMM_ALLOW_SCAN` does not open this route). Save/state
file renames require files. Audit history and notification-channel mutations
require admin: an administrator-owned token can otherwise reach broader data or
private-network notification destinations despite narrow declared scopes.
Sending a notification to explicit recipients also requires admin.

A ROM download GET with `query.format` can start a background conversion and must
use `romm_api_write` with writes, tasks, and files enabled. HTTP 202 returns a
pending result and `retry-after`, without a download artifact or automatic retry.
Check status and retry deliberately; a subsequent completed download yields an artifact.

The synthetic `romm_webdav_*` operations expose `/api/sync/retroarch/` on 5.4+ (RomM hides these
routes from its OpenAPI document, so they are written out here, per version).
Supply a relative `path.file_path` (empty for root), with literal slash-separated
segments. Encoded traversal, URL destinations, and caller authorization headers
are rejected. PUT uses `raw_artifact_id`; PROPFIND and LOCK may use a bounded
`xml_body`. XML responses use normal bounded text output or download artifacts.
All DAV operations require files; GET/HEAD also require writes because upstream
can update device/asset records. PUT, DELETE, MOVE and COPY require writes and destructive access,
and reach RomM only through `romm_api_write` with `confirm=true`, never `romm_api_read`.

| | RomM 5.4 | RomM 5.5 and later |
| --- | --- | --- |
| MOVE | **Deletion**: ignores Destination, permanent, no copy kept. Not a rename. | A Destination `deleted/<path>-YYMMDD-HHMMSS` is backed up first, then the source is removed. Any other Destination is still a permanent deletion. |
| COPY | No such route. | `romm_webdav_copy`: backs up the file an upload to the path would overwrite (needs `assets.write` and `assets.read`). Takes `Destination` (the backup path) and `Overwrite` `T` or `F`. 404 means nothing would be overwritten. |
| 423 Locked | Not used. | A save or state that a snapshot holds is never rewritten: PUT, DELETE, and MOVE answer 423. The tool reports that the file is held by a snapshot and unchanged; do not retry. |

The 5.5 behavior comes from RomM's 5.5.0 release notes and the 5.5.2 source; the exact COPY
status codes and headers have not been confirmed against a running 5.5 server.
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
requires destructive access and `confirm=true`. Generic tools return structured MCP results.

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

- Supported: `ROMM_TOKEN_FILE`, `ROMM_PASSWORD_FILE`, `ROMM_SESSION_COOKIE_FILE`, and
  `ROMM_DEVICE_TOKEN_FILE`. HTTP clients authenticate through Cloudflare Access, not a token this
  server holds ([Remote access](#remote-access-stdio-or-http-behind-cloudflare-access)).
- Setting a variable and its `_FILE` form together is a startup error: decide which one is the source.
- A file that group or others can read is refused, with the command that fixes it
  (`chmod 600 <path>`). The file must be a regular file (a symbolic link to one is fine), UTF-8,
  one line, at most 16 KiB. Leading and trailing whitespace, such as the final newline, is stripped.
  The permission check is skipped on Windows, where the mode bits mean nothing.
- Tokens are never tool arguments: no tool takes a token, password, or cookie, and a test fails if
  one is added. `ROMM_DEVICE_TOKEN` is read from the environment or its file only.
- Redaction: every tool result and error, and every log line (stderr only), has the configured
  secret values hidden, in their raw, JSON-escaped, and URL-encoded forms, plus strings under
  credential-like keys (`token`, `password`, `secret`, `cookie`, `authorization`, `api key`,
  `credential`, `private key`) and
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
| Library scan and task status (`scan_platform`, `task_status`) | `tasks.run` and `platforms.read` |
| Devices and saves (`devices`, `save_status`) | `devices.read` and `assets.read` |
| Device push-pull sync (`device_sync`) | `devices.write`, plus the two rows above it |
| Play history (`play_history`) | `roms.user.read` and `roms.read` for the token's own device; `devices.read` for another device's sessions or all of them |
| Library health (`library_health`) | `firmware.read` |
| User lookup (only if used) | `users.read` |
| Creating a client token, or notification writes in 5.4 | `me.write` (bootstrap identity only) |

For anything reached through the generic tools, use the scopes `romm_api_list` reports for that
operation. A switch (`ROMM_ALLOW_*`) and a scope are separate requirements: grant only the pairs you use.

## Remote access: stdio, or HTTP behind Cloudflare Access

There are two ways to run it:

- **stdio**: Claude Code or Claude Desktop launches it on a machine that can reach RomM.
- **`serve --http`**: Streamable HTTP on `127.0.0.1:8719/romm/mcp`, as a long-lived service.
  Published through a Cloudflare Tunnel with Cloudflare Access in front, it's one URL you add as a
  connector in Claude Code, Claude Desktop, and the mobile app, the same way as its siblings.

The HTTP transport is `remote.py`, shared byte for byte with the siblings through
[mcp-server-shared](https://github.com/SDNick484/mcp-server-shared). Behind it is a RomM token that,
with the write switches on, changes collections and progress, and with `ROMM_ALLOW_DESTRUCTIVE`
deletes things. So the server is the gate, and it doesn't rely on Cloudflare's edge alone:

- **With Access configured, every request needs a valid Access assertion**, checked here: signature
  (Access's published keys), the application's audience tag, issuer, expiry, and
  `MCP_ALLOWED_EMAILS` if set. Anything else gets a plain 403, so a request that reaches the port
  from the LAN, around the tunnel, is refused too. **Set `MCP_ALLOWED_EMAILS`** to yourself: it keeps
  the server yours even if the Access policy is later widened for another app.
- **Without Access, it serves only the machine it runs on.** It won't listen on anything but
  loopback, won't start with a `--public-host`, and answers 403 to anything a tunnel or proxy
  forwarded. `--insecure-no-auth` turns that off for a short trusted-LAN test; **never run a service
  with it**: anything that can reach the port could use the RomM token. Its Host and Origin checks
  block DNS rebinding from a browser, not a direct request.
- **Access decides who reaches the tools; the `ROMM_ALLOW_*` switches still decide what they may
  do.** The RomM token stays in the server's environment and never travels with a request.

### What each caller may do

Every tool has a tier (`@tier` in `server.py`, from shared `remote.py`):

- **read**: `list_platforms`, `search_roms`, `get_rom`, `list_collections`, `get_collection`,
  `romm_api_list`, `romm_api_describe`, `romm_api_read`.
- **everyday**: `create_collection`, `update_collection_roms`, `update_rom_progress`,
  `romm_api_write`, and `romm_artifact` and `romm_socket`, which read and write under one name.
- **curated tools**: `read` if they only read, `everyday` if they can change state
  (`tests/test_tool_names.py` pins each one's tier).

No tool is **costly**. Shared `remote.py` asks a person to confirm a costly call in an MCP
elicitation prompt, and refuses it in any app that can't show one, which today is every Claude app
but the Claude Code CLI. The write switches are the guard instead, with `confirm=true` on
destructive operations.

A person (an Access login with an email) may use every tool; so may this machine (stdio, or HTTP
without Access). An **Access service token is refused (403) unless its client ID is in
`MCP_ALLOWED_SERVICE_TOKENS`**, and then may use only the tiers in `MCP_AUTOMATION_TIERS` (default
`read,power-off`; this server has no power-off tools, so that is the read tools; add `everyday` for
the rest). Costly tools are never open to it.

### Settings

Flags win over the environment:

| Flag | Variable | Default |
| --- | --- | --- |
| `--http` | | stdio |
| `--bind` | `MCP_HTTP_BIND` | `127.0.0.1` |
| `--port` | `MCP_HTTP_PORT` | `8719` (the siblings use 8709 to 8718) |
| `--path` | `MCP_HTTP_PATH` | `/romm/mcp` |
| `--public-host` | `MCP_PUBLIC_HOSTS` | none: only loopback Host headers pass |
| | `CF_ACCESS_TEAM_DOMAIN`, `CF_ACCESS_AUD` | none: serves only this machine |
| | `MCP_ALLOWED_EMAILS` | anyone Access lets in (set it) |
| | `MCP_ALLOWED_SERVICE_TOKENS` | none: every Access service token gets 403 (comma-separated client IDs, e.g. `token-1.access`) |
| | `MCP_AUTOMATION_TIERS` | `read,power-off`: what an admitted service token may use (may add `everyday`; never `costly`) |
| `--insecure-no-auth` | | off |

To use it as a connector, with cloudflared running on the same machine (keep the `127.0.0.1` bind):

1. **Tunnel route:** a public hostname, say `mcp.example.com`, path `romm/*`, to
   `http://localhost:8719`. Several servers can share the hostname, one path each.
2. **Access application** (self-hosted) covering that hostname and path, with a policy for who may
   use it and Managed OAuth turned on, so Claude's connector can sign in through Access. Note its AUD
   tag.
3. **The server's environment:** `MCP_PUBLIC_HOSTS=mcp.example.com`,
   `CF_ACCESS_TEAM_DOMAIN=<team>.cloudflareaccess.com`, `CF_ACCESS_AUD=<the AUD tag>`,
   `MCP_ALLOWED_EMAILS=<you>`, then `mcp-server-romm serve --http`.
4. **The connector:** `https://mcp.example.com/romm/mcp`.

`GET /healthz` and `GET /romm/mcp/healthz` (the one a tunnel that routes only `romm/*` reaches)
answer without auth, for monitoring. They report the process, not RomM.

### Upstream's HTTP mode, removed

Upstream served HTTP behind a static bearer token (`MCP_AUTH_TOKEN`) with its own Host and Origin
allowlists. It is removed rather than kept beside Access: a second credential would be a way in that
skips Access's login, `MCP_ALLOWED_EMAILS`, and the per-caller tiers, and the local case it served is
covered by serving this machine only. Setting any of these now refuses startup and names the
replacement, so an old configuration fails loudly instead of quietly serving something else:

| Upstream | Replaced by |
| --- | --- |
| `--transport http`, `MCP_TRANSPORT` | `--http` |
| `--host`, `MCP_HOST` | `--bind`, `MCP_HTTP_BIND` |
| `--port`, `MCP_PORT` (8080) | `--port`, `MCP_HTTP_PORT` (8719) |
| `MCP_AUTH_TOKEN`, `MCP_AUTH_TOKEN_FILE` | Cloudflare Access: `CF_ACCESS_TEAM_DOMAIN`, `CF_ACCESS_AUD` |
| `MCP_ALLOWED_HOSTS`, `MCP_ALLOWED_ORIGINS` | `--public-host`, `MCP_PUBLIC_HOSTS` (loopback and the bind address are always allowed) |

The endpoint moves from `/mcp` to `/romm/mcp`. Upstream's stateless JSON responses and 64 KiB request
cap become the MCP SDK's defaults (sessions, event-stream responses, and a 4 MiB cap), because shared
`remote.py` builds the transport the same way for every sibling.

### In a container (optional)

Build the image from this repository (HTTP on port 8719; the Dockerfile is `deploy/docker/Dockerfile`,
and `deploy/docker/docker-compose.yml` runs it on the host network beside cloudflared):

```sh
docker build -f deploy/docker/Dockerfile -t mcp-server-romm .
docker run --rm --read-only --tmpfs /tmp:rw,nosuid,nodev,size=80m \
  -p 127.0.0.1:8719:8719 \
  -e ROMM_URL -e ROMM_TOKEN -e CF_ACCESS_TEAM_DOMAIN -e CF_ACCESS_AUD -e MCP_ALLOWED_EMAILS \
  -e MCP_PUBLIC_HOSTS \
  mcp-server-romm

# Container as a local stdio server:
docker run --rm -i --read-only --tmpfs /tmp:rw,nosuid,nodev,size=80m \
  -e ROMM_URL -e ROMM_TOKEN --entrypoint python \
  mcp-server-romm -m romm_mcp
```

A published port arrives on the container's own interface, not its loopback, so the image listens
on every interface and therefore refuses to start without `CF_ACCESS_TEAM_DOMAIN` and
`CF_ACCESS_AUD`. Pass the desired `ROMM_ALLOW_*` variables into the container explicitly with `-e`.
The image runs as UID/GID 1000 and requires no database, persistent volume, or Kubernetes access.

## Security review and going live

- [docs/SECURITY-REVIEW.md](docs/SECURITY-REVIEW.md): the server read as attack surface (switches
  and tiers, the Access path, redaction, artifact and WebDAV paths, RomM text reaching the model,
  dependencies), what was fixed with a test for each, and what is left with its severity, a
  scenario, and a suggested fix.
- [docs/DEPLOY-CHECKLIST.md](docs/DEPLOY-CHECKLIST.md): the steps to take the service live, in
  order: the RomM token, the install, the env file, Cloudflare Tunnel and Access, the connector, and
  the checks after.

## Keeping up with RomM

Tested against RomM **5.3.1, 5.4.0, and 5.5.2**; 5.5.2's full OpenAPI document is recorded in
`tests/fixtures/`. Each curated tool's endpoints are declared in
`src/romm_mcp/curated/endpoints.py`, keyed on method and path (operation IDs change when upstream
renames a function), with the query parameters and body properties it sends and the switches
`Catalog.requirements()` gives it. Two checks read that manifest:

- `tests/test_endpoint_manifest.py`, offline, in the normal gate: every curated module's literal
  requests are declared, and the manifest holds against the recorded 5.5.2 document.
- `.github/workflows/romm-drift.yml`: starts the latest RomM release's container, takes its
  OpenAPI document, and runs `scripts/check_romm_api.py` against it. On pull requests that touch
  the curated tools it fails on drift; every Monday it opens or updates one `RomM API drift` issue.
  It needs Docker Hub and GitHub, so a failure in its fetch step is the network: re-run it.
  Run the script by hand with `--schema openapi.json`.

`tests/test_live.py` is for your own instance: set `ROMM_LIVE_URL` and `ROMM_LIVE_TOKEN` and run
`uv run pytest tests/test_live.py`. It sends only `GET` requests (the test fails on any other), and
it never runs when `CI` is set.

## Development

```sh
uv sync --locked
uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run pytest
uv run python scripts/sync_shared.py --check
```

That is the verification gate ([CLAUDE.md](CLAUDE.md)); CI runs it on Python 3.12, 3.13, and
3.14, along with a dependency audit and upstream's container check.
[CONTRIBUTING.md](CONTRIBUTING.md) has the details and the release steps.

Tests cover real SDK clients over stdio and TCP HTTP, signed Cloudflare Access assertions,
per-caller tiers, Host/Origin,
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
