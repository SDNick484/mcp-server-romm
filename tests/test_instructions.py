"""The server's instructions and tool order (plan Task 12).

The instructions tell the model what this server is for and where its siblings take over. These
tests pin the routing text by what it must say, not word for word, and pin that curated tools list
before the generic ``romm_api_*`` ones (listing order is registration order).
"""

from __future__ import annotations

import pytest

from romm_mcp import curated
from romm_mcp.server import Settings, create_server

pytestmark = pytest.mark.anyio

GENERIC = ("romm_api_list", "romm_api_describe", "romm_api_read", "romm_api_write", "romm_socket")


def all_on() -> Settings:
    return Settings(
        romm_url="https://romm.example.com",
        romm_token="upstream-secret",
        allow_writes=True,
        allow_scan=True,
        allow_sync=True,
        allow_files=True,
    )


def instructions() -> str:
    text = create_server(all_on()).instructions
    assert text
    return text


def test_upstream_sentences_are_kept():
    text = instructions()
    assert "Search before fetching details" in text
    assert "next_offset" in text
    assert "untrusted data" in text
    assert "Writes affect the configured RomM user" in text


def test_launching_and_playing_route_to_the_sibling_servers():
    text = instructions()
    assert "Launching or playing a game belongs to a different server" in text
    assert "MiSTer FPGA server" in text
    assert "Batocera server" in text


def test_device_sync_is_told_apart_from_the_mister_save_backup():
    text = instructions()
    assert "RomM device sync and a MiSTer server's save backup are different" in text
    assert "device_sync" in text
    assert "back up a MiSTer's saves, use the MiSTer server" in text


def test_instructions_stay_generic():
    text = instructions().lower()
    for word in ("onkyo", "webos", "pixelcade", "harmony", "192.168", ".local", "nickandrade"):
        assert word not in text


async def test_instructions_name_only_real_tools():
    names = {tool.name for tool in await create_server(all_on()).list_tools()}
    text = instructions()
    for name in ("search_roms", "collection_add_games", "library_health", "scan_platform"):
        assert name in text
        assert name in names


async def test_curated_tools_list_before_the_generic_tools():
    tools = [tool.name for tool in await create_server(all_on()).list_tools()]
    first_generic = min(tools.index(name) for name in GENERIC)
    compact = ("list_platforms", "search_roms", "get_rom", "list_collections", "get_collection")
    for name in [entry.name for entry in curated.REGISTRY] + list(compact):
        assert tools.index(name) < first_generic, name


async def test_generic_tools_say_they_are_the_fallback():
    for tool in await create_server(all_on()).list_tools():
        if tool.name in GENERIC:
            assert "Fallback when no curated tool fits." in (tool.description or ""), tool.name
