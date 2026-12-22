"""``library_filters`` and ``find_games``: filtered browsing of the library (RomM 5.5 and later).

Both are read only, need no switch, and send ``GET`` and nothing else:

- ``GET /api/roms/filter-values`` (new in 5.5): the values the library can be filtered by, each
  list scoped to a platform and a text search.
- ``GET /api/roms``: the page of games, with RomM's own filters (genres, regions, languages,
  player counts, tags, favorites, playable, played, saves, release years, and a ``*_logic``
  parameter per list).

Two rules keep the tools honest about the RomM they talk to:

1. A query parameter is sent only when the OpenAPI document the server loaded (the same cached one
   ``romm_api_*`` uses) declares it for that route. An argument whose parameter is not declared is
   refused with a message that names it, never dropped: a filter that silently disappears turns
   "two-player games" into "every game". Optional response trimming (``with_provider_metadata``,
   ``with_files``, ``order_by`` and the like) is the one exception, because dropping it changes
   the size of an answer, not its meaning.
2. ``with_filter_values`` is never sent: RomM 5.5 moved it to the route above and ignores it.

Names RomM returns (games, platforms, filter values) are untrusted text: they are cut to a bound
and returned as data.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Annotated, Any, Literal

from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from ..models import summary  # upstream's: the row shape search_roms returns
from ..remote import tier
from . import Context, Tool
from .scan import label, matches

if TYPE_CHECKING:
    from ..client import RomMClient

MAX_LIMIT = 100  # games per page (RomM allows 1,000; a model's context does not)
MAX_VALUES = 100  # values per filter list in library_filters
MAX_FILTER_LISTS = 30  # filter lists library_filters returns, whatever RomM sends
MAX_PLATFORMS = 100  # platforms library_filters names
VALUE_CHARS = 100  # characters kept of one filter value
FILTERS_PATH = "/api/roms/filter-values"
ROMS_PATH = "/api/roms"

# find_games argument -> RomM list filter. Each also has a ``<name>_logic`` parameter.
LIST_FILTERS = {
    "genres": "genres",
    "regions": "regions",
    "languages": "languages",
    "player_counts": "player_counts",
    "tags": "tags",
}
# find_games argument -> RomM boolean filter. ``played`` is RomM's ``last_played``: "has a last
# played value for the current user".
FLAGS = {
    "favorite": "favorite",
    "playable": "playable",
    "played": "last_played",
    "has_saves": "has_saves",
}
# Response trimming and paging: sent when declared, silently left out when not.
TRIMMING = {
    "with_char_index": False,
    "with_rom_id_index": False,
    "with_files": False,
    "with_provider_metadata": False,  # 5.5: every provider ``*_metadata`` field null, a small page
    "order_by": "name",
    "order_dir": "asc",
}

Names = Annotated[list[Annotated[str, Field(min_length=1, max_length=100)]], Field(max_length=20)]


def short(value: Any, limit: int = 200) -> str:
    """Like ``models.short`` (upstream's, untyped): bound text that came from RomM."""
    return str(value or "")[:limit]


async def get(client: RomMClient, path: str, **kwargs: Any) -> Any:
    return await client.request("GET", path, **kwargs)  # type: ignore[no-untyped-call]


async def declared(ctx: Context, path: str) -> frozenset[str] | None:
    """The query parameters the loaded OpenAPI document declares for ``GET path``, or ``None``.

    ``None`` means the route is not in the document: this RomM is too old for it.
    """
    ctx.require()
    api = ctx._holder.get("api")  # the server's FullAPI; its catalog is fetched once and cached
    if api is None:
        raise ToolError("The server has not started its RomM client.")
    catalog = await api.catalog()
    for op in catalog.operations.values():
        if op.method.upper() == "GET" and op.path == path:
            return frozenset(
                p["name"]
                for p in op.spec.get("parameters", [])
                if isinstance(p, dict) and p.get("in") == "query" and "name" in p
            )
    return None


def require(params: frozenset[str], needs: dict[str, tuple[str, ...]]) -> None:
    """Refuse, naming every argument whose RomM parameter the loaded document does not declare."""
    missing = {arg: [p for p in names if p not in params] for arg, names in needs.items()}
    missing = {arg: gone for arg, gone in missing.items() if gone}
    if missing:
        what = "; ".join(
            f"{arg} (RomM parameter {', '.join(gone)})" for arg, gone in missing.items()
        )
        raise ToolError(
            "This RomM does not declare what these arguments need, and find_games will not drop a "
            f"filter silently: {what}. Leave them out, or upgrade RomM (5.5 or later)."
        )


async def platform_list(client: RomMClient) -> list[dict[str, Any]]:
    raw = await get(client, "platforms")
    if not isinstance(raw, list):
        raise ToolError("RomM returned an unexpected platform list.")
    return [p for p in raw if isinstance(p, dict)]


def resolve_platforms(platforms: list[dict[str, Any]], wanted: list[str]) -> list[dict[str, Any]]:
    """One platform per name or ID, from RomM's list; an ambiguous or unknown one is refused."""
    found: list[dict[str, Any]] = []
    for name in wanted:
        options = matches(platforms, name)
        if len(options) > 1:
            listed = "; ".join(label(item)[:150] for item in options[:10])
            raise ToolError(f"{name!r} matches {len(options)} platforms: {listed}. Use an ID.")
        if not options:
            raise ToolError(f"No platform matches {name!r}. Use list_platforms to find the ID.")
        if options[0] not in found:
            found.append(options[0])
    return found


def games_query(
    params: frozenset[str],
    *,
    limit: int,
    offset: int,
    query: str | None,
    platform_ids: list[int],
    exclude_platforms: bool,
    lists: dict[str, list[str]],
    flags: dict[str, bool | None],
    year_from: int | None,
    year_to: int | None,
    match: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """The query for ``GET /api/roms``, and the filters part of it (what the answer echoes).

    Raises ``ToolError`` for an argument the document's parameters cannot carry, before anything
    is sent. Booleans stay booleans: the HTTP layer writes them as ``true`` and ``false``.
    """
    if match not in ("any", "all"):
        raise ToolError("match is 'any' or 'all'.")
    if exclude_platforms and not platform_ids:
        raise ToolError("exclude_platforms needs platforms to exclude.")
    if year_from is not None and year_to is not None and year_from > year_to:
        raise ToolError("year_from is after year_to.")
    needs: dict[str, tuple[str, ...]] = {}
    filters: dict[str, Any] = {}
    if query:
        needs["query"] = ("search_term",)
        filters["search_term"] = query
    if platform_ids:
        needs["platforms"] = (
            ("platform_ids", "platforms_logic") if exclude_platforms else ("platform_ids",)
        )
        filters["platform_ids"] = platform_ids
        if exclude_platforms:
            filters["platforms_logic"] = "none"
    for arg, values in lists.items():
        if not values:
            continue
        name = LIST_FILTERS[arg]
        filters[name] = values
        # "any" is RomM's default, so it is sent when declared and left out when not; "all" changes
        # the answer, so a RomM that cannot take it is refused.
        if match == "all" or f"{name}_logic" in params:
            needs[arg] = (name, f"{name}_logic")
            filters[f"{name}_logic"] = match
        else:
            needs[arg] = (name,)
    for arg, flag in flags.items():
        if flag is not None:
            needs[arg] = (FLAGS[arg],)
            filters[FLAGS[arg]] = flag
    for arg, name, year in (
        ("year_from", "release_year_min", year_from),
        ("year_to", "release_year_max", year_to),
    ):
        if year is not None:
            needs[arg] = (name,)
            filters[name] = year
    require(params, needs)
    paging = {"limit": limit, "offset": offset, "with_total": True}
    trimming = {k: v for k, v in TRIMMING.items() if k in params}
    return paging | trimming | filters, filters


def row(raw: Any) -> dict[str, Any] | None:
    """One game in search_roms' compact shape, or ``None`` for something that is not a game."""
    if not isinstance(raw, dict) or not isinstance(raw.get("id"), int):
        return None
    shaped: dict[str, Any] = summary(raw).model_dump()  # type: ignore[no-untyped-call]
    return shaped


def games_page(raw: Any, limit: int, offset: int) -> dict[str, Any]:
    if not isinstance(raw, dict) or not isinstance(raw.get("items"), list):
        raise ToolError("RomM returned an unexpected ROM list.")
    items = [r for r in (row(x) for x in raw["items"][:limit]) if r is not None]
    total = raw.get("total")
    total = total if isinstance(total, int) and not isinstance(total, bool) else len(items)
    following = offset + len(items)
    return {
        "items": items,
        "total": total,
        "offset": offset,
        "limit": limit,
        "next_offset": following if items and following < total else None,
    }


def values_of(raw: Any) -> dict[str, Any]:
    """One filter list, bounded: the values kept, the count RomM sent, and how many were cut."""
    values = [short(v, VALUE_CHARS) for v in raw if isinstance(v, str) and v] if raw else []
    return {
        "values": values[:MAX_VALUES],
        "total": len(values),
        "cut": max(0, len(values) - MAX_VALUES),
    }


def filter_lists(raw: Any, platforms: list[Any]) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ToolError("RomM returned an unexpected filter list.")
    out: dict[str, Any] = {}
    for key, value in raw.items():
        if key == "platforms" or not isinstance(value, list) or len(out) >= MAX_FILTER_LISTS:
            continue
        if isinstance(key, str) and key.replace("_", "").isalnum() and len(key) <= 40:
            out[key] = values_of(value)
    ids = [v for v in raw.get("platforms") or [] if isinstance(v, int) and not isinstance(v, bool)]
    names = {p.get("id"): short(p.get("display_name") or p.get("name"), 100) for p in platforms}
    shown = [{"id": i, "name": names[i]} if i in names else {"id": i} for i in ids]
    out["platforms"] = {
        "values": shown[:MAX_PLATFORMS],
        "total": len(ids),
        "cut": max(0, len(ids) - MAX_PLATFORMS),
    }
    return out


def library_filters(ctx: Context) -> Tool:
    @tier("read")
    async def library_filters(
        platform: Annotated[str | int, Field(max_length=100)] | None = None,
        query: Annotated[str, Field(max_length=200)] | None = None,
    ) -> dict[str, object]:
        """List the values the library can be filtered by, the spellings find_games takes.

        Returns, per list (genres, regions, languages, player_counts, tags, and also franchises,
        companies, publishers, developers, game_modes, age_ratings, collections, platforms), up to
        100 values with the true count and how many were cut. Scope it to one platform (ID or exact
        name) and a text search to get the values that exist there: ask for the spelling here,
        then pass it to find_games. Read only; needs RomM 5.5 or later.
        """
        params = await declared(ctx, FILTERS_PATH)
        if params is None:
            raise ToolError(
                "library_filters needs RomM 5.5 or later (GET /api/roms/filter-values)."
            )
        client = ctx.client
        needs: dict[str, tuple[str, ...]] = {}
        sent: dict[str, Any] = {}
        if platform is not None and (isinstance(platform, bool) or not str(platform).strip()):
            raise ToolError("platform is an ID or an exact platform name.")
        if platform is not None:
            needs["platform"] = ("platform_ids",)
        if query:
            needs["query"] = ("search_term",)
            sent["search_term"] = query
        require(params, needs)
        known = await platform_list(client)
        if platform is not None:
            (chosen,) = resolve_platforms(known, [str(platform)])
            sent["platform_ids"] = [chosen["id"]]
        raw = await get(client, "roms/filter-values", params=sent)
        return {"filters": filter_lists(raw, known), "scope": sent}

    return Tool(
        library_filters,
        ToolAnnotations(
            read_only_hint=True,
            destructive_hint=False,
            idempotent_hint=True,
            open_world_hint=False,
        ),
    )


def find_games(ctx: Context) -> Tool:
    @tier("read")
    async def find_games(
        query: Annotated[str, Field(max_length=200)] | None = None,
        platforms: Annotated[list[str | int], Field(max_length=20)] | None = None,
        exclude_platforms: bool = False,
        genres: Names | None = None,
        regions: Names | None = None,
        languages: Names | None = None,
        player_counts: Names | None = None,
        tags: Names | None = None,
        favorite: bool | None = None,
        playable: bool | None = None,
        played: bool | None = None,
        has_saves: bool | None = None,
        year_from: Annotated[int, Field(ge=1, le=9999)] | None = None,
        year_to: Annotated[int, Field(ge=1, le=9999)] | None = None,
        match: Literal["any", "all"] = "any",
        limit: Annotated[int, Field(ge=1, le=MAX_LIMIT)] = 20,
        offset: Annotated[int, Field(ge=0)] = 0,
    ) -> dict[str, object]:
        """Find games with RomM's own filters; compact pages, follow next_offset.

        Every argument is optional and they combine with AND. platforms are IDs or exact names
        (an ambiguous or unknown one is refused); exclude_platforms lists every game except those.
        genres, regions, languages, player_counts, and tags take spellings from library_filters;
        within one list match=any wants one of them and match=all wants every one. favorite,
        playable, has_saves, and played (RomM's last_played: this user has played it) are true or
        false; played=false is "never played". year_from and year_to bound the release year; games
        with no release date are excluded when either is set. An argument the running RomM
        cannot honor is refused, never dropped. Read only; sorted by name.
        """
        params = await declared(ctx, ROMS_PATH)
        if params is None:
            raise ToolError("RomM does not list GET /api/roms; check the base URL.")
        client = ctx.client
        wanted: list[str] = []
        for name in platforms or []:
            if isinstance(name, bool) or not str(name).strip():
                raise ToolError("platforms are IDs or exact platform names.")
            wanted.append(str(name))
        chosen = resolve_platforms(await platform_list(client), wanted) if wanted else []
        query_params, filters = games_query(
            params,
            limit=limit,
            offset=offset,
            query=query,
            platform_ids=[p["id"] for p in chosen],
            exclude_platforms=exclude_platforms,
            lists={
                "genres": genres or [],
                "regions": regions or [],
                "languages": languages or [],
                "player_counts": player_counts or [],
                "tags": tags or [],
            },
            flags={
                "favorite": favorite,
                "playable": playable,
                "played": played,
                "has_saves": has_saves,
            },
            year_from=year_from,
            year_to=year_to,
            match=match,
        )
        result = games_page(await get(client, "roms", params=query_params), limit, offset)
        result["filters"] = filters
        if chosen:
            result["platforms"] = [label(p)[:150] for p in chosen]
        return result

    return Tool(
        find_games,
        ToolAnnotations(
            read_only_hint=True,
            destructive_hint=False,
            idempotent_hint=True,
            open_world_hint=False,
        ),
    )
