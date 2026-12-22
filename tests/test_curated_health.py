"""library_health against mock RomM responses built from the recorded 5.5.2 schema."""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from mcp.server.mcpserver.exceptions import ToolError

from romm_mcp import curated
from romm_mcp.client import RomMClient
from romm_mcp.curated import health
from romm_mcp.server import Settings, create_server
from romm_schema import example_body, example_response

pytestmark = pytest.mark.anyio


def platform(pid: int, slug: str, rom_count: int, firmware_count: int = 0, **kw: Any) -> Any:
    fields: dict[str, Any] = {
        "id": pid,
        "slug": slug,
        "fs_slug": slug,
        "name": slug.upper(),
        "display_name": slug.upper(),
        "rom_count": rom_count,
        "firmware_count": firmware_count,
    }
    return example_body("PlatformSchema", **(fields | kw))


def rom_page(total: int, items: list[Any] | None = None) -> Any:
    return example_response("get", "/api/roms", items=items or [], total=total, limit=1, offset=0)


class Romm:
    def __init__(self, **overrides: Any) -> None:
        self.calls: list[httpx.Request] = []
        self.platforms = [
            platform(1, "nes", 10, 0),
            platform(2, "psx", 5, 2),
            platform(3, "gba", 0),
        ]
        self.unmatched = {None: 4, "1": 3, "2": 1}  # platform_ids -> unidentified total
        self.missing = 2
        self.folders = [
            example_body(
                "PlatformSchema",
                id=0,
                slug="x",
                fs_slug="ngc",
                name="ngc",
                rom_count=0,
                firmware_count=0,
            )
        ]
        self.supported = [
            platform(10, "ngc", 0, name="Nintendo GameCube", display_name="Nintendo GameCube"),
            platform(11, "psx", 0),
        ]
        self.firmware = [
            example_body(
                "FirmwareSchema", id=7, platform_id=2, file_name="bios.bin", missing_from_fs=True
            )
        ]
        self.status = 200
        self.__dict__.update(overrides)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        if self.status != 200:
            return httpx.Response(self.status)
        path, q = request.url.path, request.url.params
        if path == "/api/platforms":
            return httpx.Response(200, json=self.platforms)
        if path == "/api/platforms/filesystem":
            return httpx.Response(200, json=self.folders)
        if path == "/api/platforms/supported":
            return httpx.Response(200, json=self.supported)
        if path == "/api/firmware":
            assert q["missing"] == "true"
            return httpx.Response(200, json=self.firmware)
        assert path == "/api/roms"
        if q.get("missing") == "true":
            return httpx.Response(200, json=rom_page(self.missing))
        assert q["matched"] == "false"
        total = self.unmatched.get(q.get("platform_ids"), 0)
        n = min(int(q["limit"]), total)
        items = (
            [
                example_body("SimpleRomSchema", id=i, name=f"Unknown {i}", platform_id=1)
                for i in range(n)
            ]
            if "platform_ids" not in q
            else []
        )
        return httpx.Response(200, json=rom_page(total, items))


def tool(romm: Romm) -> Any:
    client = RomMClient(
        "https://romm.example", "upstream-secret", transport=httpx.MockTransport(romm)
    )
    entry = curated.Curated("library_health", "health", None)
    ctx = curated.Context(
        entry, Settings(romm_url="https://romm.example.com", romm_token="t"), {"client": client}
    )
    return health.library_health(ctx).fn.__wrapped__  # type: ignore[attr-defined]


async def test_reports_all_three_sections():
    romm = Romm()
    report = await tool(romm)()
    un = report["unidentified_roms"]
    assert un["total"] == 4 and un["missing_from_disk"] == 2
    assert [(c["platform_id"], c["unidentified"]) for c in un["per_platform"]["items"]] == [
        (1, 3),
        (2, 1),
    ]
    assert len(un["sample"]) == 4 and not un["sample_truncated"]
    folders = report["unmatched_folders"]["items"]
    assert folders[0]["folder"] == "ngc"
    assert folders[0]["slug"] == "ngc" and folders[0]["binding"] is None
    fw = report["firmware"]
    assert fw["missing_from_disk"]["items"] == [
        {"id": 7, "platform_id": 2, "file_name": "bios.bin"}
    ]
    assert [p["platform_id"] for p in fw["no_firmware_added"]["items"]] == [1, 3]
    assert "does not list the firmware" in fw["caveat"]


async def test_read_only_and_avoids_config():
    romm = Romm()
    await tool(romm)()
    assert {r.method for r in romm.calls} == {"GET"}
    assert not any("config" in r.url.path for r in romm.calls)
    assert not any("with_filter_values" in r.url.params for r in romm.calls)
    # one call per platform that has ROMs (2), plus the sample, the missing count, and 4 lists
    assert len(romm.calls) == 2 + 2 + 4


async def test_binding_is_suggested_by_name():
    romm = Romm(folders=["gamecube", "Nintendo GameCube", "zzz"])
    folders = (await tool(romm)())["unmatched_folders"]["items"]
    by = {f["folder"]: f for f in folders}
    assert by["Nintendo GameCube"]["binding"] == (
        "system:\n  platforms:\n    Nintendo GameCube: ngc"
    )
    assert by["zzz"]["slug"] is None and by["zzz"]["candidates"] == []


async def test_ambiguous_name_gives_no_binding():
    romm = Romm(
        folders=["twin"],
        supported=[
            platform(10, "a", 0, name="Twin", display_name="Twin"),
            platform(11, "b", 0, name="Twin", display_name="Twin"),
        ],
    )
    (f,) = (await tool(romm)())["unmatched_folders"]["items"]
    assert f["slug"] is None and f["binding"] is None


async def test_lists_are_bounded():
    romm = Romm(unmatched={None: 50, "1": 50, "2": 0}, missing=0)
    report = await tool(romm)(limit=5)
    un = report["unidentified_roms"]
    assert un["total"] == 50 and len(un["sample"]) == 5 and un["sample_truncated"]
    romm = Romm(folders=[f"dir{i}" for i in range(30)])
    folders = (await tool(romm)(limit=5))["unmatched_folders"]
    assert folders["total"] == 30 and len(folders["items"]) == 5 and folders["truncated"]


async def test_romm_error_is_a_tool_error():
    with pytest.raises(ToolError, match="RomM HTTP 403"):
        await tool(Romm(status=403))()


async def test_registered_without_a_switch():
    server = create_server(Settings(romm_url="https://romm.example.com", romm_token="t"))
    assert "library_health" in {t.name for t in await server.list_tools()}
