# Sync when a game stops

Decision: **do not build an MQTT subscriber into this server. Use a Home Assistant automation that
calls `device_sync` with an Access service token.** This document is the whole deliverable of
plan Task 15 (issue #15); no code was added.

## The question

When a game ends on a MiSTer or a Batocera machine, RomM should run a push-pull save sync for that
machine's RomM device, so the next device starts from the latest save. Two ways to trigger it:

1. **Subscriber**: `src/romm_mcp/mqtt_sync.py` in this server, using `aiomqtt`, a config mapping from
   play-tracker device to RomM device, calling `device_sync` itself.
2. **Automation**: a Home Assistant automation that fires on the same MQTT event and calls this
   server's `device_sync` tool over HTTP.

## What the trackers publish

Both siblings (`mcp-server-misterfpga`'s `track.py`, `mcp-server-batocera`'s `playtracker/`) publish
the same topics to Home Assistant's broker, so one trigger covers every machine:

| Topic | Retained | Payload |
| --- | --- | --- |
| `<prefix>/<host>/now_playing` | yes | `{"state": "playing", game, system, rom, source, started, ...}` or `{"state": "idle"}` |
| `<prefix>/<host>/last_session` | yes | `{game, system, rom, source, started, ended, duration_s, ...}` |
| `<prefix>/<host>/session` | no (event) | `{"event_type": "session_start" or "session_end", ...}` |
| `<prefix>/<host>/activity` | yes | `menu`, `playing`, or `off` |
| `<prefix>/_tracker/status` | yes | `online` or `offline` (the tracker's last will) |

`<prefix>` is `misterfpga` or `batocera` by default; `<host>` is a slug such as `living_room`.
"Game stopped" is the non-retained `session` event with `event_type` `session_end`. Sessions shorter
than the tracker's minimum (60 seconds by default) are not published, so a menu flicker never fires
it. Home Assistant already has these as an `event` entity per machine, so the trigger exists
without writing any subscriber.

## Comparison

| | Subscriber in this server | Home Assistant automation |
| --- | --- | --- |
| Process model | Needs a long-lived background task. Over stdio the server lives only as long as one client session; over HTTP it is stateless per request. A real subscriber means a second service next to `serve`, as the siblings' `track` is. | None. Home Assistant is already the long-lived process that hears the event. |
| Missed events | Must handle broker reconnects and a down server itself; a non-retained event is lost while it is away. | Home Assistant owns the broker connection and can retry or queue. |
| Mapping tracker to RomM device | A new config file in this repo's settings, kept in step with two other repos' naming. | One line per machine in the automation, next to the entities it already knows. |
| New secrets and surface | Broker host and credentials in this server's environment, an outbound broker connection, and an optional dependency (`aiomqtt`) in an MCP server that is itself attack surface. | None added to this server. Home Assistant already holds the broker credentials. |
| Authorization | Calls the tool in process: no tier, no Access identity, no audit line per call. | Goes through Access and the tier check like any caller, so each sync is an authenticated, logged request. |
| Cost to the tool surface | Needs `ROMM_ALLOW_SYNC` on, plus the subscriber's own switch. | Needs `ROMM_ALLOW_SYNC` on, and the token's tiers widened (below). |
| Testing | A fake broker and a task lifecycle. | An example automation; nothing in this repo to test. |

The subscriber's only real advantage is one fewer moving part in Home Assistant. That does not
outweigh a second always-on service, a broker credential, and a new dependency here, and the
siblings already show that the tracker belongs in its own process. So the automation wins.

## The cost of the automation: the token's tiers

An Access **service token is refused (403) unless its client ID is in `MCP_ALLOWED_SERVICE_TOKENS`**,
and an admitted one may use only the tiers in `MCP_AUTOMATION_TIERS`, which defaults to `read` and
`power-off`. It can never use `costly`. `device_sync` is an `everyday` tool, so the automation needs:

```sh
MCP_ALLOWED_SERVICE_TOKENS=sync-token.access
MCP_AUTOMATION_TIERS=read,everyday
ROMM_ALLOW_SYNC=true
```

Adding `everyday` also lets that token call every other `everyday` tool: `create_collection`,
`update_collection_roms`, `update_rom_progress`, `romm_api_write` (as far as the write switches
allow), `romm_artifact`, and `romm_socket`. Two mitigations, both already in the server:

- **The switches still apply.** `everyday` only admits the call; each tool's own switch decides
  whether it is registered. Leave `ROMM_ALLOW_WRITES`, `ROMM_ALLOW_TASKS`, `ROMM_ALLOW_FILES`,
  `ROMM_ALLOW_DESTRUCTIVE`, and `ROMM_ALLOW_SCAN` off on the deployment this token talks to, and
  only `ROMM_ALLOW_SYNC=true` remains as an extra capability. The curated collection and progress
  tools stay the exposure to weigh.
- **A dedicated token and deployment.** If that exposure is too wide, run a second instance of this
  server (own port, own env file) with the narrow switches only, and give the token to that one.
  A person's Access login keeps full use of the main instance.

Rotate the token like any Access service token, and scope its Access policy to the one hostname and
path.

## Example automation (generic)

Home Assistant's `rest_command` can post to the server's Streamable HTTP endpoint. Everything below
is a placeholder; `device` is the RomM device's ID or exact name.

```yaml
# configuration.yaml
rest_command:
  romm_device_sync:
    url: "https://mcp.example.com/romm/mcp"
    method: post
    headers:
      CF-Access-Client-Id: !secret romm_access_client_id
      CF-Access-Client-Secret: !secret romm_access_client_secret
      Content-Type: application/json
      Accept: application/json, text/event-stream
    payload: >-
      {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
       "params": {"name": "device_sync", "arguments": {"device": "{{ device }}"}}}
    timeout: 30
```

```yaml
# automations.yaml
- alias: Sync saves when a game stops
  mode: queued
  trigger:
    - platform: mqtt
      topic: "+/+/session"
      value_template: "{{ value_json.event_type }}"
      payload: session_end
  condition:
    - condition: template
      value_template: "{{ trigger.topic.split('/')[1] in ['living_room', 'arcade'] }}"
  action:
    - service: rest_command.romm_device_sync
      data:
        device: >-
          {{ {'living_room': 'Living Room MiSTer', 'arcade': 'Arcade Cabinet'}
             [trigger.topic.split('/')[1]] }}
```

The mapping from tracker host to RomM device is the dictionary in the last action. Add a short
`delay` before the call if the machine writes its saves a moment after the session ends.

`device_sync` answers only that RomM accepted the request, and it never auto-retries, so the
automation should not either: a failed call is better surfaced as a Home Assistant notification than
repeated. `mode: queued` keeps two machines stopping together from dropping one.

## What RomM already has, and why it does not help

Found in the upstream audit so they are not rediscovered:

- `POST` and `DELETE /api/activity/heartbeat` ("Immediately clear an active session for a device (e.g.
  on graceful exit)") track play activity for RomM's own UI. Clearing a session does not trigger a
  sync.
- The `devices` Socket.IO service reports device state to clients. It does not trigger a sync either.

Neither is a substitute for calling `device_sync` on the stop event.

## Unverified

Not run against a live RomM or Home Assistant. Unconfirmed: that a single stateless
`tools/call` POST without an `initialize` round trip is accepted by the SDK's stateless JSON mode
(if not, send `initialize` first, or use Home Assistant's MCP client integration instead of
`rest_command`); and what a real push-pull response body looks like (see `device_sync`'s note).
