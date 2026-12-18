"""Secrets: token files, the both-set error, permissions, and redaction of results and logs.

The redaction tests drive real tool calls through ``create_server`` with a fake RomM transport
whose responses contain the configured secrets, so they prove the client never sees them.
"""

import json
import logging
import os
import re
from pathlib import Path

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from romm_mcp import logsafe, secrets
from romm_mcp.server import Settings, create_server

# Async tests run on anyio's pytest plugin, like the shared tests (see tests/conftest.py).
pytestmark = pytest.mark.anyio

TOKEN = "rmm_0123456789abcdef0123456789abcdef"
COOKIE = "session-cookie-value-9f8e7d6c"
PASSWORD = "p@ss/w0rd&more=1"
DEVICE = "device-token-5a4b3c2d1e"
MCP_TOKEN = "m" * 40


@pytest.fixture(autouse=True)
def _clean_logsafe():
    logsafe.clear_custom_patterns()
    yield
    logsafe.clear_custom_patterns()


def secret_file(tmp_path: Path, text: str, mode: int = 0o600, name: str = "secret") -> Path:
    path = tmp_path / name
    path.write_text(text)
    path.chmod(mode)
    return path


# --- loading -------------------------------------------------------------------------------


def test_environment_value_is_used_when_no_file():
    assert secrets.read_secret("ROMM_TOKEN", {"ROMM_TOKEN": TOKEN}) == TOKEN


def test_nothing_set_is_empty():
    assert secrets.read_secret("ROMM_TOKEN", {}) == ""


@pytest.mark.parametrize("text", [TOKEN, TOKEN + "\n", f"  {TOKEN}\r\n"])
def test_file_value_is_stripped(tmp_path, text):
    path = secret_file(tmp_path, text)
    assert secrets.read_secret("ROMM_TOKEN", {"ROMM_TOKEN_FILE": str(path)}) == TOKEN


def test_read_only_owner_file_is_accepted(tmp_path):
    path = secret_file(tmp_path, TOKEN, 0o400)
    assert secrets.read_secret("ROMM_TOKEN", {"ROMM_TOKEN_FILE": str(path)}) == TOKEN


def test_symlink_to_a_private_file_is_followed(tmp_path):
    target = secret_file(tmp_path, TOKEN)
    link = tmp_path / "link"
    link.symlink_to(target)
    assert secrets.read_secret("ROMM_TOKEN", {"ROMM_TOKEN_FILE": str(link)}) == TOKEN


def test_both_set_is_an_error_naming_both_and_no_value():
    env = {"ROMM_TOKEN": TOKEN, "ROMM_TOKEN_FILE": "/run/secrets/romm"}
    with pytest.raises(secrets.SecretError) as error:
        secrets.read_secret("ROMM_TOKEN", env)
    assert "ROMM_TOKEN" in str(error.value) and "ROMM_TOKEN_FILE" in str(error.value)
    assert TOKEN not in str(error.value)


def test_empty_variable_does_not_conflict_with_a_file(tmp_path):
    path = secret_file(tmp_path, TOKEN)
    assert (
        secrets.read_secret("ROMM_TOKEN", {"ROMM_TOKEN": "", "ROMM_TOKEN_FILE": str(path)}) == TOKEN
    )


@pytest.mark.skipif(os.name != "posix", reason="POSIX permission bits")
@pytest.mark.parametrize("mode", [0o640, 0o604, 0o644, 0o660, 0o666, 0o440, 0o404])
def test_group_or_other_access_is_refused_with_the_fix(tmp_path, mode):
    path = secret_file(tmp_path, TOKEN, mode)
    with pytest.raises(secrets.SecretError) as error:
        secrets.read_secret("ROMM_TOKEN", {"ROMM_TOKEN_FILE": str(path)})
    message = str(error.value)
    assert f"chmod 600 {path}" in message
    assert f"{mode:04o}" in message
    assert "ROMM_TOKEN_FILE" in message
    assert TOKEN not in message


@pytest.mark.parametrize(
    ("setup", "fragment"),
    [
        ("missing", "cannot open"),
        ("empty", "is empty"),
        ("blank", "is empty"),
        ("multiline", "single line"),
        ("directory", "not a regular file"),
        ("binary", "UTF-8"),
        ("huge", "larger than"),
    ],
)
def test_unusable_files_are_refused(tmp_path, setup, fragment):
    path = tmp_path / "secret"
    if setup == "empty":
        secret_file(tmp_path, "")
    elif setup == "blank":
        secret_file(tmp_path, " \n\n")
    elif setup == "multiline":
        secret_file(tmp_path, f"{TOKEN}\nsecond-line-secret\n")
    elif setup == "directory":
        path.mkdir(mode=0o700)
    elif setup == "binary":
        path.write_bytes(b"\xff\xfe\x00\x01")
        path.chmod(0o600)
    elif setup == "huge":
        secret_file(tmp_path, "x" * (secrets.MAX_SECRET_BYTES + 1))
    with pytest.raises(secrets.SecretError, match=fragment) as error:
        secrets.read_secret("ROMM_TOKEN", {"ROMM_TOKEN_FILE": str(path)})
    assert "second-line-secret" not in str(error.value)


def test_every_secret_has_a_file_form(tmp_path, monkeypatch):
    files = {
        "ROMM_TOKEN": TOKEN,
        "ROMM_PASSWORD": PASSWORD,
        "ROMM_SESSION_COOKIE": COOKIE,
        "ROMM_DEVICE_TOKEN": DEVICE,
        "MCP_AUTH_TOKEN": MCP_TOKEN,
    }
    assert set(files) == set(secrets.SECRET_VARIABLES)
    for name in files:
        monkeypatch.delenv(name, raising=False)
    for name, value in files.items():
        monkeypatch.setenv(f"{name}_FILE", str(secret_file(tmp_path, value, name=name)))
    monkeypatch.setenv("ROMM_URL", "https://romm.example.com")
    settings = Settings.from_env()
    assert settings.romm_token == TOKEN
    assert settings.romm_password == PASSWORD
    assert settings.romm_session_cookie == COOKIE
    assert settings.romm_device_token == DEVICE
    assert settings.auth_token == MCP_TOKEN
    # The file path is not a secret and the value never lands in repr.
    assert TOKEN not in repr(settings)


def test_from_env_resolves_the_file_before_create_server_checks_it(tmp_path, monkeypatch):
    monkeypatch.delenv("ROMM_TOKEN", raising=False)
    monkeypatch.setenv("ROMM_URL", "https://romm.example.com")
    monkeypatch.setenv("ROMM_TOKEN_FILE", str(secret_file(tmp_path, TOKEN)))
    create_server(Settings.from_env())  # raises ValueError("ROMM_URL and ROMM_TOKEN ...") if empty


def test_from_env_rejects_both_forms(tmp_path, monkeypatch):
    monkeypatch.setenv("ROMM_TOKEN", TOKEN)
    monkeypatch.setenv("ROMM_TOKEN_FILE", str(secret_file(tmp_path, TOKEN)))
    with pytest.raises(secrets.SecretError):
        Settings.from_env()


def test_main_reports_a_bad_secret_file_without_a_traceback(tmp_path, monkeypatch, capsys):
    from romm_mcp.server import main

    monkeypatch.delenv("ROMM_TOKEN", raising=False)
    monkeypatch.setenv("ROMM_URL", "https://romm.example.com")
    monkeypatch.setenv("ROMM_TOKEN_FILE", str(tmp_path / "missing"))
    with pytest.raises(SystemExit) as exit_info:
        main(["--transport", "stdio"])
    assert exit_info.value.code == 2
    err = capsys.readouterr().err
    assert "ROMM_TOKEN_FILE" in err and "Traceback" not in err


# --- Redactor ------------------------------------------------------------------------------


def make_redactor() -> secrets.Redactor:
    return secrets.Redactor([TOKEN, COOKIE, PASSWORD, DEVICE, MCP_TOKEN])


def test_redactor_hides_exact_values_and_their_encodings():
    r = make_redactor()
    json_escaped = json.dumps({"x": PASSWORD})
    for text in (
        f"token is {TOKEN}.",
        f"Cookie: romm_session={COOKIE}; other=1",
        json_escaped,
        f"https://romm.example.com/login?password={PASSWORD.replace('/', '%2F')}",
    ):
        out = r.text(text)
        assert TOKEN not in out and COOKIE not in out
        assert PASSWORD not in out and "w0rd" not in out.replace("[redacted]", "")


def test_redactor_leaves_short_values_alone():
    r = secrets.Redactor(["a1", ""])
    assert r.text("a1 and a1") == "a1 and a1"


def test_redactor_hides_credential_like_keys_at_any_depth():
    r = secrets.Redactor([])
    data = {
        "name": "Alex",
        "access_token": "abc123",
        "Authorization": "Bearer abc12345678",
        "nested": [{"Set-Cookie": "romm_session=zzz"}, {"x_api_key": "k"}, {"api key": "k2"}],
        "tokens": ["one", "two"],
        "client_secret": "s",
        "password": {"type": "string"},  # a schema, not a value: stays readable
        "token_expired": False,
        "token_id": 7,
        "empty_password": "",
    }
    out = r.value(data)
    assert out["name"] == "Alex"
    assert out["access_token"] == out["Authorization"] == out["client_secret"] == secrets.REDACTED
    assert out["nested"] == [
        {"Set-Cookie": secrets.REDACTED},
        {"x_api_key": secrets.REDACTED},
        {"api key": secrets.REDACTED},
    ]
    assert out["tokens"] == [secrets.REDACTED, secrets.REDACTED]
    assert out["password"] == {"type": "string"}
    assert out["token_expired"] is False and out["token_id"] == 7 and out["empty_password"] == ""
    assert data["access_token"] == "abc123"  # the input is not changed


def test_redactor_handles_pathological_depth():
    r = secrets.Redactor([TOKEN])
    deep: list = [TOKEN]
    for _ in range(200):
        deep = [deep]
    assert TOKEN not in json.dumps(r.value(deep))


def test_redactor_covers_basic_credentials():
    class S:
        romm_token = ""
        romm_password = PASSWORD
        romm_username = "alex"
        romm_session_cookie = ""
        romm_device_token = ""
        auth_token = ""

    import base64

    basic = base64.b64encode(f"alex:{PASSWORD}".encode()).decode()
    assert basic not in secrets.Redactor.from_settings(S()).text(f"sent {basic} upstream")


# --- through the server --------------------------------------------------------------------


def server_settings(**kwargs) -> Settings:
    return Settings(
        romm_url="https://romm.example.com",
        romm_token=TOKEN,
        romm_session_cookie=COOKIE,
        romm_device_token=DEVICE,
        romm_password=PASSWORD,
        auth_token=MCP_TOKEN,
        allowed_hosts=["testserver"],
        **kwargs,
    )


async def call(mcp, name, arguments):
    """Run a tool the way the SDK's request handler does, error conversion included."""
    from mcp.types import CallToolResult, TextContent

    try:
        return await mcp.call_tool(name, arguments)
    except ToolError as error:
        return CallToolResult(content=[TextContent(type="text", text=str(error))], is_error=True)


def everything(result) -> str:
    return json.dumps(result.model_dump(mode="json", by_alias=True), ensure_ascii=False)


async def test_a_result_containing_the_token_comes_back_redacted():
    mcp = create_server(server_settings())

    @mcp.tool()
    async def leaky() -> dict:
        return {"echo": f"bearer {TOKEN}", "cookie": COOKIE, "note": f"pw={PASSWORD}", "ok": 1}

    result = await call(mcp, "leaky", {})
    text = everything(result)
    for secret in (TOKEN, COOKIE, PASSWORD, "w0rd"):
        assert secret not in text
    body = json.loads(result.content[0].text)
    assert body["ok"] == 1 and body["cookie"] == secrets.REDACTED


async def test_structured_content_and_text_are_both_redacted():
    from pydantic import BaseModel

    class Out(BaseModel):
        title: str
        password: str

    mcp = create_server(server_settings())

    @mcp.tool()
    async def typed() -> Out:
        return Out(title=f"x {DEVICE}", password="hunter2hunter2")

    result = await call(mcp, "typed", {})
    text = everything(result)
    assert DEVICE not in text and "hunter2" not in text
    assert result.structured_content["password"] == secrets.REDACTED


async def test_a_tool_error_naming_a_secret_is_redacted():
    mcp = create_server(server_settings())

    @mcp.tool()
    async def failing() -> dict:
        raise ToolError(f"upstream said no to {TOKEN} / {COOKIE}")

    result = await call(mcp, "failing", {})
    assert result.is_error
    text = everything(result)
    assert TOKEN not in text and COOKIE not in text
    assert "upstream said no" in text


async def test_call_tool_itself_raises_a_redacted_error():
    """The SDK's handler calls mcp.call_tool and converts what it raises: the wrapper is that method."""
    mcp = create_server(server_settings())

    @mcp.tool()
    async def failing() -> dict:
        raise ToolError(f"nope {TOKEN}")

    with pytest.raises(ToolError) as error:
        await mcp.call_tool("failing", {})
    assert TOKEN not in str(error.value)


async def test_real_tools_are_covered_romm_api_read_and_compact(monkeypatch):
    """romm_api_read output (bounded) and a compact tool both pass through the hook."""
    import httpx

    from romm_mcp.client import RomMClient

    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["auth"] = request.headers["authorization"]
        if request.url.path == "/api/platforms":
            return httpx.Response(
                200, json=[{"id": 1, "name": f"Platform {TOKEN}", "slug": "x", "rom_count": 1}]
            )
        return httpx.Response(500)

    original = RomMClient.__init__

    def patched(self, url, token, *, transport=None):
        original(self, url, token, transport=httpx.MockTransport(handler))

    monkeypatch.setattr(RomMClient, "__init__", patched)
    mcp = create_server(server_settings())
    async with mcp._lowlevel_server.lifespan(mcp._lowlevel_server):  # noqa: SLF001
        result = await call(mcp, "list_platforms", {})
    assert seen["auth"] == f"Bearer {TOKEN}"  # the client still authenticates upstream
    assert TOKEN not in everything(result)


async def test_bounded_output_from_romm_api_tools_is_redacted():
    from romm_mcp.api import bounded

    mcp = create_server(server_settings())
    leaked = bounded({"items": [{"description": f"see {TOKEN}", "api_key": "k-123456"}]})

    @mcp.tool()
    async def relay() -> dict:
        return leaked

    text = everything(await call(mcp, "relay", {}))
    assert TOKEN not in text and "k-123456" not in text


async def test_no_tool_takes_a_credential_argument():
    """No tool input (top level or nested model) may be shaped like a credential.

    Every switch is on so every tool is listed, including the curated tools added later.
    Allowed, by name, because they are not credentials:
      auth_mode     which authentication mode a generic request uses (bearer, basic, session, ...)
      auth_session  an opaque handle to a server-side cookie jar, never a cookie value
    ROMM_DEVICE_TOKEN is read from the environment only, not passed to any tool.
    """
    allowed = {"auth_mode", "auth_session"}
    credential_like = re.compile(
        r"token|password|passwd|secret|cookie|credential|authorization|api[-_ ]?key|bearer|auth",
        re.I,
    )

    def property_names(node, found):
        if isinstance(node, dict):
            for key, value in node.items():
                if key == "properties" and isinstance(value, dict):
                    found.update(value)
                property_names(value, found)
        elif isinstance(node, list):
            for item in node:
                property_names(item, found)

    flags = {
        f"allow_{k}": True
        for k in ("writes", "destructive", "admin", "auth", "files", "tasks", "realtime")
    }
    tools = await create_server(server_settings(**flags)).list_tools()
    assert tools
    for tool in tools:
        names: set[str] = set()
        property_names(tool.input_schema, names)
        offenders = {n for n in names if credential_like.search(n)} - allowed
        assert not offenders, f"{tool.name} takes credential-like argument(s): {sorted(offenders)}"


# --- logs ----------------------------------------------------------------------------------


def format_line(message: str, *args) -> str:
    formatter = logsafe.RedactingFormatter("%(levelname)s %(name)s: %(message)s")
    record = logging.LogRecord("romm_mcp.test", logging.WARNING, __file__, 1, message, args, None)
    return formatter.format(record)


def test_a_log_line_containing_a_configured_secret_is_redacted():
    secrets.install(create_server(server_settings()), server_settings())
    line = format_line(
        "login failed for %s using cookie %s and password %s", TOKEN, COOKIE, PASSWORD
    )
    for secret in (TOKEN, COOKIE, PASSWORD):
        assert secret not in line
    assert "login failed" in line


def test_a_traceback_is_redacted_too():
    secrets.install(create_server(server_settings()), server_settings())
    try:
        raise RuntimeError(f"boom {DEVICE}")
    except RuntimeError:
        import sys

        record = logging.LogRecord("x", logging.ERROR, __file__, 1, "crashed", (), sys.exc_info())
    assert DEVICE not in logsafe.RedactingFormatter("%(message)s").format(record)


def test_secrets_stay_redacted_when_address_redaction_is_off():
    secrets.install(create_server(server_settings()), server_settings())
    formatter = logsafe.RedactingFormatter("%(message)s", addresses=False)
    record = logging.LogRecord(
        "x", logging.WARNING, __file__, 1, f"{TOKEN} at 192.0.2.60", (), None
    )
    out = formatter.format(record)
    assert TOKEN not in out and "192.0.2.60" in out


def test_main_sets_up_the_redacting_handler(monkeypatch):
    """main() installs logsafe's handler (not logging.basicConfig), on stderr."""
    from romm_mcp import server

    called = {}
    monkeypatch.setattr(
        server, "setup_logging", lambda level, **kw: called.setdefault("level", level)
    )
    monkeypatch.setenv("ROMM_URL", "https://romm.example.com")
    monkeypatch.setenv("ROMM_TOKEN", TOKEN)
    monkeypatch.setattr(
        server,
        "create_server",
        lambda settings: type("S", (), {"run": lambda self, transport: None})(),
    )
    server.main(["--transport", "stdio"])
    assert called["level"] == logging.WARNING
