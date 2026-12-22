"""Devices and saves (plan Task 11): `devices`, `save_status`, and `device_sync`.

Every RomM answer here is built from the recorded RomM 5.5.2 document (`romm_schema`), served by a
fake RomM behind httpx's `MockTransport` that records every request. Nothing contacts a host.

The property that matters most: the two reads never change sync state. `assert_reads_only` fails
on any request that is not a `GET` on the short list in `sync.READS`, on any `GET` RomM or the
catalog knows to change state (`MUTATING_GETS`, `Catalog.is_write`), and on `device_id` sent to
`/api/saves`, which 5.5.2 describes as a read without promising it records nothing.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass, fields
from typing import Any

import httpx
import pytest
from mcp import Client

from romm_mcp.catalog import Catalog
from romm_mcp.client import RomMClient
from romm_mcp.curated import sync
from romm_mcp.server import Settings, create_server
from romm_schema import example_body, example_response, load_document, validate_response
from test_tool_names import CURATED, READ_TOOLS

# Async tests run on anyio's pytest plugin, like the shared tests (see tests/conftest.py).
pytestmark = pytest.mark.anyio

EVERY = {f.name: True for f in fields(Settings) if f.name.startswith("allow_")}
UPSTREAM_ONLY = {**EVERY, "allow_sync": False, "allow_scan": False}
PUSH_PULL = "trigger_push_pull_api_sync_devices__device_id__push_pull_post"
DOCUMENT = load_document()
# GETs that change sync or other state: the catalog's own list plus what 5.5.2 says of snapshots
# ("A first page that shows the current records it as the device's latest known"; `hold=true`).
MUTATING_GETS = {
    "/api/saves/{id}/content",
    "/api/snapshots",
    "/api/snapshots/{id}",
    "/api/tasks/status",
    "/api/memory-cards/{id}/versions",
    "/api/login/openid",
    "/api/oauth/openid",
}
NEVER = {"/api/sync/negotiate", "/api/sync/sessions/{session_id}/complete"} | MUTATING_GETS


def settings(**switches: bool) -> Settings:
    return Settings(romm_url="https://romm.example.com", romm_token="upstream-secret", **switches)


# The fake RomM.


@dataclass
class Seen:
    method: str
    path: str  # raw, still percent-encoded
    query: dict[str, list[str]]

    @property
    def template(self) -> str:
        return template(self.path)


def template(path: str) -> str:
    """The 5.5.2 path template a request path belongs to (a literal route wins)."""
    matches = [
        candidate
        for candidate in DOCUMENT["paths"]
        if re.fullmatch(re.sub(r"\{[^}]+\}", "[^/]+", candidate), path)
    ]
    if not matches:
        return path
    return min(matches, key=lambda candidate: candidate.count("{"))


Reply = tuple[int, Any] | Callable[[Seen], tuple[int, Any]]


class FakeRomM:
    def __init__(self) -> None:
        self.routes: dict[tuple[str, str], Reply] = {}
        self.requests: list[Seen] = []

    def on(self, method: str, path: str, body: Any, status: int = 200) -> None:
        self.routes[(method, path)] = (status, body)

    def handle(self, request: httpx.Request) -> httpx.Response:
        query: dict[str, list[str]] = {}
        for key, value in request.url.params.multi_items():
            query.setdefault(key, []).append(value)
        seen = Seen(request.method, request.url.raw_path.decode().split("?")[0], query)
        self.requests.append(seen)
        reply = self.routes.get((seen.method, seen.path))
        if reply is None:
            return httpx.Response(404)
        status, body = reply(seen) if callable(reply) else reply
        if body is None:
            return httpx.Response(status)
        return httpx.Response(status, json=body)

    def paths(self) -> list[tuple[str, str]]:
        return [(seen.method, seen.path) for seen in self.requests]

    def writes(self) -> list[tuple[str, str]]:
        return [(seen.method, seen.path) for seen in self.requests if seen.method != "GET"]


@pytest.fixture
def romm(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeRomM]:
    fake = FakeRomM()

    def client(url: str, token: str) -> RomMClient:
        return RomMClient(url, token, transport=httpx.MockTransport(fake.handle))

    monkeypatch.setattr("romm_mcp.server.RomMClient", client)
    yield fake


async def call(switches: dict[str, bool], tool: str, arguments: dict[str, Any]) -> Any:
    async with Client(create_server(settings(**switches))) as c:
        return await c.call_tool(tool, arguments)


def text(result: Any) -> str:
    return " ".join(getattr(part, "text", "") for part in result.content)


def assert_reads_only(requests: list[Seen]) -> None:
    """Fail unless every request is a state-neutral GET the read tools are allowed to make."""
    catalog = Catalog(DOCUMENT, settings())
    gets = {op.path: op for op in catalog.operations.values() if op.method == "get"}
    for seen in requests:
        assert seen.method == "GET", f"a read tool sent {seen.method} {seen.path}"
        assert seen.template not in NEVER, f"a read tool called {seen.path}"
        assert ("GET", seen.template) in sync.READS, f"{seen.path} is not on the read list"
        flat = {key: values[0] for key, values in seen.query.items()}
        assert not catalog.is_write(gets[seen.template], flat), f"{seen.path} changes state"
        if seen.template == "/api/saves":
            assert "device_id" not in seen.query, "device_id on /api/saves is unconfirmed"


# RomM bodies, from the 5.5.2 schema.


def device(
    device_id: str, name: str | None, mode: str = "push_pull", enabled: bool = True, **extra: Any
) -> dict[str, Any]:
    return example_body(  # type: ignore[no-any-return]
        "DeviceSchema",
        id=device_id,
        name=name,
        platform="example-platform",
        sync_mode=mode,
        sync_enabled=enabled,
        sync_config={"ssh_host": "handheld.example.com", "ssh_key_path": "/keys/example"},
        ip_address="192.0.2.10",
        mac_address="00:00:5e:00:53:01",
        hostname="handheld.example.com",
        last_seen="2026-01-03T10:00:00Z",
        **extra,
    )


def session(session_id: int, device_id: str, initiated: str, status: str = "completed") -> Any:
    return example_body(
        "SyncSessionSchema",
        id=session_id,
        device_id=device_id,
        status=status,
        initiated_at=initiated,
    )


def rom(rom_id: int, name: str) -> Any:
    return example_body(
        "SimpleRomSchema", id=rom_id, name=name, platform_display_name="Example Platform"
    )


def save(save_id: int, updated: str, origin: str | None, slot: str | None = "autosave") -> Any:
    return example_body(
        "SaveSchema",
        id=save_id,
        rom_id=7,
        file_name=f"example-{save_id}.srm",
        updated_at=updated,
        origin_device_id=origin,
        slot=slot,
    )


HANDHELD = device("dev-a", "Handheld")
CABINET = device("dev-b", "Cabinet", mode="api")


def serve_sessions(fake: FakeRomM, by_device: dict[str, list[Any]]) -> None:
    def reply(seen: Seen) -> tuple[int, Any]:
        rows = by_device.get(seen.query["device_id"][0], [])
        offset, limit = int(seen.query["offset"][0]), int(seen.query["limit"][0])
        page = rows[offset : offset + limit]
        validate_response("get", "/api/sync/sessions", page)
        return 200, page

    fake.routes[("GET", "/api/sync/sessions")] = reply


# The read list itself.


def test_the_read_list_is_real_gets_and_avoids_every_known_mutating_route():
    for method, path in sync.READS:
        assert method.lower() in DOCUMENT["paths"][path], path
    assert {path for _method, path in sync.READS}.isdisjoint(NEVER)
    for method, path in sync.SYNC_REQUESTS:
        assert method.lower() in DOCUMENT["paths"][path], path
    for path in NEVER:
        assert path in DOCUMENT["paths"], f"{path} is no longer in the 5.5.2 document"


@pytest.mark.parametrize(
    "request_",
    [
        Seen("POST", "/api/sync/devices/dev-a/push-pull", {}),
        Seen("PUT", "/api/devices/dev-a", {}),
        Seen("GET", "/api/snapshots", {}),
        Seen("GET", "/api/saves/3/content", {"device_id": ["dev-a"]}),
        Seen("GET", "/api/saves", {"rom_id": ["7"], "device_id": ["dev-a"]}),
        Seen("GET", "/api/collections", {}),  # harmless, but not on the list
    ],
)
def test_the_read_check_fails_on_anything_else(request_):
    with pytest.raises(AssertionError):
        assert_reads_only([request_])


# devices


async def test_devices_lists_mode_last_seen_online_and_the_latest_session(romm):
    romm.on("GET", "/api/devices", [HANDHELD, CABINET])
    romm.on("GET", "/api/devices/online", ["dev-a"])
    serve_sessions(
        romm,
        {  # oldest first: the latest is picked by initiated_at, not by position
            "dev-a": [
                session(1, "dev-a", "2026-01-01T08:00:00Z"),
                session(2, "dev-a", "2026-01-02T08:00:00Z", status="failed"),
            ],
        },
    )
    result = await call({}, "devices", {})
    assert not result.is_error, text(result)
    out = result.structured_content
    handheld, cabinet = out["devices"]
    assert handheld["id"] == "dev-a" and handheld["name"] == "Handheld"
    assert (handheld["sync_mode"], handheld["sync_enabled"], handheld["online"]) == (
        "push_pull",
        True,
        True,
    )
    assert handheld["last_seen"] == "2026-01-03T10:00:00Z"
    assert handheld["last_sync"]["id"] == 2
    assert handheld["last_sync"]["status"] == "failed"  # verbatim
    assert (cabinet["sync_mode"], cabinet["online"], cabinet["last_sync"]) == ("api", False, None)
    assert out["total"] == 2 and out["truncated"] is False
    assert "does not expose pending sync conflicts" in out["conflicts"]
    dumped = json.dumps(out)
    for private in ("ssh_", "/keys/", "192.0.2.10", "00:00:5e", "handheld.example.com"):
        assert private not in dumped  # sync_config, addresses, and hostnames stay in RomM
    assert_reads_only(romm.requests)


async def test_devices_says_online_is_unknown_when_romm_has_no_online_route(romm):
    romm.on("GET", "/api/devices", [HANDHELD])
    romm.on("GET", "/api/devices/online", None, status=404)
    serve_sessions(romm, {})
    result = await call({}, "devices", {})
    assert not result.is_error, text(result)
    assert result.structured_content["devices"][0]["online"] is None  # unknown, not offline
    assert_reads_only(romm.requests)


async def test_devices_pages_sync_sessions_and_says_when_it_stopped(romm, monkeypatch):
    monkeypatch.setattr(sync, "SESSION_PAGE", 2)
    monkeypatch.setattr(sync, "SESSION_MAX", 4)
    romm.on("GET", "/api/devices", [HANDHELD, device("dev-c", "Phone")])
    romm.on("GET", "/api/devices/online", [])
    serve_sessions(
        romm,
        {
            "dev-a": [session(i, "dev-a", f"2026-01-0{i}T00:00:00Z") for i in range(1, 6)],
            "dev-c": [session(9, "dev-c", "2026-01-01T00:00:00Z")],
        },
    )
    result = await call({}, "devices", {})
    handheld, phone = result.structured_content["devices"]
    assert handheld["last_sync"]["id"] == 4  # the fifth is past SESSION_MAX
    assert "first 4 sync sessions" in handheld["last_sync_note"]
    assert phone["last_sync"]["id"] == 9 and "last_sync_note" not in phone
    offsets = [
        (seen.query["device_id"][0], seen.query["offset"][0])
        for seen in romm.requests
        if seen.path == "/api/sync/sessions"
    ]
    assert offsets == [("dev-a", "0"), ("dev-a", "2"), ("dev-c", "0")]
    assert_reads_only(romm.requests)


async def test_devices_reports_a_romm_error(romm):
    romm.on("GET", "/api/devices", None, status=401)
    result = await call({}, "devices", {})
    assert result.is_error
    assert "RomM HTTP 401" in text(result)
    assert_reads_only(romm.requests)


async def test_devices_refuses_an_unexpected_answer(romm):
    romm.on("GET", "/api/devices", {"items": []})
    result = await call({}, "devices", {})
    assert result.is_error
    assert "Unexpected RomM response" in text(result)


# save_status


SAVES = [
    save(1, "2026-01-01T00:00:00Z", "dev-a"),
    save(2, "2026-01-05T00:00:00Z", "dev-a", slot="slot1"),
    save(3, "2026-01-03T00:00:00Z", "dev-b"),
    save(4, "2026-01-04T00:00:00Z", None),
]


async def test_save_status_by_rom_id_gives_the_latest_per_device_and_slot(romm):
    romm.on("GET", "/api/roms/7/simple", rom(7, "Example Quest"))
    romm.on("GET", "/api/saves", SAVES)
    romm.on("GET", "/api/devices", [HANDHELD, CABINET])
    result = await call({}, "save_status", {"game": 7})
    assert not result.is_error, text(result)
    out = result.structured_content
    assert out["rom"] == {"id": 7, "name": "Example Quest", "platform": "Example Platform"}
    assert out["total_saves"] == 4
    by_device = {row["device_id"]: row for row in out["latest_by_device"]}
    assert by_device["dev-a"]["latest"]["id"] == 2 and by_device["dev-a"]["saves"] == 2
    assert by_device["dev-a"]["device_name"] == "Handheld"
    assert by_device["dev-b"]["device_name"] == "Cabinet"
    assert by_device[None]["latest"]["id"] == 4 and by_device[None]["device_name"] is None
    assert [row["device_id"] for row in out["latest_by_device"]] == ["dev-a", None, "dev-b"]
    by_slot = {row["slot"]: row["latest"]["id"] for row in out["latest_by_slot"]}
    assert by_slot == {"slot1": 2, "autosave": 4}
    assert "does not expose pending sync conflicts" in out["conflicts"]
    saves = [seen for seen in romm.requests if seen.path == "/api/saves"]
    assert [seen.query for seen in saves] == [{"rom_id": ["7"]}]
    assert_reads_only(romm.requests)


async def test_save_status_by_title_with_one_match(romm):
    romm.on("GET", "/api/roms", example_response("get", "/api/roms", items=[rom(7, "Quest")]))
    romm.on("GET", "/api/saves", [])
    romm.on("GET", "/api/devices", [])
    result = await call({}, "save_status", {"game": "quest"})
    assert not result.is_error, text(result)
    assert result.structured_content["rom"]["id"] == 7
    assert result.structured_content["latest_by_device"] == []
    search = next(seen for seen in romm.requests if seen.path == "/api/roms")
    assert search.query["search_term"] == ["quest"]
    assert "with_filter_values" not in search.query
    assert_reads_only(romm.requests)


async def test_save_status_prefers_the_one_exact_title(romm):
    items = [rom(7, "Example Quest"), rom(8, "Example Quest II")]
    romm.on("GET", "/api/roms", example_response("get", "/api/roms", items=items, total=2))
    romm.on("GET", "/api/saves", [])
    romm.on("GET", "/api/devices", [])
    result = await call({}, "save_status", {"game": "example quest"})
    assert not result.is_error, text(result)
    assert result.structured_content["rom"]["id"] == 7
    assert_reads_only(romm.requests)


async def test_save_status_refuses_an_ambiguous_title_with_the_candidates(romm):
    items = [rom(7, "Example Quest"), rom(8, "Example Quest II")]
    romm.on("GET", "/api/roms", example_response("get", "/api/roms", items=items, total=12))
    result = await call({}, "save_status", {"game": "Example"})
    assert result.is_error
    message = text(result)
    assert "more than one game" in message and "showing 2 of 12" in message
    assert "'id': 7" in message and "'id': 8" in message
    assert all(seen.path != "/api/saves" for seen in romm.requests)
    assert_reads_only(romm.requests)


async def test_save_status_says_when_no_game_matches(romm):
    romm.on("GET", "/api/roms", example_response("get", "/api/roms", items=[], total=0))
    result = await call({}, "save_status", {"game": "Nothing"})
    assert result.is_error
    assert "No game matches" in text(result)
    assert all(seen.path != "/api/saves" for seen in romm.requests)


async def test_save_status_reports_a_romm_error(romm):
    romm.on("GET", "/api/roms/7/simple", rom(7, "Example Quest"))
    romm.on("GET", "/api/saves", None, status=403)
    result = await call({}, "save_status", {"game": 7})
    assert result.is_error
    assert "RomM HTTP 403" in text(result)
    assert_reads_only(romm.requests)


async def test_save_status_answers_without_device_names_when_devices_are_refused(romm):
    romm.on("GET", "/api/roms/7/simple", rom(7, "Example Quest"))
    romm.on("GET", "/api/saves", SAVES[:1])
    romm.on("GET", "/api/devices", None, status=403)
    result = await call({}, "save_status", {"game": 7})
    assert not result.is_error, text(result)
    assert result.structured_content["latest_by_device"][0]["device_name"] is None
    assert_reads_only(romm.requests)


async def test_save_status_takes_only_a_game():
    """The saves endpoints take no user: the token's own user is the only one."""
    tools = await create_server(settings()).list_tools()
    schema = next(tool for tool in tools if tool.name == "save_status").input_schema
    assert set(schema["properties"]) == {"game"} and schema["required"] == ["game"]


async def test_the_reads_change_no_sync_state_with_every_switch_on(romm):
    romm.on("GET", "/api/devices", [HANDHELD, CABINET])
    romm.on("GET", "/api/devices/online", ["dev-b"])
    serve_sessions(romm, {"dev-a": [session(1, "dev-a", "2026-01-01T00:00:00Z")]})
    romm.on("GET", "/api/roms/7/simple", rom(7, "Example Quest"))
    romm.on("GET", "/api/roms", example_response("get", "/api/roms", items=[rom(7, "Quest")]))
    romm.on("GET", "/api/saves", SAVES)
    async with Client(create_server(settings(**EVERY))) as c:
        for tool, arguments in (
            ("devices", {}),
            ("save_status", {"game": 7}),
            ("save_status", {"game": "Quest"}),
        ):
            result = await c.call_tool(tool, arguments)
            assert not result.is_error, text(result)
    assert romm.requests
    assert_reads_only(romm.requests)


# device_sync


def sync_ready(fake: FakeRomM, current: dict[str, Any] | None = None, *others: Any) -> None:
    fake.on("GET", "/api/devices", [HANDHELD, CABINET, *others])
    fake.on("GET", "/api/devices/dev-a", current or HANDHELD)
    answer = example_response(
        "post", "/api/sync/devices/{device_id}/push-pull", device_id="dev-a", status="pending"
    )
    fake.on("POST", "/api/sync/devices/dev-a/push-pull", answer)


async def test_device_sync_pushes_and_pulls_one_device_with_only_allow_sync(romm):
    sync_ready(romm)
    result = await call({"allow_sync": True}, "device_sync", {"device": "handheld"})
    assert not result.is_error, text(result)
    out = result.structured_content
    assert out["device"]["id"] == "dev-a" and out["requested"] is True
    assert out["romm_answer"]["status"] == "pending"  # verbatim
    assert out["romm_answer"]["completed_at"] is None
    assert "does not mean the sync finished" in out["note"]
    assert "get_sync_sessions_api_sync_sessions_get" in out["note"]
    assert romm.paths() == [
        ("GET", "/api/devices"),
        ("GET", "/api/devices/dev-a"),
        ("POST", "/api/sync/devices/dev-a/push-pull"),
    ]
    assert [seen.template for seen in romm.requests] == [p for _m, p in sync.SYNC_REQUESTS]


async def test_device_sync_takes_a_device_id(romm):
    sync_ready(romm, None, device("dev-x", "dev-a"))  # an ID wins over another device's name
    result = await call({"allow_sync": True}, "device_sync", {"device": "dev-a"})
    assert not result.is_error, text(result)
    assert romm.writes() == [("POST", "/api/sync/devices/dev-a/push-pull")]


async def test_allow_sync_alone_unlocks_nothing_generic(romm):
    """The curated side of tests/test_switches.py: one tool more than the defaults, no writes."""
    async with Client(create_server(settings(allow_sync=True))) as c:
        names = {tool.name for tool in (await c.list_tools()).tools}
        unswitched = {name for name, (switch, _tier) in CURATED.items() if switch is None}
        assert names == READ_TOOLS | unswitched | {"device_sync"}
        request = {"path": {"device_id": "dev-a"}}
        read = await c.call_tool("romm_api_read", {"operation_id": PUSH_PULL, "request": request})
        assert read.is_error
    assert romm.writes() == []


async def test_the_generic_switches_do_not_unlock_device_sync(romm):
    sync_ready(romm)
    async with Client(create_server(settings(**UPSTREAM_ONLY))) as c:
        names = {tool.name for tool in (await c.list_tools()).tools}
        assert "romm_api_write" in names and "device_sync" not in names
        result = await c.call_tool("device_sync", {"device": "dev-a"})
        assert result.is_error
    assert romm.writes() == []


async def test_device_sync_refuses_at_call_time_once_its_switch_is_off(romm):
    sync_ready(romm)
    switched = settings(allow_sync=True)
    async with Client(create_server(switched)) as c:
        switched.allow_sync = False
        result = await c.call_tool("device_sync", {"device": "dev-a"})
        assert result.is_error
        assert "ROMM_ALLOW_SYNC=true" in text(result)
    assert romm.requests == []


@pytest.mark.parametrize("mode", ["api", "file_transfer"])
async def test_device_sync_refuses_a_device_that_is_not_push_pull_now(romm, mode):
    sync_ready(romm, device("dev-a", "Handheld", mode=mode))  # listed push_pull, reread as not
    result = await call({"allow_sync": True}, "device_sync", {"device": "Handheld"})
    assert result.is_error
    assert f"syncs by '{mode}', not push_pull" in text(result)
    assert "Nothing was synced" in text(result)
    assert romm.writes() == []


async def test_device_sync_refuses_a_device_whose_sync_is_off(romm):
    sync_ready(romm, device("dev-a", "Handheld", enabled=False))
    result = await call({"allow_sync": True}, "device_sync", {"device": "dev-a"})
    assert result.is_error
    assert "Sync is turned off" in text(result)
    assert romm.writes() == []


async def test_device_sync_refuses_an_ambiguous_name_with_the_candidates(romm):
    sync_ready(romm, None, device("dev-c", "handheld"))
    result = await call({"allow_sync": True}, "device_sync", {"device": "Handheld"})
    assert result.is_error
    message = text(result)
    assert "2 devices are named 'Handheld'" in message
    assert "'dev-a'" in message and "'dev-c'" in message
    assert romm.paths() == [("GET", "/api/devices")]


async def test_device_sync_never_acts_on_a_partial_name(romm):
    sync_ready(romm)
    result = await call({"allow_sync": True}, "device_sync", {"device": "Hand"})
    assert result.is_error
    message = text(result)
    assert "No device has the ID or exact name 'Hand'" in message
    assert "Did you mean" in message and "'dev-a'" in message
    assert romm.paths() == [("GET", "/api/devices")]


async def test_device_sync_reports_a_romm_refusal_and_does_not_retry(romm):
    sync_ready(romm)
    romm.on("POST", "/api/sync/devices/dev-a/push-pull", None, status=400)
    result = await call({"allow_sync": True}, "device_sync", {"device": "dev-a"})
    assert result.is_error
    assert "Push-pull for Handheld (dev-a): RomM HTTP 400" in text(result)
    assert romm.writes() == [("POST", "/api/sync/devices/dev-a/push-pull")]


async def test_device_sync_stops_when_the_device_cannot_be_reread(romm):
    sync_ready(romm)
    romm.on("GET", "/api/devices/dev-a", None, status=404)
    result = await call({"allow_sync": True}, "device_sync", {"device": "dev-a"})
    assert result.is_error
    assert "RomM HTTP 404" in text(result)
    assert romm.writes() == []


async def test_device_sync_quotes_the_device_id_into_one_path_segment(romm):
    odd = device("../tasks/x", "Odd")
    romm.on("GET", "/api/devices", [odd])
    romm.on("GET", "/api/devices/..%2Ftasks%2Fx", odd)
    answer = example_response("post", "/api/sync/devices/{device_id}/push-pull", status="queued")
    romm.on("POST", "/api/sync/devices/..%2Ftasks%2Fx/push-pull", answer)
    result = await call({"allow_sync": True}, "device_sync", {"device": "Odd"})
    assert not result.is_error, text(result)
    assert romm.writes() == [("POST", "/api/sync/devices/..%2Ftasks%2Fx/push-pull")]
