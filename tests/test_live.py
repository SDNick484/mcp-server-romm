"""Optional checks against a real RomM. Skipped unless you turn them on; never run in CI.

    ROMM_LIVE_URL=https://romm.example.com ROMM_LIVE_TOKEN=... uv run pytest tests/test_live.py -v

Both variables are required. This is for you, at a terminal, pointed at an instance you own, to
see what the recorded 5.5.2 document and the mocks cannot: that a real RomM answers the curated
reads the way the manifest says. It performs reads only (every request is a ``GET``, enforced
below), starts no scan and no sync, and writes nothing. ``tests/test_endpoint_manifest.py`` and the
drift job (``.github/workflows/romm-drift.yml``) need no instance; this file is the one thing that
does.

The skip also holds when ``CI`` is set (GitHub Actions sets it), so a stray variable in a workflow
cannot turn this on. The token is read from the environment and never printed.
"""

from __future__ import annotations

import os
from typing import Any

import httpx
import pytest
from jsonschema import ValidationError

from romm_mcp import curated
from romm_mcp.client import RomMClient
from romm_mcp.curated import collections, health, sync
from romm_mcp.server import Settings
from romm_schema import validate_response

URL = os.environ.get("ROMM_LIVE_URL", "")
TOKEN = os.environ.get("ROMM_LIVE_TOKEN", "")

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.skipif(
        not (URL and TOKEN) or bool(os.environ.get("CI")),
        reason="live RomM tests need ROMM_LIVE_URL and ROMM_LIVE_TOKEN, and never run when CI is set",
    ),
]

# Reads that take no argument, and the 5.5.2 document's own schema for each answer.
LISTINGS = [
    "/api/heartbeat",
    "/api/platforms",
    "/api/platforms/filesystem",
    "/api/platforms/supported",
    "/api/collections",
    "/api/users/me",
    "/api/devices",
    "/api/devices/online",
]


class ReadsOnly(httpx.AsyncBaseTransport):
    """The real transport, but a request that is not a GET fails the test."""

    def __init__(self) -> None:
        self.inner = httpx.AsyncHTTPTransport()
        self.seen: list[str] = []

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        assert request.method == "GET", f"a live test sent {request.method} {request.url.path}"
        self.seen.append(request.url.path)
        return await self.inner.handle_async_request(request)

    async def aclose(self) -> None:
        await self.inner.aclose()


@pytest.fixture
async def client() -> Any:
    async with RomMClient(URL, TOKEN, transport=ReadsOnly()) as live:
        yield live


@pytest.mark.parametrize("path", LISTINGS)
async def test_a_listing_answers_in_the_recorded_shape(client, path):
    body = await client.request("GET", path.removeprefix("/api/"))
    try:
        validate_response("get", path, body)
    except ValidationError as exc:
        pytest.fail(f"GET {path} no longer matches the recorded 5.5.2 schema: {exc.message[:300]}")


def tool(module: Any, name: str, client: Any) -> Any:
    entry = curated.Curated(name, module.__name__.rsplit(".", 1)[1], None)
    ctx = curated.Context(entry, Settings(romm_url=URL, romm_token=TOKEN), {"client": client})
    fn = getattr(module, name)(ctx).fn
    return getattr(fn, "__wrapped__", fn)  # the tool body, without the tier wrapper


async def test_library_health_reads(client):
    report = await tool(health, "library_health", client)(limit=5)
    assert {"unidentified_roms", "firmware"} <= set(report)


async def test_collections_for_user_reads(client):
    assert await tool(collections, "collections_for_user", client)()


async def test_devices_reads(client):
    assert "devices" in await tool(sync, "devices", client)()
