"""Play history (#40): ``play_history``, a bounded read of RomM's play sessions.

RomM records a play session per user, game, and device (``GET /api/play-sessions``). The raw rows
carry IDs only, so this tool resolves the game and device the caller names, labels each row with the
game's and device's names, and totals the minutes for the page. It is a pure read: only ``GET``.

What it calls, and why
----------------------
- ``GET /api/play-sessions`` with ``rom_id``, ``device_id``, ``start_after``, ``end_before``,
  ``limit``, and ``offset``. RomM ignores ``limit`` whenever ``start_after`` or ``end_before`` is
  set and returns every match after ``offset`` (the 5.5.2 document says so), so the tool asks for
  one row more than the page, cuts the answer to the page itself, and reads that extra row as "there
  is more". A date window therefore never returns more than ``limit`` rows to the model, though RomM
  may send more (the client stops at 16 MiB).
- ``GET /api/devices``: resolves ``device`` (an ID or an exact name) and labels rows with device
  names. A token without ``devices.read`` cannot list devices; RomM still lets it read its own
  device's sessions, so the value is then sent as a device ID, and the answer says so.
- ``GET /api/roms`` and ``GET /api/roms/{id}/simple``: resolves ``game``, and names the games in
  the rows. RomM 5.5 loads exactly the ROMs named by ``rom_ids`` in one call; on an older RomM the
  tool falls back to one ``simple`` read per game, at most one page of them. ``GET /api/heartbeat``
  tells the two apart. Neither call sends ``with_filter_values``.

Helpers shared with ``sync.py`` (``_text``, ``_unexpected``, ``_list_devices``, ``_candidates``,
``_rom``) are imported as they are; ``_resolve_rom`` is not, because it still sends
``with_filter_values``, which this tool must not.

What the answer does not say
----------------------------
RomM does not document the order of the rows, so they stay in the order RomM gave them. A session
whose duration RomM leaves unset (``null``, such as one still open) counts as zero minutes and is
counted in ``sessions_without_duration``; its time is never worked out from the start and end.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import UTC, date, datetime, time
from typing import Annotated, Any

from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from ..models import Id, Limit, Offset
from ..remote import tier
from . import Context, Tool
from .scan import version_of
from .sync import _candidates, _list_devices, _rom, _text, _unexpected

MIN_ROM_IDS_VERSION = (5, 5)  # GET /api/roms?rom_ids= is in the recorded 5.5.2 document
ROM_SEARCH = 10  # candidates when a title matches several games
MAX_CANDIDATES = 10
NAME_LIMIT = 200  # RomM names are data: bounded in length

READ = ToolAnnotations(
    read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False
)

GameRef = Annotated[str, Field(min_length=1, max_length=200)] | Id
DeviceRef = Annotated[str, Field(min_length=1, max_length=200)]
Moment = Annotated[str, Field(min_length=1, max_length=40)]

_EXAMPLE = "for example 2026-01-31 or 2026-01-31T18:30:00Z"


async def _call(ctx: Context, method: str, path: str, **kwargs: Any) -> Any:
    """Every RomM request this tool makes. ``ctx.client`` refuses while a switch is off."""
    request: Callable[..., Awaitable[Any]] = ctx.client.request  # upstream's, untyped
    return await request(method, path, **kwargs)


def _moment(value: str, name: str, *, end_of_day: bool) -> datetime:
    """An ISO 8601 date or date-time, in UTC; anything else is refused, never guessed.

    A bare date is midnight UTC for ``since`` and the last instant of that day for ``until``
    (RomM's ``end_before`` is inclusive: "started at or before"). A time with no offset is UTC.
    """
    text = value.strip()
    try:
        day = date.fromisoformat(text)
    except ValueError:
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError:
            raise ToolError(
                f"{name} {text[:40]!r} is not an ISO 8601 date or date-time ({_EXAMPLE}). "
                "Nothing was read."
            ) from None
        return (parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)).astimezone(UTC)
    return datetime.combine(day, time.max if end_of_day else time.min, UTC)


def _window(since: str | None, until: str | None) -> dict[str, datetime]:
    found: dict[str, datetime] = {}
    if since is not None:
        found["start_after"] = _moment(since, "since", end_of_day=False)
    if until is not None:
        found["end_before"] = _moment(until, "until", end_of_day=True)
    if len(found) == 2 and found["start_after"] > found["end_before"]:
        raise ToolError("since is later than until, so no session can match. Nothing was read.")
    return found


def _resolve_device(rows: list[dict[str, Any]], device: str) -> dict[str, Any]:
    """Exact ID, else exact name (any case). A partial name is refused with the candidates."""
    wanted = device.strip()
    for row in rows:
        if str(row.get("id")) == wanted:
            return row
    folded = wanted.casefold()
    named = [row for row in rows if str(row.get("name") or "").strip().casefold() == folded]
    if len(named) == 1:
        return named[0]
    if named:
        raise ToolError(
            f"{len(named)} devices are named {wanted[:NAME_LIMIT]!r}; call again with one device "
            f"ID. Candidates: {_candidates(named)}"
        )
    partial = [row for row in rows if folded in str(row.get("name") or "").casefold()]
    hint = f" Did you mean one of these? {_candidates(partial)}" if partial else ""
    raise ToolError(
        f"No device has the ID or exact name {wanted[:NAME_LIMIT]!r}; nothing was read.{hint} "
        "Use devices to list them."
    )


async def _find_game(ctx: Context, game: str | int) -> dict[str, Any]:
    """A ROM ID is read back; a title is searched for, and an ambiguous one is refused."""
    if isinstance(game, int):
        return _rom(await _call(ctx, "GET", f"roms/{game}/simple"))
    params = {
        "search_term": game,
        "limit": ROM_SEARCH,
        "offset": 0,
        "with_char_index": False,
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
        raise ToolError(
            f"No game matches {game[:NAME_LIMIT]!r}. Try search_roms, then pass its ROM ID."
        )
    total = found.get("total") or len(roms)
    more = f" (showing {len(roms)} of {total})" if total > len(roms) else ""
    raise ToolError(
        f"{game[:NAME_LIMIT]!r} matches more than one game{more}; call again with game set to "
        f"one ROM ID. Candidates: {exact or roms}"
    )


async def _game_names(ctx: Context, rom_ids: list[int]) -> tuple[dict[int, dict[str, Any]], str]:
    """Name and platform per ROM ID, and a note when a name could not be found.

    RomM 5.5 and later: one ``GET /api/roms`` with ``rom_ids``. Earlier, or when the version is
    unknown: one ``simple`` read per game (``rom_ids`` is at most one page, so the loop is
    bounded), and a game RomM refuses is left unnamed rather than failing the answer.
    """
    names: dict[int, dict[str, Any]] = {}
    if not rom_ids:
        return names, ""
    try:
        version = version_of(await _call(ctx, "GET", "heartbeat"))
    except ToolError:
        version = None
    if version is not None and version >= MIN_ROM_IDS_VERSION:
        params = {
            "rom_ids": rom_ids,
            "limit": len(rom_ids),
            "offset": 0,
            "with_char_index": False,
            "with_rom_id_index": False,
            "with_files": False,
            "with_total": False,
        }
        page = await _call(ctx, "GET", "roms", params=params)
        wanted = set(rom_ids)
        for raw in page["items"]:
            if raw["id"] in wanted:
                names[raw["id"]] = _rom(raw)
    else:
        for rom_id in rom_ids:
            try:
                names[rom_id] = _rom(await _call(ctx, "GET", f"roms/{rom_id}/simple"))
            except ToolError:
                continue
    missing = len(rom_ids) - len(names)
    note = (
        f"{missing} game(s) could not be named (RomM did not return them: deleted, or not "
        "visible to this token); their rows show only the ROM ID."
        if missing
        else ""
    )
    return names, note


def _minutes(duration_ms: Any) -> float | None:
    if isinstance(duration_ms, bool) or not isinstance(duration_ms, int | float):
        return None
    return round(duration_ms / 60000, 1) if duration_ms >= 0 else None


def _refused(error: ToolError, device_given: bool) -> ToolError:
    """RomM's 403 and 404 on the sessions route, said in terms of what the caller can change."""
    text = str(error)
    if "HTTP 403" in text:
        return ToolError(
            "RomM refused to list play sessions (403). A token may read only its own device's "
            "sessions with roms.user.read; reading another device's, or all of them, needs "
            "devices.read. Pass device as this token's own device, or grant devices.read."
        )
    if "HTTP 404" in text:
        which = "the device or game" if device_given else "the play-sessions route"
        return ToolError(
            f"RomM answered 404 for {which}: it may not exist, or this RomM may be older than "
            "5.4, which has no play sessions. Use devices or search_roms to check the ID."
        )
    return error


def play_history(ctx: Context) -> Tool:
    @tier("read")
    async def play_history(
        game: GameRef | None = None,
        device: DeviceRef | None = None,
        since: Moment | None = None,
        until: Moment | None = None,
        limit: Limit = 20,
        offset: Offset = 0,
    ) -> dict[str, Any]:
        """What was played, on which device, and for how long, from RomM's play sessions for the
        token's user. game is a title or a ROM ID; device is a device ID or exact name; since and
        until are ISO 8601 dates or date-times (UTC unless an offset is given; a bare until date
        covers that day) and select sessions that started inside them. Returns up to limit rows
        (game, platform, device, start, end, minutes) and the page's total minutes, in minutes per
        game. When next_offset is present the totals cover only the rows returned. Reads only.
        """
        window = _window(since, until)  # refuse a bad date before any request
        try:
            try:
                devices = await _list_devices(ctx)
                names = {str(d["id"]): _text(d.get("name"), NAME_LIMIT) or None for d in devices}
                device_id = str(_resolve_device(devices, device)["id"]) if device else None
                device_note = ""
            except ToolError as error:
                if device is None:
                    names, device_id = {}, None
                    device_note = "Device names are not shown: RomM did not list devices."
                elif "No device" in str(error) or "devices are named" in str(error):
                    raise
                else:
                    # devices.read is missing: RomM still lets a token read its own device
                    names, device_id = {}, device.strip()
                    device_note = (
                        "RomM did not list devices (the token may lack devices.read), so device "
                        "was sent as a device ID, unchecked, and device names are not shown."
                    )
            rom = await _find_game(ctx, game) if game is not None else None
            params: dict[str, Any] = {"limit": limit + 1, "offset": offset}
            if rom is not None:
                params["rom_id"] = rom["id"]
            if device_id is not None:
                params["device_id"] = device_id
            for key, moment in window.items():
                params[key] = moment.isoformat()
            try:
                raw = await _call(ctx, "GET", "play-sessions", params=params)
            except ToolError as error:
                raise _refused(error, device_id is not None or rom is not None) from None
            if not isinstance(raw, list):
                raise _unexpected()
            more = len(raw) > limit
            page = raw[:limit]  # RomM ignores limit when start_after or end_before is set
            if rom is not None:
                games, game_note = {rom["id"]: rom}, ""
            else:
                ids = sorted({r["rom_id"] for r in page if isinstance(r.get("rom_id"), int)})
                games, game_note = await _game_names(ctx, ids)
            rows = []
            per_game: dict[int | None, dict[str, Any]] = {}
            total_ms = 0.0
            no_duration = 0
            for session in page:
                rom_id = session.get("rom_id")
                rom_id = rom_id if isinstance(rom_id, int) else None
                known = games.get(rom_id) if rom_id is not None else None
                device_ref = session.get("device_id")
                minutes = _minutes(session.get("duration_ms"))
                rows.append(
                    {
                        "session_id": session.get("id"),
                        "game_id": rom_id,
                        "game": known["name"] if known else None,
                        "platform": known["platform"] if known else None,
                        "device_id": device_ref,
                        "device": names.get(str(device_ref)) if device_ref is not None else None,
                        "start": session.get("start_time"),
                        "end": session.get("end_time"),
                        "minutes": minutes,
                    }
                )
                if minutes is None:
                    no_duration += 1
                else:
                    total_ms += session["duration_ms"]
                entry = per_game.setdefault(
                    rom_id,
                    {
                        "game_id": rom_id,
                        "game": known["name"] if known else None,
                        "sessions": 0,
                        "ms": 0.0,
                    },
                )
                entry["sessions"] += 1
                entry["ms"] += session["duration_ms"] if minutes is not None else 0
        except (KeyError, TypeError, AttributeError):
            raise _unexpected() from None
        by_game = sorted(
            (
                {
                    "game_id": e["game_id"],
                    "game": e["game"],
                    "sessions": e["sessions"],
                    "minutes": round(e["ms"] / 60000, 1),
                }
                for e in per_game.values()
            ),
            key=lambda e: (-e["minutes"], str(e["game"] or ""), e["game_id"] or 0),
        )
        notes = [n for n in (device_note, game_note) if n]
        if more:
            notes.append(
                f"The totals cover only the {len(rows)} rows returned, not every session in "
                f"range: call again with offset={offset + limit} for the next rows."
            )
        result: dict[str, Any] = {
            "sessions": rows,
            "count": len(rows),
            "offset": offset,
            "order": "as RomM returned them (RomM does not document the order)",
            "summary": {
                "scope": "the rows returned" + (" only" if more else ""),
                "total_minutes": round(total_ms / 60000, 1),
                "sessions_without_duration": no_duration,
                "minutes_by_game": by_game,
            },
        }
        if more:
            result["next_offset"] = offset + limit
        if window:
            result["window"] = {
                "since": window["start_after"].isoformat() if "start_after" in window else None,
                "until": window["end_before"].isoformat() if "end_before" in window else None,
                "note": "UTC; sessions are selected by when they started",
            }
        if notes:
            result["notes"] = notes
        return result

    return Tool(play_history, READ)
