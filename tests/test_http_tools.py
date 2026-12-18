"""This server's real tools over Streamable HTTP, behind the Cloudflare Access check.

test_remote.py (shared with the sibling servers) tests the transport with a one-tool server. This
runs *these* tools end to end, the way `serve --http` serves them: uvicorn on a free port, MCP over
HTTP, Access assertions signed with a throwaway RSA key (so nothing here needs Cloudflare), and a
fake RomM behind it all that records every request, so a refusal can be shown to reach nothing.
Same shape as mcp-server-misterfpga's test_http_tools.py.
"""

from __future__ import annotations

import json
import os
import socket
import threading
import time
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import anyio
import httpx2
import jwt
import pytest
import uvicorn
from cryptography.hazmat.primitives.asymmetric import rsa
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from romm_mcp import cli, remote, secrets
from romm_mcp.server import Settings, build_parser, create_http_app
from test_tool_names import expected_tools

# Async tests run on anyio's pytest plugin, like the shared tests (see tests/conftest.py).
pytestmark = pytest.mark.anyio

TEAM = "example.cloudflareaccess.com"
AUD = "romm-aud"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
POLICY = remote.AccessPolicy(TEAM, (AUD,))
SERVICE_TOKEN = "automation-1.access"  # an Access service token's client ID (the JWT's common_name)
REMOVE = {"collection_id": 501, "rom_ids": [42], "operation": "remove"}


def token(**overrides: object) -> str:
    now = int(time.time())
    claims: dict[str, object] = {
        "iss": f"https://{TEAM}",
        "aud": [AUD],
        "iat": now,
        "exp": now + 300,
        "email": "alex@example.com",
    }
    claims.update(overrides)
    return jwt.encode({k: v for k, v in claims.items() if v is not None}, KEY, algorithm="RS256")


async def public_key(_token: str) -> object:
    return KEY.public_key()


class FakeRomM:
    """Just enough of RomM for search_roms and update_collection_roms; records every request."""

    def __init__(self) -> None:
        self.requests: list[tuple[str, str]] = []
        self.members = {42, 43}
        self.rom_name = "Test ROM"


@pytest.fixture
def romm() -> Iterator[tuple[FakeRomM, str]]:
    fake = FakeRomM()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args: Any) -> None:
            pass

        def reply(self, status: int, data: object = None) -> None:
            self.send_response(status)
            if data is None:
                self.end_headers()
                return
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(data).encode())

        def do_GET(self) -> None:
            fake.requests.append(("GET", self.path))
            if self.path == "/api/collections/501":
                self.reply(200, {"id": 501, "name": "Test", "rom_ids": sorted(fake.members)})
            else:
                items = [{"id": 42, "name": fake.rom_name, "platform_id": 2}]
                self.reply(200, {"items": items, "total": 1})

        def do_DELETE(self) -> None:
            fake.requests.append(("DELETE", self.path))
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            fake.members.difference_update(body["rom_ids"])
            self.reply(204)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield fake, f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    thread.join()
    server.server_close()


@asynccontextmanager
async def serving(romm_url: str, policy: remote.AccessPolicy | None = POLICY) -> AsyncIterator[str]:
    settings = Settings(romm_url=romm_url, romm_token="upstream-secret", allow_writes=True)
    cfg = remote.HttpConfig(path="/romm/mcp", access=policy)
    verifier = remote.AccessVerifier(policy, public_key) if policy else None
    app = create_http_app(settings, cfg, verifier)
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    srv = uvicorn.Server(uvicorn.Config(app, log_level="warning", lifespan="on"))
    async with anyio.create_task_group() as tg:
        tg.start_soon(srv.serve, [sock])
        while not srv.started:
            await anyio.sleep(0.01)
        yield f"http://127.0.0.1:{port}/romm/mcp"
        srv.should_exit = True


def client(url: str, headers: dict[str, str]) -> Client:
    return Client(streamable_http_client(url, http_client=httpx2.AsyncClient(headers=headers)))


def access(assertion: str) -> dict[str, str]:
    return {remote.ACCESS_HEADER: assertion}


def tool_call(name: str, arguments: dict[str, object]) -> dict[str, object]:
    params = {"name": name, "arguments": arguments}
    return {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": params}


async def test_a_result_containing_the_token_comes_back_redacted_over_http(romm):
    """secrets.install wraps every tool result, including the ones the HTTP transport serves."""
    fake, romm_url = romm
    fake.rom_name = "Leaked upstream-secret here"  # RomM echoing the configured ROMM_TOKEN
    async with serving(romm_url) as url, client(url, access(token())) as c:
        found = await c.call_tool("search_roms", {"query": "Leaked", "limit": 1})
    assert not found.is_error
    assert found.structured_content["items"][0]["name"] == f"Leaked {secrets.REDACTED} here"
    assert "upstream-secret" not in json.dumps(found.structured_content)
    assert all("upstream-secret" not in getattr(part, "text", "") for part in found.content)


async def test_tools_work_over_http_with_a_valid_assertion(romm):
    fake, romm_url = romm
    async with serving(romm_url) as url, client(url, access(token())) as c:
        listed = {tool.name for tool in (await c.list_tools()).tools}
        assert listed == expected_tools(Settings(romm_url, "upstream-secret", allow_writes=True))
        found = await c.call_tool("search_roms", {"query": "Test", "limit": 1})
        assert not found.is_error
        assert found.structured_content["items"][0]["id"] == 42
        removed = await c.call_tool("update_collection_roms", REMOVE)  # everyday: a person may
        assert not removed.is_error
        assert removed.structured_content["verified"]
    assert ("DELETE", "/api/collections/501/roms") in fake.requests
    assert fake.members == {43}


@pytest.mark.parametrize(
    "assertion",
    [
        None,  # no header: didn't come through Access
        "garbage",
        token(exp=int(time.time()) - 3600),  # expired
        token(aud=["someone-elses-app"]),  # wrong audience
        token(iss="https://evil.cloudflareaccess.com"),  # wrong issuer
        token(email=None, common_name="unknown.access"),  # a service token nobody listed
    ],
    ids=["missing", "garbage", "expired", "wrong-audience", "wrong-issuer", "unlisted-service"],
)
async def test_bad_assertions_never_reach_romm(romm, assertion):
    fake, romm_url = romm
    async with serving(romm_url) as url, httpx2.AsyncClient() as http:
        headers = access(assertion) if assertion else {}
        response = await http.post(
            url, json=tool_call("update_collection_roms", REMOVE), headers=headers
        )
        assert (response.status_code, response.json()) == (403, {"error": "forbidden"})
    assert fake.requests == []
    assert fake.members == {42, 43}


async def test_forwarded_request_without_access_is_refused(romm):
    """Without Access the server is this machine's only: a tunnel or proxy on this machine reaches
    the loopback port too, so anything carrying its forwarding headers is refused."""
    fake, romm_url = romm
    async with serving(romm_url, policy=None) as url:
        async with httpx2.AsyncClient() as http:
            for header in ("cf-connecting-ip", "cf-ray", "x-forwarded-for", "forwarded"):
                response = await http.post(
                    url, json=tool_call("update_collection_roms", REMOVE), headers={header: "x"}
                )
                assert (response.status_code, response.json()) == (403, {"error": "forbidden"})
        assert fake.requests == []
        # The same server answers a request that starts on this machine: a local caller.
        async with client(url, {}) as c:
            assert not (await c.call_tool("search_roms", {"limit": 1})).is_error


async def test_service_token_gets_only_the_automation_tiers(romm):
    """An admitted service token may use read tools (MCP_AUTOMATION_TIERS defaults to read and
    power-off); every tool that can change RomM is everyday, so it is refused before RomM is asked."""
    fake, romm_url = romm
    policy = remote.AccessPolicy(TEAM, (AUD,), service_tokens=frozenset({SERVICE_TOKEN}))
    machine = token(email=None, common_name=SERVICE_TOKEN)
    async with serving(romm_url, policy) as url, client(url, access(machine)) as c:
        assert not (await c.call_tool("search_roms", {"limit": 1})).is_error
        for name, arguments in [
            ("update_collection_roms", REMOVE),
            ("romm_socket", {"action": "catalog"}),
        ]:
            refused = await c.call_tool(name, arguments)
            assert refused.is_error, name
            assert "automated callers may only use" in refused.content[0].text
    assert all(method == "GET" for method, _ in fake.requests)
    assert fake.members == {42, 43}


async def test_allowed_emails_narrow_what_access_admits(romm):
    fake, romm_url = romm
    narrow = remote.AccessPolicy(TEAM, (AUD,), frozenset({"owner@example.com"}))
    async with serving(romm_url, narrow) as url, httpx2.AsyncClient() as http:
        body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
        response = await http.post(url, json=body, headers=access(token(email="sam@example.com")))
        assert response.status_code == 403
    assert fake.requests == []


def test_http_flags_and_defaults():
    args = build_parser().parse_args(["--http"])
    cfg = remote.http_config(args, env={})
    assert (args.http, cfg.bind, cfg.port, cfg.path, cfg.access) == (
        True,
        "127.0.0.1",
        8719,
        "/romm/mcp",
        None,
    )
    # The service's env file sets these; flags would win over them.
    env = {"MCP_HTTP_PORT": "9001", "CF_ACCESS_TEAM_DOMAIN": TEAM, "CF_ACCESS_AUD": AUD}
    cfg = remote.http_config(args, env=env)
    assert (cfg.port, cfg.access) == (9001, POLICY)


@pytest.fixture
def clean_env(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    for name in list(os.environ):
        if name.startswith(("CF_ACCESS_", "MCP_", "ROMM_")):
            monkeypatch.delenv(name)
    return monkeypatch


def test_unsafe_bind_is_refused_before_serving(clean_env, capsys):
    with pytest.raises(SystemExit) as exit_info:
        cli.main(["serve", "--http", "--bind", "0.0.0.0"])
    assert exit_info.value.code == 2
    assert "Refusing to serve on 0.0.0.0 without Cloudflare Access" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("name", "replacement"),
    [
        ("MCP_AUTH_TOKEN", "Cloudflare Access"),
        ("MCP_AUTH_TOKEN_FILE", "Cloudflare Access"),
        ("MCP_TRANSPORT", "--http"),
        ("MCP_ALLOWED_HOSTS", "MCP_PUBLIC_HOSTS"),
    ],
)
def test_upstream_http_settings_refuse_startup(clean_env, capsys, name, replacement):
    """Upstream's settings are never a silent fallback, nor silently ignored."""
    clean_env.setenv(name, "x" * 48)
    with pytest.raises(SystemExit) as exit_info:
        cli.main(["serve"])
    assert exit_info.value.code == 2
    err = capsys.readouterr().err
    assert f"{name} by " in err and replacement in err
    assert "x" * 48 not in err  # the value (a token, for MCP_AUTH_TOKEN) is never echoed
