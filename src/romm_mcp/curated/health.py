"""``library_health``: one read-only report of what needs attention in the library.

Three sections, each bounded (a capped list, its true count, and a ``truncated`` flag, like
``models.page``): ROMs RomM could not identify, platform folders on disk that RomM has not bound
to a platform, and firmware. It needs no switch. It never reads ``GET /api/config`` (upstream gates
that behind ``ROMM_ALLOW_ADMIN``) and never writes: the ``config.yml`` binding it suggests for a
folder is text for the owner to add, not a call to ``POST /api/config/system/platforms``.
"""

from __future__ import annotations

import asyncio
import json
import re
from typing import Any

from mcp.types import ToolAnnotations

from ..remote import tier
from . import Context, Tool


def short(value: Any, limit: int = 200) -> str:
    """Like ``models.short`` (upstream's, untyped): bound text that came from RomM."""
    return str(value or "")[:limit]


MAX_PLATFORMS = 50  # per-platform count calls: one per platform with ROMs, at most this many
MAX_LIMIT = 100

FIRMWARE_CAVEAT = (
    "RomM 5.5 does not list the firmware a platform requires. 'missing_from_disk' are firmware "
    "records whose file is gone; 'no_firmware_added' are platforms with no firmware record, which "
    "is normal for platforms that need none."
)


async def get(client: Any, path: str, **kwargs: Any) -> Any:
    return await client.request("GET", path, **kwargs)


def _bound(items: list[Any], total: int, limit: int) -> dict[str, Any]:
    return {"total": total, "items": items[:limit], "truncated": total > min(len(items), limit)}


def _folder_name(entry: Any) -> str:
    if isinstance(entry, dict):
        return short(entry.get("fs_slug") or entry.get("slug") or entry.get("name"))
    return short(entry)


def _supported_slug(entry: dict[str, Any]) -> str:
    return short(entry.get("slug") or entry.get("fs_slug"))


# What may stand in config.yml unquoted: letters, digits, and a few plain separators, starting with
# a letter or digit. Anything else is written as a double-quoted scalar.
PLAIN_YAML = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9 ._+()-]*[A-Za-z0-9._+()-])?")


def yaml_scalar(text: str) -> str:
    """``text`` as one YAML scalar the owner can paste into config.yml as is.

    A folder name comes from the library's disk, so it is untrusted: a name holding a newline, a
    ``:`` or a ``#`` would otherwise add or change config.yml lines when the suggestion is pasted
    (docs/SECURITY-REVIEW.md, S5). A JSON string is also a valid YAML double-quoted scalar, with
    every control character escaped.
    """
    return text if PLAIN_YAML.fullmatch(text) else json.dumps(text, ensure_ascii=True)


def suggest_binding(folder: str, supported: list[dict[str, Any]]) -> dict[str, Any]:
    """The ``config.yml`` binding to add for ``folder``, from RomM's supported platforms."""
    key = folder.casefold()
    exact = [
        s
        for s in supported
        if key in {_supported_slug(s).casefold(), short(s.get("fs_slug")).casefold()}
    ]
    by_name = [
        s
        for s in supported
        if key in {short(s.get("name")).casefold(), short(s.get("display_name")).casefold()}
    ]
    if exact:
        slug = _supported_slug(exact[0])
        return {
            "folder": folder,
            "slug": slug,
            "binding": None,
            "advice": f"The folder name is already a supported slug ({slug}); a scan creates it.",
        }
    match = by_name[0] if len(by_name) == 1 else None
    if match is not None:
        slug = _supported_slug(match)
        return {
            "folder": folder,
            "slug": slug,
            "binding": f"system:\n  platforms:\n    {yaml_scalar(folder)}: {yaml_scalar(slug)}",
            "advice": "Add this to config.yml, then scan.",
        }
    near = sorted(
        {
            _supported_slug(s)
            for s in supported
            if key
            and (key in _supported_slug(s).casefold() or _supported_slug(s).casefold() in key)
        }
    )
    return {
        "folder": folder,
        "slug": None,
        "binding": None,
        "candidates": near[:5],
        "advice": "No supported platform matches by name; pick a slug from the candidates or "
        "from GET /api/platforms/supported, and bind it in config.yml under system.platforms.",
    }


def library_health(ctx: Context) -> Tool:
    @tier("read")
    async def library_health(limit: int = 20) -> dict[str, object]:
        """Report what needs attention in the library, read only: unidentified ROMs (counts per
        platform and a sample), platform folders on disk RomM has not matched to a platform (with
        the config.yml binding to add for each), firmware records missing from disk, and
        platforms with no firmware added. Lists are capped at limit (1 to 100) and carry their
        true total and a truncated flag. Starts no scan and changes nothing."""
        client = ctx.client
        limit = max(1, min(limit, MAX_LIMIT))

        async def roms(**params: Any) -> dict[str, Any]:
            base = {"with_total": True, "with_char_index": False, "with_filter_values": False}
            raw = await get(client, "roms", params=base | params)
            return raw if isinstance(raw, dict) else {}

        platforms = await get(client, "platforms")
        platforms = [p for p in platforms if isinstance(p, dict)]
        with_roms = [p for p in platforms if p.get("rom_count", 0) > 0]
        counted = with_roms[:MAX_PLATFORMS]

        sample, missing, *per_platform = await asyncio.gather(
            roms(matched=False, limit=limit, order_by="id", order_dir="asc"),
            roms(missing=True, limit=1),
            *(roms(matched=False, platform_ids=p["id"], limit=1) for p in counted),
        )
        counts = [
            {
                "platform_id": p["id"],
                "platform": short(p.get("display_name") or p.get("name")),
                "unidentified": int(raw.get("total") or 0),
                "rom_count": p.get("rom_count", 0),
            }
            for p, raw in zip(counted, per_platform, strict=True)
            if raw.get("total")
        ]
        counts.sort(key=lambda c: (-c["unidentified"], c["platform_id"]))
        unidentified: dict[str, Any] = {
            "total": int(sample.get("total") or 0),
            "missing_from_disk": int(missing.get("total") or 0),
            "per_platform": _bound(counts, len(counts), limit),
            "platforms_not_counted": max(0, len(with_roms) - len(counted)),
            "sample": [
                {
                    "id": r.get("id"),
                    "name": short(r.get("name") or r.get("fs_name")),
                    "platform_id": r.get("platform_id"),
                }
                for r in sample.get("items", [])[:limit]
            ],
        }
        unidentified["sample_truncated"] = unidentified["total"] > len(unidentified["sample"])

        folders = await get(client, "platforms/filesystem")
        supported = await get(client, "platforms/supported")
        supported = [s for s in supported if isinstance(s, dict)]
        names = sorted({n for n in map(_folder_name, folders) if n})
        suggestions = [suggest_binding(n, supported) for n in names]

        firmware = await get(client, "firmware", params={"missing": True})
        records = [
            {
                "id": f.get("id"),
                "platform_id": f.get("platform_id"),
                "file_name": short(f.get("file_name")),
            }
            for f in firmware
            if isinstance(f, dict)
        ]
        bare = [
            {"platform_id": p["id"], "platform": short(p.get("display_name") or p.get("name"))}
            for p in platforms
            if p.get("firmware_count", 0) == 0
        ]
        return {
            "unidentified_roms": unidentified,
            "unmatched_folders": {
                **_bound(suggestions, len(suggestions), limit),
                "note": "Folders on disk with no platform in RomM. Add a binding to config.yml "
                "(never written by this tool), then scan.",
            },
            "firmware": {
                "missing_from_disk": _bound(records, len(records), limit),
                "no_firmware_added": _bound(bare, len(bare), limit),
                "caveat": FIRMWARE_CAVEAT,
            },
        }

    return Tool(
        library_health,
        ToolAnnotations(
            title="Library health",
            read_only_hint=True,
            destructive_hint=False,
            idempotent_hint=True,
            open_world_hint=False,
        ),
    )
