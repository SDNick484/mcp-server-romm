"""Devices and saves (plan Task 11): ``devices``, ``save_status``, and ``device_sync``.

RomM's sync engine keeps saves in step across a user's devices. ``devices`` and ``save_status``
show where things stand; ``device_sync`` asks RomM to run one push-pull sync now.

What the two reads may call, and why
------------------------------------
A read that changes sync state is worse than a failed read: it can make RomM believe a device
holds a save it does not, and the next sync then overwrites the wrong copy. So ``devices`` and
``save_status`` call only these, every one a ``GET`` that the recorded RomM 5.5.2 document
describes as a listing (``READS`` below; ``tests/test_curated_sync.py`` fails on anything else):

- ``GET /api/devices``, ``GET /api/devices/online``, ``GET /api/sync/sessions?device_id=``
- ``GET /api/saves?rom_id=``, never with ``device_id``: with it, 5.5.2 adds every device's sync
  state to each save. That is described as a read, but the document does not promise it records
  nothing, so it is left out until a live RomM shows it is safe.
- ``GET /api/roms`` and ``GET /api/roms/{id}/simple``, to find the game.

Never from these tools: ``GET /api/saves/{id}/content`` (with ``device_id`` or ``session_id`` it
marks a device as synced), ``GET /api/snapshots`` ("a first page that shows the current records it
as the device's latest known"), ``POST /api/sync/negotiate`` (starts a session), and
``POST /api/sync/sessions/{id}/complete``.

Pending conflicts
-----------------
RomM 5.5.2 has no endpoint or field that lists pending conflicts. A conflict exists only inside a
device's own ``POST /api/sync/negotiate`` answer, a snapshot push's answer, and the transient
``sync:conflict`` Socket.IO event, so neither read reports conflicts; both say so.

``device_sync``
---------------
Needs ``ROMM_ALLOW_SYNC`` and nothing else; that switch is read here and nowhere else, so it never
unlocks the generic ``romm_api_write`` path to the same endpoint (which needs
``ROMM_ALLOW_WRITES`` and ``ROMM_ALLOW_TASKS``). It resolves the device by exact ID or exact name
only, refuses an ambiguous or partial name with the candidates, rereads the device, refuses unless
its ``sync_mode`` is ``push_pull`` and sync is enabled, then calls
``POST /api/sync/devices/{device_id}/push-pull`` once and reports RomM's answer as given. RomM
answers with a sync session whose ``status`` is a free-form string: the tool never says the sync
finished.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable
from datetime import UTC, datetime
from typing import Annotated, Any
from urllib.parse import quote

from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from ..models import Id
from ..remote import tier
from . import Context, Tool

# The only requests the two read tools make: (method, OpenAPI path template).
READS = frozenset(
    {
        ("GET", "/api/devices"),
        ("GET", "/api/devices/online"),
        ("GET", "/api/sync/sessions"),
        ("GET", "/api/saves"),
        ("GET", "/api/roms"),
        ("GET", "/api/roms/{id}/simple"),
    }
)
# What device_sync adds to them, in order.
SYNC_REQUESTS = (
    ("GET", "/api/devices"),
    ("GET", "/api/devices/{device_id}"),
    ("POST", "/api/sync/devices/{device_id}/push-pull"),
)

NO_CONFLICTS = (
    "RomM does not expose pending sync conflicts: they exist only inside a device's own sync "
    "negotiation and the transient sync:conflict event, so they are not listed here."
)
SESSION_PAGE = 200  # sync sessions per request (RomM allows up to 1000)
SESSION_MAX = 1000  # sessions read per device before the answer says it stopped
MAX_ROWS = 50  # devices, save groups, or candidates in one answer
MAX_CANDIDATES = 10
ROM_SEARCH = 10

READ = ToolAnnotations(
    read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False
)
# Not destructive (docs/UPSTREAM-AUDIT.md, #6: no curated tool is), but it reaches a device.
SYNC = ToolAnnotations(
    read_only_hint=False, destructive_hint=False, idempotent_hint=False, open_world_hint=True
)

GameRef = Annotated[str, Field(min_length=1, max_length=200)] | Id
DeviceRef = Annotated[str, Field(min_length=1, max_length=200)]


def _text(value: Any, limit: int = 200) -> str:
    """RomM text, bounded (as ``models.short``, typed for this strict module)."""
    return str(value or "")[:limit]


async def _call(ctx: Context, method: str, path: str, **kwargs: Any) -> Any:
    """Every RomM request these tools make. ``ctx.client`` refuses while the switch is off."""
    request: Callable[..., Awaitable[Any]] = ctx.client.request  # upstream's, untyped
    return await request(method, path, **kwargs)


def _unexpected() -> ToolError:
    return ToolError("Unexpected RomM response schema; verify compatibility with RomM 5.5.")


def _when(value: Any) -> datetime:
    """A RomM timestamp, for ordering only; anything unreadable sorts first."""
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return datetime.min.replace(tzinfo=UTC)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _latest(rows: Iterable[dict[str, Any]], key: str) -> dict[str, Any] | None:
    return max(rows, key=lambda row: _when(row.get(key)), default=None)


def _newest_first(groups: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(groups, key=lambda group: _when(group["latest"]["updated_at"]), reverse=True)


def _device(raw: dict[str, Any]) -> dict[str, Any]:
    """What a person needs to tell devices apart. Never ``sync_config`` (it can hold SSH
    settings for push-pull), the IP or MAC address, or the hostname."""
    return {
        "id": _text(raw["id"]),
        "name": _text(raw.get("name")) or None,
        "platform": _text(raw.get("platform")) or None,
        "client": _text(raw.get("client")) or None,
        "sync_mode": _text(raw.get("sync_mode"), 50),
        "sync_enabled": raw.get("sync_enabled") is True,
        "last_seen": raw.get("last_seen"),
    }


def _session(raw: dict[str, Any]) -> dict[str, Any]:
    """A sync session as RomM gave it (``status`` verbatim: RomM does not list its values)."""
    return {
        "id": raw.get("id"),
        "status": _text(raw.get("status"), 100),
        "initiated_at": raw.get("initiated_at"),
        "completed_at": raw.get("completed_at"),
        "operations_planned": raw.get("operations_planned"),
        "operations_completed": raw.get("operations_completed"),
        "operations_failed": raw.get("operations_failed"),
        "error_message": _text(raw.get("error_message"), 500) or None,
    }


def _save(raw: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": raw["id"],
        "file_name": _text(raw.get("file_name"), 300),
        "slot": _text(raw.get("slot")) or None,
        "emulator": _text(raw.get("emulator")) or None,
        "file_size_bytes": raw.get("file_size_bytes"),
        "updated_at": raw.get("updated_at"),
        "missing_from_fs": raw.get("missing_from_fs") is True,
    }


async def _list_devices(ctx: Context) -> list[dict[str, Any]]:
    raw = await _call(ctx, "GET", "devices")
    if not isinstance(raw, list):
        raise _unexpected()
    return raw


async def _sessions(ctx: Context, device_id: str) -> tuple[list[dict[str, Any]], bool]:
    """This device's sync sessions, paged, and whether there were more than ``SESSION_MAX``.

    RomM does not document the order, so the newest is picked by ``initiated_at``, not position.
    """
    rows: list[dict[str, Any]] = []
    while len(rows) < SESSION_MAX:
        params = {"device_id": device_id, "limit": SESSION_PAGE, "offset": len(rows)}
        page = await _call(ctx, "GET", "sync/sessions", params=params)
        if not isinstance(page, list):
            raise _unexpected()
        rows.extend(page)
        if len(page) < SESSION_PAGE:
            return rows, False
    return rows, True


def _candidates(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    keep = ("id", "name", "platform", "sync_mode")
    return [{k: v for k, v in _device(row).items() if k in keep} for row in rows[:MAX_CANDIDATES]]


def _resolve_device(rows: list[dict[str, Any]], device: str) -> dict[str, Any]:
    """Exact ID, else exact name (any case). A partial name is never enough to sync."""
    wanted = device.strip()
    by_id = [row for row in rows if str(row.get("id")) == wanted]
    if by_id:
        return by_id[0]
    folded = wanted.casefold()
    named = [row for row in rows if str(row.get("name") or "").strip().casefold() == folded]
    if len(named) == 1:
        return named[0]
    if named:
        raise ToolError(
            f"{len(named)} devices are named {wanted!r}; call again with one device ID. "
            f"Candidates: {_candidates(named)}"
        )
    partial = [row for row in rows if folded in str(row.get("name") or "").casefold()]
    hint = f" Did you mean one of these? {_candidates(partial)}" if partial else ""
    raise ToolError(
        f"No device has the ID or exact name {wanted!r}; nothing was synced.{hint} "
        "Use devices to list them."
    )


def _rom(raw: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": raw["id"],
        "name": _text(raw.get("name") or raw.get("fs_name")),
        "platform": _text(raw.get("platform_display_name")) or None,
    }


async def _resolve_rom(ctx: Context, game: str | int) -> dict[str, Any]:
    """A ROM ID is read back (``/api/roms/{id}/simple``); a title is searched for."""
    if isinstance(game, int):
        return _rom(await _call(ctx, "GET", f"roms/{game}/simple"))
    params = {
        "search_term": game,
        "limit": ROM_SEARCH,
        "offset": 0,
        "with_char_index": False,
        "with_filter_values": False,
        "with_rom_id_index": False,
        "with_files": False,
        "with_total": True,
    }
    found = await _call(ctx, "GET", "roms", params=params)
    roms = [_rom(raw) for raw in found["items"][:ROM_SEARCH]]
    if len(roms) == 1:
        return roms[0]
    exact = [rom for rom in roms if rom["name"].casefold() == game.strip().casefold()]
    if len(exact) == 1:
        return exact[0]
    if not roms:
        raise ToolError(f"No game matches {game!r}. Try search_roms, then pass its ROM ID.")
    total = found.get("total") or len(roms)
    more = f" (showing {len(roms)} of {total})" if total > len(roms) else ""
    raise ToolError(
        f"{game!r} matches more than one game{more}; call again with game set to one ROM ID. "
        f"Candidates: {exact or roms}"
    )


def devices(ctx: Context) -> Tool:
    @tier("read")
    async def devices() -> dict[str, Any]:
        """List the RomM user's registered sync devices: sync mode (api, file_transfer,
        push_pull), whether sync is on, last seen, online now, and the latest sync session.
        Reads only; changes no sync state. RomM does not expose pending conflicts.
        """
        try:
            rows = await _list_devices(ctx)
            online: set[str] | None = None  # unknown (before 5.4, or refused), not offline
            try:
                ids = await _call(ctx, "GET", "devices/online")
            except ToolError:
                ids = None
            if isinstance(ids, list):
                online = {str(x) for x in ids}
            listed = []
            for raw in rows[:MAX_ROWS]:
                entry = _device(raw)
                sessions, more = await _sessions(ctx, entry["id"])
                latest = _latest(sessions, "initiated_at")
                entry["online"] = None if online is None else entry["id"] in online
                entry["last_sync"] = _session(latest) if latest else None
                if more:
                    entry["last_sync_note"] = (
                        f"Read the first {SESSION_MAX} sync sessions only; a later one may exist."
                    )
                listed.append(entry)
        except (KeyError, TypeError, AttributeError):
            raise _unexpected() from None
        return {
            "devices": listed,
            "total": len(rows),
            "truncated": len(rows) > MAX_ROWS,
            "conflicts": NO_CONFLICTS,
        }

    return Tool(devices, READ)


def save_status(ctx: Context) -> Tool:
    @tier("read")
    async def save_status(game: GameRef) -> dict[str, Any]:
        """Show the saves RomM holds for one game: the latest per uploading device and per slot.
        game is a title to search for, or a ROM ID (a number). Covers the token's own RomM user
        only (RomM's saves endpoints take no user). Reads only; changes no sync state. RomM does
        not expose pending conflicts.
        """
        try:
            rom = await _resolve_rom(ctx, game)
            raw = await _call(ctx, "GET", "saves", params={"rom_id": rom["id"]})
            if not isinstance(raw, list):
                raise _unexpected()
            try:
                names = {
                    str(d["id"]): _text(d.get("name")) or None for d in await _list_devices(ctx)
                }
            except ToolError:  # the saves are the answer; device names only label them
                names = {}
            by_device: dict[str | None, list[dict[str, Any]]] = {}
            by_slot: dict[str | None, list[dict[str, Any]]] = {}
            for save in raw:
                origin = save.get("origin_device_id")
                by_device.setdefault(None if origin is None else str(origin), []).append(save)
                by_slot.setdefault(save.get("slot"), []).append(save)
            devices = _newest_first(
                {
                    "device_id": origin,
                    "device_name": names.get(origin) if origin else None,
                    "saves": len(saves),
                    "latest": _save(max(saves, key=lambda save: _when(save.get("updated_at")))),
                }
                for origin, saves in by_device.items()
            )
            slots = _newest_first(
                {
                    "slot": slot,
                    "saves": len(saves),
                    "latest": _save(max(saves, key=lambda save: _when(save.get("updated_at")))),
                }
                for slot, saves in by_slot.items()
            )
        except (KeyError, TypeError, AttributeError):
            raise _unexpected() from None
        return {
            "rom": rom,
            "total_saves": len(raw),
            "latest_by_device": devices[:MAX_ROWS],
            "latest_by_slot": slots[:MAX_ROWS],
            "truncated": max(len(devices), len(slots)) > MAX_ROWS,
            "device_note": "device_id is the device that uploaded the save (null: no device, "
            "such as the web interface). Which save each device holds now is not read: RomM "
            "reports it only with a device_id query, which this tool does not send.",
            "conflicts": NO_CONFLICTS,
        }

    return Tool(save_status, READ)


def device_sync(ctx: Context) -> Tool:
    @tier("everyday")
    async def device_sync(device: DeviceRef) -> dict[str, Any]:
        """Ask RomM to run a push-pull save sync for one device now (ROMM_ALLOW_SYNC). device
        is the device's ID or exact name; an ambiguous name is refused with the candidates.
        Only for a device whose sync mode is push_pull and whose sync is enabled. Returns what
        RomM answered; it does not mean the sync finished. Never auto-retry.
        """
        ctx.require()  # refuses unless ROMM_ALLOW_SYNC=true (every _call checks it again)
        try:
            listed = _resolve_device(await _list_devices(ctx), device)
            device_id = str(listed["id"])
            path_id = quote(device_id, safe="")  # an ID is RomM data: never let it add a path
            current = await _call(ctx, "GET", f"devices/{path_id}")  # the mode as of now
            if not isinstance(current, dict) or str(current.get("id")) != device_id:
                raise _unexpected()
            found = _device(current)
        except (KeyError, TypeError, AttributeError):
            raise _unexpected() from None
        label = f"{found['name'] or device_id} ({device_id})"
        if found["sync_mode"] != "push_pull":
            raise ToolError(
                f"{label} syncs by {found['sync_mode']!r}, not push_pull: RomM pushes and pulls "
                "only for push_pull devices, and a device in another mode starts its own syncs. "
                "Nothing was synced."
            )
        if not found["sync_enabled"]:
            raise ToolError(f"Sync is turned off for {label} in RomM. Nothing was synced.")
        try:
            answer = await _call(ctx, "POST", f"sync/devices/{path_id}/push-pull")
        except ToolError as error:
            raise ToolError(f"Push-pull for {label}: {error}") from None
        return {
            "device": found,
            "requested": True,
            "romm_answer": (
                _session(answer) if isinstance(answer, dict) else {"body": _text(answer, 500)}
            ),
            "note": "RomM accepted the request; this does not mean the sync finished or "
            "succeeded. Check later with devices (last_sync), or romm_api_read "
            "get_sync_sessions_api_sync_sessions_get with query device_id.",
        }

    return Tool(device_sync, SYNC)
