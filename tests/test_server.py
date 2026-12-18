import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from starlette.testclient import TestClient

from romm_mcp import remote
from romm_mcp.server import HTTP_PATH, HTTP_PORT, Settings, create_http_app, create_server
from test_tool_names import expected_tools

TEAM = "example.cloudflareaccess.com"
AUD = "romm-aud"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
POLICY = remote.AccessPolicy(TEAM, (AUD,))
LOCAL = f"http://127.0.0.1:{HTTP_PORT}"  # a Host header the transport's DNS-rebinding check allows

# Async tests run on anyio's pytest plugin, like the shared tests (see tests/conftest.py).
pytestmark = pytest.mark.anyio


def settings(**kwargs):
    return Settings(romm_url="https://romm.example", romm_token="upstream-secret", **kwargs)


def assertion() -> str:
    now = int(time.time())
    claims = {"iss": f"https://{TEAM}", "aud": [AUD], "iat": now, "exp": now + 300}
    return jwt.encode({**claims, "email": "alex@example.com"}, KEY, algorithm="RS256")


async def public_key(_token: str) -> object:
    return KEY.public_key()


def test_http_fails_closed_without_auth():
    # Upstream refused HTTP without MCP_AUTH_TOKEN. Without Cloudflare Access, shared remote.py
    # serves this machine only: it refuses to listen beyond loopback or answer for a public name...
    with pytest.raises(remote.ConfigError, match="without Cloudflare Access"):
        create_http_app(settings(), remote.HttpConfig(bind="0.0.0.0", path=HTTP_PATH))
    with pytest.raises(remote.ConfigError, match="--public-host"):
        create_http_app(
            settings(), remote.HttpConfig(path=HTTP_PATH, public_hosts=("mcp.example.com",))
        )
    # ...and refuses what a tunnel or proxy forwarded to its loopback port, health check included.
    app = create_http_app(settings(), remote.HttpConfig(path=HTTP_PATH))
    with TestClient(app, base_url=LOCAL) as c:
        assert c.get("/healthz").json() == {"status": "ok"}
        for header in ("cf-connecting-ip", "x-forwarded-for", "forwarded"):
            response = c.post(HTTP_PATH, json={}, headers={header: "192.0.2.10"})
            assert (response.status_code, response.json()) == (403, {"error": "forbidden"})
            assert c.get("/healthz", headers={header: "192.0.2.10"}).status_code == 403


def test_http_health_auth_and_origin():
    cfg = remote.HttpConfig(path=HTTP_PATH, public_hosts=("mcp.example.com",), access=POLICY)
    app = create_http_app(settings(), cfg, remote.AccessVerifier(POLICY, public_key))
    with TestClient(app, base_url=LOCAL) as c:
        assert c.get("/healthz").json() == {"status": "ok"}
        assert c.get(HTTP_PATH + "/healthz").json() == {"status": "ok"}  # what the tunnel reaches
        assert c.post(HTTP_PATH, json={}).status_code == 403
        # Neither upstream's bearer nor the RomM token is an MCP credential.
        for auth in ("Bearer " + "a" * 48, "Bearer upstream-secret"):
            assert c.post(HTTP_PATH, json={}, headers={"Authorization": auth}).status_code == 403
        auth = {remote.ACCESS_HEADER: assertion()}
        response = c.post(HTTP_PATH, json={}, headers={**auth, "Host": "evil.example"})
        assert response.status_code == 421
        response = c.post(HTTP_PATH, json={}, headers={**auth, "Origin": "https://evil.example"})
        assert response.status_code == 403
        assert "Origin" in response.text  # the transport's Origin check, past the Access one


async def test_registration_readonly_and_typed_bounded_schema():
    mcp = create_server(settings())
    tools = await mcp.list_tools()
    assert {t.name for t in tools} == expected_tools(settings())  # upstream's 10, plus curated
    search = next(t for t in tools if t.name == "search_roms")
    assert search.input_schema["properties"]["limit"]["maximum"] == 100
    assert search.output_schema
    assert search.annotations.read_only_hint
    rw = await create_server(settings(allow_writes=True)).list_tools()
    assert {t.name for t in rw} == expected_tools(settings(allow_writes=True))  # 14, plus curated
    assert all(t.output_schema for t in rw)
    assert not next(t for t in rw if t.name == "update_collection_roms").annotations.read_only_hint


async def test_webdav_methods_are_available_in_discovery_filter():
    tools = await create_server(settings()).list_tools()
    catalog = next(tool for tool in tools if tool.name == "romm_api_list")
    options = catalog.input_schema["properties"]["method"]["anyOf"][0]["enum"]
    assert {"PROPFIND", "MOVE", "MKCOL", "LOCK", "UNLOCK"} <= set(options)
