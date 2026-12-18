# Upstream route inventories

`romm-5.3.1-operations.json` records OpenAPI operation metadata from RomM 5.3.1.

`romm-5.4.0-routes.json` records 280 HTTP routes derived from official RomM tag
5.4.0, commit `68f71259f7c6de39fbeedff9cc9ac114c18ee250`. Router prefixes and includes,
route decorators, tags and Scope enum values were extracted from the Python AST,
without starting upstream services. Operation IDs follow FastAPI's generated name
format. This is an inventory, not a complete schema: parameter/request/response
validation uses the live OpenAPI document. The ten hidden RetroArch WebDAV methods
are excluded upstream and covered separately by the MCP's explicit supplement.

Source: https://github.com/rommapp/romm/tree/5.4.0/backend/endpoints

## `romm-5.5.2-openapi.json`: the full 5.5.2 document

The complete OpenAPI document of RomM **5.5.2** (`info.version` `5.5.2`, OpenAPI 3.1.0), exactly as
`GET /openapi.json` returned it, only re-indented. It has 234 paths, 293 operations, and 353
`components.schemas`, with parameters, request bodies, and response schemas. It is the fixture
behind `tests/test_compat55.py`, and `tests/romm_schema.py` builds example bodies from it.
5.5.2 was the latest 5.5.x release (2026-12-08) when it was recorded; the hidden RetroArch WebDAV
methods are not in it, as in 5.4 (the MCP supplies them).

Treat the document as read-only data: it describes a stock RomM and holds no library content, no
credentials, and no addresses. Do not hand-edit it. To record a newer release, repeat the steps
below and rename the file for the exact version.

### How it was recorded

A throwaway RomM container with a throwaway MariaDB, on a private Docker network, bound to the
loopback interface only, with generated secrets, and removed afterwards:

```sh
V=5.5.2
docker network create romm-fixture-net
docker volume create romm-fixture-db
docker run -d --name romm-fixture-db --network romm-fixture-net -v romm-fixture-db:/var/lib/mysql \
  -e MARIADB_ROOT_PASSWORD="$(openssl rand -hex 16)" -e MARIADB_DATABASE=romm \
  -e MARIADB_USER=romm-user -e MARIADB_PASSWORD="$DBPW" mariadb:11   # DBPW="$(openssl rand -hex 16)"
until docker exec romm-fixture-db healthcheck.sh --connect --innodb_initialized; do sleep 3; done
docker run -d --name romm-fixture-app --network romm-fixture-net -p 127.0.0.1:18055:8080 \
  -e DB_HOST=romm-fixture-db -e DB_NAME=romm -e DB_USER=romm-user -e DB_PASSWD="$DBPW" \
  -e ROMM_AUTH_SECRET_KEY="$(openssl rand -hex 32)" "rommapp/romm:$V-slim"
until curl -fs http://127.0.0.1:18055/api/heartbeat >/dev/null; do sleep 3; done
curl -s http://127.0.0.1:18055/openapi.json > openapi.raw.json     # no login is needed
docker rm -f romm-fixture-app romm-fixture-db
docker volume rm romm-fixture-db; docker network rm romm-fixture-net
python3 -c 'import json,sys; d=json.load(open("openapi.raw.json")); \
json.dump(d, open("tests/fixtures/romm-'$V'-openapi.json","w"), indent=1, ensure_ascii=False)'
```

The document is at `/openapi.json`, not `/api/openapi.json` (404). Find the latest release with
`gh api repos/rommapp/romm/releases`. The slim image (no bundled emulators) is enough: the API is
the same. The tarball of the release tag was also read, only to find what the document leaves
unsaid (see "Scan types" below); nothing in the fixture comes from it.

### What the 5.5.2 document answers

These are the items of "Not verifiable from the fixtures" in `docs/UPSTREAM-AUDIT.md`. Each is
asserted in `tests/test_compat55.py` (the test named `test_answer_N_...`), so issues #8 to #11 can
cite the schema and rely on the assertion.

1. Response schemas for every operation in section 4: answered. All are in the document, and
   `tests/romm_schema.py` builds a valid example for each (`example_body("DeviceSchema")`,
   `example_response("get", "/api/devices")`).
2. Request body of `POST /api/tasks/scan`: **`ScanPayload`**, every property optional, so an empty
   body is valid ("An empty body runs a quick scan of the whole library"). Properties: `type`
   (**`ScanType`**, default `quick`), `platforms` (platform IDs), `platform_fs_slugs` (platform
   folder names), `roms_ids`, `apis` (**`MetadataSource`** list), `launchbox_remote_enabled`. One
   platform is `{"type": "quick", "platforms": [<id>]}` or `{"platform_fs_slugs": ["<fs_slug>"]}`.
   Responds `202` with **`TaskExecutionResponse`** (`task_id`, `status`), `409` or `503` without a
   body. `ScanType` values: `new_platforms`, `quick`, `update`, `unmatched`, `complete`, `hashes`.
   The document gives no meaning for them. 5.5.2's source (`backend/endpoints/sockets/scan.py`,
   `_should_scan_rom`) says `new_platforms` "only looks for roms it has never seen" and `quick`
   "adds new roms and reconciles the files of the ones it knows"; `complete` rescans everything.
   That is source reading, not recorded behavior: the missing-from-disk flag is not described by
   the document.
3. Collections and users: `CollectionSchema` has `user_id`, `owner_username`, `is_public`,
   `is_smart`, `is_virtual`, so a client-side owner filter needs no `/api/users` call. Reads say
   "the caller's collections and other users' public collections"; `POST` and `DELETE`
   `/api/collections/{id}/roms` say "one of the caller's collections" (payload
   **`CollectionRomsPayload`**, `rom_ids`), so a token changes its own user's collections only.
   Neither collections nor saves endpoints take a user parameter. Not answered: how RomM treats a
   write to another user's collection by an administrator token (the text suggests a refusal);
   that needs a live instance. `GET /api/users` still needs `users.read`.
4. Devices: **`DeviceSchema`** has `id`, `user_id`, `name`, `platform`, `client`, `sync_mode`,
   `sync_enabled`, `sync_config`, `capabilities`, `last_seen`. `sync_mode` is **`SyncMode`**:
   `api`, `file_transfer`, `push_pull`. `POST /api/sync/devices/{device_id}/push-pull` answers
   `200` with **`SyncSessionSchema`** (`id`, `device_id`, `status` as a plain string,
   `initiated_at`, `completed_at`, `operations_planned`, `operations_completed`,
   `operations_failed`, `error_message`); the document does not list the `status` values.
   `GET /api/sync/sessions` takes `device_id`, `limit` (max 1000), `offset`.
5. Conflicts: there is no listing endpoint and no conflict field on devices, sync sessions, or
   saves. A conflict appears only as an `action` of `conflict` in **`SyncOperationSchema`**, counted
   by `total_conflict` in **`SyncNegotiateResponse`** (the result of `POST /api/sync/negotiate`,
   which starts a session and is not a read), and as **`SnapshotConflictSchema`** (`ConflictReason`
   `moved` or `moved_from_older`) from `POST /api/snapshots`. Drop "pending conflicts" from
   `devices` and `save_status`, or point to the Socket.IO `sync:conflict` event.
6. `GET /api/saves` and `GET /api/saves/{id}` with `device_id`: the parameter is described as "When
   set, each save lists the sync state of every device that has synced it" (**`DeviceSyncSchema`**
   in `SaveSchema.device_syncs`: `last_synced_at`, `is_untracked`, `is_current`). That is read
   wording, but the document does not promise it records nothing. `GET /api/saves/{id}/content`
   keeps `device_id`, `session_id`, and `optimistic` (the one that changes state, per the
   catalog). `POST /api/saves/{id}/content` is new in 5.5 and merges a save into a client's card.
7. Firmware and platforms: **`FirmwareSchema`** has `missing_from_fs` (the `missing` query
   parameter on `GET /api/firmware`: "Whether the firmware is missing from the filesystem"),
   `is_verified`, and hashes. **`PlatformSchema`** has `fs_slug` (the folder name), `slug`,
   `firmware` (a list), `firmware_count`, and `missing_from_fs`. `GET /api/platforms/filesystem`
   returns `PlatformSchema` rows ("platform folders on disk that have no database row yet"). No
   endpoint or field lists the firmware a platform requires: "platforms missing firmware" can only
   be platforms whose `firmware_count` is 0, as the audit expected. `GET /api/stats` returns
   **`StatsReturn`**: `PLATFORMS`, `ROMS`, `SAVES`, `STATES`, `SCREENSHOTS`,
   `TOTAL_FILESIZE_BYTES`, and with `include_platform_stats` also `METADATA_COVERAGE` and
   `REGION_BREAKDOWN` by platform. `GET /api/config` returns **`ConfigResponse`** with
   `PLATFORMS_BINDING` (a string map); the binding to add is **`PlatformBindingPayload`**
   (`fs_slug`, `slug`).
8. Operation IDs, paths, and parameters named in the audit: all kept (see
   `AUDIT_SECTION_4` in the test). Differences from 5.4.0: three operation IDs changed because
   `{id}` became `{file_id}` in the ROM file routes (`get_romfile_api_roms__file_id__files_get`,
   `get_romfile_content_api_roms__file_id__files_content__file_name__get`,
   `patch_rom_api_roms__file_id__patch_post`), and `GET /api/roms` `limit` is at most 1000. New in
   5.5 are the channels, snapshots, and `/api/saves/layouts` routes, `GET /api/roms/filter-values`,
   and `POST /api/saves/{id}/content`.

Task status (for #9): `GET /api/tasks/{task_id}` answers with one of seven
`*TaskStatusResponse` schemas (`task_type` `scan`, `conversion`, `cleanup`, `update`, `sync`,
`watcher`, `generic`); for a scan, **`ScanTaskStatusResponse`** has `status` (**`JobStatus`**:
`created`, `queued`, `started`, `finished`, `failed`, `deferred`, `scheduled`, `stopped`,
`canceled`, `rate_limited`, `ready_to_enqueue`), `started_at`, `ended_at`, and `meta.scan_stats`
(**`ScanStats`**: `scanned_roms`, `new_roms`, `new_files`, `updated_roms`, `scanned_platforms`,
`new_firmware`, ...). `GET /api/tasks/status` returns the same variants as a list, most recent first.
Both need scope `tasks.run`.

### The example-body helper

`tests/romm_schema.py`, imported in tests as `from romm_schema import example_body`. It builds the
smallest valid body from the recorded document and checks it against the schema before returning
it, so a mock response cannot drift from what RomM sends:

```python
from romm_schema import example_body, example_response, example_request, validate_response

device = example_body("DeviceSchema", name="Handheld", sync_mode="push_pull")
started = example_response("post", "/api/tasks/scan", "202", task_id="job-1", status="queued")
body = example_request("post", "/api/collections/{id}/roms", rom_ids=[1, 2])
validate_response("get", "/api/devices", [device])        # raises jsonschema.ValidationError
```

`full_example_body` also fills optional properties. Generated values are generic (`example`,
`example.com`, `1`); pass what the test is about as keywords.
