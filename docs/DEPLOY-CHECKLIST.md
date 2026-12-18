# Deploy checklist

The steps to take `mcp-server-romm` live as an OpenRC service behind Cloudflare Tunnel and Cloudflare
Access, in order. Each step is a command (run as root on the service host unless it says otherwise)
or a place in a UI. Every name and address here is a placeholder: `romm.example.com` or
`192.0.2.10` for RomM, `mcp.example.com` for the public hostname, `example.cloudflareaccess.com` for
the Access team domain, and `you@example.com` for you. Put your real values only in
`/etc/mcp-server-romm/env` and the token file on the host, never in this repository.

`docs/SECURITY-REVIEW.md` says why several steps are here; the finding IDs (N1, N2, ...) point to it.

| Setting | Value |
|---|---|
| Service (OpenRC) | `mcp-server-romm` (`/etc/init.d/mcp-server-romm`), runs as user `mcp-romm` |
| Listens on | `127.0.0.1:8719`, MCP endpoint `/romm/mcp` |
| Health | `GET /healthz` and `GET /romm/mcp/healthz`, no auth, report the installed commit |
| Settings | `/etc/mcp-server-romm/env` (`root:mcp-romm`, 0640) |
| RomM token | `/etc/mcp-server-romm/romm-token` (`mcp-romm`, 0400), named by `ROMM_TOKEN_FILE` |
| Artifact storage | `ROMM_TRANSFER_DIRECTORY=/var/lib/mcp-server-romm/transfer` (`mcp-romm`, 0700), capped by `ROMM_MAX_TRANSFER_BYTES` |
| Log | `/var/log/mcp-server-romm/server.log` |

## Before you start

1. The host: an Alpine container or VM with OpenRC that reaches RomM over the LAN and runs
   `cloudflared` on the same machine (so the server can keep its `127.0.0.1` bind).
2. RomM 5.3.1 or later (5.5.2 is the newest tested; `scan_platform` needs 5.4). Check from the host:

   ```sh
   wget -qO- https://romm.example.com/api/heartbeat | head -c 200; echo
   ```

   It prints JSON with `"VERSION"`. Use RomM's HTTPS front door if it has one: with `http://`, the
   token crosses the LAN in clear text (N11).
3. Port 8719 is free. Nothing should print:

   ```sh
   netstat -ltn | grep ':8719 '
   ```

## The RomM token

4. **RomM web UI, signed in as the user this server should act as**: your profile, then **Client API
   tokens**, then create one named `mcp-server-romm`. Every Access user of this server acts as this
   one RomM user (N2), so pick the user whose collections and saves you want managed. Grant only the
   scopes for what you will use (README, "Creating a dedicated RomM API token"); for the read tools
   with every switch off:

   `me.read`, `roms.read`, `platforms.read`, `collections.read`, `roms.user.read`, `firmware.read`,
   `devices.read`, `assets.read`

   Copy the token now: RomM shows it once.

## Install

5. Install the code, the service user, the init script, and the env file (a rerun upgrades and never
   touches the env file or `/var/lib/mcp-server-romm`). From a checkout at the commit you reviewed:

   ```sh
   apk add --no-cache git
   git clone https://github.com/SDNick484/mcp-server-romm.git /root/mcp-server-romm
   git -C /root/mcp-server-romm checkout <commit-or-tag>
   sh /root/mcp-server-romm/deploy/alpine/install.sh /root/mcp-server-romm
   ```

   With no argument, `install.sh` installs `main` as of now instead. If ha-deploy manages the host,
   adopt the repository there instead (`deploy/app.toml`); the steps below are the same.
6. Put the token in a file only the service user can read, never in the env file (it would show in
   `/proc/<pid>/environ`):

   ```sh
   install -m 0600 -o mcp-romm -g mcp-romm /dev/null /etc/mcp-server-romm/romm-token
   vim /etc/mcp-server-romm/romm-token          # paste the token on one line, save
   chmod 0400 /etc/mcp-server-romm/romm-token
   ```

## The env file, local first

7. `vim /etc/mcp-server-romm/env` and set exactly these (the rest of the file stays commented):

   ```sh
   # RomM's base URL without /api (or http://192.0.2.10:8080 on the LAN)
   ROMM_URL=https://romm.example.com
   ROMM_TOKEN_FILE=/etc/mcp-server-romm/romm-token
   # ROMM_TOKEN stays commented: setting both is a startup error

   # All nine switches stay false at go-live. Turn one on later only for a feature you use
   # (step 16). DESTRUCTIVE, ADMIN, and AUTH stay false on this service for good (N1).
   ROMM_ALLOW_WRITES=false
   ROMM_ALLOW_DESTRUCTIVE=false
   ROMM_ALLOW_ADMIN=false
   ROMM_ALLOW_AUTH=false
   ROMM_ALLOW_FILES=false
   ROMM_ALLOW_TASKS=false
   ROMM_ALLOW_REALTIME=false
   ROMM_ALLOW_SCAN=false
   ROMM_ALLOW_SYNC=false

   # Artifact storage (only used with ROMM_ALLOW_FILES): an existing directory the service user
   # owns, and the cap in bytes across all artifacts (a whole number above 0, or startup fails).
   ROMM_TRANSFER_DIRECTORY=/var/lib/mcp-server-romm/transfer
   ROMM_MAX_TRANSFER_BYTES=67108864

   MCP_HTTP_BIND=127.0.0.1
   MCP_HTTP_PORT=8719
   MCP_HTTP_PATH=/romm/mcp
   ```

   Leave `ROMM_PASSWORD`, `ROMM_SESSION_COOKIE`, and `ROMM_DEVICE_TOKEN` unset: nothing at go-live
   uses them.
8. Start it and enable it at boot:

   ```sh
   rc-update add mcp-server-romm default
   rc-service mcp-server-romm start
   ```

9. Check it locally. The first answers `{"status": "ok", "commit": ..., "repo": ...}` with the
   commit you installed; the second answers an `event: message` whose `serverInfo` is `romm-mcp`
   (without Access configured yet, the server serves requests that start on this machine):

   ```sh
   curl -fsS http://127.0.0.1:8719/romm/mcp/healthz; echo
   curl -sS -X POST http://127.0.0.1:8719/romm/mcp \
     -H 'content-type: application/json' -H 'accept: application/json, text/event-stream' \
     -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"curl","version":"0"}}}' \
     | head -c 300; echo
   tail -n 20 /var/log/mcp-server-romm/server.log
   ```

## Cloudflare Tunnel and Access

10. **Cloudflare Zero Trust dashboard, Networks, Tunnels**: open the tunnel this host's `cloudflared`
    runs, then its public hostnames (published application routes), and add one: hostname
    `mcp.example.com`, path `romm/*`, service `http://localhost:8719`. Several servers can share the
    hostname, one path each.
11. **Zero Trust, Access, Applications**: add a **self-hosted** application for `mcp.example.com`
    with path `romm/*`. Policy: **Allow**, include **Emails** `you@example.com` and nobody else.
    Turn on **Managed OAuth** for it, so Claude's connector signs in through Access. Save, then copy
    the application's **Application Audience (AUD) tag** from its overview. Your team domain is under
    **Settings, Custom pages** (`example.cloudflareaccess.com`).
12. Add the Access settings to `/etc/mcp-server-romm/env` and restart:

    ```sh
    MCP_PUBLIC_HOSTS=mcp.example.com
    CF_ACCESS_TEAM_DOMAIN=example.cloudflareaccess.com
    CF_ACCESS_AUD=<the AUD tag from step 11>
    # Required here, not optional (N2)
    MCP_ALLOWED_EMAILS=you@example.com
    # MCP_ALLOWED_SERVICE_TOKENS stays unset: every Access service token gets 403
    # MCP_AUTOMATION_TIERS stays unset (read,power-off); never add everyday without reading N8
    ```

    ```sh
    rc-service mcp-server-romm restart
    ```

    Never add `--insecure-no-auth` to `MCP_SERVE_ARGS`.
13. Check the gates. On the host, a request without an Access assertion now gets 403, and the health
    check still answers:

    ```sh
    curl -s -o /dev/null -w '%{http_code}\n' -X POST http://127.0.0.1:8719/romm/mcp   # 403
    curl -fsS http://127.0.0.1:8719/romm/mcp/healthz; echo                            # ok
    ```

    From a machine with no Access session (a phone off Wi-Fi, or a private browser window), open
    `https://mcp.example.com/romm/mcp`: Access's login page must appear, never an answer from the
    server.

## The connector

14. **Claude (Desktop, web, or mobile), Settings, Connectors, Add custom connector**: URL
    `https://mcp.example.com/romm/mcp`, then sign in through Access as `you@example.com`. For Claude
    Code:

    ```sh
    claude mcp add --transport http romm https://mcp.example.com/romm/mcp
    ```

15. Ask Claude "list my RomM platforms". It calls `list_platforms` and shows your platforms with ROM
    counts. The tool list should show no write tools (`create_collection`, `romm_api_write`) and no
    `scan_platform` or `device_sync`, because every switch is off.

## After go-live

16. Turning on a feature: set its switch in `/etc/mcp-server-romm/env`, add the RomM scopes it needs
    to the token (README, "Creating a dedicated RomM API token"), and
    `rc-service mcp-server-romm restart`. One at a time; `ROMM_ALLOW_SCAN` and `ROMM_ALLOW_SYNC` are
    the narrow ones. Keep `ROMM_ALLOW_DESTRUCTIVE`, `ROMM_ALLOW_ADMIN`, and `ROMM_ALLOW_AUTH` off on
    this service; do that work from Claude Code over stdio on a machine you sit at (N1).
17. After upgrading RomM: `rc-service mcp-server-romm restart`, so the generic tools reload RomM's
    OpenAPI document and its gates (N13).
18. Upgrading this server: rerun step 5 at the new commit, then `rc-service mcp-server-romm restart`
    and step 9's health check, which reports the new commit.
19. If the token appears in a log, a result, or a screenshot: delete it in RomM (**Client API
    tokens**), repeat steps 4 and 6, and restart.
