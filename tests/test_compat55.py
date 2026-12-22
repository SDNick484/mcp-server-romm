"""RomM 5.5 compatibility, against the full OpenAPI document recorded from RomM 5.5.2.

Same checks as `test_compat54.py` (every operation describable and enabled with every switch on,
counts pinned), then the endpoints the curated tools (plan Tasks 8 to 11) depend on, with the
parameters they use, then what the document says about the questions
`docs/UPSTREAM-AUDIT.md` ("Not verifiable from the fixtures") left open. The README beside the
fixture lists the answers by schema name.

A failure here after the fixture is re-recorded means RomM changed something a curated tool
relies on: read the failing assertion's message before adjusting it.
"""

# ruff: noqa: E501
# (the endpoint table below is one row per operation, and operation IDs are long)

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from jsonschema import ValidationError

from romm_mcp.catalog import Catalog
from romm_mcp.webdav import DAV_METHODS, DAV_METHODS_55, DAV_PATH, webdav_operations
from romm_schema import (
    example_body,
    example_request,
    example_response,
    full_example_body,
    load_document,
    operation,
    resolve,
    schema_names,
    validate,
    validate_response,
)

HTTP_METHODS = ("get", "head", "post", "put", "patch", "delete", "options")
SWITCHES = ("writes", "admin", "files", "tasks", "destructive", "auth", "realtime")
# The supplement `Catalog` adds for versions 5.5 and later: the 5.4 set (10) plus COPY.
DAV_OPERATIONS = len(DAV_METHODS) + len(DAV_METHODS_55)
# 5.4.0 operation IDs that 5.5.2 no longer has: the file routes' `{id}` became `{file_id}`.
RENAMED_SINCE_54 = {
    "get_romfile_api_roms__id__files_get",
    "get_romfile_content_api_roms__id__files_content__file_name__get",
    "patch_rom_api_roms__id__patch_post",
}


def all_switches() -> SimpleNamespace:
    return SimpleNamespace(**{"allow_" + name: True for name in SWITCHES})


@pytest.fixture(scope="module")
def document() -> dict:
    return load_document()


@pytest.fixture(scope="module")
def catalog(document) -> Catalog:
    return Catalog(document, all_switches())


def operations(document):
    return [
        (method, path, spec)
        for path, item in document["paths"].items()
        for method, spec in item.items()
        if method in HTTP_METHODS
    ]


def param_names(document, method, path):
    return {p["name"] for p in operation(method, path, document).get("parameters", [])}


# --- the recorded document -------------------------------------------------------------------


def test_document_is_the_recorded_552_release(document):
    assert document["openapi"].startswith("3.1")
    assert document["info"]["version"] == "5.5.2"
    assert len(document["paths"]) == 234
    assert len(operations(document)) == 293
    assert len(document["components"]["schemas"]) == 353
    assert len(schema_names(document)) == 353


def test_every_operation_is_describable_and_enabled_with_all_switches(document, catalog):
    assert len(catalog.operations) == 293 + DAV_OPERATIONS
    assert len({(op.method, op.path) for op in catalog.operations.values()}) == (
        293 + DAV_OPERATIONS
    )
    for operation_id, op in catalog.operations.items():
        assert catalog.describe(operation_id)["operation"]["enabled"]
        catalog.check(op)


def test_the_55_supplement_adds_copy_to_the_54_set(document, catalog):
    ids = {op.id for op in catalog.operations.values() if op.path == DAV_PATH}
    assert ids == {"romm_webdav_" + m for m in (*DAV_METHODS, *DAV_METHODS_55)}
    assert set(webdav_operations((5, 5))[DAV_PATH]) == set(DAV_METHODS) | set(DAV_METHODS_55)
    assert len(webdav_operations((5, 4))[DAV_PATH]) == len(DAV_METHODS) == 10
    assert "copy" not in webdav_operations((5, 4))[DAV_PATH]
    assert "romm_webdav_copy" in catalog.operations
    assert not any(path == DAV_PATH for path in document["paths"])  # RomM hides it from OpenAPI


def test_every_schema_reference_resolves(document):
    refs = []

    def walk(node):
        if isinstance(node, dict):
            if "$ref" in node:
                refs.append(node["$ref"])
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(document)
    assert len(refs) > 500
    for ref in set(refs):
        assert ref.startswith("#/components/schemas/"), ref
        resolve(ref, document)


def test_catalog_describes_a_recorded_schema(catalog):
    described = catalog.describe(
        "start_scan_api_tasks_scan_post", "#/components/schemas/ScanPayload"
    )
    assert set(described["schema"]["properties"]) >= {"type", "platforms", "platform_fs_slugs"}


def test_every_54_operation_id_survives_except_the_renamed_file_routes(document):
    rows = json.loads((Path(__file__).parent / "fixtures/romm-5.4.0-routes.json").read_text())
    ids_54 = {row["operationId"] for row in rows}
    ids_55 = {spec["operationId"] for _, _, spec in operations(document)}
    assert ids_54 - ids_55 == RENAMED_SINCE_54
    assert {
        "get_romfile_api_roms__file_id__files_get",
        "get_romfile_content_api_roms__file_id__files_content__file_name__get",
        "patch_rom_api_roms__file_id__patch_post",
    } <= ids_55


# --- the switches still gate the new surface ---------------------------------------------------


@pytest.mark.parametrize(
    "method,path,gates",
    [
        ("post", "/api/tasks/scan", {"writes", "tasks", "files", "destructive"}),
        ("post", "/api/sync/devices/{device_id}/push-pull", {"writes", "tasks"}),
        ("post", "/api/saves/{id}/content", {"writes", "files"}),
        ("post", "/api/collections/{id}/roms", {"writes"}),
        ("delete", "/api/collections/{id}/roms", {"writes"}),
        ("get", "/api/tasks/{task_id}", {"tasks"}),
        ("get", "/api/tasks/status", {"writes", "tasks"}),
        ("get", "/api/config", {"admin"}),
        ("get", "/api/users", {"admin"}),
    ],
)
def test_gates_on_real_5_5_operations(catalog, document, method, path, gates):
    op = next(o for o in catalog.operations.values() if (o.method, o.path) == (method, path))
    assert gates <= set(catalog.requirements(op))


@pytest.mark.parametrize(
    "method,path",
    [
        ("get", "/api/collections"),
        ("get", "/api/collections/{id}"),
        ("get", "/api/roms"),
        ("get", "/api/platforms"),
        ("get", "/api/platforms/filesystem"),
        ("get", "/api/firmware"),
        ("get", "/api/devices"),
        ("get", "/api/devices/online"),
        ("get", "/api/sync/sessions"),
        ("get", "/api/saves"),
        ("get", "/api/saves/summary"),
        ("get", "/api/stats"),
    ],
)
def test_curated_reads_need_no_switch(catalog, method, path):
    op = next(o for o in catalog.operations.values() if (o.method, o.path) == (method, path))
    assert catalog.requirements(op) == []


# --- the endpoints the curated tools use (UPSTREAM-AUDIT.md section 4) -------------------------

# method, path, operationId, scopes, parameters the tool passes
# fmt: off
AUDIT_SECTION_4 = [
    # 4.1 collections
    ("get", "/api/collections", "get_collections_api_collections_get", ["collections.read"], set()),
    ("get", "/api/collections/{id}", "get_collection_api_collections__id__get", ["collections.read"], {"id"}),
    ("post", "/api/collections/{id}/roms", "add_roms_to_collection_api_collections__id__roms_post", ["collections.write"], {"id"}),
    ("delete", "/api/collections/{id}/roms", "remove_roms_from_collection_api_collections__id__roms_delete", ["collections.write"], {"id"}),
    ("get", "/api/roms", "get_roms_api_roms_get", ["roms.read"], {"search_term", "platform_ids", "collection_id", "limit", "offset", "with_total", "matched", "missing"}),
    ("get", "/api/users", "get_users_api_users_get", ["users.read"], set()),
    ("get", "/api/users/me", "get_current_user_api_users_me_get", ["me.read"], set()),
    ("get", "/api/collections/smart", "get_smart_collections_api_collections_smart_get", ["collections.read"], set()),
    ("get", "/api/collections/virtual", "get_virtual_collections_api_collections_virtual_get", ["collections.read"], set()),
    # 4.2 scan and task status
    ("get", "/api/platforms", "get_platforms_api_platforms_get", ["platforms.read"], set()),
    ("get", "/api/platforms/filesystem", "get_filesystem_platforms_endpoint_api_platforms_filesystem_get", ["platforms.read"], set()),
    ("post", "/api/tasks/scan", "start_scan_api_tasks_scan_post", ["tasks.run"], set()),
    ("get", "/api/tasks", "list_tasks_api_tasks_get", ["tasks.run"], set()),
    ("get", "/api/tasks/status", "get_tasks_status_api_tasks_status_get", ["tasks.run"], set()),
    ("get", "/api/tasks/{task_id}", "get_task_by_id_api_tasks__task_id__get", ["tasks.run"], {"task_id"}),
    ("post", "/api/tasks/run/{task_name}", "run_single_task_api_tasks_run__task_name__post", None, {"task_name"}),
    # 4.3 library health
    ("get", "/api/platforms/supported", "get_supported_platforms_endpoint_api_platforms_supported_get", ["platforms.read"], set()),
    ("get", "/api/firmware", "get_platform_firmware_api_firmware_get", ["firmware.read"], {"platform_id", "missing"}),
    ("get", "/api/config", "get_config_api_config_get", None, set()),
    ("post", "/api/config/system/platforms", "add_platform_binding_api_config_system_platforms_post", ["platforms.write"], set()),
    ("get", "/api/stats", "stats_api_stats_get", ["roms.read"], {"include_platform_stats"}),
    # 4.4 devices and saves
    ("get", "/api/devices", "get_devices_api_devices_get", ["devices.read"], set()),
    ("get", "/api/devices/{device_id}", "get_device_api_devices__device_id__get", ["devices.read"], {"device_id"}),
    ("get", "/api/devices/online", "get_online_devices_api_devices_online_get", ["devices.read"], set()),
    ("get", "/api/sync/sessions", "get_sync_sessions_api_sync_sessions_get", ["devices.read"], {"device_id", "limit"}),
    ("get", "/api/sync/sessions/{session_id}", "get_sync_session_api_sync_sessions__session_id__get", ["devices.read"], {"session_id"}),
    ("get", "/api/saves", "get_saves_api_saves_get", ["assets.read"], {"rom_id", "rom_ids", "platform_id", "device_id", "slot"}),
    ("get", "/api/saves/summary", "get_saves_summary_api_saves_summary_get", ["assets.read"], {"rom_id"}),
    ("get", "/api/saves/{id}", "get_save_api_saves__id__get", ["assets.read"], {"id", "device_id"}),
    ("post", "/api/sync/devices/{device_id}/push-pull", "trigger_push_pull_api_sync_devices__device_id__push_pull_post", ["devices.write"], {"device_id"}),
]
# fmt: on


@pytest.mark.parametrize("method,path,operation_id,scopes,params", AUDIT_SECTION_4)
def test_audit_section_4_endpoint_exists_with_its_parameters(
    document, method, path, operation_id, scopes, params
):
    spec = operation(method, path, document)
    assert spec["operationId"] == operation_id
    if scopes is not None:
        granted = sorted(s for sec in spec["security"] for s in sec.get("OAuth2PasswordBearer", []))
        assert granted == scopes
    assert params <= param_names(document, method, path)


def test_roms_limit_maximum_is_1000_not_10000(document):
    # The 5.3.1 fixture said 10000. `search_roms` caps itself at 100, so this only matters to
    # anything that pages with `limit` (library health counts per platform).
    limit = next(
        p for p in operation("get", "/api/roms", document)["parameters"] if p["name"] == "limit"
    )
    assert limit["schema"]["maximum"] == 1000


# --- what the 5.5.2 document answers (audit, "Not verifiable from the fixtures") ---------------


def test_answer_2_scan_request_body_and_types(document):
    spec = operation("post", "/api/tasks/scan", document)
    assert spec["requestBody"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/ScanPayload"
    }
    assert "required" not in spec["requestBody"] or not spec["requestBody"]["required"]
    assert "An empty body runs a quick scan of the whole library" in spec["description"]
    payload = document["components"]["schemas"]["ScanPayload"]
    assert "required" not in payload  # every property is optional: `{}` is a valid body
    assert set(payload["properties"]) == {
        "type",
        "platforms",  # platform IDs
        "platform_fs_slugs",  # platform folder names
        "roms_ids",
        "apis",  # metadata sources
        "launchbox_remote_enabled",
    }
    assert payload["properties"]["type"]["default"] == "quick"
    assert document["components"]["schemas"]["ScanType"]["enum"] == [
        "new_platforms",
        "quick",
        "update",
        "unmatched",
        "complete",
        "hashes",
    ]
    assert set(spec["responses"]) >= {"202", "409", "503"}  # 409/503 carry no declared body
    assert spec["responses"]["202"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/TaskExecutionResponse"
    }
    # One platform, as the curated tool will send it, and the empty body, both validate.
    validate("ScanPayload", {"type": "quick", "platforms": [1]}, document)
    validate("ScanPayload", {"type": "new_platforms", "platform_fs_slugs": ["snes"]}, document)
    validate("ScanPayload", {}, document)
    with pytest.raises(ValidationError):
        validate("ScanPayload", {"type": "everything"}, document)


def test_answer_2_scan_stats_report_new_files_and_new_roms(document):
    stats = document["components"]["schemas"]["ScanStats"]["properties"]
    assert {"new_roms", "new_files", "updated_roms", "scanned_roms", "new_firmware"} <= set(stats)


def test_answer_4_device_sync_mode_values_and_fields(document):
    schemas = document["components"]["schemas"]
    assert schemas["SyncMode"]["enum"] == ["api", "file_transfer", "push_pull"]
    device = schemas["DeviceSchema"]
    assert device["properties"]["sync_mode"] == {"$ref": "#/components/schemas/SyncMode"}
    assert {"id", "name", "sync_mode", "sync_enabled", "last_seen"} <= set(device["required"])
    assert example_body("DeviceSchema", sync_mode="push_pull")["sync_mode"] == "push_pull"
    with pytest.raises(ValidationError):
        example_body("DeviceSchema", sync_mode="rsync")
    # The push-pull trigger answers with the sync session it started.
    spec = operation("post", "/api/sync/devices/{device_id}/push-pull", document)
    assert spec["responses"]["200"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/SyncSessionSchema"
    }
    assert {"status", "completed_at", "error_message", "operations_failed"} <= set(
        schemas["SyncSessionSchema"]["properties"]
    )
    assert schemas["SyncSessionSchema"]["properties"]["status"] == {
        "type": "string",
        "title": "Status",
    }


def test_answer_5_no_conflict_listing_endpoint(document):
    assert not [path for _, path, _ in operations(document) if "conflict" in path.lower()]
    schemas = document["components"]["schemas"]
    # Conflicts exist only as the result of a negotiate call (a state-changing client protocol
    # call, not a listing) and as snapshot branches.
    assert "total_conflict" in schemas["SyncNegotiateResponse"]["properties"]
    assert "conflict" in schemas["SyncOperationSchema"]["properties"]["action"]["enum"]
    negotiate = operation("post", "/api/sync/negotiate", document)
    assert negotiate["responses"]["200"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/SyncNegotiateResponse"
    }
    assert schemas["ConflictReason"]["enum"] == ["moved", "moved_from_older"]
    referring = {
        path
        for _, path, spec in operations(document)
        if "SnapshotConflictSchema" in json.dumps(spec)
    }
    assert referring == {"/api/snapshots"}
    # Neither a device nor a session nor a save has a conflict field.
    for name in ("DeviceSchema", "SyncSessionSchema", "SaveSchema", "DeviceSyncSchema"):
        assert not [k for k in schemas[name]["properties"] if "conflict" in k]


def test_answer_6_saves_per_device_state_is_read_only_text(document):
    schemas = document["components"]["schemas"]
    assert set(schemas["DeviceSyncSchema"]["properties"]) == {
        "device_id",
        "device_name",
        "last_synced_at",
        "is_untracked",
        "is_current",
    }
    for path in ("/api/saves", "/api/saves/{id}"):
        device_id = next(
            p for p in operation("get", path, document)["parameters"] if p["name"] == "device_id"
        )
        assert "lists the sync state of every device" in device_id["description"]
    # The content download is the one that records sync state; it is gated separately.
    content = operation("get", "/api/saves/{id}/content", document)
    assert {"device_id", "session_id", "optimistic"} <= {p["name"] for p in content["parameters"]}


def test_answer_7_firmware_missing_is_a_flag_and_requirements_are_not_listed(document):
    schemas = document["components"]["schemas"]
    missing = next(
        p
        for p in operation("get", "/api/firmware", document)["parameters"]
        if p["name"] == "missing"
    )
    assert missing["description"] == "Whether the firmware is missing from the filesystem."
    assert schemas["FirmwareSchema"]["properties"]["missing_from_fs"] == {
        "type": "boolean",
        "title": "Missing From Fs",
    }
    assert "is_verified" in schemas["FirmwareSchema"]["properties"]
    platform = schemas["PlatformSchema"]["properties"]
    assert {"firmware", "firmware_count", "fs_slug", "missing_from_fs"} <= set(platform)
    # Nothing names a required BIOS file: no schema field says "required", no path says "bios".
    assert not [p for _, p, _ in operations(document) if "bios" in p.lower()]
    for name in ("FirmwareSchema", "PlatformSchema"):
        assert not [k for k in schemas[name]["properties"] if "requir" in k.lower()]
    # `GET /api/platforms/filesystem` returns PlatformSchema rows, so `fs_slug` is there too.
    assert operation("get", "/api/platforms/filesystem", document)["responses"]["200"]["content"][
        "application/json"
    ]["schema"]["items"] == {"$ref": "#/components/schemas/PlatformSchema"}


def test_answer_7_stats_shape(document):
    stats = document["components"]["schemas"]["StatsReturn"]["properties"]
    assert {"PLATFORMS", "ROMS", "SAVES", "STATES", "TOTAL_FILESIZE_BYTES"} <= set(stats)
    assert {"METADATA_COVERAGE", "REGION_BREAKDOWN"} <= set(stats)  # with include_platform_stats


def test_answer_3_collections_and_saves_take_no_user_parameter(document):
    for method, path, _ in operations(document):
        if path.startswith(("/api/collections", "/api/saves")):
            names = param_names(document, method, path)
            assert not {n for n in names if "user" in n.lower()}, (method, path)
    collection = document["components"]["schemas"]["CollectionSchema"]
    assert {"user_id", "owner_username", "is_public", "is_smart", "is_virtual"} <= set(
        collection["properties"]
    )
    assert {"user_id", "owner_username"} <= set(collection["required"])
    # Reads cover the caller's own and other users' public collections; the writes say "one of
    # the caller's collections", so another user's collection is not the token's to change.
    assert (
        "caller's collections and other users' public collections"
        in operation("get", "/api/collections", document)["description"]
    )
    for method in ("post", "delete"):
        description = operation(method, "/api/collections/{id}/roms", document)["description"]
        assert "one of the caller's collections" in description
    saves = operation("get", "/api/saves", document)
    assert saves["description"] == "Retrieve saves for the current user."


def test_answer_8_task_status_endpoints(document):
    schemas = document["components"]["schemas"]
    by_id = operation("get", "/api/tasks/{task_id}", document)
    assert by_id["description"] == "Get the status of a task by its job ID."
    listing = operation("get", "/api/tasks/status", document)
    assert "List running, queued, finished and failed tasks" in listing["description"]
    assert schemas["JobStatus"]["enum"] == [
        "created",
        "queued",
        "finished",
        "failed",
        "started",
        "deferred",
        "scheduled",
        "stopped",
        "canceled",
        "rate_limited",
        "ready_to_enqueue",
    ]
    assert set(schemas["TaskExecutionResponse"]["required"]) == {
        "task_key",
        "task_name",
        "task_id",
        "status",
        "created_at",
        "enqueued_at",
    }
    scan = schemas["ScanTaskStatusResponse"]
    assert scan["properties"]["task_type"] == {
        "type": "string",
        "const": "scan",
        "title": "Task Type",
    }
    assert scan["properties"]["meta"] == {"$ref": "#/components/schemas/ScanTaskMeta"}
    variants = operation("get", "/api/tasks/status", document)["responses"]["200"]["content"][
        "application/json"
    ]["schema"]["items"]["anyOf"]
    assert len(variants) == 7


# --- the example-body helper -----------------------------------------------------------------


def test_every_schema_has_a_valid_minimal_and_full_example(document):
    for name in schema_names(document):
        validate(name, example_body(name), document)
        validate(name, full_example_body(name), document)


def test_every_json_success_response_has_a_valid_example(document):
    checked = 0
    for method, path, spec in operations(document):
        for status, response in spec["responses"].items():
            if status.startswith("2") and "application/json" in response.get("content", {}):
                validate_response(method, path, example_response(method, path, status), status)
                checked += 1
    assert checked > 250


def test_example_helpers_cover_the_bodies_issues_8_to_11_mock(document):
    device = example_body("DeviceSchema", name="Handheld", sync_mode="push_pull", last_seen=None)
    assert device["name"] == "Handheld" and device["last_seen"] is None
    session = example_response("post", "/api/sync/devices/{device_id}/push-pull", status="finished")
    assert session["status"] == "finished"
    task = example_response("post", "/api/tasks/scan", "202", task_id="job-1", status="queued")
    assert (task["task_id"], task["status"]) == ("job-1", "queued")
    assert example_request("post", "/api/collections/{id}/roms", rom_ids=[1, 2]) == {
        "rom_ids": [1, 2]
    }
    collection = example_body("CollectionSchema", id=7, name="Favorites", rom_ids=[1, 2])
    assert collection["rom_ids"] == [1, 2] and collection["owner_username"] == "example"
    listing = [example_body("PlatformSchema", id=1, slug="snes", fs_slug="snes", rom_count=3)]
    validate_response("get", "/api/platforms", listing)


def test_example_helpers_refuse_a_body_that_breaks_the_schema():
    with pytest.raises(ValidationError):
        example_body("DeviceSchema", sync_mode="nonsense")
    with pytest.raises(ValidationError):
        example_body("CollectionSchema", rom_ids="1,2")
    with pytest.raises(ValidationError):
        validate_response("get", "/api/platforms", [{"id": "not an integer"}])
