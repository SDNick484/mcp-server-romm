"""Wire-level regression tests for RomM's hidden DAV routes and asynchronous downloads."""

import json
import threading
from collections.abc import Iterator
from dataclasses import fields
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import httpx
import pytest
from mcp import Client
from mcp.server.mcpserver.exceptions import ToolError

from romm_mcp.api import APIRequest, FullAPI
from romm_mcp.catalog import Catalog, Operation
from romm_mcp.server import Settings, create_server
from romm_mcp.webdav import DAV_METHODS, DAV_PATH, webdav_operations
from romm_schema import load_document

# Async tests run on anyio's pytest plugin, like the shared tests (see tests/conftest.py).
pytestmark = pytest.mark.anyio

DAV = "/api/sync/retroarch/{file_path}"


def make_api(handler, method="get", spec=None, **settings):
    defaults = {
        **{
            f"allow_{gate}": True
            for gate in ("files", "writes", "destructive", "admin", "auth", "tasks")
        },
        "romm_url": "https://romm.example",
        "romm_token": "test-secret",
        "romm_username": "u",
        "romm_password": "p",
        "transfer_directory": None,
        "max_transfer_bytes": 1024 * 1024,
    }
    a = FullAPI(SimpleNamespace(**(defaults | settings)), transport=httpx.MockTransport(handler))
    a._catalog = Catalog({"paths": {}}, a.settings)
    a._catalog.operations["dav"] = Operation(
        "dav",
        method,
        DAV,
        spec
        or {
            "x-romm-webdav": True,
            "parameters": [
                {"in": "path", "name": "file_path", "required": True, "schema": {"type": "string"}},
                {"in": "header", "name": "Destination", "schema": {"type": "string"}},
                {"in": "header", "name": "Depth", "schema": {"type": "string", "enum": ["0", "1"]}},
            ],
        },
    )
    return a


async def test_conversion_202_does_not_create_download_artifact():
    a = make_api(lambda r: httpx.Response(202, headers={"Retry-After": "5"}))
    a._catalog.operations["dav"] = Operation("dav", "get", "/api/test", {})
    try:
        result = await a.call("dav", APIRequest(download=True))
        assert result["status_code"] == 202
        assert result["pending"] is True
        assert result["headers"]["retry-after"] == "5"
        assert "artifact" not in result
    finally:
        a.close()


@pytest.mark.parametrize(
    "file_path, wire",
    [
        ("", b"/api/sync/retroarch/"),
        ("saves/core/Game name.srm", b"/api/sync/retroarch/saves/core/Game%20name.srm"),
    ],
)
async def test_dav_root_and_nested_path_encoding(file_path, wire):
    seen = []
    a = make_api(lambda r: seen.append(r) or httpx.Response(204), method="options")
    try:
        await a.call("dav", APIRequest(path={"file_path": file_path}))
        assert seen[0].url.raw_path == wire
    finally:
        a.close()


@pytest.mark.parametrize(
    "path",
    [
        "../users",
        "/api/users",
        "//evil/x",
        "saves//x",
        "saves/./x",
        "saves/%252e%252e/x",
        "saves/%2f..%2fusers",
        "saves/\\x",
        "saves/a\x7f",
        "https://evil/x",
        "x" * 2049,
    ],
)
async def test_dav_rejects_ambiguous_paths_before_dispatch(path):
    seen = []
    a = make_api(lambda r: seen.append(r) or httpx.Response(204), method="options")
    try:
        with pytest.raises(ToolError):
            await a.call("dav", APIRequest(path={"file_path": path}))
        assert not seen
    finally:
        a.close()


async def test_propfind_xml_body_and_multistatus_are_bounded_text():
    seen = []
    a = make_api(
        lambda r: (
            seen.append(r)
            or httpx.Response(
                207,
                text="<D:multistatus>" + "x" * 6000,
                headers={"content-type": "application/xml"},
            )
        ),
        method="propfind",
    )
    try:
        result = await a.call(
            "dav",
            APIRequest(
                path={"file_path": ""},
                headers={"Depth": "1"},
                xml_body='<D:propfind xmlns:D="DAV:"/>',
            ),
        )
        assert seen[0].method == "PROPFIND"
        assert seen[0].content == b'<D:propfind xmlns:D="DAV:"/>'
        assert seen[0].headers["content-type"] == "application/xml; charset=utf-8"
        assert result["status_code"] == 207 and len(result["data"]) == 4096
        assert result["next_offset"] == 4096
    finally:
        a.close()


async def test_dav_put_streams_existing_artifact():
    seen = []
    a = make_api(lambda r: seen.append(r) or httpx.Response(201), method="put")
    try:
        artifact = a.artifacts.create()["artifact_id"]
        a.artifacts.append_bytes(artifact, b"save\x00bytes")
        result = await a.call(
            "dav",
            APIRequest(path={"file_path": "saves/core/Game.srm"}, raw_artifact_id=artifact),
            write=True,
        )
        assert seen[0].content == b"save\x00bytes"
        assert seen[0].headers["content-type"] == "application/octet-stream"
        assert result["status_code"] == 201
        assert result["verification"] == "not_performed"
    finally:
        a.close()


@pytest.mark.parametrize(
    "destination",
    [
        "https://evil.example/x",
        "https://romm.example/api/users",
        "/api/users",
        "//evil.example/x",
        "deleted/%2e%2e/x",
        "deleted/../x",
        "deleted/\r\nx",
    ],
)
async def test_move_rejects_unsafe_destination_before_dispatch(destination):
    seen = []
    a = make_api(lambda r: seen.append(r) or httpx.Response(204), method="move")
    try:
        with pytest.raises(ToolError):
            await a.call(
                "dav",
                APIRequest(
                    path={"file_path": "saves/core/x"}, headers={"Destination": destination}
                ),
                write=True,
            )
        assert not seen
    finally:
        a.close()


async def test_move_destination_is_fixed_origin_dav_path():
    seen = []
    a = make_api(lambda r: seen.append(r) or httpx.Response(204), method="move")
    try:
        await a.call(
            "dav",
            APIRequest(
                path={"file_path": "saves/core/x"},
                headers={"Destination": "deleted/saves/core/x y"},
            ),
            write=True,
        )
        assert (
            seen[0].headers["destination"]
            == "https://romm.example/api/sync/retroarch/deleted/saves/core/x%20y"
        )
    finally:
        a.close()


async def test_dav_options_and_lock_headers_survive():
    a = make_api(
        lambda r: httpx.Response(
            200,
            headers={
                "DAV": "1, 2",
                "Allow": "GET, PROPFIND",
                "Lock-Token": "<opaquelocktoken:1>",
                "Set-Cookie": "secret",
            },
        ),
        method="options",
    )
    try:
        result = await a.call("dav", APIRequest(path={"file_path": ""}))
        assert result["headers"]["dav"] == "1, 2"
        assert result["headers"]["allow"] == "GET, PROPFIND"
        assert result["headers"]["lock-token"] == "<opaquelocktoken:1>"
        assert "set-cookie" not in result["headers"]
    finally:
        a.close()


async def test_pending_download_keeps_json_job_metadata_without_artifact():
    a = make_api(lambda r: httpx.Response(202, json={"job_id": "abc"}))
    a._catalog.operations["dav"] = Operation("dav", "get", "/api/test", {})
    try:
        result = await a.call("dav", APIRequest(download=True))
        assert result["pending"] is True
        assert result["data"] == {"job_id": "abc"}
        assert "artifact" not in result
    finally:
        a.close()


async def test_xml_rejects_excessive_utf8_before_dispatch():
    body = "é" * 32769
    seen = []
    a = make_api(lambda r: seen.append(r) or httpx.Response(207), method="propfind")
    try:
        with pytest.raises(ToolError):
            await a.call("dav", APIRequest(path={"file_path": ""}, xml_body=body))
        assert not seen
    finally:
        a.close()


@pytest.mark.parametrize(
    "api_request",
    [
        APIRequest(path={"file_path": ""}, xml_body="<propfind/>", body={}),
        APIRequest(path={"file_path": ""}, xml_body="<propfind/>", form={}),
        APIRequest(path={"file_path": ""}, xml_body="<propfind/>", raw_artifact_id="missing"),
    ],
)
async def test_xml_cannot_mix_with_other_body_encodings(api_request):
    seen = []
    a = make_api(lambda r: seen.append(r) or httpx.Response(207), method="propfind")
    try:
        with pytest.raises(ToolError):
            await a.call("dav", api_request, write=True)
        assert not seen
    finally:
        a.close()


async def test_notification_other_recipients_require_admin_before_dispatch():
    seen = []
    a = make_api(lambda r: seen.append(r) or httpx.Response(201), allow_admin=False)
    a._catalog.operations["dav"] = Operation(
        "dav",
        "post",
        "/api/notifications",
        {"requestBody": {"content": {"application/json": {"schema": {"type": "object"}}}}},
    )
    try:
        with pytest.raises(ToolError, match="ADMIN"):
            await a.call("dav", APIRequest(body={"recipients": [2], "message": "hi"}), write=True)
        assert not seen
        await a.call("dav", APIRequest(body={"recipients": None, "message": "hi"}), write=True)
        assert len(seen) == 1
    finally:
        a.close()


async def test_device_http_auth_requires_dedicated_token_without_dispatch():
    seen = []
    a = make_api(lambda r: seen.append(r) or httpx.Response(200), method="options")
    try:
        with pytest.raises(ToolError, match="ROMM_DEVICE_TOKEN"):
            await a.call("dav", APIRequest(path={"file_path": ""}, auth_mode="device"))
        assert not seen
    finally:
        a.close()


async def test_device_http_auth_is_isolated_from_main_token_and_cookies():
    seen = []
    a = make_api(
        lambda r: seen.append(r) or httpx.Response(200, headers={"Set-Cookie": "device=secret"}),
        method="options",
        romm_device_token="device-only-secret",
    )
    try:
        await a.call("dav", APIRequest(path={"file_path": ""}, auth_mode="device"))
        await a.call("dav", APIRequest(path={"file_path": ""}))
        assert seen[0].headers["authorization"] == "Bearer device-only-secret"
        assert seen[1].headers["authorization"] == "Bearer test-secret"
        assert all("cookie" not in request.headers for request in seen)
        with pytest.raises(ToolError):
            await a.call(
                "dav", APIRequest(path={"file_path": ""}, auth_mode="device", auth_session="new")
            )
        assert len(seen) == 2
    finally:
        a.close()


@pytest.mark.parametrize(
    "method",
    ["OPTIONS", "LOCK", "UNLOCK", "PROPFIND", "GET", "HEAD", "PUT", "DELETE", "MOVE", "MKCOL"],
)
async def test_supplemented_catalog_dispatches_each_hidden_dav_method(method):
    seen = []
    a = make_api(lambda r: seen.append(r) or httpx.Response(204))
    a._catalog = Catalog({"info": {"version": "5.4.0"}, "paths": {}}, a.settings)
    try:
        fields = {"path": {"file_path": "saves/core/Game.srm"}}
        if method == "PUT":
            artifact = a.artifacts.create()["artifact_id"]
            a.artifacts.append_bytes(artifact, b"save-bytes")
            fields["raw_artifact_id"] = artifact
        if method == "MOVE":
            fields["headers"] = {"Destination": "deleted/saves/core/Game.srm"}
        if method == "PROPFIND":
            fields["xml_body"] = '<D:propfind xmlns:D="DAV:"/>'
            fields["headers"] = {"Depth": "0"}
        result = await a.call(
            "romm_webdav_" + method.lower(),
            APIRequest(**fields),
            write=method not in ("OPTIONS", "PROPFIND"),
        )
        assert result["status_code"] == 204
        assert seen[0].method == method
        assert seen[0].url.raw_path == b"/api/sync/retroarch/saves/core/Game.srm"
        assert seen[0].headers["authorization"] == "Bearer test-secret"
    finally:
        a.close()


async def test_dav_redirect_is_reported_without_sending_credentials_to_target():
    seen = []
    a = make_api(
        lambda r: (
            seen.append(r)
            or httpx.Response(307, headers={"Location": "https://other.example/game"})
        )
    )
    a._catalog = Catalog({"info": {"version": "5.4.0"}, "paths": {}}, a.settings)
    try:
        result = await a.call(
            "romm_webdav_get",
            APIRequest(path={"file_path": "roms/psx/Game.cue"}, download=True),
            write=True,
        )
        assert result["redirect_followed"] is False
        assert "artifact" not in result
        assert len(seen) == 1
    finally:
        a.close()


# --- RomM 5.5: COPY, MOVE as a backup, and 423 Locked ------------------------------------------

NO_SWITCHES = SimpleNamespace(**{f"allow_{g}": False for g in ("files", "writes", "destructive")})
ALL_SWITCHES = SimpleNamespace(**{f"allow_{g}": True for g in ("files", "writes", "destructive")})
BACKUP = "deleted/saves/core/Game.srm-261118-120000"


def dav_catalog(version, settings=ALL_SWITCHES):
    return Catalog({"info": {"version": version}, "paths": {}}, settings)


@pytest.mark.parametrize("version", ["5.5.0", "5.5.2", "6.0.0"])
def test_copy_exists_from_55_on(version):
    catalog = dav_catalog(version)
    op = catalog.get("romm_webdav_copy")
    assert op.method == "copy" and op.path == DAV_PATH
    assert len(catalog.operations) == len(DAV_METHODS) + 1


@pytest.mark.parametrize("version", ["5.3.1", "5.4.0", "5.4.9", "unknown"])
def test_copy_does_not_exist_before_55(version):
    catalog = dav_catalog(version)
    assert "romm_webdav_copy" not in catalog.operations
    assert len(catalog.operations) == (len(DAV_METHODS) if version.startswith("5.4") else 0)


def test_the_54_supplement_is_unchanged_by_the_55_additions():
    assert webdav_operations() == webdav_operations((5, 4))
    old, new = webdav_operations((5, 4))[DAV_PATH], webdav_operations((5, 5))[DAV_PATH]
    assert set(new) - set(old) == {"copy"}
    for method in old:
        if method != "move":
            assert new[method] == old[method], method
    names = {p["name"] for p in old["move"]["parameters"] if p["in"] == "header"}
    assert names == {"Destination"}  # no Overwrite on 5.4: the route ignores Destination


def test_copy_is_gated_like_put_and_is_a_write():
    catalog = dav_catalog("5.5.2")
    copy, put = catalog.get("romm_webdav_copy"), catalog.get("romm_webdav_put")
    assert (
        catalog.requirements(copy)
        == catalog.requirements(put)
        == [
            "destructive",
            "files",
            "writes",
        ]
    )
    assert catalog.is_write(copy)
    assert copy.spec["security"] == [{"OAuth2PasswordBearer": ["assets.write", "assets.read"]}]
    assert catalog.summary(copy)["scopes"] == ["assets.read", "assets.write"]


@pytest.mark.parametrize("gate", ["files", "writes", "destructive"])
def test_copy_is_refused_when_any_one_of_its_switches_is_off(gate):
    settings = SimpleNamespace(**{**vars(ALL_SWITCHES), f"allow_{gate}": False})
    catalog = dav_catalog("5.5.2", settings)
    with pytest.raises(ToolError, match=f"ROMM_ALLOW_{gate.upper()}"):
        catalog.check(catalog.get("romm_webdav_copy"))
    assert not catalog.summary(catalog.get("romm_webdav_copy"))["enabled"]
    assert dav_catalog("5.5.2").check(dav_catalog("5.5.2").get("romm_webdav_copy"))


def test_copy_describes_what_romm_does_and_what_a_404_means():
    spec = dav_catalog("5.5.2").get("romm_webdav_copy").spec
    text = spec["description"]
    assert "overwrite" in text and "Destination" in text and "deleted/" in text
    assert "404" in text and "nothing" in text
    headers = {p["name"]: p for p in spec["parameters"] if p["in"] == "header"}
    assert headers["Destination"]["required"] is True
    assert headers["Overwrite"]["schema"]["enum"] == ["T", "F"]
    assert "requestBody" not in spec


def test_move_description_follows_the_version():
    old = dav_catalog("5.4.0").get("romm_webdav_move").spec["description"]
    assert "permanent DELETE, ignoring Destination" in old
    assert "back" not in old
    for version in ("5.5.0", "5.5.2", "6.0.0"):
        spec = dav_catalog(version).get("romm_webdav_move").spec
        new = spec["description"]
        assert "backs the file up" in new and "deleted/" in new and "removes the source" in new
        assert "any other Destination is ignored and the source is permanently deleted" in new
        assert "423" in new
        assert "ignoring Destination; it does not retain" not in new
        headers = {p["name"] for p in spec["parameters"] if p["in"] == "header"}
        assert headers == {"Destination", "Overwrite"}


def copy_api(handler):
    return make_api(
        handler, method="copy", spec=webdav_operations((5, 5))[DAV_PATH]["copy"], allow_files=True
    )


async def test_copy_sends_destination_and_overwrite_like_move():
    seen = []
    a = copy_api(lambda r: seen.append(r) or httpx.Response(201))
    try:
        result = await a.call(
            "dav",
            APIRequest(
                path={"file_path": "saves/core/Game.srm"},
                headers={"Destination": BACKUP, "Overwrite": "F"},
            ),
            write=True,
        )
        assert result["status_code"] == 201
        assert seen[0].method == "COPY"
        assert seen[0].url.raw_path == b"/api/sync/retroarch/saves/core/Game.srm"
        assert seen[0].headers["destination"] == (
            "https://romm.example/api/sync/retroarch/" + BACKUP
        )
        assert seen[0].headers["overwrite"] == "F"
        assert seen[0].headers["authorization"] == "Bearer test-secret"
    finally:
        a.close()


async def test_copy_needs_a_destination_and_a_valid_overwrite_before_dispatch():
    seen = []
    a = copy_api(lambda r: seen.append(r) or httpx.Response(201))
    try:
        path = {"file_path": "saves/core/Game.srm"}
        for headers in ({}, {"Destination": BACKUP, "Overwrite": "maybe"}):
            with pytest.raises(ToolError):
                await a.call("dav", APIRequest(path=path, headers=headers), write=True)
        assert not seen
    finally:
        a.close()


async def test_copy_without_romm_api_write_is_refused_and_sends_nothing():
    seen = []
    a = copy_api(lambda r: seen.append(r) or httpx.Response(201))
    try:
        request = APIRequest(
            path={"file_path": "saves/core/Game.srm"}, headers={"Destination": BACKUP}
        )
        with pytest.raises(ToolError, match="romm_api_write"):
            await a.call("dav", request)  # the romm_api_read path: write is False
        assert not seen
    finally:
        a.close()


@pytest.mark.parametrize(
    "destination",
    [
        "https://evil.example/x",
        "https://romm.example/api/users",
        "/api/users",
        "//evil.example/x",
        "deleted/%2e%2e/x",
        "deleted/../x",
        "deleted/\r\nx",
    ],
)
async def test_copy_rejects_unsafe_destination_before_dispatch(destination):
    seen = []
    a = copy_api(lambda r: seen.append(r) or httpx.Response(201))
    try:
        with pytest.raises(ToolError):
            await a.call(
                "dav",
                APIRequest(
                    path={"file_path": "saves/core/x"}, headers={"Destination": destination}
                ),
                write=True,
            )
        assert not seen
    finally:
        a.close()


async def test_copy_refuses_a_caller_authorization_header():
    seen = []
    a = copy_api(lambda r: seen.append(r) or httpx.Response(201))
    try:
        with pytest.raises(ToolError):
            await a.call(
                "dav",
                APIRequest(
                    path={"file_path": "saves/core/x"},
                    headers={"Destination": BACKUP, "Authorization": "Bearer other"},
                ),
                write=True,
            )
        assert not seen
    finally:
        a.close()


@pytest.mark.parametrize("method", ["put", "delete", "move", "copy"])
async def test_a_423_says_a_snapshot_holds_the_file_and_echoes_nothing(method):
    seen = []
    a = make_api(
        lambda r: seen.append(r) or httpx.Response(423, text="secret-body /srv/romm/path"),
        method=method,
        spec=webdav_operations((5, 5))[DAV_PATH][method],
        allow_files=True,
    )
    try:
        with pytest.raises(ToolError) as error:
            await a.call(
                "dav",
                APIRequest(
                    path={"file_path": "saves/core/Game.srm"},
                    headers={"Destination": BACKUP} if method in ("move", "copy") else {},
                    **(
                        {"raw_artifact_id": a.artifacts.create()["artifact_id"]}
                        if method == "put"
                        else {}
                    ),
                ),
                write=True,
            )
        message = str(error.value)
        assert "423" in message and "snapshot holds" in message and "unchanged" in message
        assert "Do not retry" in message
        assert "secret-body" not in message and "/srv/romm" not in message
        assert len(seen) == 1  # never retried
    finally:
        a.close()


async def test_a_423_from_a_route_that_is_not_dav_keeps_the_generic_error():
    a = make_api(lambda r: httpx.Response(423, text="x"), method="get")
    a._catalog.operations["dav"] = Operation("dav", "get", "/api/test", {})
    try:
        with pytest.raises(ToolError) as error:
            await a.call("dav", APIRequest())
        assert "snapshot" not in str(error.value) and "423" in str(error.value)
    finally:
        a.close()


# --- the gate end to end: only romm_api_write with confirm=true reaches COPY -------------------

COPY = "romm_webdav_copy"
COPY_REQUEST = {"path": {"file_path": "saves/core/Game.srm"}, "headers": {"Destination": BACKUP}}
EVERY = {f.name: True for f in fields(Settings) if f.name.startswith("allow_")}


class FakeRomM:
    """Serves the 5.5.2 document and records every other request, with its method and headers."""

    def __init__(self):
        self.requests = []
        self.document = json.dumps(load_document()).encode()


@pytest.fixture
def romm() -> Iterator[tuple[FakeRomM, str]]:
    fake = FakeRomM()

    class Handler(BaseHTTPRequestHandler):
        def reply(self):
            if self.path == "/openapi.json":
                body = fake.document
                self.send_response(200)
            else:
                fake.requests.append(
                    (self.command, self.path, {k.lower(): v for k, v in self.headers.items()})
                )
                body = b""
                self.send_response(201)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        do_GET = do_COPY = reply

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield fake, f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    thread.join()
    server.server_close()


def server_for(url, **switches):
    return create_server(Settings(romm_url=url, romm_token="upstream-secret", **switches))


def message(result):
    return " ".join(getattr(part, "text", "") for part in result.content)


async def test_copy_is_never_reachable_through_romm_api_read(romm):
    fake, url = romm
    async with Client(server_for(url, **EVERY)) as c:
        refused = await c.call_tool(
            "romm_api_read", {"operation_id": COPY, "request": COPY_REQUEST}
        )
        assert refused.is_error
        assert "romm_api_write" in message(refused)
    assert fake.requests == []


async def test_copy_through_romm_api_write_needs_confirm_true(romm):
    fake, url = romm
    async with Client(server_for(url, **EVERY)) as c:
        for arguments in ({}, {"confirm": False}):
            refused = await c.call_tool(
                "romm_api_write", {"operation_id": COPY, "request": COPY_REQUEST, **arguments}
            )
            assert refused.is_error
            assert "confirm=true" in message(refused)
            assert "ROMM_ALLOW_DESTRUCTIVE" in message(refused)
        assert fake.requests == []
        done = await c.call_tool(
            "romm_api_write", {"operation_id": COPY, "request": COPY_REQUEST, "confirm": True}
        )
        assert not done.is_error, message(done)
    [(method, path, headers)] = fake.requests
    assert (method, path) == ("COPY", "/api/sync/retroarch/saves/core/Game.srm")
    assert headers["destination"] == f"{url}/api/sync/retroarch/{BACKUP}"


@pytest.mark.parametrize("gate", ["files", "writes", "destructive"])
async def test_copy_stays_refused_with_confirm_while_a_switch_is_off(romm, gate):
    fake, url = romm
    switches = {**EVERY, f"allow_{gate}": False}
    async with Client(server_for(url, **switches)) as c:
        for tool, extra in (("romm_api_read", {}), ("romm_api_write", {"confirm": True})):
            if tool == "romm_api_write" and gate == "writes":
                continue  # the tool itself is not registered without ROMM_ALLOW_WRITES
            refused = await c.call_tool(
                tool, {"operation_id": COPY, "request": COPY_REQUEST, **extra}
            )
            assert refused.is_error
    assert fake.requests == []
