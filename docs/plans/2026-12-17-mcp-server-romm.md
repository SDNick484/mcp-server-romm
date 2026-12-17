# Plan: mcp-server-romm

An MCP server for a self-hosted [RomM](https://github.com/rommapp/romm) library, built on
sharkusmanch/romm-mcp (see `docs/UPSTREAM.md`) and shaped like its sibling servers
(SDNick484/mcp-server-misterfpga, SDNick484/mcp-server-batocera, and the others that share
SDNick484/mcp-server-shared). Each task below is one prompt issue and one pull request.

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

### Task 1: upstream audit

Read all of upstream's code and tests and write `docs/UPSTREAM-AUDIT.md`: what already exists,
mapped against every task below (tool by tool, switch by switch), which enhancements upstream already
covers and should be dropped or narrowed, and which RomM endpoints each curated tool in Tasks 8 to 11
would use, checked against upstream's 5.4 fixtures. Recommend edits to this plan and to the open
issues; apply the plan edits in the same pull request.

### Task 2: scaffold and sibling conventions

- Distribution name `mcp-server-romm` (PyPI name is free; `mcp-romm` is another project), console
  script `mcp-server-romm`, `python -m romm_mcp`, version in `src/romm_mcp/__init__.py`.
- `CLAUDE.md`, `CONTRIBUTING.md`, `CHANGELOG.md` like the siblings'; the verification gate
  (`ruff check`, `ruff format --check`, type checking if the imported code can pass it, `pytest`,
  `python scripts/sync_shared.py --check`) written in `CLAUDE.md` and run by CI.
- Join mcp-server-shared: `scripts/sync_shared.py`, `shared.lock` (package `romm_mcp`), modules
  `remote`, `logsafe`, and `tasks` with their shared tests, and the `shared-drift` CI job. Exclude
  what is not used.
- The privacy check the siblings use, if they have one in CI or pre-commit; otherwise say so.
- `LICENSE` keeps upstream's copyright notice and adds this project's. README restructured like the
  siblings', crediting upstream.
- CI like the siblings' (`test` matrix, `audit`, `shared-drift`), actions pinned to commits. A
  `release.yml` may exist but nothing is tagged or published.

### Task 3: Streamable HTTP behind Cloudflare Access

`serve --http` on shared `remote.py`: verifies the Access assertion on every request, serves only its
own machine without Access, and honors `MCP_HTTP_BIND`, `MCP_HTTP_PORT` (8719, the next free port
after the siblings' 8709 to 8718), `MCP_HTTP_PATH` (`/romm/mcp`), `MCP_PUBLIC_HOSTS`,
`CF_ACCESS_TEAM_DOMAIN`, `CF_ACCESS_AUD`, `MCP_ALLOWED_EMAILS`, and the service-token settings. Every
tool gets a `@tier(...)`. Decide, and document, what happens to upstream's static-bearer HTTP mode.
`tests/test_http_tools.py` covers the real tools over HTTP with signed Access assertions.

### Task 4: deploy layout

`deploy/alpine/` (`install.sh`, `mcp-server-romm.initd`, `env.example`, `run.sh`, `smoke-test.sh`,
`commit.sh`), `deploy/app.toml`, `deploy/release/` (`build.sh`, `rehearse.sh`), and `deploy/docker/`,
following mcp-server-misterfpga's layout: service and user names, `/etc/mcp-server-romm/env`,
`/var/lib/mcp-server-romm`, `/var/log/mcp-server-romm`, `/opt/mcp-server-romm`. The installer never
overwrites existing data or config. CI gains the `alpine`, `release`, and `docker` jobs. Nothing is
deployed.

### Task 5: secrets

`ROMM_TOKEN_FILE` (and file forms for the other secrets), refusal when both the variable and the file
are set, redaction of tokens and credential-like fields from tool responses and logs through shared
`logsafe`, a test that no tool takes a token argument, and README instructions for creating a
dedicated RomM client API token with the minimum scopes per feature.

### Task 6: narrow switches, confirm, and the curated-tool registry

- `ROMM_ALLOW_SCAN` (the scan tool only) and `ROMM_ALLOW_SYNC` (the device sync tool only), so those
  tools do not need the broad files or destructive switches. Upstream's switches stay as they are.
- Destructive operations need `confirm=true` in addition to their switch.
- `src/romm_mcp/curated/__init__.py`: where curated tools register, one entry per line, each naming
  the single switch it needs, listed ahead of the generic API tools in descriptions.

### Task 7: RomM 5.5 fixtures and compatibility

Record the OpenAPI schema of a RomM 5.5.x release as a test fixture (run the `rommapp/romm` container
or download the schema), add compatibility tests like upstream's for 5.4, and state the tested RomM
versions in the README.

### Task 8: curated collection tools

`collection_add_games(collection, query or rom_ids)`, `collection_remove_games(...)`,
`collections_for_user(user)`. Resolve names to IDs, refuse ambiguity by naming the candidates, and
report exactly what changed. Thin, typed wrappers; reuse upstream's verified membership write.

### Task 9: scan and task tools

`scan_platform(platform)`: a quick, new-files scan of one platform only, never a full or destructive
rescan, gated by `ROMM_ALLOW_SCAN`. `task_status()`: running and recent tasks, such as scan progress.

### Task 10: library health

`library_health()`: unidentified ROMs, folders not matched to a platform (with the `config.yml`
binding to add), and platforms missing firmware. Read only.

### Task 11: devices and saves

`devices()`: registered devices with sync mode, last sync, and pending conflicts.
`save_status(game, user optional)`: latest save per device, plus conflicts.
`device_sync(device)`: trigger push-pull for a `push_pull` device, gated by `ROMM_ALLOW_SYNC`.

### Task 12: server instructions and routing

Server instructions: this server is for the library and catalog, collections, saves, and sync.
Launching or playing a game on a MiSTer belongs to mcp-server-misterfpga; on an arcade cabinet, to
mcp-server-batocera. Spell out the difference between RomM device sync and the MiSTer server's own
save backup. Curated tools come first in descriptions; the generic tools are the fallback.

### Task 13: routing eval cases (in mcp-server-shared)

A `romm` snapshot and routing cases in the shared eval harness, for example: "is Super Metroid in my
library" (romm), "launch Super Metroid on the MiSTer" (misterfpga), "add the Kirby games to a user's
collection" (romm), "sync saves for the office MiSTer" (romm `device_sync`), "back up the MiSTer
saves to the NAS" (misterfpga). This is a pull request in SDNick484/mcp-server-shared.

### Task 14: keeping up with RomM

A CI job, weekly and on pull requests, that gets the OpenAPI schema of the latest RomM release and
checks that every endpoint the curated tools use still exists with compatible parameters; on the
schedule it opens an issue when something drifts. An optional integration test against a live
instance that runs only when an environment variable is set.

### Task 15: sync on "game stopped" (optional, off by default)

Decide between an MQTT subscriber in this server (aiomqtt, a config-defined mapping from the
siblings' play-tracker devices to RomM devices, calling `device_sync`) and a Home Assistant
automation that calls this server with an Access service token. Write the comparison. Build the
subscriber only if it is the better fit; otherwise document the automation and build nothing.

### Task 16: security review and deploy checklist

A security review pass like the siblings', and `docs/DEPLOY-CHECKLIST.md` for going live: service
name, port, environment variables, token setup, and the Cloudflare Access hostname.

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
