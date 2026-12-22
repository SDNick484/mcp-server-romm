"""Curated collection tools: add or remove games by name, and see whose collections are visible.

RomM's membership writes act only on the token owner's own collections (no endpoint takes a user),
so ``collection_add_games`` and ``collection_remove_games`` refuse a collection somebody else owns,
and say whose it is. Names are resolved here, and an ambiguous collection, user, or game is refused
with the candidates named, before anything is written. The membership write itself is upstream's
verified ``RomMClient.update_collection_roms``; this module adds the name resolution and a read
before the write, to report exactly what was already present.

The read tools also see RomM's other two kinds of collection: smart (a saved filter) and virtual
(generated from the library's metadata, such as one per genre). Their members cannot be edited by
hand, so the write tools still refuse them; ``collections_for_user`` lists them and
``collection_games`` pages their games. Everything added for them is a ``GET``.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from ..models import page as _page
from ..models import summary as _summary
from ..remote import tier
from . import Context, Tool

MAX_GAMES = 100  # RomM's per-call limit on membership writes
CANDIDATES = 20  # search results asked for per game query
SHOWN = 10  # candidates named in a refusal

READ = ToolAnnotations(
    read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False
)
WRITE = ToolAnnotations(
    read_only_hint=False, destructive_hint=False, idempotent_hint=True, open_world_hint=False
)

Name = Annotated[str, Field(min_length=1, max_length=200)]

# The kinds of virtual collection RomM 5.5.2 generates: the backticked words in the description of
# the ``type`` query parameter of ``GET /api/collections/virtual`` (tests/test_curated_collections.py
# compares this tuple with the recorded document). ``all`` is the route's other value.
VIRTUAL_TYPES = ("genre", "franchise", "collection", "mode", "company", "publisher", "developer")
ROW_NAME = 200  # characters of a collection's name, owner, or type returned
ROW_TEXT = 500  # characters of a collection's description or filter summary returned


def _named(items: list[str], total: int) -> str:
    more = f" (and {total - len(items)} more)" if total > len(items) else ""
    return "; ".join(items) + more


def short(value: object, limit: int = 200) -> str:
    """``value`` as text, cut to ``limit`` characters: RomM's names are other people's data."""
    return str(value or "")[:limit]


def _check_virtual_type(type: str | None) -> str:
    """The ``type`` to send for virtual collections: one RomM declares, else ``all``."""
    if type is None:
        return "all"
    wanted = type.strip().casefold()
    if wanted != "all" and wanted not in VIRTUAL_TYPES:
        raise ToolError(
            f"Unknown virtual collection type {short(type, 50)!r}. Use one of: "
            + ", ".join((*VIRTUAL_TYPES, "all"))
            + "."
        )
    return wanted


def _row(kind: str, raw: dict[str, Any], *, with_kind: bool) -> dict[str, Any]:
    """One collection as listed: bounded text, the kind when the answer mixes kinds."""
    row: dict[str, Any] = {"kind": kind} if with_kind else {}
    row |= {
        "id": raw["id"],
        "name": short(raw.get("name"), ROW_NAME),
        "rom_count": raw.get("rom_count", len(raw.get("rom_ids", []))),
    }
    if kind == "virtual":
        row["type"] = short(raw.get("type"), 50)
    else:
        row["is_public"] = raw.get("is_public", False)
    if kind == "smart":
        row["owner"] = short(raw.get("owner_username") or raw.get("user_id"), ROW_NAME)
        row["filter_summary"] = short(raw.get("filter_summary"), ROW_TEXT)
    return row


def _collection_label(raw: dict[str, Any]) -> str:
    return f"{raw['name']!r} (id {raw['id']}, owner {raw.get('owner_username') or raw['user_id']})"


async def _get(client: Any, path: str) -> Any:
    return await client.request("GET", path)


async def _pick_collection(client: Any, name: str) -> dict[str, Any]:
    """The one regular collection called ``name``: exact (case-insensitive) first, else a part."""
    wanted = name.strip().casefold()
    every: list[dict[str, Any]] = await _get(client, "collections")
    regular = [x for x in every if not x.get("is_smart") and not x.get("is_virtual")]
    matches = [x for x in regular if x["name"].casefold() == wanted] or [
        x for x in regular if wanted in x["name"].casefold()
    ]
    if len(matches) > 1:
        raise ToolError(
            f"{len(matches)} collections match {name!r}; use a more exact name. "
            + _named([_collection_label(x) for x in matches[:SHOWN]], len(matches))
        )
    if matches:
        return matches[0]
    special = [x["name"] for x in every if x["name"].casefold() == wanted and x not in regular]
    if special:
        raise ToolError(
            f"{name!r} is a smart or virtual collection; its members are not edited by hand."
        )
    raise ToolError(
        f"No collection matches {name!r}. Try collections_for_user or list_collections."
    )


async def _resolve_games(
    client: Any, games: list[str], platform_id: int | None
) -> tuple[dict[int, str], list[str]]:
    """Map each query to one ROM: (rom id -> name, queries that matched nothing).

    A query that matches several ROMs is refused with the candidates, unless exactly one of them
    carries the query as its whole name (case-insensitive).
    """
    resolved: dict[int, str] = {}
    missing: list[str] = []
    for query in dict.fromkeys(q.strip() for q in games if q.strip()):
        page = await client.search_roms(
            query=query,
            platform_ids=None if platform_id is None else [platform_id],
            limit=CANDIDATES,
        )
        found = list(page.items)
        if not found:
            missing.append(query)
            continue
        exact = [x for x in found if x.name.casefold() == query.casefold()]
        chosen = exact if exact else found
        if len(chosen) > 1:
            labels = [f"{x.name!r} (id {x.id}, {x.platform or 'unknown platform'})" for x in chosen]
            raise ToolError(
                f"{len(chosen)} games match {query!r}; nothing was changed. Be more exact or pass "
                f"platform_id. " + _named(labels[:SHOWN], max(page.total, len(chosen)))
            )
        resolved[chosen[0].id] = chosen[0].name
    if len(resolved) > MAX_GAMES:
        raise ToolError(
            f"{len(resolved)} games resolved; at most {MAX_GAMES} per call. Nothing was changed."
        )
    return resolved, missing


async def _edit(
    ctx: Context,
    operation: Literal["add", "remove"],
    collection: str,
    games: list[str],
    platform_id: int | None,
) -> dict[str, Any]:
    client: Any = ctx.client  # refuses unless ROMM_ALLOW_WRITES=true
    me = await _get(client, "users/me")
    target = await _pick_collection(client, collection)
    if target["user_id"] != me["id"]:
        raise ToolError(
            f"Collection {_collection_label(target)} belongs to another user. Writes act only on "
            "the token owner's own collections; use a token created as its owner."
        )
    resolved, missing = await _resolve_games(client, games, platform_id)
    async with client.write_lock:
        current = await _get(client, f"collections/{target['id']}")
        members = set(current["rom_ids"])
        if operation == "add":
            todo = [i for i in resolved if i not in members]
            skipped = [i for i in resolved if i in members]
        else:
            todo = [i for i in resolved if i in members]
            skipped = [i for i in resolved if i not in members]
        if todo:
            await client.update_collection_roms(target["id"], todo, operation)

    def listed(ids: list[int]) -> list[dict[str, Any]]:
        return [{"id": i, "name": resolved[i]} for i in ids]

    done = "added" if operation == "add" else "removed"
    return {
        "collection": {"id": target["id"], "name": target["name"]},
        done: listed(todo),
        "already_present" if operation == "add" else "not_in_collection": listed(skipped),
        "not_found": missing,
        "verified": bool(todo) or not resolved,
    }


def collection_add_games(ctx: Context) -> Tool:
    @tier("everyday")
    async def collection_add_games(
        collection: Name,
        games: Annotated[list[Name], Field(min_length=1, max_length=MAX_GAMES)],
        platform_id: Annotated[int, Field(ge=1)] | None = None,
    ) -> dict[str, Any]:
        """Add games, by title, to one of your own collections, by name. Needs ROMM_ALLOW_WRITES.

        Refuses, naming the candidates and writing nothing, when the collection or a game is
        ambiguous. Lists which games were added, already present, or not found. Only collections
        the token's user owns can be changed.
        """
        return await _edit(ctx, "add", collection, games, platform_id)

    return Tool(collection_add_games, WRITE)


def collection_remove_games(ctx: Context) -> Tool:
    @tier("everyday")
    async def collection_remove_games(
        collection: Name,
        games: Annotated[list[Name], Field(min_length=1, max_length=MAX_GAMES)],
        platform_id: Annotated[int, Field(ge=1)] | None = None,
    ) -> dict[str, Any]:
        """Remove games, by title, from one of your own collections. Needs ROMM_ALLOW_WRITES.

        The games stay in the library; only the membership ends. Refuses, naming the candidates and
        writing nothing, when the collection or a game is ambiguous. Lists which games were removed,
        were not in the collection, or were not found.
        """
        return await _edit(ctx, "remove", collection, games, platform_id)

    return Tool(collection_remove_games, WRITE)


def collections_for_user(ctx: Context) -> Tool:
    @tier("read")
    async def collections_for_user(
        user: Annotated[str, Field(max_length=100)] | None = None,
        kind: Literal["regular", "smart", "virtual", "all"] = "regular",
        type: Annotated[str, Field(max_length=50)] | None = None,
        limit: Annotated[int, Field(ge=1, le=500)] = 100,
        offset: Annotated[int, Field(ge=0)] = 0,
    ) -> dict[str, Any]:
        """List the collections one user owns that this token can see, by username.

        With no user, the token's own. kind picks regular collections (the default: hand-picked),
        smart (a saved filter, listed with its filter_summary), virtual (generated from the
        library's metadata, one per genre, franchise, and so on; owned by nobody), or all three.
        type narrows virtual collections to one of genre, franchise, collection, mode, company,
        publisher, or developer. Another user's private collections are not visible to this token;
        only their public ones are. Returns user IDs and usernames, never email addresses. Smart
        and virtual rows are paged by limit and offset, and say their kind when kinds are mixed.
        Use collection_games to read a collection's games.
        """
        client: Any = ctx.client
        if type is not None and kind not in ("virtual", "all"):
            raise ToolError("type narrows virtual collections; pass kind='virtual' or 'all'.")
        if user is not None and kind == "virtual":
            raise ToolError(
                "Virtual collections are generated, not owned by a user; leave user out, or use "
                "kind='regular', 'smart', or 'all'."
            )
        virtual_type = _check_virtual_type(type)
        me = await _get(client, "users/me")
        regular: list[dict[str, Any]] = []
        if kind in ("regular", "all"):
            every: list[dict[str, Any]] = await _get(client, "collections")
            regular = [x for x in every if not x.get("is_smart") and not x.get("is_virtual")]
        smart: list[dict[str, Any]] = []
        if kind in ("smart", "all"):
            smart = await _get(client, "collections/smart")
        if user is None:
            owner = {"id": me["id"], "username": me["username"]}
        else:
            wanted = user.strip().casefold()
            owners = {x["user_id"]: x.get("owner_username") or "" for x in (*regular, *smart)}
            owners[me["id"]] = me["username"]
            matches = {i: n for i, n in owners.items() if n.casefold() == wanted} or {
                i: n for i, n in owners.items() if wanted in n.casefold()
            }
            if len(matches) > 1:
                raise ToolError(
                    f"{len(matches)} users match {user!r}; use a more exact username. "
                    + "; ".join(f"{n!r} (id {i})" for i, n in sorted(matches.items()))
                )
            if not matches:
                raise ToolError(
                    f"No visible collection belongs to a user matching {user!r}. Users whose "
                    "collections are all private are not visible to this token."
                )
            ((owner_id, owner_name),) = matches.items()
            owner = {"id": owner_id, "username": owner_name}
        note = (
            "Your own collections, public and private."
            if owner["id"] == me["id"]
            else "Only this user's public collections are visible to this token; private "
            "ones are not. Writes act only on the token owner's own collections."
        )
        mine = [x for x in regular if x["user_id"] == owner["id"]]
        if kind == "regular":  # the original answer, unchanged
            return {
                "user": owner,
                "collections": [
                    {
                        "id": x["id"],
                        "name": x["name"],
                        "rom_count": x.get("rom_count", len(x.get("rom_ids", []))),
                        "is_public": x.get("is_public", False),
                    }
                    for x in sorted(mine, key=lambda x: x["id"])
                ],
                "note": note,
            }
        rows = [_row("regular", x, with_kind=True) for x in sorted(mine, key=lambda x: x["id"])]
        rows += [
            _row("smart", x, with_kind=True)
            for x in sorted(smart, key=lambda x: x["id"])
            if x["user_id"] == owner["id"]
        ]
        if kind in ("virtual", "all") and user is None:
            found: list[dict[str, Any]] = await _get_virtual(client, virtual_type)
            rows += [
                _row("virtual", x, with_kind=True)
                for x in sorted(
                    found, key=lambda x: (str(x.get("type")), str(x["name"]), str(x["id"]))
                )
            ]
            note += " Virtual collections are generated from the library, owned by nobody."
        elif kind == "all":
            note += " Virtual collections belong to nobody, so they are not listed for a user."
        if kind == "smart":
            note += " A smart collection's games are chosen by its filter_summary."
        shown = rows[offset : offset + limit]
        return {
            "user": owner,
            "collections": shown,
            "total": len(rows),
            "offset": offset,
            "limit": limit,
            "next_offset": offset + len(shown) if offset + len(shown) < len(rows) else None,
            "note": note,
        }

    return Tool(collections_for_user, READ)


async def _get_virtual(client: Any, type: str) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = await client.request(
        "GET", "collections/virtual", params={"type": type}
    )
    return found


def _kind_of(raw: dict[str, Any]) -> str:
    return "smart" if raw.get("is_smart") else "virtual" if raw.get("is_virtual") else "regular"


async def _every_collection(client: Any, kind: str | None) -> list[tuple[str, dict[str, Any]]]:
    """Every visible collection of ``kind`` (all kinds when None), as (kind, raw) pairs."""
    found: list[tuple[str, dict[str, Any]]] = []
    if kind in (None, "regular"):
        every: list[dict[str, Any]] = await _get(client, "collections")
        found += [("regular", x) for x in every if _kind_of(x) == "regular"]
    if kind in (None, "smart"):
        found += [("smart", x) for x in await _get(client, "collections/smart")]
    if kind in (None, "virtual"):
        found += [("virtual", x) for x in await _get_virtual(client, "all")]
    return found


def _kinded_label(kind: str, raw: dict[str, Any]) -> str:
    owner = raw.get("owner_username") or raw.get("user_id")
    by = "" if kind == "virtual" else f", owner {short(owner, 100)}"
    return f"{kind} {short(raw.get('name'), 100)!r} (id {short(raw['id'], 100)}{by})"


async def _find_collection(client: Any, name: str, kind: str | None) -> tuple[str, dict[str, Any]]:
    """The one collection called ``name`` (or whose ID is ``name``): exact name, then ID, then a part.

    Ambiguity, across kinds too, is refused with every candidate and its kind.
    """
    wanted = name.strip().casefold()
    every = await _every_collection(client, kind)
    matches = (
        [x for x in every if str(x[1].get("name")).casefold() == wanted]
        or [x for x in every if str(x[1]["id"]).casefold() == wanted]
        or [x for x in every if wanted in str(x[1].get("name")).casefold()]
    )
    if len(matches) > 1:
        raise ToolError(
            f"{len(matches)} collections match {short(name, 100)!r}; use a more exact name, or "
            "pass kind. " + _named([_kinded_label(k, x) for k, x in matches[:SHOWN]], len(matches))
        )
    if not matches:
        raise ToolError(
            f"No {kind + ' ' if kind else ''}collection matches {short(name, 100)!r}. "
            "Try collections_for_user with kind='all'."
        )
    return matches[0]


def collection_games(ctx: Context) -> Tool:
    @tier("read")
    async def collection_games(
        collection: Name,
        kind: Literal["regular", "smart", "virtual"] | None = None,
        limit: Annotated[int, Field(ge=1, le=100)] = 20,
        offset: Annotated[int, Field(ge=0)] = 0,
    ) -> dict[str, Any]:
        """List the games in a collection of any kind, by name or ID, one page at a time.

        Works for regular, smart (a saved filter), and virtual (generated, for example by genre)
        collections, including other users' public ones. Pass kind to narrow the search; a name
        that matches several collections, of one kind or more, is refused with the candidates and
        their kinds. A smart collection's answer carries its filter_summary, which says why its
        games are there. Rows are the compact shape search_roms returns; follow games.next_offset.
        """
        client: Any = ctx.client
        found_kind, raw = await _find_collection(client, collection, kind)
        param = {
            "regular": "collection_id",
            "smart": "smart_collection_id",
            "virtual": "virtual_collection_id",
        }[found_kind]
        data = await client.request(
            "GET",
            "roms",
            params={
                "limit": limit,
                "offset": offset,
                "with_char_index": False,
                "with_rom_id_index": False,
                "with_files": False,
                "with_total": True,
                "order_by": "id",
                "order_dir": "asc",
                param: raw["id"],
            },
        )
        games = _page(  # type: ignore[no-untyped-call]
            [_summary(x) for x in data["items"][:limit]],  # type: ignore[no-untyped-call]
            data["total"],
            offset,
            limit,
        )
        header = _row(found_kind, raw, with_kind=True)
        header["description"] = short(raw.get("description"), ROW_TEXT)
        return {"collection": header, "games": games.model_dump()}

    return Tool(collection_games, READ)
