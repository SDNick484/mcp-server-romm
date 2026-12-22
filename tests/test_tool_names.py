"""The tool names this server advertises, and each one's tier, pinned by name.

Adding, removing, or renaming a tool changes this file, the README's tool table, and CHANGELOG.md
together (CLAUDE.md, "A new tool"). A curated tool also adds its line to the registry,
`src/romm_mcp/curated/__init__.py`, and one line to `CURATED` below.

`expected_tools` is what other tests (test_server.py, test_transports.py, test_http_tools.py)
compare a server's tool list with, so a new tool never changes a number anywhere.
"""

from typing import Any

import pytest

from romm_mcp import curated, remote, server
from romm_mcp.server import Settings, create_server

# Async tests run on anyio's pytest plugin, like the shared tests (see tests/conftest.py).
pytestmark = pytest.mark.anyio

READ_TOOLS = {
    "list_platforms",
    "search_roms",
    "get_rom",
    "list_collections",
    "get_collection",
    "romm_api_list",
    "romm_api_describe",
    "romm_api_read",
    "romm_artifact",
    "romm_socket",
}
WRITE_TOOLS = {  # registered only with ROMM_ALLOW_WRITES=true
    "create_collection",
    "update_collection_roms",
    "update_rom_progress",
    "romm_api_write",
}
# The curated tools: name -> (the one switch it needs, or None for none; its tier). One line per
# tool, under its issue's heading, in the same order as the registry. For example:
#     "scan_platform": ("allow_scan", "everyday"),
CURATED: dict[str, tuple[str | None, str]] = {
    # Collections (#8)
    "collection_add_games": ("allow_writes", "everyday"),
    "collection_remove_games": ("allow_writes", "everyday"),
    "collections_for_user": (None, "read"),
    "collection_games": (None, "read"),
    # Scan and task status (#9)
    "scan_platform": ("allow_scan", "everyday"),
    "task_status": ("allow_scan", "read"),
    # Library health (#10)
    "library_health": (None, "read"),
    # Devices and saves (#11)
    "devices": (None, "read"),
    "save_status": (None, "read"),
    "device_sync": ("allow_sync", "everyday"),
    # Play history (#40)
    "play_history": (None, "read"),
    # Filtered browsing (#41)
    "library_filters": (None, "read"),
    "find_games": (None, "read"),
}


def expected_tools(settings: Any) -> set[str]:
    """The tool names a server built from ``settings`` lists, derived from the registry."""
    names = READ_TOOLS | (WRITE_TOOLS if settings.allow_writes else set())
    return names | {entry.name for entry in curated.enabled(settings)}


def settings(**kwargs: bool) -> Settings:
    return Settings(
        romm_url="https://romm.example.com",
        romm_token="upstream-secret",
        **kwargs,
    )


def test_the_registry_is_pinned_by_name_and_switch():
    assert [(entry.name, entry.switch) for entry in curated.REGISTRY] == [
        (name, switch) for name, (switch, _tier) in CURATED.items()
    ]


async def test_default_tools():
    tools = await create_server(settings()).list_tools()
    assert {tool.name for tool in tools} == expected_tools(settings())
    unswitched = {name for name, (switch, _tier) in CURATED.items() if switch is None}
    assert {tool.name for tool in tools} == READ_TOOLS | unswitched


async def test_tools_with_writes():
    tools = await create_server(settings(allow_writes=True)).list_tools()
    assert {tool.name for tool in tools} == expected_tools(settings(allow_writes=True))
    assert READ_TOOLS | WRITE_TOOLS <= {tool.name for tool in tools}


@pytest.mark.parametrize("switch", ["allow_scan", "allow_sync"])
async def test_a_narrow_switch_registers_only_its_curated_tools(switch):
    tools = {tool.name for tool in await create_server(settings(**{switch: True})).list_tools()}
    narrow = {name for name, (needs, _tier) in CURATED.items() if needs == switch}
    unswitched = {name for name, (needs, _tier) in CURATED.items() if needs is None}
    assert tools == READ_TOOLS | unswitched | narrow  # no write tool, no romm_api_write


# Shared remote.py's tier per tool. Never costly: remote.py refuses a costly call from any client
# that can't show a confirmation prompt (every Claude app but the CLI). romm_artifact and
# romm_socket mix reads and writes under one name, so everyday is their honest tier.
EVERYDAY = WRITE_TOOLS | {"romm_artifact", "romm_socket"}


async def test_tiers():
    # server.mcp registers every tool (every switch on): the one the shared tier checks read.
    tools = await server.mcp.list_tools()
    assert {tool.name for tool in tools} == READ_TOOLS | WRITE_TOOLS | set(CURATED)
    tiers = {
        tool.name: remote.tier_of(server.mcp._tool_manager.get_tool(tool.name).fn).tier
        for tool in tools
    }
    expected = {name: "everyday" if name in EVERYDAY else "read" for name in tiers}
    expected.update({name: tier for name, (_switch, tier) in CURATED.items()})
    assert tiers == expected
