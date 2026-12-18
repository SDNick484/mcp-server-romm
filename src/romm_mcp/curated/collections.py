"""Curated collection tools: add or remove games by name, and see whose collections are visible.

RomM's membership writes act only on the token owner's own collections (no endpoint takes a user),
so ``collection_add_games`` and ``collection_remove_games`` refuse a collection somebody else owns,
and say whose it is. Names are resolved here, and an ambiguous collection, user, or game is refused
with the candidates named, before anything is written. The membership write itself is upstream's
verified ``RomMClient.update_collection_roms``; this module adds the name resolution and a read
before the write, to report exactly what was already present.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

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


def _named(items: list[str], total: int) -> str:
    more = f" (and {total - len(items)} more)" if total > len(items) else ""
    return "; ".join(items) + more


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
    ) -> dict[str, Any]:
        """List the regular collections one user owns that this token can see, by username.

        With no user, the token's own. Another user's private collections are not visible to this
        token; only their public ones are. Returns user IDs and usernames, never email addresses.
        """
        client: Any = ctx.client
        me = await _get(client, "users/me")
        every: list[dict[str, Any]] = await _get(client, "collections")
        regular = [x for x in every if not x.get("is_smart") and not x.get("is_virtual")]
        if user is None:
            owner = {"id": me["id"], "username": me["username"]}
        else:
            wanted = user.strip().casefold()
            owners = {x["user_id"]: x.get("owner_username") or "" for x in regular}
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
        mine = [x for x in regular if x["user_id"] == owner["id"]]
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
            "note": (
                "Your own collections, public and private."
                if owner["id"] == me["id"]
                else "Only this user's public collections are visible to this token; private "
                "ones are not. Writes act only on the token owner's own collections."
            ),
        }

    return Tool(collections_for_user, READ)
