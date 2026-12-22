"""library_filters and find_games: filtered browsing, GET only, parameters sent only when declared.

Mock RomM responses are built from the recorded 5.5.2 OpenAPI document (tests/romm_schema.py), so
they validate against RomM's own schema. The fake serves that document (or a trimmed copy, or the
5.4 route list) at ``/openapi.json``, because the tools decide what to send from the loaded
document. Nothing here contacts a host.
"""

from __future__ import annotations

import copy
import inspect
import typing
from dataclasses import dataclass, field
from typing import Any

import httpx
import pytest
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import TypeAdapter, ValidationError

from romm_mcp import curated
from romm_mcp.api import FullAPI
from romm_mcp.client import RomMClient
from romm_mcp.curated import browse
from romm_schema import example_body, example_response, load_document, validate_response
from test_switches import routes_54, settings

pytestmark = pytest.mark.anyio

SNES = example_body(
    "PlatformSchema",
    id=7,
    name="Super Nintendo",
    display_name="Super Nintendo",
    slug="snes",
    fs_slug="snes",
)
GBA = example_body(
    "PlatformSchema",
    id=9,
    name="Game Boy Advance",
    display_name="Game Boy Advance",
    slug="gba",
    fs_slug="gba",
)
GBA_TWIN = example_body(
    "PlatformSchema", id=12, name="gba", display_name="gba", slug="gba-2", fs_slug="gba-hack"
)
KART = example_body(
    "SimpleRomSchema",
    id=3,
    name="Example Kart",
    platform_id=7,
    platform_display_name="Super Nintendo",
    regions=["USA"],
    languages=["English"],
    ra_id=None,
)


def roms_page(items: list[Any], total: int) -> Any:
    page = example_response("get", "/api/roms", items=items, total=total)
    validate_response("get", "/api/roms", page)
    return page


def trimmed(*gone: str) -> dict[str, Any]:
    """The 5.5.2 document without the named query parameters of ``GET /api/roms``."""
    document = copy.deepcopy(load_document())
    get = document["paths"]["/api/roms"]["get"]
    get["parameters"] = [p for p in get["parameters"] if p["name"] not in gone]
    return document


@dataclass
class Romm:
    """A fake RomM behind httpx.MockTransport: canned answers, every request recorded."""

    document: dict[str, Any] = field(default_factory=load_document)
    platforms: list[Any] = field(default_factory=lambda: [SNES, GBA])
    page: Any = None
    values: Any = None
    requests: list[httpx.Request] = field(default_factory=list)

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if path == "/openapi.json":
            return httpx.Response(200, json=self.document)
        if path == "/api/platforms":
            return httpx.Response(200, json=self.platforms)
        if path == "/api/roms":
            return httpx.Response(200, json=self.page or roms_page([KART], 1))
        if path == "/api/roms/filter-values":
            return httpx.Response(200, json=self.values or example_body("RomFiltersDict"))
        return httpx.Response(404, json={})

    def api(self) -> list[httpx.Request]:
        return [r for r in self.requests if r.url.path.startswith("/api/")]

    def reached(self) -> list[str]:
        return [f"{r.method} {r.url.path}" for r in self.api()]

    def query(self, path: str = "/api/roms") -> httpx.QueryParams:
        (request,) = [r for r in self.api() if r.url.path == path]
        return request.url.params


def build(fake: Romm, name: str) -> Any:
    """The curated tool's function, bound to a client and a catalog that talk to ``fake``."""
    entry = next(e for e in curated.REGISTRY if e.name == name)
    transport = httpx.MockTransport(fake.handler)
    config = settings()
    client = RomMClient("https://romm.example.com", "upstream-secret", transport=transport)
    holder = {"client": client, "api": FullAPI(config, transport=transport)}
    ctx = curated.Context(entry, config, holder)
    return getattr(browse, name)(ctx).fn.__wrapped__  # past @tier, which the server tests cover


# find_games: each argument becomes the declared parameter.


async def test_with_no_filter_the_request_is_a_plain_page_without_provider_metadata():
    fake = Romm()
    result = await build(fake, "find_games")()
    assert fake.reached() == ["GET /api/roms"]
    query = fake.query()
    assert query["limit"] == "20" and query["offset"] == "0" and query["with_total"] == "true"
    assert query["with_provider_metadata"] == "false" and query["with_files"] == "false"
    assert "with_filter_values" not in query
    assert result["items"] == [
        {
            "id": 3,
            "name": "Example Kart",
            "platform_id": 7,
            "platform": "Super Nintendo",
            "regions": ["USA"],
            "languages": ["English"],
            "ra_id": None,
        }
    ]
    assert (result["total"], result["next_offset"], result["filters"]) == (1, None, {})


async def test_each_argument_maps_to_the_declared_parameter():
    fake = Romm()
    await build(fake, "find_games")(
        query="kart",
        platforms=["snes", 9],
        genres=["Racing"],
        regions=["USA", "Europe"],
        languages=["English"],
        player_counts=["2"],
        tags=["Proto"],
        favorite=True,
        playable=False,
        played=False,
        has_saves=True,
        year_from=1992,
        year_to=1996,
        limit=50,
        offset=100,
    )
    query = fake.query()
    assert query["search_term"] == "kart"
    assert query.get_list("platform_ids") == ["7", "9"]
    assert query.get_list("regions") == ["USA", "Europe"]  # a list repeats the parameter
    assert (query["genres"], query["languages"], query["player_counts"]) == (
        "Racing",
        "English",
        "2",
    )
    assert query["tags"] == "Proto"
    assert (query["favorite"], query["playable"], query["has_saves"]) == ("true", "false", "true")
    assert query["last_played"] == "false"  # played=false: never played
    assert (query["release_year_min"], query["release_year_max"]) == ("1992", "1996")
    assert (query["limit"], query["offset"]) == ("50", "100")
    assert "played" not in query and "platforms_logic" not in query


@pytest.mark.parametrize("match", ["any", "all"])
async def test_match_sets_the_logic_of_each_list_filter_sent(match):
    fake = Romm()
    await build(fake, "find_games")(genres=["Racing"], tags=["Proto"], match=match)
    query = fake.query()
    assert query["genres_logic"] == query["tags_logic"] == match
    assert "regions_logic" not in query and "languages_logic" not in query  # not sent, no logic


async def test_exclude_platforms_sets_platforms_logic_none():
    fake = Romm()
    result = await build(fake, "find_games")(platforms=["snes"], exclude_platforms=True)
    query = fake.query()
    assert query.get_list("platform_ids") == ["7"] and query["platforms_logic"] == "none"
    assert result["platforms"] == ["Super Nintendo (id 7)"]


async def test_exclude_platforms_without_platforms_is_refused_before_anything_is_sent():
    fake = Romm()
    with pytest.raises(ToolError, match="needs platforms"):
        await build(fake, "find_games")(exclude_platforms=True)
    assert fake.api() == []


async def test_every_boolean_filter_is_sent_as_true_or_false():
    fake = Romm()
    await build(fake, "find_games")(favorite=False, playable=True, played=True, has_saves=False)
    query = fake.query()
    assert (query["favorite"], query["playable"]) == ("false", "true")
    assert (query["last_played"], query["has_saves"]) == ("true", "false")


async def test_the_next_page_offset_and_total_come_back():
    fake = Romm(page=roms_page([KART, {**KART, "id": 4}], 5))
    result = await build(fake, "find_games")(limit=2, offset=2)
    assert (result["total"], result["offset"], result["limit"]) == (5, 2, 2)
    assert result["next_offset"] == 4
    last = Romm(page=roms_page([KART], 5))
    assert (await build(last, "find_games")(limit=2, offset=4))["next_offset"] is None


async def test_names_from_romm_are_bounded():
    long = "x" * 5000
    fake = Romm(page=roms_page([{**KART, "name": long, "regions": [long]}], 1))
    item = (await build(fake, "find_games")())["items"][0]
    assert len(item["name"]) == 200 and len(item["regions"][0]) == 50


# Platforms: by name or ID, ambiguity refused.


async def test_an_ambiguous_platform_is_refused_with_the_candidates_and_no_roms_are_read():
    fake = Romm(platforms=[SNES, GBA, GBA_TWIN])
    with pytest.raises(ToolError, match="matches 2 platforms"):
        await build(fake, "find_games")(platforms=["gba"])
    assert fake.reached() == ["GET /api/platforms"]


async def test_an_unknown_platform_is_refused():
    fake = Romm()
    with pytest.raises(ToolError, match="No platform matches 'saturn'"):
        await build(fake, "find_games")(platforms=["saturn"])
    assert fake.reached() == ["GET /api/platforms"]


# Declared parameters only: an argument the running RomM cannot honor is refused, not dropped.


async def test_an_undeclared_filter_is_refused_naming_it_and_nothing_is_sent():
    fake = Romm(document=trimmed("release_year_min", "has_saves"))
    with pytest.raises(ToolError, match="has_saves .*year_from .*release_year_min"):
        await build(fake, "find_games")(year_from=1990, has_saves=True, genres=["RPG"])
    assert fake.reached() == []


async def test_match_all_is_refused_without_a_logic_parameter_but_any_is_not():
    fake = Romm(document=trimmed("genres_logic"))
    with pytest.raises(ToolError, match="genres_logic"):
        await build(fake, "find_games")(genres=["RPG"], match="all")
    assert fake.reached() == []
    await build(fake, "find_games")(genres=["RPG"], match="any")
    assert "genres_logic" not in fake.query() and fake.query()["genres"] == "RPG"


async def test_exclude_platforms_is_refused_without_platforms_logic():
    fake = Romm(document=trimmed("platforms_logic"))
    with pytest.raises(ToolError, match="platforms_logic"):
        await build(fake, "find_games")(platforms=["snes"], exclude_platforms=True)
    assert fake.reached() == ["GET /api/platforms"]


async def test_trimming_parameters_are_left_out_when_undeclared():
    fake = Romm(document=trimmed("with_provider_metadata", "order_by", "with_files"))
    await build(fake, "find_games")()
    query = fake.query()
    assert not {"with_provider_metadata", "order_by", "with_files"} & set(query)
    assert query["order_dir"] == "asc" and query["limit"] == "20"


async def test_a_5_4_document_refuses_every_filter():
    fake = Romm(document=routes_54())  # routes only: no query parameter is declared at all
    with pytest.raises(ToolError, match="upgrade RomM"):
        await build(fake, "find_games")(genres=["RPG"])
    assert fake.reached() == []


@pytest.mark.parametrize(
    "bad",
    [{"year_from": 2000, "year_to": 1990}, {"match": "some"}],
)
async def test_nonsense_is_refused_before_anything_is_sent(bad):
    fake = Romm()
    with pytest.raises(ToolError):
        await build(fake, "find_games")(**bad)
    assert fake.api() == []


# library_filters.


def filter_values(**fields: Any) -> Any:
    body = example_body("RomFiltersDict", **fields)
    validate_response("get", "/api/roms/filter-values", body)
    return body


async def test_library_filters_returns_the_lists_with_counts_and_scope():
    values = filter_values(genres=["Racing", "RPG"], player_counts=["1", "2"], platforms=[7, 99])
    fake = Romm(values=values)
    result = await build(fake, "library_filters")(platform="snes", query="kart")
    assert fake.reached() == ["GET /api/platforms", "GET /api/roms/filter-values"]
    query = fake.query("/api/roms/filter-values")
    assert query.get_list("platform_ids") == ["7"] and query["search_term"] == "kart"
    assert "with_filter_values" not in query
    filters = result["filters"]
    assert filters["genres"] == {"values": ["Racing", "RPG"], "total": 2, "cut": 0}
    assert filters["player_counts"]["values"] == ["1", "2"]
    assert filters["platforms"]["values"] == [{"id": 7, "name": "Super Nintendo"}, {"id": 99}]
    assert result["scope"] == {"search_term": "kart", "platform_ids": [7]}


async def test_library_filters_without_scope_sends_no_parameter():
    fake = Romm()
    await build(fake, "library_filters")()
    assert dict(fake.query("/api/roms/filter-values")) == {}


async def test_library_filters_caps_each_list_and_counts_what_was_cut():
    many = [f"Genre {n}" for n in range(250)]
    fake = Romm(values=filter_values(genres=many, tags=["x" * 1000]))
    filters = (await build(fake, "library_filters")())["filters"]
    assert len(filters["genres"]["values"]) == browse.MAX_VALUES == 100
    assert (filters["genres"]["total"], filters["genres"]["cut"]) == (250, 150)
    assert len(filters["tags"]["values"][0]) == browse.VALUE_CHARS


async def test_library_filters_on_5_4_gives_the_version_error_and_sends_nothing():
    fake = Romm(document=routes_54())
    with pytest.raises(ToolError, match="needs RomM 5.5 or later"):
        await build(fake, "library_filters")()
    assert fake.reached() == []


async def test_library_filters_refuses_a_scope_the_document_does_not_declare():
    document = copy.deepcopy(load_document())
    get = document["paths"]["/api/roms/filter-values"]["get"]
    get["parameters"] = [p for p in get["parameters"] if p["name"] != "search_term"]
    fake = Romm(document=document)
    with pytest.raises(ToolError, match="search_term"):
        await build(fake, "library_filters")(query="kart")
    assert fake.reached() == []


async def test_library_filters_refuses_an_ambiguous_platform():
    fake = Romm(platforms=[SNES, GBA, GBA_TWIN])
    with pytest.raises(ToolError, match="matches 2 platforms"):
        await build(fake, "library_filters")(platform="gba")
    assert "GET /api/roms/filter-values" not in fake.reached()


# Both tools: GET only, read tier, bounded.


async def test_only_get_is_ever_sent_and_with_filter_values_never():
    fake = Romm()
    await build(fake, "library_filters")(platform="snes", query="kart")
    await build(fake, "find_games")(platforms=["snes"], genres=["RPG"], match="all", played=True)
    assert {r.method for r in fake.requests} == {"GET"}
    assert all("with_filter_values" not in str(r.url) for r in fake.requests)
    assert all(r.content == b"" for r in fake.requests)


@pytest.mark.parametrize("name", ["library_filters", "find_games"])
def test_the_tools_are_read_tier_and_read_only(name):
    entry = next(e for e in curated.REGISTRY if e.name == name)
    tool = getattr(browse, name)(curated.Context(entry, settings(), {}))
    assert entry.switch is None
    assert tool.annotations.read_only_hint is True and tool.annotations.destructive_hint is False
    assert tool.fn.__wrapped__ is not tool.fn  # @tier wraps it


def test_find_games_limit_is_at_most_100_and_takes_no_provider_metadata_argument():
    entry = next(e for e in curated.REGISTRY if e.name == "find_games")
    fn = browse.find_games(curated.Context(entry, settings(), {})).fn
    limit = typing.get_type_hints(fn.__wrapped__, include_extras=True)["limit"]
    adapter = TypeAdapter(limit)
    assert adapter.validate_python(100) == 100
    with pytest.raises(ValidationError):
        adapter.validate_python(101)
    assert browse.MAX_LIMIT == 100
    assert "with_provider_metadata" not in inspect.signature(fn).parameters


async def test_the_tools_refuse_before_the_server_has_started_its_client():
    entry = next(e for e in curated.REGISTRY if e.name == "find_games")
    ctx = curated.Context(entry, settings(), {})
    with pytest.raises(ToolError, match="has not started"):
        await browse.find_games(ctx).fn.__wrapped__()
