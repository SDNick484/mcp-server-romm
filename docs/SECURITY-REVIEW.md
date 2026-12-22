# Security review

An adversarial read of the whole server (plan Task 16, issue #16), done on `main` after every other
plan issue merged (#2 to #12, #14, #15). It covers the areas the siblings' reviews cover: switches
and tiers, the Access path, redaction, artifact and WebDAV paths, RomM content reaching the model,
and dependencies. It starts from the upstream audit's findings (`docs/UPSTREAM-AUDIT.md`, F2 and F7)
and three findings from the issue queue run, each confirmed or refuted below.

Small fixes are in the same pull request, each with a test in `tests/test_security_review.py`
named by its ID. Everything else is in [Not fixed](#not-fixed): the owner accepts or schedules each
row. A finding in a shared file (`remote.py`, `logsafe.py`, `tasks.py`, and their tests) is never
fixed here; it goes to mcp-server-shared with its reproduction.

Severity is about this deployment: one operator, RomM on the LAN, the server behind Cloudflare
Access, every `ROMM_ALLOW_*` switch off unless turned on.

| Severity | Meaning |
|---|---|
| High | Reachable with default settings and changes or exposes data the operator did not open up |
| Medium | Needs a switch on, a widened Access policy, or a hostile RomM user, and then changes state or exposes data |
| Low | Needs several conditions, or the damage is small or recoverable |
| Info | Working as designed; recorded so the choice is explicit |

No High finding was found.

## Fixed in this pull request

| ID | Severity | Finding | Fix | Test |
|---|---|---|---|---|
| S1 | Medium | `romm_api_read` could call RomM 5.5's `GET /api/snapshots`, `GET /api/channels`, and `GET /api/snapshots/{id}?hold=true` with no switch, and each records save sync state | `Catalog.is_write` counts them as writes, so they need `romm_api_write` and `ROMM_ALLOW_WRITES`; `romm_api_describe` says why | `test_s1_*` |
| S2 | Low | `sockets.py` closed an expired Socket.IO session from an unreferenced `asyncio.create_task` (audit F7) | the shared `spawn_task`, which keeps the task alive and logs a failure | `test_s2_*` |
| S3 | Low | `ROMM_MAX_TRANSFER_BYTES` was a bare `int()`: a typo failed as "invalid literal for int()", and 0 or a negative failed only when a client connected (audit F7) | `Settings.from_env` refuses it at startup and names the variable | `test_s3_*` |
| S4 | Low | Result redaction did not hide the TURN `credential` in `GET /api/config`'s netplay ICE servers | `credential` and `private key` join the credential-like keys in `secrets.py` | `test_s4_*` |
| S5 | Low | `library_health` pasted a folder name from disk into a suggested `config.yml` line unquoted | the name is written as a YAML double-quoted scalar unless it is plain text | `test_s5_*` |

Also added: `test_curated_tools_bypass_no_generic_gate_beyond_the_documented_ones` and
`test_no_curated_tool_reads_users_or_config_beyond_me`, which pin the two checks the audit asked for
(below), so a new curated tool cannot quietly widen either.

### S1 in detail

The RomM 5.5.2 document says, for `GET /api/snapshots`: "A first page that shows the current records
it as the device's latest known", and for its `device_id` (also on `GET /api/channels`): "Listing a
channel's current for a device records it as the current the device knows, which a push without
`expected_current_id` expects." `GET /api/snapshots/{id}` with `hold=true` "Records the snapshot as
the one the device holds, as a download it applies."

Scenario: a handheld's last sync was snapshot 40; another device has since pushed 41 to the same
channel. The model, asked "what saves are in this channel", calls `romm_api_read` on
`get_snapshots_api_snapshots_get` with the handheld's `device_id` (or with a device-bound token,
none). RomM records 41 as the snapshot the handheld knows. The handheld's next push, built on 40 and
sent without `expected_current_id`, is now checked against 41 as if it had seen it, so the conflict
that should have stopped it may not be raised, and the save from the other device can be replaced.
With every switch off, nothing stopped this: `romm_api_read` is a `read` tier tool that an admitted
Access service token may call too.

Every listing counts, not only a first page: whether a page shows the current depends on RomM's data,
not on anything the server sees. `hold` counts unless it is absent or plainly false (`false`, `0`).
The curated `devices` and `save_status` tools already avoided these routes (`curated/sync.py`); the
gap was the generic path.

## Not fixed

Each row is the owner's to accept or schedule. "Where" says which repository the fix belongs in.

| ID | Severity | Scenario | Suggested fix | Where |
|---|---|---|---|---|
| N1 | Medium | With `ROMM_ALLOW_DESTRUCTIVE` on, text in RomM (or a model mistake) leads the model to call `romm_api_write` on a delete with `confirm=true`; no person sees a prompt, because `confirm` is an argument the model sets (audit F2) | Keep `ROMM_ALLOW_DESTRUCTIVE` off on the HTTP service (the checklist does). If destructive work is wanted, give `romm_api_write` a tier function that returns `costly` when `confirm` is true, so the Claude Code CLI asks the person and other apps refuse | this repo |
| N2 | Medium | The Access application for a shared hostname (one path per server) is widened to admit a second person for another app; with `MCP_ALLOWED_EMAILS` unset, that person reaches `/romm/mcp` and acts as the RomM token's user: its private collections, saves, and every switch that is on (audit F7) | Set `MCP_ALLOWED_EMAILS` (checklist step 6). In code: refuse `--http` with Access configured and `MCP_ALLOWED_EMAILS` empty unless an explicit opt-out is set, for every sibling | mcp-server-shared (`remote.py`) |
| N3 | Medium | Another user of the same RomM names a public collection, writes a public ROM note, or names a device with instructions, or hides them in invisible Unicode tag characters; `list_collections`, `collections_for_user`, `devices`, or `romm_api_read` return the text verbatim, and the model acts on it with whatever switches are on (audit F7) | Strip Unicode tag characters (U+E0000 to U+E007F), bidirectional controls, and zero-width characters from every result string in the one result hook (`secrets.install`), and keep the "untrusted data" line in the instructions; switches off by default bound the damage | this repo |
| N4 | Low | HTTP auth sessions (`auth_session`), artifacts, and socket sessions are process-wide: a handle one Access caller got works for another caller who learns it (handles are 128 or more random bits and appear only in tool results) | Key each handle by the caller (`remote.caller_of(ctx)`), or accept: README already calls this a single-user gateway | this repo |
| N5 | Low | With `ROMM_ALLOW_AUTH` and `ROMM_ALLOW_FILES` on, a token-issuing operation called with `download=true` stores RomM's answer in an artifact, and `romm_artifact read` returns it base64, which no redaction rule sees | Refuse `download=true` for operations tagged `auth`, `device-auth`, or `client-tokens`, or redact the decoded text of a JSON or text artifact before encoding it | this repo |
| N6 | Low | `GET /api/saves` and `GET /api/saves/{id}` with `device_id` are described as reads ("each save lists the sync state of every device"), but the 5.5.2 document does not promise they record nothing; if they do, `romm_api_read` has the S1 problem there too | Run `tests/test_live.py`'s pattern against a real 5.5 instance and compare a device's sync state before and after; gate them in `Catalog.is_write` if it moves | this repo |
| N7 | Low | `GET /api/roms/{id}/content/{file_name}` with `purpose=play` "is recorded as a player load rather than a download": a model download can change play or download statistics. It already needs `ROMM_ALLOW_FILES` | Accept, or count `purpose=play` as a write in `Catalog.is_write` | this repo |
| N8 | Low | `docs/SYNC-ON-STOP.md` widens `MCP_AUTOMATION_TIERS` to `read,everyday` for one Home Assistant service token, which also opens `romm_api_write`, `romm_socket`, `romm_artifact`, and the collection writes to whoever holds that token | A per-tool allow-list for service tokens (for example `MCP_AUTOMATION_TOOLS=device_sync`) next to the tiers | mcp-server-shared (`remote.py`) |
| N9 | Low | `deploy/docker/docker-compose.yml` passes `ROMM_TOKEN` in the environment, which `docker inspect` and `/proc/<pid>/environ` show | Mount a 0400 secret file and set `ROMM_TOKEN_FILE` in the compose file; the Alpine layout (the primary deploy) already supports this | this repo |
| N10 | Low | `logsafe.redact` is not idempotent (queue finding Q2): a log line that passes two redacting handlers can change on the second, and `tests/test_logsafe.py::test_email_rule_is_idempotent` fails CI at random | See [Q2](#q2-shared-logsaferedact-is-not-idempotent) | mcp-server-shared (`logsafe.py`) |
| N11 | Info | `ROMM_URL=http://...` on the LAN sends the RomM bearer token in clear text to anyone who can sniff that segment | Point `ROMM_URL` at RomM's HTTPS front door, or accept the LAN | deploy |
| N12 | Info | A `ROMM_ALLOW_*` value other than `true` (any case) is false: `1`, `yes`, and `on` silently leave the switch off. Fail-closed, but confusing | Warn at startup on a value that is neither `true` nor `false` | this repo |
| N13 | Info | The OpenAPI catalog (and so every generic gate) is loaded once per process; after a RomM upgrade the gates describe the old document until a restart | Restart the service after upgrading RomM (checklist step 11) | deploy |
| N14 | Info | Upstream's client still sends `with_filter_values=false` on `GET /api/roms`, which 5.5 dropped (queue finding Q3). Fixed for the curated modules; upstream's `client.py` is still open | Correctness only; see [Q3](#q3-with_filter_values-on-get-apiroms) | this repo |
| N15 | Info | `sockets.py` imports `aiohttp`, which `pyproject.toml` does not declare; it arrives through `python-socketio[asyncio-client]` | Declare `aiohttp` with the range `uv.lock` already resolves | this repo |

## The three queue findings

### Q1: `GET /api/snapshots` with no switch

Confirmed, and it is two routes and a parameter more than reported: S1 above.

### Q2: shared `logsafe.redact` is not idempotent

Confirmed. Reproduction, from a checkout of this repository (`logsafe.py` at `shared.lock`'s
`28f18b3`; the same two patterns are unchanged in mcp-server-shared at `6230ff7`):

```sh
uv run python -c "from romm_mcp.logsafe import redact
for t in ('a::@a.aa', 'a@b.cc@d.ee'):
    once = redact(t); print(repr(t), repr(once), repr(redact(once)))"
```

```
'a::@a.aa' 'x:x::0@a.aa' 'x:x::0***@a.aa'
'a@b.cc@d.ee' 'a***@b.cc@d.ee' 'a***@b***@d.ee'
```

There are at least three causes, all of one kind: a rule's replacement creates a match for a rule
that ran earlier in the same pass.

1. **IPv6 filler before an e-mail.** `a::` is a valid IPv6 address. `_ipv6` masks it as
   `x:x::` plus the last hextet, and writes `0` when the last hextet is empty. The `0` lands right
   before `@`, and the e-mail rule, which ran first, matches `0@a.aa` on the next pass.
2. **Chained addresses.** In `a@b.cc@d.ee` the first match, `a@b.cc`, consumes `b.cc`, which is also
   the local part of `b.cc@d.ee`. Once `a` is masked, the second pass finds `b.cc@d.ee`.
3. **IPv6 mask before a URL password.** In `ce://::ae=...@host`, the URL-password rule needs a host
   before the `:`, and finds none; the IPv6 mask writes `x:x::ae`, which supplies one, so the next
   pass masks it.

Why CI fails only sometimes: Hypothesis draws 300 strings from a small alphabet, and only a few
strings in 100,000 hit one of these shapes (6 in 200,000 for the test's alphabet in a local run).

Suggested fix, in mcp-server-shared: make idempotence structural. Run the rules until the text stops
changing, with a small cap:

```python
def redact(text: str) -> str:
    for _ in range(4):  # every rule only masks, so this settles in one or two passes
        new = _redact_once(text)  # the current body of redact()
        if new == text:
            return new
        text = new
    return text
```

With that loop, a local run of 360,000 random strings over the two test alphabets and a mixed one
found no case where a second `redact` changed the output, and never hit the cap. Narrower regex fixes exist (no `0` filler in `_ipv6`, and `@` in `_EMAIL`'s lookbehind)
and close causes 1 and 2, but not 3, and a third tried fix (`@` in `_IPV6`'s lookahead) leaves the
start of an address such as `2001:db8::1@example.com` unmasked. Whatever lands, the test in
`tests/test_logsafe.py` stays as it is; it is right.

Severity: Low. Nothing leaks: a second pass only masks more. The cost is a CI job that can fail on
an unrelated pull request.

### Q3: `with_filter_values` on `GET /api/roms`

Confirmed, and not a security issue. `RomMClient.search_roms` (upstream), `library_health`, and
`save_status`'s game lookup sent `with_filter_values=false`. RomM 5.5 dropped the parameter (filter
values moved to `GET /api/roms/filter-values`, which nothing here calls). FastAPI ignores an unknown
query parameter, so RomM answers as if it were absent: no error, no extra work, nothing exposed.
The parameter only ever turned work off, so sending it to a RomM that ignores it cannot widen what
RomM returns. The generic path already adapts: `FullAPI.prepare` sets it only when the operation
declares it. The one risk is correctness: a future RomM that rejects unknown parameters would fail
these reads loudly, which the drift check (#14) would show first.

Status: fixed for the curated modules. `curated/health.py` and `curated/sync.py` no longer send the
parameter, and `curated/endpoints.py` does not declare it. Still open: upstream's `client.py` keeps
sending it until upstream drops it.

## What was checked

### Switches and tiers

- Every generic operation goes through `Catalog.check` with the request's query, so a
  query-dependent write (`/api/saves/{id}/content` with `device_id`, S1's routes) is judged on the
  call actually made. `romm_api_read` refuses anything `is_write` flags, and anything destructive,
  before a request is built.
- Every tool has a tier; none is `costly` (by design: shared `remote.py` would refuse it in Claude
  Desktop and the mobile app). The `read` tools change nothing in RomM after S1. `romm_artifact` and
  `romm_socket` are `everyday` because they read and write under one name, so an admitted service
  token with the default tiers cannot use them.
- `confirm=true` is an argument guard, not a person's yes (audit F2, N1). README and `CLAUDE.md` say
  so.
- The narrow switches (`ROMM_ALLOW_SCAN`, `ROMM_ALLOW_SYNC`) are read only by their curated tools;
  `tests/test_switches.py` fails if one unlocks a generic operation or socket event.

### Curated tools against the generic gates

The audit asked whether any curated tool gets past a gate that the generic path enforces. For each
curated tool, its declared endpoints (`curated/endpoints.py`, which a test keeps true to the code)
were compared with the gates `Catalog.requirements()` gives them and the tool's own switch:

| Tool | Switch | Generic gates it reaches | Verdict |
|---|---|---|---|
| `collection_add_games`, `collection_remove_games` | `allow_writes` | `writes` (the membership write) | same gate |
| `collections_for_user`, `library_health`, `devices`, `save_status` | none | none | no bypass |
| `scan_platform` | `allow_scan` | `writes`, `tasks`, `files`, `destructive` (`POST /api/tasks/scan`) | narrowed by design: the scan type is the constant `quick` and the body names one resolved platform |
| `task_status` | `allow_scan` | `tasks` (`GET /api/tasks/{task_id}`) | narrowed by design: a read of one job, returning identity, status, times, and counters |
| `device_sync` | `allow_sync` | `writes`, `tasks` (push-pull) | narrowed by design: one resolved `push_pull` device, refused for any other mode |

`test_curated_tools_bypass_no_generic_gate_beyond_the_documented_ones` pins exactly these three
narrowings. Upstream's compact tools skip `Catalog` for their reads (none of which is gated) and run
`policy.check` for their three writes.

### `GET /api/users` and `GET /api/config`

Both stay behind `ROMM_ALLOW_ADMIN` on the generic path (`tests/test_compat55.py` pins it).
`GET /api/config` needs no RomM authentication at all, so the switch is the only gate; with it on,
S4 now hides the TURN credential. No curated tool reads either: they read `GET /api/users/me` only,
and return the user's ID and username, never the e-mail address
(`test_no_curated_tool_reads_users_or_config_beyond_me`). `romm_api_read` on `/api/users/me` returns
the token user's own record, e-mail included, with no switch; that is the operator's own data.

### The Access path

`remote.py` (shared) checks every request's Access assertion: RS256 only; audience, issuer, expiry,
and issued-at required; `MCP_ALLOWED_EMAILS` when set; a service token only if listed in
`MCP_ALLOWED_SERVICE_TOKENS`, and then only `MCP_AUTOMATION_TIERS`. Without Access it binds only to
loopback, refuses `--public-host`, and answers 403 to anything carrying a proxy's forwarding
headers, so a tunnel on the same machine cannot carry anyone in. Host and Origin checks block DNS
rebinding. Upstream's static bearer is gone, and setting it refuses startup. `/healthz` and
`/romm/mcp/healthz` answer without authentication and report only status, commit, and repository
(by design). Findings: N2 and N8.

### Redaction

Every tool result and error passes one hook (`secrets.install`): configured secrets by value (raw,
JSON-escaped, URL-encoded, and the Basic header form), strings under credential-like keys, and the
credential shapes `logsafe` knows. A crash inside a tool reaches the client only as "Error executing
tool <name>" (the MCP SDK's `UnexpectedToolError`). Error bodies from RomM are never echoed. Socket
events are redacted before capture, and `logs:entry` needs `ROMM_ALLOW_ADMIN`. Tokens are never tool
arguments, `Settings` hides them from `repr`, and a secret file that group or others can read is
refused. Findings: S4, N5, N10.

### Artifact and WebDAV paths

Artifacts are named by 128-bit random IDs, never by a path from the model, in a 0700 temporary
directory, opened with `O_NOFOLLOW`, checked as regular files, capped in count (16), size
(`ROMM_MAX_TRANSFER_BYTES` across all of them), chunk (32 KiB), and lifetime (one hour). WebDAV paths
are relative only, refuse `.`, `..`, `//`, `%`, `\`, `:`, `?`, `#`, and control characters, and each
segment is encoded once; `Destination` is rebuilt on the configured RomM origin. Generic path
parameters are decoded three times before the traversal check. Requests never follow redirects
(`httpx` with `follow_redirects=False`; the Socket.IO client aborts on any redirect), ignore proxy
environment variables, and allow only declared headers, never `Authorization`, `Cookie`, or `Host`.
OpenAPI references must be local, and schema validation refuses to fetch anything. Findings: S3, N4,
N5.

### RomM content reaching the model

RomM text (ROM names and summaries, collection names, usernames, device names, notes, socket event
payloads) is returned as data, bounded in length, and the server instructions say it is untrusted.
It is not otherwise filtered. Other RomM users can author some of it. Findings: N3, and S5 for text
that flows back to the operator's config.

### Dependencies

`uv.lock` pins the runtime set; `mcp` is bounded `>=2.3,<3` in `pyproject.toml` and locked at 2.4.0. `pip-audit` over a fresh
runtime environment from `uv sync --locked --no-dev` reported no known vulnerabilities on
2026-12-17; CI's `audit` job runs the same scan on every pull request and weekly, with no ignores.
Finding: N15.

### Upstream audit F7, item by item

| F7 item | Outcome |
|---|---|
| Unreferenced `create_task` in `sockets.py` | Fixed: S2 |
| One shared RomM identity behind multi-person Access | Not fixed: N2 (deploy step now, code in mcp-server-shared) |
| Unfiltered RomM text | Not fixed: N3 |
| Unvalidated integer environment variable | Fixed: S3 |
| `/healthz` unauthenticated | By design (above) |
