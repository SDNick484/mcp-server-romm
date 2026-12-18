"""The curated collection tools, replaying RomM 5.5.2 response shapes (tests/romm_schema.py)."""

from __future__ import annotations

import importlib
import json
from typing import Any

import httpx
import pytest
from mcp.server.mcpserver.exceptions import ToolError

from romm_mcp import curated
from romm_mcp.client import RomMClient
from romm_mcp.server import Settings, create_server

pytestmark = pytest.mark.anyio

ME = {"id": 1, "username": "alex"}


def coll(id: int, name: str, user_id: int = 1, owner: str = "alex", roms=(), **kw: Any):
    return {
        "id": id,
        "name": name,
        "user_id": user_id,
        "owner_username": owner,
        "rom_ids": list(roms),
        "rom_count": len(roms),
        **kw,
    }


def rom(id: int, name: str, platform: str = "NES") -> dict[str, Any]:
    return {"id": id, "name": name, "platform_id": 1, "platform_display_name": platform}


class FakeRomM:
    """A small stateful RomM: the routes these tools use, with bodies checked against 5.5.2."""

    def __init__(self, collections, roms, fail_write: int | None = None):
        self.collections = {c["id"]: c for c in collections}
        self.roms = roms
        self.fail_write = fail_write
        self.writes: list[tuple[str, int, list[int]]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix("/api/")
        if path == "users/me":
            return httpx.Response(200, json=ME)
        if path == "collections":
            return httpx.Response(200, json=list(self.collections.values()))
        if path == "roms":
            term = request.url.params.get("search_term", "").casefold()
            items = [r for r in self.roms if term in r["name"].casefold()]
            return httpx.Response(200, json={"items": items, "total": len(items)})
        parts = path.split("/")
        if parts[0] == "collections" and len(parts) == 2:
            return httpx.Response(200, json=self.collections[int(parts[1])])
        if parts[0] == "collections" and parts[2:] == ["roms"]:
            if self.fail_write:
                return httpx.Response(self.fail_write)
            cid, ids = int(parts[1]), json.loads(request.content)["rom_ids"]
            members = self.collections[cid]["rom_ids"]
            self.writes.append((request.method, cid, ids))
            if request.method == "POST":
                members.extend(i for i in ids if i not in members)
            else:
                members[:] = [i for i in members if i not in ids]
            return httpx.Response(200, json={})
        return httpx.Response(404)


def tool(name: str, fake: FakeRomM, **switches: bool):
    entry = next(e for e in curated.REGISTRY if e.name == name)
    settings = Settings(romm_url="https://romm.example.com", romm_token="t", **switches)
    client = RomMClient("https://romm.example.com", "t", transport=httpx.MockTransport(fake))
    module = importlib.import_module(f"romm_mcp.curated.{entry.module}")
    fn = getattr(module, name)(curated.Context(entry, settings, {"client": client})).fn
    return fn.__wrapped__  # past @tier's authorization check, which test_remote.py covers


WRITES = {"allow_writes": True}
ROMS = [
    rom(10, "Zelda"),
    rom(11, "Zelda II"),
    rom(12, "Metroid"),
    rom(13, "Tetris", "Game Boy"),
    rom(14, "Tetris", "NES"),
]


def library(**kw: Any) -> FakeRomM:
    return FakeRomM(
        [
            coll(1, "Favorites", roms=[10]),
            coll(2, "Co-op", roms=[]),
            coll(3, "Favorites Mix", user_id=2, owner="sam", is_public=True),
            coll(4, "Mine Too", roms=[]),
            coll(5, "Mine too", roms=[]),
        ],
        ROMS,
        **kw,
    )


async def test_add_reports_added_already_present_and_not_found():
    fake = library()
    add = tool("collection_add_games", fake, **WRITES)
    out = await add(collection="favorites", games=["Zelda", "Metroid", "Nonesuch"])
    assert out["collection"] == {"id": 1, "name": "Favorites"}
    assert out["added"] == [{"id": 12, "name": "Metroid"}]
    assert out["already_present"] == [{"id": 10, "name": "Zelda"}]
    assert out["not_found"] == ["Nonesuch"]
    assert fake.writes == [("POST", 1, [12])]  # only what was missing is written
    assert fake.collections[1]["rom_ids"] == [10, 12]  # unrelated members are kept


async def test_add_that_changes_nothing_does_not_write():
    fake = library()
    out = await tool("collection_add_games", fake, **WRITES)(
        collection="Favorites", games=["Zelda"]
    )
    assert out["added"] == [] and out["already_present"] == [{"id": 10, "name": "Zelda"}]
    assert fake.writes == []


async def test_remove_reports_removed_and_not_in_collection():
    fake = library()
    remove = tool("collection_remove_games", fake, **WRITES)
    out = await remove(collection="Favorites", games=["Zelda", "Metroid"])
    assert out["removed"] == [{"id": 10, "name": "Zelda"}]
    assert out["not_in_collection"] == [{"id": 12, "name": "Metroid"}]
    assert fake.writes == [("DELETE", 1, [10])]
    assert fake.collections[1]["rom_ids"] == []


async def test_an_exact_name_beats_a_longer_one_and_a_part_of_a_name_is_enough():
    fake = library()
    add = tool("collection_add_games", fake, **WRITES)
    assert (await add(collection="FAVORITES", games=["Metroid"]))["collection"]["id"] == 1
    assert (await add(collection="co-", games=["Metroid"]))["collection"]["id"] == 2


async def test_an_ambiguous_collection_is_refused_with_its_candidates():
    fake = library()
    with pytest.raises(ToolError, match=r"2 collections match.*id 4.*id 5"):
        await tool("collection_add_games", fake, **WRITES)(collection="mine too", games=["Zelda"])
    assert fake.writes == []


async def test_an_ambiguous_game_is_refused_before_anything_is_written():
    fake = library()
    add = tool("collection_add_games", fake, **WRITES)
    with pytest.raises(ToolError, match=r"2 games match 'Tetris'.*Game Boy.*NES"):
        await add(collection="Co-op", games=["Metroid", "Tetris"])
    with pytest.raises(ToolError, match=r"2 games match 'zel'"):  # a part of a name, two hits
        await add(collection="Co-op", games=["zel"])
    assert fake.writes == []
    assert (await add(collection="Co-op", games=["Zelda"]))["added"] == [
        {"id": 10, "name": "Zelda"}
    ]


async def test_too_many_resolved_games_are_refused_with_the_count():
    roms = [rom(i, f"Game {i:03}") for i in range(1, 102)]
    fake = FakeRomM([coll(1, "Big")], roms)
    with pytest.raises(ToolError, match="101 games resolved"):
        await tool("collection_add_games", fake, **WRITES)(
            collection="Big", games=[r["name"] for r in roms]
        )
    assert fake.writes == []


async def test_a_collection_owned_by_someone_else_is_refused_naming_the_owner():
    fake = library()
    with pytest.raises(ToolError, match=r"owner sam.*another user"):
        await tool("collection_add_games", fake, **WRITES)(
            collection="Favorites Mix", games=["Zelda"]
        )
    assert fake.writes == []


async def test_smart_and_virtual_collections_are_not_edited():
    fake = FakeRomM([coll(9, "Auto", is_smart=True), coll(8, "Genre", is_virtual=True)], ROMS)
    add = tool("collection_add_games", fake, **WRITES)
    for name in ("Auto", "Genre"):
        with pytest.raises(ToolError, match="smart or virtual"):
            await add(collection=name, games=["Zelda"])
    with pytest.raises(ToolError, match="No collection matches"):
        await add(collection="Missing", games=["Zelda"])


@pytest.mark.parametrize("status", [403, 500])
async def test_a_romm_error_on_the_write_is_reported(status):
    fake = library(fail_write=status)
    with pytest.raises(ToolError, match=f"HTTP {status}|uncertain"):
        await tool("collection_add_games", fake, **WRITES)(collection="Co-op", games=["Metroid"])


async def test_the_write_tools_need_the_switch_and_the_read_tool_does_not():
    fake = library()
    for name in ("collection_add_games", "collection_remove_games"):
        with pytest.raises(ToolError, match="ROMM_ALLOW_WRITES=true"):
            await tool(name, fake)(collection="Favorites", games=["Zelda"])
    off = Settings(romm_url="https://romm.example.com", romm_token="t")
    names = {t.name for t in await create_server(off).list_tools()}
    assert "collections_for_user" in names
    assert not names & {"collection_add_games", "collection_remove_games"}
    on = {
        t.name
        for t in await create_server(
            Settings(romm_url="https://romm.example.com", romm_token="t", allow_writes=True)
        ).list_tools()
    }
    assert {"collection_add_games", "collection_remove_games"} <= on


async def test_collections_for_user_defaults_to_the_tokens_own():
    out = await tool("collections_for_user", library())()
    assert out["user"] == ME
    assert [c["name"] for c in out["collections"]] == ["Favorites", "Co-op", "Mine Too", "Mine too"]
    assert "email" not in json.dumps(out)


async def test_collections_for_user_names_another_users_public_collections():
    out = await tool("collections_for_user", library())(user="SAM")
    assert out["user"] == {"id": 2, "username": "sam"}
    assert [(c["id"], c["is_public"]) for c in out["collections"]] == [(3, True)]
    assert "private" in out["note"]


async def test_collections_for_user_refuses_an_unknown_or_ambiguous_user():
    fake = FakeRomM(
        [
            coll(1, "A"),
            coll(2, "B", user_id=2, owner="sam"),
            coll(3, "C", user_id=3, owner="samuel"),
        ],
        ROMS,
    )
    who = tool("collections_for_user", fake)
    assert (await who(user="sam"))["user"]["id"] == 2  # exact beats a longer name
    with pytest.raises(ToolError, match=r"2 users match 'sa'.*sam.*samuel"):
        await who(user="sa")
    with pytest.raises(ToolError, match="private"):
        await who(user="nobody")
