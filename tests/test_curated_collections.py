"""The curated collection tools, replaying RomM 5.5.2 response shapes (tests/romm_schema.py)."""

from __future__ import annotations

import importlib
import json
import re
from typing import Any

import httpx
import pytest
from mcp.server.mcpserver.exceptions import ToolError

from romm_mcp import curated
from romm_mcp.client import RomMClient
from romm_mcp.curated.collections import VIRTUAL_TYPES
from romm_mcp.server import Settings, create_server
from romm_schema import example_body, load_document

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

    def __init__(
        self, collections, roms, fail_write: int | None = None, smart=(), virtual=()
    ) -> None:
        self.collections = {c["id"]: c for c in collections}
        self.smart = list(smart)
        self.virtual = list(virtual)
        self.roms = roms
        self.fail_write = fail_write
        self.writes: list[tuple[str, int, list[int]]] = []
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path.removeprefix("/api/")
        if path == "users/me":
            return httpx.Response(200, json=ME)
        if path == "collections":
            return httpx.Response(200, json=list(self.collections.values()))
        if path == "collections/smart":
            return httpx.Response(200, json=self.smart)
        if path == "collections/virtual":  # `type` is required, as in 5.5.2
            wanted = request.url.params.get("type")
            if wanted is None:
                return httpx.Response(422)
            return httpx.Response(
                200, json=[v for v in self.virtual if wanted in ("all", v["type"])]
            )
        if path == "roms":
            params = request.url.params
            term = params.get("search_term", "").casefold()
            items = [r for r in self.roms if term in r["name"].casefold()]
            members = self.members(params)
            if members is not None:
                items = [r for r in items if r["id"] in members]
            total = len(items)
            start = int(params.get("offset", 0))
            items = items[start : start + int(params.get("limit", 50))]
            return httpx.Response(200, json={"items": items, "total": total})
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

    def members(self, params: Any) -> list[int] | None:
        """The ROM IDs a collection filter on ``GET /api/roms`` selects, None without one."""
        for param, source in (
            ("collection_id", self.collections.values()),
            ("smart_collection_id", self.smart),
            ("virtual_collection_id", self.virtual),
        ):
            if param in params:
                found = [c for c in source if str(c["id"]) == params[param]]
                return list(found[0]["rom_ids"]) if found else []
        return None

    def paths(self) -> list[tuple[str, str]]:
        return [(r.method, r.url.path.removeprefix("/api/")) for r in self.requests]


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


# --- smart and virtual collections, read only ---------------------------------------------------


def smart(id: int, name: str, roms=(), user_id: int = 1, owner: str = "alex", **kw: Any):
    return example_body(
        "SmartCollectionSchema",
        id=id,
        name=name,
        rom_ids=list(roms),
        rom_count=len(roms),
        user_id=user_id,
        owner_username=owner,
        filter_summary=kw.pop("filter_summary", f"{name} filter"),
        **kw,
    )


def virtual(id: str, name: str, type: str, roms=()):
    return example_body(
        "VirtualCollectionSchema",
        id=id,
        name=name,
        type=type,
        rom_ids=list(roms),
        rom_count=len(roms),
    )


def mixed(**kw: Any) -> FakeRomM:
    """A regular, two smart (one owned by another user, public), and two virtual collections."""
    return FakeRomM(
        [coll(1, "Favorites", roms=[10]), coll(2, "Co-op", roms=[12])],
        [rom(i, f"Game {i:02}") for i in range(10, 20)],
        smart=[
            smart(
                5,
                "Couch Co-op",
                roms=[10, 11, 12, 13, 14],
                filter_summary="Game mode is Co-operative; platforms are not NES",
            ),
            smart(6, "Co-op", roms=[15], user_id=2, owner="sam", is_public=True),
        ],
        virtual=[
            virtual("genre:rpg", "RPG", "genre", roms=[16, 17]),
            virtual("genre:platformer", "Platformer", "genre", roms=[18]),
            virtual("developer:acme", "Acme", "developer", roms=[19]),
        ],
        **kw,
    )


def test_the_virtual_types_are_the_ones_the_recorded_document_declares():
    parameters = load_document()["paths"]["/api/collections/virtual"]["get"]["parameters"]
    [declared] = [p["description"] for p in parameters if p["name"] == "type"]
    named = set(re.findall(r"`(\w+)`", declared))
    assert named == {*VIRTUAL_TYPES, "all"}


async def test_the_default_kind_answers_as_before_and_asks_for_nothing_else():
    fake = mixed()
    out = await tool("collections_for_user", fake)()
    assert out == {
        "user": ME,
        "collections": [
            {"id": 1, "name": "Favorites", "rom_count": 1, "is_public": False},
            {"id": 2, "name": "Co-op", "rom_count": 1, "is_public": False},
        ],
        "note": "Your own collections, public and private.",
    }
    assert out == await tool("collections_for_user", fake)(kind="regular")
    assert {path for _, path in fake.paths()} == {"users/me", "collections"}


async def test_kind_smart_lists_the_callers_smart_collections_with_their_filters():
    fake = mixed()
    out = await tool("collections_for_user", fake)(kind="smart")
    assert out["user"] == ME
    [row] = out["collections"]
    assert row == {
        "kind": "smart",
        "id": 5,
        "name": "Couch Co-op",
        "rom_count": 5,
        "is_public": False,
        "owner": "alex",
        "filter_summary": "Game mode is Co-operative; platforms are not NES",
    }
    assert out["total"] == 1 and out["next_offset"] is None
    assert {path for _, path in fake.paths()} == {"users/me", "collections/smart"}


async def test_another_users_public_smart_collection_is_listed_for_that_user():
    out = await tool("collections_for_user", mixed())(user="SAM", kind="smart")
    assert out["user"] == {"id": 2, "username": "sam"}
    [row] = out["collections"]
    assert (row["id"], row["owner"], row["is_public"]) == (6, "sam", True)
    assert "private" in out["note"]


async def test_kind_virtual_sends_the_type_and_lists_generated_collections():
    fake = mixed()
    who = tool("collections_for_user", fake)
    out = await who(kind="virtual", type="Genre")
    assert [(c["kind"], c["id"], c["type"]) for c in out["collections"]] == [
        ("virtual", "genre:platformer", "genre"),
        ("virtual", "genre:rpg", "genre"),
    ]
    assert fake.requests[-1].url.params["type"] == "genre"
    every = await who(kind="virtual")
    assert fake.requests[-1].url.params["type"] == "all" and every["total"] == 3
    assert "filter_summary" not in every["collections"][0]


async def test_an_unknown_virtual_type_is_refused_before_anything_is_sent():
    fake = mixed()
    who = tool("collections_for_user", fake)
    with pytest.raises(ToolError, match=r"Unknown virtual collection type 'mood'.*genre.*all"):
        await who(kind="virtual", type="mood")
    with pytest.raises(ToolError, match="kind='virtual'"):
        await who(kind="smart", type="genre")
    with pytest.raises(ToolError, match="not owned by a user"):
        await who(kind="virtual", user="sam")
    assert fake.requests == []


async def test_kind_all_lists_every_kind_and_pages():
    fake = mixed()
    who = tool("collections_for_user", fake)
    out = await who(kind="all")
    kinds = [(c["kind"], c["name"]) for c in out["collections"]]
    assert kinds == [
        ("regular", "Favorites"),
        ("regular", "Co-op"),
        ("smart", "Couch Co-op"),
        ("virtual", "Acme"),
        ("virtual", "Platformer"),
        ("virtual", "RPG"),
    ]
    first = await who(kind="all", limit=4)
    assert len(first["collections"]) == 4 and first["total"] == 6 and first["next_offset"] == 4
    last = await who(kind="all", limit=4, offset=4)
    assert [c["name"] for c in last["collections"]] == ["Platformer", "RPG"]
    assert last["next_offset"] is None
    with_user = await who(kind="all", user="sam")
    assert [(c["kind"], c["id"]) for c in with_user["collections"]] == [("smart", 6)]
    assert "not listed for a user" in with_user["note"]


async def test_names_from_romm_are_bounded_in_the_rows():
    fake = mixed()
    fake.smart[0]["name"] = "N" * 5000
    fake.smart[0]["filter_summary"] = "F" * 5000
    out = await tool("collections_for_user", fake)(kind="smart")
    [row] = out["collections"]
    assert len(row["name"]) == 200 and len(row["filter_summary"]) == 500


async def test_collection_games_pages_a_smart_collection_with_its_filter():
    fake = mixed()
    games = tool("collection_games", fake)
    out = await games(collection="couch co-op", limit=2)
    assert out["collection"] == {
        "kind": "smart",
        "id": 5,
        "name": "Couch Co-op",
        "rom_count": 5,
        "is_public": False,
        "owner": "alex",
        "filter_summary": "Game mode is Co-operative; platforms are not NES",
        "description": "",
    }
    page = out["games"]
    assert [g["id"] for g in page["items"]] == [10, 11]
    assert (page["total"], page["offset"], page["limit"], page["next_offset"]) == (5, 0, 2, 2)
    assert set(page["items"][0]) == {
        "id",
        "name",
        "platform_id",
        "platform",
        "regions",
        "languages",
        "ra_id",
    }
    last = await games(collection="Couch Co-op", limit=2, offset=4)
    assert [g["id"] for g in last["games"]["items"]] == [14]
    assert last["games"]["next_offset"] is None
    sent = fake.requests[-1].url.params
    assert sent["smart_collection_id"] == "5" and "with_filter_values" not in sent
    assert "collection_id" not in sent and "virtual_collection_id" not in sent


async def test_collection_games_reads_virtual_and_regular_collections():
    fake = mixed()
    games = tool("collection_games", fake)
    out = await games(collection="rpg")
    assert out["collection"]["kind"] == "virtual" and out["collection"]["type"] == "genre"
    assert "filter_summary" not in out["collection"]
    assert [g["id"] for g in out["games"]["items"]] == [16, 17]
    assert fake.requests[-1].url.params["virtual_collection_id"] == "genre:rpg"
    assert "smart_collection_id" not in fake.requests[-1].url.params
    out = await games(collection="Favorites")
    assert out["collection"]["kind"] == "regular"
    assert [g["id"] for g in out["games"]["items"]] == [10]
    assert fake.requests[-1].url.params["collection_id"] == "1"


async def test_collection_games_reads_another_users_public_smart_collection():
    out = await tool("collection_games", mixed())(collection="Co-op", kind="smart")
    assert out["collection"]["owner"] == "sam" and out["collection"]["is_public"] is True
    assert [g["id"] for g in out["games"]["items"]] == [15]


async def test_a_name_across_kinds_is_refused_with_the_candidates_and_their_kinds():
    fake = mixed()
    games = tool("collection_games", fake)
    with pytest.raises(
        ToolError, match=r"2 collections match 'co-op'.*regular 'Co-op'.*smart 'Co-op'"
    ):
        await games(collection="co-op")
    assert fake.paths().count(("GET", "roms")) == 0  # nothing was read for a refused name
    assert (await games(collection="Co-op", kind="regular"))["collection"]["id"] == 2
    assert (await games(collection="Co-op", kind="smart"))["collection"]["id"] == 6
    twins = FakeRomM(
        [], ROMS, smart=[smart(3, "Dup"), smart(4, "dup", user_id=2, owner="sam", is_public=True)]
    )
    with pytest.raises(ToolError, match=r"2 collections match 'Dup'.*owner alex.*owner sam"):
        await tool("collection_games", twins)(collection="Dup", kind="smart")
    with pytest.raises(ToolError, match="No virtual collection matches 'Co-op'"):
        await games(collection="Co-op", kind="virtual")


async def test_collection_games_takes_an_id_when_no_name_matches():
    games = tool("collection_games", mixed())
    assert (await games(collection="6"))["collection"]["name"] == "Co-op"  # smart, owned by sam
    out = await games(collection="genre:platformer")  # a virtual collection's ID is a string
    assert out["collection"]["name"] == "Platformer"
    with pytest.raises(ToolError, match="No collection matches 'nonesuch'"):
        await games(collection="nonesuch")
    clash = FakeRomM([coll(2, "Alpha")], ROMS, smart=[smart(2, "Beta")])
    with pytest.raises(ToolError, match=r"2 collections match '2'.*regular 'Alpha'.*smart 'Beta'"):
        await tool("collection_games", clash)(collection="2")
    assert (await tool("collection_games", clash)(collection="2", kind="smart"))["collection"][
        "name"
    ] == "Beta"


async def test_the_new_reads_send_only_get():
    fake = mixed()
    await tool("collections_for_user", fake)(kind="all")
    await tool("collection_games", fake)(collection="Couch Co-op")
    await tool("collection_games", fake)(collection="RPG")
    assert {method for method, _ in fake.paths()} == {"GET"}


async def test_the_write_tools_still_refuse_smart_and_virtual_collections():
    flagged = FakeRomM([coll(9, "Auto", is_smart=True), coll(8, "Genre", is_virtual=True)], ROMS)
    for name in ("collection_add_games", "collection_remove_games"):
        for target in ("Auto", "Genre"):
            with pytest.raises(ToolError, match="smart or virtual"):
                await tool(name, flagged, **WRITES)(collection=target, games=["Zelda"])
    # Served only by their own routes, as RomM 5.5.2 does: still refused, and nothing is written.
    fake = mixed()
    for name in ("collection_add_games", "collection_remove_games"):
        for target in ("Couch Co-op", "RPG"):
            with pytest.raises(ToolError, match="No collection matches"):
                await tool(name, fake, **WRITES)(collection=target, games=["Game 10"])
    assert fake.writes == []
    assert {method for method, _ in fake.paths()} == {"GET"}


def test_the_new_tool_is_registered_as_a_read_tool_with_no_switch():
    [entry] = [e for e in curated.REGISTRY if e.name == "collection_games"]
    assert (entry.module, entry.switch) == ("collections", None)
