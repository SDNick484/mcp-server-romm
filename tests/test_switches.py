"""The narrow switches (ROMM_ALLOW_SCAN, ROMM_ALLOW_SYNC) and the confirm=true guard (plan Task 6).

A narrow switch exists for one curated tool. These tests pin what it must never do: unlock a
generic operation (`romm_api_read`, `romm_api_write`) or a socket event, whatever else is on. The
gates those paths check come from `Catalog.requirements()` and `SocketAPI`, which never name a
narrow switch; the tests below hold that against every operation in the recorded RomM 5.5.2 and
5.4.0 documents, and end to end through the real tools against a fake RomM that records every
request, so a refusal is shown to reach nothing.

`confirm=true` is an argument the destructive generic operations need on top of their switches:
any operation whose requirements include `destructive`, and the socket `scan` send. It is checked
in the tool bodies (`romm_api_write`, `romm_api_read`, `romm_socket` in server.py), not in
`FullAPI` or `SocketAPI`, whose upstream tests call them directly.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from dataclasses import fields
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from itertools import product
from pathlib import Path
from typing import Any

import pytest
from mcp import Client

from romm_mcp.catalog import Catalog
from romm_mcp.server import Settings, create_server
from romm_schema import example_request, load_document

# Async tests run on anyio's pytest plugin, like the shared tests (see tests/conftest.py).
pytestmark = pytest.mark.anyio

UPSTREAM = ("writes", "destructive", "admin", "auth", "files", "tasks", "realtime")
NARROW = ("allow_scan", "allow_sync")
EVERY = {f.name: True for f in fields(Settings) if f.name.startswith("allow_")}
SCAN = "start_scan_api_tasks_scan_post"  # POST /api/tasks/scan
PUSH_PULL = "trigger_push_pull_api_sync_devices__device_id__push_pull_post"
DELETE_COLLECTION = "delete_collection_api_collections__id__delete"  # destructive
SCAN_BODY = example_request("post", "/api/tasks/scan")


def settings(romm_url: str = "https://romm.example.com", **switches: bool) -> Settings:
    return Settings(
        romm_url=romm_url,
        romm_token="upstream-secret",
        romm_session_cookie="session-value",
        **switches,
    )


def routes_54() -> dict[str, Any]:
    rows = json.loads((Path(__file__).parent / "fixtures/romm-5.4.0-routes.json").read_text())
    paths: dict[str, Any] = {}
    for row in rows:
        spec = dict(row)
        path, method = spec.pop("path"), spec.pop("method")
        paths.setdefault(path, {})[method] = spec
    return {"info": {"version": "5.4.0"}, "paths": paths}


DOCUMENTS = {"5.5.2": load_document(), "5.4.0": routes_54()}


# The narrow switches unlock nothing generic.


@pytest.mark.parametrize("version", DOCUMENTS)
def test_no_generic_operation_needs_or_accepts_a_narrow_switch(version):
    document = DOCUMENTS[version]
    narrow = Catalog(document, settings(allow_scan=True, allow_sync=True))
    off = Catalog(document, settings())
    for operation_id, op in narrow.operations.items():
        assert not {"scan", "sync"} & set(narrow.requirements(op)), operation_id
        assert narrow.summary(op)["enabled"] == off.summary(op)["enabled"], operation_id


@pytest.mark.parametrize("operation_id", [SCAN, PUSH_PULL])
def test_narrow_switches_change_no_outcome_of_the_scan_and_push_pull_routes(operation_id):
    """Every combination of upstream's seven switches, with and without both narrow ones."""
    document = DOCUMENTS["5.5.2"]
    for combination in product((False, True), repeat=len(UPSTREAM)):
        upstream = {"allow_" + name: on for name, on in zip(UPSTREAM, combination, strict=True)}
        plain = Catalog(document, settings(**upstream))
        narrow = Catalog(document, settings(**upstream, allow_scan=True, allow_sync=True))
        op = plain.get(operation_id)
        assert narrow.summary(op)["enabled"] == plain.summary(op)["enabled"], upstream


def test_the_scan_route_still_needs_its_four_upstream_gates():
    catalog = Catalog(DOCUMENTS["5.5.2"], settings())
    assert catalog.requirements(catalog.get(SCAN)) == ["destructive", "files", "tasks", "writes"]
    assert catalog.requirements(catalog.get(PUSH_PULL)) == ["tasks", "writes"]


class FakeRomM:
    """Serves the recorded 5.5.2 OpenAPI document and records every other request."""

    def __init__(self) -> None:
        self.requests: list[tuple[str, str]] = []
        self.document = json.dumps(load_document()).encode()

    def writes(self) -> list[tuple[str, str]]:
        return [(method, path) for method, path in self.requests if method != "GET"]


@pytest.fixture
def romm() -> Iterator[tuple[FakeRomM, str]]:
    fake = FakeRomM()

    class Handler(BaseHTTPRequestHandler):
        def reply(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            if length:
                self.rfile.read(length)
            if self.path == "/openapi.json":
                body = fake.document
            else:
                fake.requests.append((self.command, self.path))
                body = b"{}"
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = reply

        def log_message(self, *args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield fake, f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    thread.join()
    server.server_close()


class FakeSocket:
    """Stands in for socketio.AsyncClient (as in test_sockets.py); records what is emitted."""

    sent: list[tuple[str, Any]] = []

    def __init__(self, **kwargs: Any) -> None:
        self.handlers: dict[str, Any] = {}

    def on(self, name: str, handler: Any, namespace: str = "/") -> None:
        self.handlers[name] = handler

    async def connect(self, url: str, **kwargs: Any) -> None:
        pass

    async def emit(self, event: str, data: Any = None, callback: Any = None) -> None:
        FakeSocket.sent.append((event, data))
        if callback:
            await callback({"ok": True})

    async def disconnect(self) -> None:
        pass


@pytest.fixture
def sockets(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, Any]]:
    FakeSocket.sent = []
    monkeypatch.setattr("romm_mcp.sockets.socketio.AsyncClient", FakeSocket)
    return FakeSocket.sent


def text(result: Any) -> str:
    return " ".join(getattr(part, "text", "") for part in result.content)


async def test_only_allow_scan_reaches_no_generic_scan(romm):
    fake, url = romm
    async with Client(create_server(settings(url, allow_scan=True))) as c:
        names = {tool.name for tool in (await c.list_tools()).tools}
        assert "romm_api_write" not in names  # needs ROMM_ALLOW_WRITES; scan is not writes
        read = await c.call_tool("romm_api_read", {"operation_id": SCAN})
        assert read.is_error
    # With writes on as well, the generic scan still needs tasks, files, and destructive.
    async with Client(create_server(settings(url, allow_writes=True, allow_scan=True))) as c:
        request = {"body": SCAN_BODY}
        arguments = {"operation_id": SCAN, "request": request, "confirm": True}
        written = await c.call_tool("romm_api_write", arguments)
        assert written.is_error
        for switch in ("ROMM_ALLOW_TASKS", "ROMM_ALLOW_FILES", "ROMM_ALLOW_DESTRUCTIVE"):
            assert switch in text(written)
    assert fake.writes() == []


async def test_only_allow_sync_reaches_no_generic_push_pull(romm):
    fake, url = romm
    request = {"path": {"device_id": "device-1"}}
    async with Client(create_server(settings(url, allow_sync=True))) as c:
        names = {tool.name for tool in (await c.list_tools()).tools}
        assert "romm_api_write" not in names
        read = await c.call_tool("romm_api_read", {"operation_id": PUSH_PULL, "request": request})
        assert read.is_error
    async with Client(create_server(settings(url, allow_writes=True, allow_sync=True))) as c:
        arguments = {"operation_id": PUSH_PULL, "request": request, "confirm": True}
        written = await c.call_tool("romm_api_write", arguments)
        assert written.is_error
        assert "ROMM_ALLOW_TASKS" in text(written)
    assert fake.writes() == []


@pytest.mark.parametrize("narrow", NARROW)
async def test_a_narrow_switch_alone_opens_no_socket(narrow, romm, sockets):
    _fake, url = romm
    async with Client(create_server(settings(url, **{narrow: True}))) as c:
        opened = await c.call_tool("romm_socket", {"action": "open", "service": "main"})
        assert opened.is_error
        assert "ROMM_ALLOW_REALTIME" in text(opened)
    assert sockets == []


@pytest.mark.parametrize("narrow", NARROW)
async def test_a_narrow_switch_never_stands_in_for_the_socket_scan_gates(narrow, romm, sockets):
    """Realtime, writes, and tasks on, files and destructive off: the scan send stays refused."""
    _fake, url = romm
    switches = {"allow_realtime": True, "allow_writes": True, "allow_tasks": True, narrow: True}
    async with Client(create_server(settings(url, **switches))) as c:
        opened = await c.call_tool("romm_socket", {"action": "open", "service": "main"})
        assert not opened.is_error, text(opened)
        session = opened.structured_content["session_id"]
        sent = await c.call_tool(
            "romm_socket",
            {"action": "send", "session_id": session, "event": "scan", "confirm": True},
        )
        assert sent.is_error
        assert "ROMM_ALLOW_FILES" in text(sent)
    assert sockets == []


def test_the_narrow_switches_come_from_the_environment(monkeypatch):
    monkeypatch.setenv("ROMM_URL", "https://romm.example.com")
    monkeypatch.setenv("ROMM_TOKEN", "upstream-secret")
    assert (Settings.from_env().allow_scan, Settings.from_env().allow_sync) == (False, False)
    monkeypatch.setenv("ROMM_ALLOW_SCAN", "TRUE")
    monkeypatch.setenv("ROMM_ALLOW_SYNC", "yes")  # only "true" (any case) turns a switch on
    loaded = Settings.from_env()
    assert (loaded.allow_scan, loaded.allow_sync, loaded.allow_writes) == (True, False, False)


# confirm=true: destructive operations need it on top of their switches.


async def test_a_destructive_write_without_confirm_is_refused_with_its_switches_on(romm):
    fake, url = romm
    request = {"path": {"id": 7}}
    async with Client(create_server(settings(url, **EVERY))) as c:
        refused = await c.call_tool(
            "romm_api_write", {"operation_id": DELETE_COLLECTION, "request": request}
        )
        assert refused.is_error
        assert "confirm=true" in text(refused)
        assert "ROMM_ALLOW_DESTRUCTIVE" in text(refused)
        explicit = await c.call_tool(
            "romm_api_write",
            {"operation_id": DELETE_COLLECTION, "request": request, "confirm": False},
        )
        assert explicit.is_error
        assert fake.writes() == []
        done = await c.call_tool(
            "romm_api_write",
            {"operation_id": DELETE_COLLECTION, "request": request, "confirm": True},
        )
        assert not done.is_error, text(done)
    assert fake.writes() == [("DELETE", "/api/collections/7")]


async def test_the_generic_scan_needs_confirm_with_every_switch_on(romm):
    fake, url = romm
    request = {"body": SCAN_BODY}
    async with Client(create_server(settings(url, **EVERY))) as c:
        refused = await c.call_tool("romm_api_write", {"operation_id": SCAN, "request": request})
        assert refused.is_error
        assert "confirm=true" in text(refused)
        assert fake.writes() == []
        arguments = {"operation_id": SCAN, "request": request, "confirm": True}
        done = await c.call_tool("romm_api_write", arguments)
        assert not done.is_error, text(done)
    assert fake.writes() == [("POST", "/api/tasks/scan")]


async def test_a_switch_that_is_off_is_reported_before_confirm(romm):
    fake, url = romm
    switches = {**EVERY, "allow_destructive": False}
    async with Client(create_server(settings(url, **switches))) as c:
        refused = await c.call_tool(
            "romm_api_write", {"operation_id": DELETE_COLLECTION, "request": {"path": {"id": 7}}}
        )
        assert refused.is_error
        assert "ROMM_ALLOW_DESTRUCTIVE" in text(refused)
        assert "confirm" not in text(refused)  # nothing to ask the person while it can't run
    assert fake.writes() == []


async def test_a_write_that_is_not_destructive_needs_no_confirm(romm):
    fake, url = romm
    request = {"path": {"device_id": "device-1"}}
    async with Client(create_server(settings(url, **EVERY))) as c:
        done = await c.call_tool("romm_api_write", {"operation_id": PUSH_PULL, "request": request})
        assert not done.is_error, text(done)
    assert fake.writes() == [("POST", "/api/sync/devices/device-1/push-pull")]


def test_every_destructive_operation_is_a_write():
    """So romm_api_read can never run one: it refuses writes (and destructive ones by name)."""
    catalog = Catalog(DOCUMENTS["5.5.2"], settings(**EVERY))
    destructive = [
        op for op in catalog.operations.values() if "destructive" in catalog.requirements(op)
    ]
    assert destructive
    assert all(catalog.is_write(op) for op in destructive)


async def test_romm_api_read_refuses_a_destructive_operation(romm):
    fake, url = romm
    async with Client(create_server(settings(url, **EVERY))) as c:
        refused = await c.call_tool(
            "romm_api_read", {"operation_id": DELETE_COLLECTION, "request": {"path": {"id": 7}}}
        )
        assert refused.is_error
        assert "romm_api_write" in text(refused)
    assert fake.requests == []


async def test_the_socket_scan_needs_confirm_with_every_switch_on(romm, sockets):
    _fake, url = romm
    async with Client(create_server(settings(url, **EVERY))) as c:
        opened = await c.call_tool("romm_socket", {"action": "open", "service": "main"})
        session = opened.structured_content["session_id"]
        send = {"action": "send", "session_id": session, "event": "scan", "payload": {}}
        refused = await c.call_tool("romm_socket", send)
        assert refused.is_error
        assert "confirm=true" in text(refused)
        assert sockets == []
        stopped = await c.call_tool(
            "romm_socket", {"action": "send", "session_id": session, "event": "scan:stop"}
        )
        assert not stopped.is_error, text(stopped)  # stopping a scan destroys nothing
        done = await c.call_tool("romm_socket", {**send, "confirm": True})
        assert not done.is_error, text(done)
    assert [event for event, _data in sockets] == ["scan:stop", "scan"]
