"""One test (or more) per finding fixed in docs/SECURITY-REVIEW.md, named by its ID (S1, S2, ...).

The review's "Fixed in this pull request" table points here. A failure means a fix regressed: read
the finding in the review before changing the assertion.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from mcp.server.mcpserver.exceptions import ToolError

from romm_mcp import curated, secrets, sockets
from romm_mcp.api import APIRequest, FullAPI
from romm_mcp.catalog import Catalog
from romm_mcp.curated import health
from romm_mcp.curated.endpoints import MANIFEST
from romm_mcp.server import Settings
from romm_schema import load_document

pytestmark = pytest.mark.anyio

SWITCHES = ("writes", "destructive", "admin", "auth", "files", "tasks", "realtime")


def every_switch(**changes: Any) -> SimpleNamespace:
    values: dict[str, Any] = {"allow_" + name: True for name in SWITCHES}
    values.update(
        romm_url="https://romm.example.com",
        romm_token="romm-token-placeholder",
        transfer_directory=None,
        max_transfer_bytes=1024 * 1024,
    )
    values.update(changes)
    return SimpleNamespace(**values)


@pytest.fixture(scope="module")
def catalog() -> Catalog:
    return Catalog(load_document(), every_switch())


def op(catalog: Catalog, method: str, path: str) -> Any:
    return next(o for o in catalog.operations.values() if (o.method, o.path) == (method, path))


# --- S1: RomM 5.5 snapshot and channel listings record sync state ------------------------------


@pytest.mark.parametrize(
    "path,query",
    [
        ("/api/snapshots", {"channel_id": "00000000-0000-4000-8000-000000000000"}),
        ("/api/snapshots", {"channel_id": "00000000-0000-4000-8000-000000000000", "cursor": "9"}),
        ("/api/channels", {"rom_file_id": 1}),
        ("/api/snapshots/{id}", {"hold": True}),
        ("/api/snapshots/{id}", {"hold": "true"}),
        ("/api/snapshots/{id}", {"hold": "1"}),
    ],
)
def test_s1_snapshot_reads_that_record_state_are_writes(catalog, path, query):
    found = op(catalog, "get", path)
    assert catalog.is_write(found, query)
    assert "writes" in catalog.requirements(found, query)


@pytest.mark.parametrize("hold", [None, False, "false", "False", 0, "0"])
def test_s1_a_snapshot_read_without_hold_stays_a_read(catalog, hold):
    query = {} if hold is None else {"hold": hold}
    found = op(catalog, "get", "/api/snapshots/{id}")
    assert not catalog.is_write(found, query)
    assert catalog.requirements(found, query) == []


@pytest.mark.parametrize(
    "operation_id,request_",
    [
        (
            "get_snapshots_api_snapshots_get",
            APIRequest(query={"channel_id": "00000000-0000-4000-8000-000000000000"}),
        ),
        ("get_channels_api_channels_get", APIRequest(query={"rom_file_id": 1})),
        ("get_snapshot_api_snapshots__id__get", APIRequest(path={"id": 1}, query={"hold": True})),
    ],
)
async def test_s1_romm_api_read_refuses_them_before_anything_is_sent(operation_id, request_):
    sent: list[httpx.Request] = []

    def romm(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(200, json=[])

    api = FullAPI(every_switch(), transport=httpx.MockTransport(romm))
    api._catalog = Catalog(load_document(), api.settings)
    try:
        with pytest.raises(ToolError, match="changes state; use romm_api_write"):
            await api.call(operation_id, request_)  # romm_api_read's path: write=False
    finally:
        api.close()
    assert not sent


def test_s1_describe_says_why(catalog):
    for path in ("/api/snapshots", "/api/channels", "/api/snapshots/{id}"):
        described = catalog.describe(op(catalog, "get", path).id)
        assert any("sync state" in text for text in described["corrections"]), path


# --- S2: the socket expiry task is kept alive ----------------------------------------------------


class FakeSocket:
    def __init__(self) -> None:
        self.disconnected = False

    def on(self, name: str, handler: Any, namespace: str = "/") -> None:
        pass

    async def connect(self, url: str, **kwargs: Any) -> None:
        pass

    async def disconnect(self) -> None:
        self.disconnected = True


async def test_s2_expiry_closes_the_session_through_spawn_task(monkeypatch):
    fake = FakeSocket()
    spawned: list[asyncio.Task[Any]] = []
    real = sockets.spawn_task

    def recording(coro: Any, **kwargs: Any) -> asyncio.Task[Any]:
        task = real(coro, **kwargs)
        spawned.append(task)
        return task

    monkeypatch.setattr("romm_mcp.sockets.socketio.AsyncClient", lambda **kw: fake)
    monkeypatch.setattr("romm_mcp.sockets.spawn_task", recording)
    monkeypatch.setattr("romm_mcp.sockets.SESSION_TTL", 0.01)
    api = sockets.SocketAPI(every_switch(romm_session_cookie="cookie-placeholder"))
    await api.open("netplay")
    await asyncio.sleep(0.05)
    assert len(spawned) == 1 and spawned[0].done() and spawned[0].exception() is None
    assert spawned[0].get_name() == "romm-socket-expiry"
    assert not api.sessions and fake.disconnected


# --- S3: an unusable ROMM_MAX_TRANSFER_BYTES is a startup error that names it --------------------


@pytest.mark.parametrize("value", ["64MiB", "0", "-1", "1.5"])
def test_s3_bad_transfer_cap_names_the_variable(monkeypatch, value):
    monkeypatch.setenv("ROMM_MAX_TRANSFER_BYTES", value)
    with pytest.raises(ValueError, match="ROMM_MAX_TRANSFER_BYTES must be a whole number above 0"):
        Settings.from_env()


@pytest.mark.parametrize("value,expected", [("", 67108864), (" 1048576 ", 1048576)])
def test_s3_good_transfer_cap(monkeypatch, value, expected):
    monkeypatch.setenv("ROMM_MAX_TRANSFER_BYTES", value)
    assert Settings.from_env().max_transfer_bytes == expected


def test_s3_main_reports_it_as_a_usage_error(monkeypatch, capsys):
    from romm_mcp.server import main

    monkeypatch.setattr("romm_mcp.server.setup_logging", lambda *args, **kwargs: None)
    monkeypatch.setenv("ROMM_MAX_TRANSFER_BYTES", "lots")
    with pytest.raises(SystemExit) as exit_:
        main([])
    assert exit_.value.code == 2
    assert "ROMM_MAX_TRANSFER_BYTES must be a whole number above 0" in capsys.readouterr().err


# --- S4: credential-named fields are hidden from results ----------------------------------------


def test_s4_turn_credentials_in_config_are_redacted():
    redactor = secrets.Redactor([])
    config = {
        "EJS_NETPLAY_ICE_SERVERS": [
            {"urls": "turn:turn.example.com:3478", "username": "alex", "credential": "hunter22"}
        ],
        "SS_DEV_CREDENTIALS_SET": True,
        "deploy": {"private_key": "-placeholder-"},
    }
    cleaned = redactor.value(config)
    assert cleaned["EJS_NETPLAY_ICE_SERVERS"][0]["credential"] == secrets.REDACTED
    assert cleaned["EJS_NETPLAY_ICE_SERVERS"][0]["username"] == "alex"
    assert cleaned["SS_DEV_CREDENTIALS_SET"] is True  # a flag keeps its type
    assert cleaned["deploy"]["private_key"] == secrets.REDACTED
    assert "hunter22" not in json.dumps(cleaned)


# --- S5: a folder name never adds lines to the suggested config.yml binding ----------------------


@pytest.mark.parametrize(
    "name,quoted",
    [
        ("Nintendo GameCube", False),
        ("PC-8800 Series (x.y)", False),
        ("Evil\n  exclude: [all]", True),
        ("a: b # c", True),
        ("-dash", True),
        ("Sega Genesis/Mega Drive", True),
    ],
)
def test_s5_binding_is_one_line_per_level_whatever_the_folder(name, quoted):
    supported = [{"slug": "ngc", "fs_slug": "ngc", "name": name, "display_name": name}]
    binding = health.suggest_binding(name, supported)["binding"]
    assert binding is not None
    lines = binding.split("\n")
    assert lines[:2] == ["system:", "  platforms:"] and len(lines) == 3
    key = lines[2].removeprefix("    ").removesuffix(": ngc")
    if quoted:  # a JSON string is a YAML double-quoted scalar: the whole name, as one key
        assert key.startswith('"') and json.loads(key) == name
    else:
        assert key == name


def test_s5_plain_names_stay_plain():
    assert health.yaml_scalar("Nintendo GameCube") == "Nintendo GameCube"
    assert health.yaml_scalar("a: b") == '"a: b"'
    assert health.yaml_scalar("x\ny") == '"x\\ny"'


# --- review check: no curated tool gets past a generic gate except the documented narrowings -----

# Each registry switch, and the generic gates it stands for. The narrow switches stand for none:
# their tools reach gated endpoints only where NARROWED says, by design (plan Task 6).
SWITCH_GATES: dict[str | None, set[str]] = {
    None: set(),
    "allow_writes": {"writes"},
    "allow_scan": set(),
    "allow_sync": set(),
}
NARROWED = {
    # One quick scan of one resolved platform; no argument reaches the type or the whole library.
    ("scan_platform", "POST", "/api/tasks/scan"),
    # A read of one job by ID, returning only identity, status, times, and counters.
    ("task_status", "GET", "/api/tasks/{task_id}"),
    # Push-pull for one resolved push_pull device, refused for any other mode.
    ("device_sync", "POST", "/api/sync/devices/{device_id}/push-pull"),
}


def test_curated_tools_bypass_no_generic_gate_beyond_the_documented_ones():
    bypasses = set()
    for entry in curated.REGISTRY:
        allowed = SWITCH_GATES[entry.switch]
        for endpoint in MANIFEST[entry.name]:
            if not set(endpoint.gates) <= allowed:
                bypasses.add((entry.name, endpoint.method, endpoint.path))
    assert bypasses == NARROWED


def test_no_curated_tool_reads_users_or_config_beyond_me():
    for endpoints in MANIFEST.values():
        for endpoint in endpoints:
            assert not endpoint.path.startswith("/api/config"), endpoint
            assert not endpoint.path.startswith("/api/users") or endpoint.path == "/api/users/me"
