"""The tool names this server advertises, and each one's tier, pinned by name.

Adding, removing, or renaming a tool changes this file, the README's tool table, and CHANGELOG.md
together (CLAUDE.md, "A new tool").
"""

import pytest

from romm_mcp import remote, server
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


def settings(**kwargs: bool) -> Settings:
    return Settings(
        romm_url="https://romm.example.com",
        romm_token="upstream-secret",
        **kwargs,
    )


async def test_default_tools():
    tools = await create_server(settings()).list_tools()
    assert {tool.name for tool in tools} == READ_TOOLS


async def test_tools_with_writes():
    tools = await create_server(settings(allow_writes=True)).list_tools()
    assert {tool.name for tool in tools} == READ_TOOLS | WRITE_TOOLS


# Shared remote.py's tier per tool. Never costly: remote.py refuses a costly call from any client
# that can't show a confirmation prompt (every Claude app but the CLI). romm_artifact and
# romm_socket mix reads and writes under one name, so everyday is their honest tier.
EVERYDAY = WRITE_TOOLS | {"romm_artifact", "romm_socket"}


async def test_tiers():
    # server.mcp registers every tool (every switch on): the one the shared tier checks read.
    tools = await server.mcp.list_tools()
    assert {tool.name for tool in tools} == READ_TOOLS | WRITE_TOOLS
    tiers = {
        tool.name: remote.tier_of(server.mcp._tool_manager.get_tool(tool.name).fn).tier
        for tool in tools
    }
    assert tiers == {name: "everyday" if name in EVERYDAY else "read" for name in tiers}
