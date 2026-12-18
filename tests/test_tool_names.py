"""The tool names this server advertises, pinned by name.

Adding, removing, or renaming a tool changes this file, the README's tool table, and CHANGELOG.md
together (CLAUDE.md, "A new tool").
"""

import pytest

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
        auth_token="a" * 48,
        allowed_hosts=["testserver"],
        **kwargs,
    )


async def test_default_tools():
    tools = await create_server(settings()).list_tools()
    assert {tool.name for tool in tools} == READ_TOOLS


async def test_tools_with_writes():
    tools = await create_server(settings(allow_writes=True)).list_tools()
    assert {tool.name for tool in tools} == READ_TOOLS | WRITE_TOOLS
