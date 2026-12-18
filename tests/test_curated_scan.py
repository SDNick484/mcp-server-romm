"""scan_platform and task_status (plan Task 9): the scan can only ever be one platform, quick.

Mock RomM responses are built from the recorded 5.5.2 OpenAPI document (tests/romm_schema.py), so
they validate against RomM's own schema. Nothing here contacts a host.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

import httpx
import pytest
from mcp import Client
from mcp.server.mcpserver.exceptions import ToolError

from romm_mcp import curated
from romm_mcp.client import RomMClient
from romm_mcp.curated import scan
from romm_mcp.server import create_server
from romm_schema import example_body, example_response, validate_response
from test_switches import SCAN, SCAN_BODY, romm, settings, text  # noqa: F401  (romm: a fixture)

pytestmark = pytest.mark.anyio

SNES = example_body("PlatformSchema", id=7, name="Super Nintendo", slug="snes", fs_slug="snes")
GBA = example_body("PlatformSchema", id=9, name="Game Boy Advance", slug="gba", fs_slug="gba")
GBA_TWIN = example_body("PlatformSchema", id=12, name="gba", slug="gba-2", fs_slug="gba-hack")
FOLDER = example_body("PlatformSchema", id=0, name="Dreamcast", slug="dc", fs_slug="dc")


def heartbeat(version: str = "5.5.2") -> Any:
    return example_response(
        "get", "/api/heartbeat", SYSTEM=example_body("SystemDict", VERSION=version)
    )


def queued(task_id: str = "job-1") -> Any:
    return example_response("post", "/api/tasks/scan", "202", task_id=task_id, status="queued")


@dataclass
class Romm:
    """A fake RomM behind httpx.MockTransport: canned answers, every request recorded."""

    platforms: list[Any] = field(default_factory=lambda: [SNES, GBA])
    folders: list[Any] = field(default_factory=lambda: [FOLDER])
    version: str = "5.5.2"
    scan_status: int = 202
    task: Any = None
    requests: list[httpx.Request] = field(default_factory=list)

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if path == "/api/heartbeat":
            return httpx.Response(200, json=heartbeat(self.version))
        if path == "/api/platforms":
            return httpx.Response(200, json=self.platforms)
        if path == "/api/platforms/filesystem":
            return httpx.Response(200, json=self.folders)
        if path == "/api/tasks/scan" and request.method == "POST":
            return httpx.Response(
                self.scan_status, json=queued() if self.scan_status == 202 else {}
            )
        if path.startswith("/api/tasks/") and request.method == "GET" and self.task is not None:
            return httpx.Response(200, json=self.task)
        return httpx.Response(404, json={})

    def posts(self) -> list[httpx.Request]:
        return [r for r in self.requests if r.method != "GET"]

    def reached(self) -> list[str]:
        return [f"{r.method} {r.url.path}" for r in self.requests]


def build(fake: Romm, name: str, **switches: bool) -> Any:
    """The curated tool's function, bound to a client that talks to ``fake``."""
    entry = next(e for e in curated.REGISTRY if e.name == name)
    client = RomMClient(
        "https://romm.example.com", "upstream-secret", transport=httpx.MockTransport(fake.handler)
    )
    holder = {"client": client}
    ctx = curated.Context(entry, settings(**({"allow_scan": True} | switches)), holder)
    return getattr(scan, name)(ctx).fn.__wrapped__  # past @tier, which the server tests cover


# The request: one platform, the quick type, nothing else.


async def test_the_request_names_one_platform_and_the_quick_type():
    fake = Romm()
    result = await build(fake, "scan_platform")("Game Boy Advance")
    (post,) = fake.posts()
    assert (post.method, post.url.path) == ("POST", "/api/tasks/scan")
    assert json.loads(post.content) == {"type": "quick", "platforms": [9]}
    assert result["task"]["task_id"] == "job-1" and result["scan_type"] == "quick"


@pytest.mark.parametrize("wanted", ["7", "snes", "SNES", " Super Nintendo "])
async def test_a_platform_resolves_by_id_name_or_slug(wanted):
    fake = Romm()
    await build(fake, "scan_platform")(wanted)
    assert json.loads(fake.posts()[0].content) == {"type": "quick", "platforms": [7]}


def test_the_tool_has_no_argument_that_picks_a_scan_type_or_widens_the_scan():
    import inspect

    assert list(inspect.signature(build(Romm(), "scan_platform")).parameters) == ["platform"]
    assert scan.QUICK == "quick"
    assert "type" not in inspect.signature(scan.scan_body).parameters


@pytest.mark.parametrize("bad", [0, -1, True, None, "9", [9], 9.0])
def test_the_body_builder_never_builds_an_empty_or_unnamed_scan(bad):
    with pytest.raises(ToolError, match="exactly one platform"):
        scan.scan_body(bad)


def test_the_body_builder_output_validates_against_the_5_5_2_schema():
    from romm_schema import validate

    body = scan.scan_body(9)
    validate("ScanPayload", body)
    assert body == {"type": "quick", "platforms": [9]}
    assert body["type"] != "complete" and set(body) == {"type", "platforms"}


async def test_no_input_can_reach_another_scan_type_or_an_empty_platform_list():
    """Whatever the argument says, the one POST body is the quick type with one platform ID."""
    attempts = ["9", "gba", "complete", "hashes", "", "all", "*", "9, 7", "[9]", "type=complete"]
    for attempt in attempts:
        fake = Romm(platforms=[SNES, GBA])
        try:
            await build(fake, "scan_platform")(attempt)
        except ToolError:
            pass
        for post in fake.posts():
            body = json.loads(post.content)
            assert body["type"] == "quick" and len(body["platforms"]) == 1, attempt


# Resolution: exactly one, or a refusal that sends nothing.


async def test_several_matches_are_refused_and_nothing_is_sent():
    fake = Romm(platforms=[SNES, GBA, GBA_TWIN])
    with pytest.raises(ToolError, match="matches 2 platforms"):
        await build(fake, "scan_platform")("gba")
    assert fake.posts() == []


async def test_no_match_is_refused_and_nothing_is_sent():
    fake = Romm()
    with pytest.raises(ToolError, match="No platform matches 'saturn'"):
        await build(fake, "scan_platform")("saturn")
    assert fake.posts() == []


async def test_a_folder_without_a_platform_is_named_but_not_scanned():
    fake = Romm()
    with pytest.raises(ToolError, match="no platform for it yet"):
        await build(fake, "scan_platform")("dc")
    assert fake.posts() == []


async def test_an_older_romm_is_refused_before_anything_is_sent():
    for version in ("5.3.1", "4.9.0", "unknown"):
        fake = Romm(version=version)
        with pytest.raises(ToolError, match="5.4 or later"):
            await build(fake, "scan_platform")("snes")
        assert fake.reached() == ["GET /api/heartbeat"]
    fake = Romm(version="5.4.0")
    await build(fake, "scan_platform")("snes")
    assert len(fake.posts()) == 1


@pytest.mark.parametrize(
    ("status", "message"),
    [(409, "already queued or running"), (503, "no scan worker"), (403, "token scopes")],
)
async def test_romm_errors_become_clear_refusals(status, message):
    fake = Romm(scan_status=status)
    with pytest.raises(ToolError, match=message):
        await build(fake, "scan_platform")("snes")


# task_status: read only, by job ID.


async def test_task_status_reads_one_task_by_id_and_returns_the_counters():
    stats = example_body("ScanStats", new_roms=3, new_files=5, updated_roms=1)
    task = example_body(
        "ScanTaskStatusResponse", task_id="job-1", status="finished", meta={"scan_stats": stats}
    )
    validate_response("get", "/api/tasks/{task_id}", task)
    fake = Romm(task=task)
    result = await build(fake, "task_status")("job-1")
    assert fake.reached() == ["GET /api/tasks/job-1"]
    assert result["status"] == "finished"
    assert {k: result["scan_stats"][k] for k in ("new_roms", "new_files", "updated_roms")} == {
        "new_roms": 3,
        "new_files": 5,
        "updated_roms": 1,
    }


@pytest.mark.parametrize(
    "bad", ["status", "STATUS", "scan", "run", "../scan", "a/b", "job 1", "x" * 200, ""]
)
async def test_task_status_never_calls_the_list_all_route_or_another_path(bad):
    fake = Romm(task={})
    with pytest.raises(ToolError):
        await build(fake, "task_status")(bad)
    assert fake.requests == []


def test_task_status_takes_only_a_job_id():
    import inspect

    assert list(inspect.signature(build(Romm(), "task_status")).parameters) == ["task_id"]


# The switch, on the curated side.


@pytest.mark.parametrize("name", ["scan_platform", "task_status"])
async def test_a_tool_refuses_at_call_time_without_its_switch(name):
    fake = Romm(task={})
    tool = build(fake, name, allow_scan=False)
    with pytest.raises(ToolError, match="ROMM_ALLOW_SCAN"):
        await (tool("snes") if name == "scan_platform" else tool("job-1"))
    assert fake.requests == []


async def test_the_tools_are_listed_only_with_the_scan_switch():
    base = settings()
    assert {"scan_platform", "task_status"}.isdisjoint(
        t.name for t in await create_server(base).list_tools()
    )
    tools = {t.name: t for t in await create_server(settings(allow_scan=True)).list_tools()}
    assert tools["task_status"].annotations.read_only_hint is True
    assert tools["scan_platform"].annotations.read_only_hint is False
    assert tools["scan_platform"].annotations.destructive_hint is False


async def test_allow_scan_alone_still_unlocks_no_generic_scan(romm):  # noqa: F811
    """The curated tool relaxes the four gates for itself; the generic route keeps all four."""
    fake, url = romm
    async with Client(create_server(settings(url, allow_scan=True))) as c:
        names = {tool.name for tool in (await c.list_tools()).tools}
        assert {"scan_platform", "task_status"} <= names
        assert "romm_api_write" not in names
        read = await c.call_tool("romm_api_read", {"operation_id": SCAN})
        assert read.is_error
        status = await c.call_tool(
            "romm_api_read", {"operation_id": "get_tasks_status_api_tasks_status_get"}
        )
        assert status.is_error  # upstream classes the list-all GET as a write
    async with Client(create_server(settings(url, allow_writes=True, allow_scan=True))) as c:
        arguments = {"operation_id": SCAN, "request": {"body": SCAN_BODY}, "confirm": True}
        written = await c.call_tool("romm_api_write", arguments)
        assert written.is_error
        for switch in ("ROMM_ALLOW_TASKS", "ROMM_ALLOW_FILES", "ROMM_ALLOW_DESTRUCTIVE"):
            assert switch in text(written)
    assert fake.writes() == []
