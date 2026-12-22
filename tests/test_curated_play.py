"""`play_history` (#40): RomM's play sessions, named, totalled, and bounded.

Every RomM answer is built from the recorded 5.5.2 document (`romm_schema`) and served by a fake
RomM behind httpx's `MockTransport`, which records each request. Nothing contacts a host.

The properties that matter: only `GET` is ever sent, only to the routes the manifest declares
with the query parameters it declares (never `with_filter_values`), a bad date is refused before
any request, an ambiguous game or device is refused with its candidates, and the answer is bounded
by `limit` even though RomM ignores `limit` when a date window is set.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any

import httpx
import pytest
from mcp import Client

from romm_mcp.client import RomMClient
from romm_mcp.curated.endpoints import MANIFEST
from romm_mcp.server import Settings, create_server
from romm_schema import example_body, example_response, load_document

pytestmark = pytest.mark.anyio

DOCUMENT = load_document()
ALLOWED = {(ep.method, ep.path): ep.params for ep in MANIFEST["play_history"]}


@dataclass
class Seen:
    method: str
    path: str
    query: dict[str, list[str]]

    @property
    def template(self) -> str:
        matches = [
            candidate
            for candidate in ALLOWED_PATHS
            if re.fullmatch(re.sub(r"\{[^}]+\}", "[^/]+", candidate[1]), self.path)
        ]
        return matches[0][1] if matches else self.path


ALLOWED_PATHS = sorted(ALLOWED)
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
        return httpx.Response(status) if body is None else httpx.Response(status, json=body)

    def sessions_call(self) -> Seen:
        [seen] = [s for s in self.requests if s.path == "/api/play-sessions"]
        return seen

    def paths(self) -> list[str]:
        return [s.path for s in self.requests]


@pytest.fixture
def romm(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeRomM]:
    fake = FakeRomM()

    def client(url: str, token: str) -> RomMClient:
        return RomMClient(url, token, transport=httpx.MockTransport(fake.handle))

    monkeypatch.setattr("romm_mcp.server.RomMClient", client)
    fake.on("GET", "/api/heartbeat", heartbeat())
    yield fake


def assert_get_only_and_declared(fake: FakeRomM) -> None:
    for seen in fake.requests:
        assert seen.method == "GET", f"play_history sent {seen.method} {seen.path}"
        assert ("GET", seen.template) in ALLOWED, f"{seen.path} is not declared in the manifest"
        sent = set(seen.query)
        assert sent <= ALLOWED[("GET", seen.template)], (seen.path, sent)
        assert "with_filter_values" not in sent


async def call(arguments: dict[str, Any]) -> Any:
    settings = Settings(romm_url="https://romm.example.com", romm_token="upstream-secret")
    async with Client(create_server(settings)) as c:
        return await c.call_tool("play_history", arguments)


def text(result: Any) -> str:
    return " ".join(getattr(part, "text", "") for part in result.content)


# RomM bodies, from the 5.5.2 schema.


def heartbeat(version: str = "5.5.2") -> Any:
    return example_response(
        "get", "/api/heartbeat", SYSTEM=example_body("SystemDict", VERSION=version)
    )


def rom(rom_id: int, name: str, platform: str = "Example Platform") -> Any:
    return example_body("SimpleRomSchema", id=rom_id, name=name, platform_display_name=platform)


def roms_page(*roms: Any) -> Any:
    return example_response("get", "/api/roms", items=list(roms), total=len(roms))


def device(device_id: str, name: str | None) -> Any:
    return example_body("DeviceSchema", id=device_id, name=name, platform="example-platform")


def play(
    session_id: int,
    rom_id: int | None,
    device_id: str | None,
    minutes: float | None,
    start: str = "2026-01-02T10:00:00Z",
    end: str = "2026-01-02T11:00:00Z",
) -> Any:
    fields: dict[str, Any] = {
        "id": session_id,
        "rom_id": rom_id,
        "device_id": device_id,
        "start_time": start,
        "end_time": end,
    }
    if minutes is not None:
        fields["duration_ms"] = int(minutes * 60000)
    body = example_body("PlaySessionSchema", **fields)
    if minutes is None:
        body["duration_ms"] = None  # not valid per the schema; what an open session might look like
    return body


def serve_sessions(fake: FakeRomM, rows: list[Any]) -> None:
    """RomM's behavior as documented: `limit` is ignored when a date window is set."""

    def reply(seen: Seen) -> tuple[int, Any]:
        offset = int(seen.query["offset"][0])
        dated = "start_after" in seen.query or "end_before" in seen.query
        limit = len(rows) if dated else int(seen.query["limit"][0])
        wanted = seen.query.get("rom_id")
        chosen = [r for r in rows if not wanted or str(r["rom_id"]) == wanted[0]]
        wanted_device = seen.query.get("device_id")
        chosen = [r for r in chosen if not wanted_device or r["device_id"] == wanted_device[0]]
        return 200, chosen[offset : offset + limit]

    fake.routes[("GET", "/api/play-sessions")] = reply


def serve_roms_by_id(fake: FakeRomM, *roms: Any) -> None:
    def reply(seen: Seen) -> tuple[int, Any]:
        ids = [int(i) for i in seen.query["rom_ids"]]
        return 200, roms_page(*[r for r in roms if r["id"] in ids])

    fake.routes[("GET", "/api/roms")] = reply


HANDHELD = device("dev-a", "Handheld")
CABINET = device("dev-b", "Cabinet")


# The answer.


async def test_rows_are_named_and_totalled(romm):
    romm.on("GET", "/api/devices", [HANDHELD, CABINET])
    serve_sessions(
        romm,
        [
            play(1, 7, "dev-a", 30),
            play(2, 7, "dev-b", 15.5),
            play(3, 9, "dev-a", 60, start="2026-01-03T10:00:00Z", end="2026-01-03T11:00:00Z"),
        ],
    )
    serve_roms_by_id(romm, rom(7, "Quest"), rom(9, "Racer", "Other Platform"))
    result = await call({})
    assert not result.is_error, text(result)
    out = result.structured_content
    first, second, third = out["sessions"]
    assert (first["game"], first["game_id"], first["platform"]) == ("Quest", 7, "Example Platform")
    assert (first["device"], first["device_id"], first["minutes"]) == ("Handheld", "dev-a", 30)
    assert (first["start"], first["end"]) == ("2026-01-02T10:00:00Z", "2026-01-02T11:00:00Z")
    assert (second["device"], second["minutes"]) == ("Cabinet", 15.5)
    assert (third["game"], third["platform"]) == ("Racer", "Other Platform")
    summary = out["summary"]
    assert summary["total_minutes"] == 105.5
    assert summary["sessions_without_duration"] == 0
    assert summary["minutes_by_game"] == [
        {"game_id": 9, "game": "Racer", "sessions": 1, "minutes": 60},
        {"game_id": 7, "game": "Quest", "sessions": 2, "minutes": 45.5},
    ]
    assert "next_offset" not in out and "window" not in out
    # One page of sessions, one device list, one heartbeat, one ROM call with repeated rom_ids.
    [roms_call] = [s for s in romm.requests if s.path == "/api/roms"]
    assert sorted(roms_call.query["rom_ids"]) == ["7", "9"]
    assert romm.sessions_call().query["limit"] == ["21"]  # one more than the page, to see "more"
    assert_get_only_and_declared(romm)


async def test_an_older_romm_names_games_one_at_a_time(romm):
    romm.on("GET", "/api/heartbeat", heartbeat("5.4.0"))
    romm.on("GET", "/api/devices", [HANDHELD])
    serve_sessions(romm, [play(1, 7, "dev-a", 10), play(2, 8, "dev-a", 5), play(3, 7, "dev-a", 5)])
    romm.on("GET", "/api/roms/7/simple", rom(7, "Quest"))
    romm.on("GET", "/api/roms/8/simple", None, status=404)  # a deleted game
    result = await call({})
    assert not result.is_error, text(result)
    out = result.structured_content
    assert [r["game"] for r in out["sessions"]] == ["Quest", None, "Quest"]
    assert out["sessions"][1]["game_id"] == 8
    assert any("1 game(s) could not be named" in note for note in out["notes"])
    assert "/api/roms" not in romm.paths()  # no rom_ids call on a RomM that predates it
    assert romm.paths().count("/api/roms/7/simple") == 1
    assert_get_only_and_declared(romm)


async def test_game_names_fall_back_when_the_version_is_unknown(romm):
    romm.on("GET", "/api/heartbeat", None, status=500)
    romm.on("GET", "/api/devices", [HANDHELD])
    serve_sessions(romm, [play(1, 7, "dev-a", 10)])
    romm.on("GET", "/api/roms/7/simple", rom(7, "Quest"))
    result = await call({})
    assert result.structured_content["sessions"][0]["game"] == "Quest"


async def test_no_sessions_is_an_empty_answer(romm):
    romm.on("GET", "/api/devices", [HANDHELD])
    serve_sessions(romm, [])
    result = await call({})
    out = result.structured_content
    assert out["sessions"] == [] and out["count"] == 0
    assert out["summary"]["total_minutes"] == 0 and out["summary"]["minutes_by_game"] == []
    assert romm.paths() == ["/api/devices", "/api/play-sessions"]  # nothing to name


async def test_a_session_with_no_duration_counts_as_zero_and_is_counted(romm):
    romm.on("GET", "/api/devices", [HANDHELD])
    serve_sessions(romm, [play(1, 7, "dev-a", 20), play(2, 7, "dev-a", None)])
    serve_roms_by_id(romm, rom(7, "Quest"))
    out = (await call({})).structured_content
    assert out["sessions"][1]["minutes"] is None
    assert out["summary"]["total_minutes"] == 20
    assert out["summary"]["sessions_without_duration"] == 1
    assert out["summary"]["minutes_by_game"][0]["sessions"] == 2


async def test_names_from_romm_are_bounded(romm):
    romm.on("GET", "/api/devices", [device("dev-a", "D" * 1000)])
    serve_sessions(romm, [play(1, 7, "dev-a", 1)])
    serve_roms_by_id(romm, rom(7, "G" * 1000))
    [row] = (await call({})).structured_content["sessions"]
    assert len(row["game"]) == 200 and len(row["device"]) == 200


# Resolving the game and the device.


async def test_a_game_title_resolves_to_one_rom_id(romm):
    romm.on("GET", "/api/devices", [HANDHELD])
    romm.on("GET", "/api/roms", roms_page(rom(7, "Quest")))
    serve_sessions(romm, [play(1, 7, "dev-a", 10), play(2, 9, "dev-a", 99)])
    out = (await call({"game": "quest"})).structured_content
    assert [r["game_id"] for r in out["sessions"]] == [7]
    assert out["sessions"][0]["game"] == "Quest"
    assert romm.sessions_call().query["rom_id"] == ["7"]
    [search] = [s for s in romm.requests if s.path == "/api/roms"]
    assert search.query["search_term"] == ["quest"]
    assert "/api/heartbeat" not in romm.paths()  # the game is already known
    assert_get_only_and_declared(romm)


async def test_a_rom_id_is_read_back(romm):
    romm.on("GET", "/api/devices", [HANDHELD])
    romm.on("GET", "/api/roms/7/simple", rom(7, "Quest"))
    serve_sessions(romm, [play(1, 7, "dev-a", 10)])
    out = (await call({"game": 7})).structured_content
    assert out["sessions"][0]["game"] == "Quest"
    assert_get_only_and_declared(romm)


async def test_an_exact_title_wins_over_longer_matches(romm):
    romm.on("GET", "/api/devices", [HANDHELD])
    romm.on("GET", "/api/roms", roms_page(rom(7, "Quest"), rom(8, "Quest II")))
    serve_sessions(romm, [play(1, 7, "dev-a", 10), play(2, 8, "dev-a", 10)])
    out = (await call({"game": "quest"})).structured_content
    assert [r["game_id"] for r in out["sessions"]] == [7]


async def test_an_ambiguous_title_is_refused_with_the_candidates(romm):
    romm.on("GET", "/api/devices", [HANDHELD])
    romm.on("GET", "/api/roms", roms_page(rom(7, "Quest One"), rom(8, "Quest II")))
    serve_sessions(romm, [])
    result = await call({"game": "Quest"})
    assert result.is_error
    assert "matches more than one game" in text(result)
    assert "Quest One" in text(result) and "Quest II" in text(result)
    assert "/api/play-sessions" not in romm.paths()


async def test_an_unknown_title_is_refused(romm):
    romm.on("GET", "/api/devices", [HANDHELD])
    romm.on("GET", "/api/roms", roms_page())
    result = await call({"game": "Nothing"})
    assert result.is_error and "No game matches" in text(result)
    assert "/api/play-sessions" not in romm.paths()


async def test_a_device_name_resolves_to_its_id(romm):
    romm.on("GET", "/api/devices", [HANDHELD, CABINET])
    serve_sessions(romm, [play(1, 7, "dev-a", 10), play(2, 7, "dev-b", 20)])
    serve_roms_by_id(romm, rom(7, "Quest"))
    out = (await call({"device": "cabinet"})).structured_content
    assert [r["device"] for r in out["sessions"]] == ["Cabinet"]
    assert romm.sessions_call().query["device_id"] == ["dev-b"]
    by_id = (await call({"device": "dev-a"})).structured_content
    assert [r["device"] for r in by_id["sessions"]] == ["Handheld"]
    assert_get_only_and_declared(romm)


async def test_an_ambiguous_device_name_is_refused_with_the_candidates(romm):
    romm.on("GET", "/api/devices", [device("dev-a", "Deck"), device("dev-c", "deck")])
    result = await call({"device": "Deck"})
    assert result.is_error
    assert "2 devices are named" in text(result) and "dev-a" in text(result)
    assert "dev-c" in text(result)
    assert "/api/play-sessions" not in romm.paths()


async def test_a_partial_device_name_is_refused_with_a_hint(romm):
    romm.on("GET", "/api/devices", [HANDHELD, CABINET])
    result = await call({"device": "Hand"})
    assert result.is_error
    assert "No device has the ID or exact name" in text(result) and "dev-a" in text(result)
    assert "/api/play-sessions" not in romm.paths()


async def test_a_token_that_cannot_list_devices_may_still_read_its_own(romm):
    romm.on("GET", "/api/devices", None, status=403)
    serve_sessions(romm, [play(1, 7, "dev-a", 10)])
    serve_roms_by_id(romm, rom(7, "Quest"))
    out = (await call({"device": "dev-a"})).structured_content
    assert romm.sessions_call().query["device_id"] == ["dev-a"]
    assert out["sessions"][0]["device"] is None and out["sessions"][0]["device_id"] == "dev-a"
    assert any("sent as a device ID, unchecked" in note for note in out["notes"])
    plain = (await call({})).structured_content
    assert any("did not list devices" in note for note in plain["notes"])


# Dates.


async def test_since_and_until_become_start_after_and_end_before_in_utc(romm):
    romm.on("GET", "/api/devices", [HANDHELD])
    serve_sessions(romm, [])
    out = (
        await call({"since": "2026-01-01", "until": "2026-01-31T18:30:00+02:00"})
    ).structured_content
    query = romm.sessions_call().query
    assert query["start_after"] == ["2026-01-01T00:00:00+00:00"]
    assert query["end_before"] == ["2026-01-31T16:30:00+00:00"]
    assert out["window"]["since"] == "2026-01-01T00:00:00+00:00"
    assert out["window"]["until"] == "2026-01-31T16:30:00+00:00"
    assert_get_only_and_declared(romm)


async def test_a_bare_until_date_covers_that_whole_day_and_a_naive_time_is_utc(romm):
    romm.on("GET", "/api/devices", [HANDHELD])
    serve_sessions(romm, [])
    await call({"until": "2026-01-31"})
    assert romm.sessions_call().query["end_before"] == ["2026-01-31T23:59:59.999999+00:00"]
    romm.requests.clear()
    await call({"since": "2026-01-31T08:00:00"})
    assert romm.sessions_call().query["start_after"] == ["2026-01-31T08:00:00+00:00"]


@pytest.mark.parametrize(
    "arguments",
    [
        {"since": "yesterday"},
        {"since": "01/02/2026"},
        {"until": "2026-13-45"},
        {"until": "soon"},
        {"since": "2026-02-01", "until": "2026-01-01"},
    ],
)
async def test_a_date_that_does_not_parse_is_refused_before_any_request(romm, arguments):
    result = await call(arguments)
    assert result.is_error
    assert "Nothing was read" in text(result)
    assert romm.requests == []


# Bounds and pagination.


async def test_the_page_is_cut_to_limit_and_says_where_the_next_one_starts(romm):
    romm.on("GET", "/api/devices", [HANDHELD])
    rows = [play(i, 7, "dev-a", 10) for i in range(1, 6)]
    serve_sessions(romm, rows)
    serve_roms_by_id(romm, rom(7, "Quest"))
    out = (await call({"limit": 2})).structured_content
    assert [r["session_id"] for r in out["sessions"]] == [1, 2]
    assert out["next_offset"] == 2
    assert out["summary"]["total_minutes"] == 20
    assert out["summary"]["scope"] == "the rows returned only"
    assert any("totals cover only the 2 rows returned" in n for n in out["notes"])
    last = (await call({"limit": 2, "offset": 4})).structured_content
    assert [r["session_id"] for r in last["sessions"]] == [5]
    assert "next_offset" not in last and last["summary"]["scope"] == "the rows returned"
    assert not any("only the" in n for n in last.get("notes", []))
    assert [s.query["offset"] for s in romm.requests if s.path == "/api/play-sessions"] == [
        ["0"],
        ["4"],
    ]


async def test_a_date_window_is_still_cut_to_limit(romm):
    # RomM returns every match when a window is set; the tool must not pass them all on.
    romm.on("GET", "/api/devices", [HANDHELD])
    serve_sessions(romm, [play(i, 7, "dev-a", 1) for i in range(1, 8)])
    serve_roms_by_id(romm, rom(7, "Quest"))
    out = (await call({"since": "2026-01-01", "limit": 3})).structured_content
    assert out["count"] == 3 and out["next_offset"] == 3


@pytest.mark.parametrize("arguments", [{"limit": 101}, {"limit": 0}, {"offset": -1}])
async def test_limit_and_offset_are_bounded(romm, arguments):
    result = await call(arguments)
    assert result.is_error
    assert romm.requests == []


# Errors.


async def test_a_403_says_what_scope_the_token_needs(romm):
    romm.on("GET", "/api/devices", [HANDHELD, CABINET])
    romm.on("GET", "/api/play-sessions", None, status=403)
    result = await call({"device": "Cabinet"})
    assert result.is_error
    assert "devices.read" in text(result) and "roms.user.read" in text(result)
    assert "HTTP 403" not in text(result)  # said in play-history terms, not RomM's generic hint


async def test_a_404_names_what_to_check(romm):
    romm.on("GET", "/api/devices", [HANDHELD])
    result = await call({"device": "Handheld"})  # the fake has no play-sessions route: 404
    assert result.is_error
    assert "404" in text(result) and "devices or search_roms" in text(result)


async def test_an_unexpected_answer_is_refused(romm):
    romm.on("GET", "/api/devices", [HANDHELD])
    romm.on("GET", "/api/play-sessions", {"items": []})
    result = await call({})
    assert result.is_error and "Unexpected RomM response" in text(result)


async def test_a_malformed_session_row_is_refused(romm):
    romm.on("GET", "/api/devices", [HANDHELD])
    serve_roms_by_id(romm)
    romm.on("GET", "/api/play-sessions", ["not a session"])
    result = await call({})
    assert result.is_error and "Unexpected RomM response" in text(result)


def test_the_manifest_declares_only_gets():
    assert {method for method, _path in ALLOWED} == {"GET"}
    for _method, path in ALLOWED:
        assert "get" in DOCUMENT["paths"][path]
