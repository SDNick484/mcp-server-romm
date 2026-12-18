"""The curated-tool registry (`src/romm_mcp/curated/__init__.py`, plan Task 6).

The real registry is checked for shape (unique names, importable factories, real switches, a tier
on every tool); test_tool_names.py pins its names. The mechanism is tested with a fake curated
module, since the registry starts empty: a tool whose switch is off is not registered, a
registered one still refuses at call time if its switch is off, and curated tools list after
upstream's compact tools and before the generic `romm_api_*` ones.
"""

from __future__ import annotations

import importlib
import sys
import types
from dataclasses import fields
from typing import Any

import pytest
from mcp import Client
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from romm_mcp import curated, remote
from romm_mcp.server import Settings, create_server

# Async tests run on anyio's pytest plugin, like the shared tests (see tests/conftest.py).
pytestmark = pytest.mark.anyio

SWITCHES = {f.name for f in fields(Settings) if f.name.startswith("allow_")}
READ = ToolAnnotations(read_only_hint=True, destructive_hint=False, open_world_hint=False)
WRITE = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=False)


def settings(**switches: bool) -> Settings:
    return Settings(romm_url="https://romm.example.com", romm_token="upstream-secret", **switches)


def test_the_real_registry_is_well_formed():
    names = [entry.name for entry in curated.REGISTRY]
    assert len(names) == len(set(names)), "a tool name appears twice"
    every = settings(**dict.fromkeys(SWITCHES, True))
    for entry in curated.REGISTRY:
        assert entry.name.isidentifier() and not entry.name.startswith("romm_api_"), entry
        assert entry.switch is None or entry.switch in SWITCHES, entry
        module = importlib.import_module(f"romm_mcp.curated.{entry.module}")
        tool = getattr(module, entry.name)(curated.Context(entry, every, {}))
        assert isinstance(tool, curated.Tool), entry
        assert remote.tier_of(tool.fn) is not None, f"{entry.name} has no @tier"


def test_an_entry_must_name_a_real_switch():
    with pytest.raises(ValueError, match="allow_"):
        curated.Curated("bad_tool", "fake", "writes")
    with pytest.raises(ValueError, match="tool name"):
        curated.Curated("bad-tool", "fake", None)
    typo = curated.Curated("typo_tool", "fake", "allow_scna")
    with pytest.raises(ValueError, match="allow_scna"):
        curated.enabled(settings(), [typo])


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> dict[str, list[str]]:
    """A curated module with a read that needs no switch and a write behind ROMM_ALLOW_SCAN."""
    reached: dict[str, list[str]] = {"fake_read": [], "fake_scan": []}
    module = types.ModuleType("romm_mcp.curated.fake")

    def fake_read(ctx: curated.Context) -> curated.Tool:
        @remote.tier("read")
        async def fake_read() -> dict[str, Any]:
            """Read something."""
            ctx.client  # noqa: B018  (the gate: refuses unless its switch is on)
            reached["fake_read"].append("called")
            return {"ok": True}

        return curated.Tool(fake_read, READ)

    def fake_scan(ctx: curated.Context) -> curated.Tool:
        @remote.tier("everyday")
        async def fake_scan(platform_id: int) -> dict[str, Any]:
            """Scan one platform."""
            ctx.client  # noqa: B018
            reached["fake_scan"].append(str(platform_id))
            return {"platform_id": platform_id}

        return curated.Tool(fake_scan, WRITE)

    module.fake_read = fake_read  # type: ignore[attr-defined]
    module.fake_scan = fake_scan  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "romm_mcp.curated.fake", module)
    monkeypatch.setattr(
        curated,
        "REGISTRY",
        (
            curated.Curated("fake_read", "fake", None),
            curated.Curated("fake_scan", "fake", "allow_scan"),
        ),
    )
    return reached


async def test_a_curated_tool_whose_switch_is_off_is_not_registered(fake):
    names = [tool.name for tool in await create_server(settings()).list_tools()]
    assert "fake_read" in names
    assert "fake_scan" not in names
    assert [entry.name for entry in curated.enabled(settings())] == ["fake_read"]


async def test_curated_tools_list_after_the_compact_tools_and_before_the_generic_ones(fake):
    tools = await create_server(settings(allow_scan=True, allow_writes=True)).list_tools()
    names = [tool.name for tool in tools]
    first_generic = min(i for i, name in enumerate(names) if name.startswith("romm_api_"))
    assert names.index("fake_read") < names.index("fake_scan") < first_generic  # registry order
    for compact in ("get_collection", "update_rom_progress"):
        assert names.index(compact) < names.index("fake_read")
    scan = next(tool for tool in tools if tool.name == "fake_scan")
    assert scan.annotations == WRITE
    assert scan.description == "Scan one platform."


async def test_a_registered_curated_tool_still_refuses_when_its_switch_is_off(fake):
    switched = settings(allow_scan=True)
    async with Client(create_server(switched)) as c:
        done = await c.call_tool("fake_scan", {"platform_id": 3})
        assert not done.is_error
        switched.allow_scan = False  # registered while on; the call-time check reads it again
        refused = await c.call_tool("fake_scan", {"platform_id": 4})
        assert refused.is_error
        assert "ROMM_ALLOW_SCAN" in refused.content[0].text
    assert fake["fake_scan"] == ["3"]


def test_the_context_is_the_gate():
    entry = curated.Curated("fake_scan", "fake", "allow_scan")
    off = curated.Context(entry, settings(), {"client": object()})
    for attribute in ("client", "settings"):
        with pytest.raises(ToolError, match="ROMM_ALLOW_SCAN=true"):
            getattr(off, attribute)
    client = object()
    on = curated.Context(entry, settings(allow_scan=True), {"client": client})
    assert on.client is client
    assert on.settings.allow_scan
    unswitched = curated.Context(curated.Curated("fake_read", "fake", None), settings(), {})
    assert unswitched.settings.romm_url == "https://romm.example.com"
    with pytest.raises(ToolError, match="not started"):
        unswitched.client  # noqa: B018  (before the server's lifespan has made a client)
