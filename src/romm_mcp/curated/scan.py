"""``scan_platform`` and ``task_status``: quick-scan one platform and follow the job (plan Task 9).

``ROMM_ALLOW_SCAN`` is deliberately narrower than the generic scan route's four gates (``writes``,
``tasks``, ``files``, ``destructive``), because this tool cannot do what those gates guard against:

- the scan type is the constant ``QUICK``; no argument selects another (RomM's ``complete``,
  ``hashes``, ``update``, ``unmatched``, and ``new_platforms`` scans are unreachable here);
- the request body is built by ``scan_body`` from one resolved platform ID, and it refuses to build
  one without exactly one ID, because RomM treats an empty ``platforms`` list as the whole library.

It uses ``POST /api/tasks/scan`` (RomM 5.4 and later, scope ``tasks.run``), not the Socket.IO
``scan`` event, so it needs no session cookie and no ``ROMM_ALLOW_REALTIME``.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Annotated, Any
from urllib.parse import quote

from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from ..remote import tier
from . import Context, Tool

if TYPE_CHECKING:
    from ..client import RomMClient

QUICK = "quick"  # the only scan type this module can send
MIN_VERSION = (5, 4)  # POST /api/tasks/scan first appears in RomM 5.4
JOB_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}")
# GET /api/tasks/{task_id} shares its path with these fixed routes. "status" is the list-all GET
# that upstream classes as state-changing, so a job ID spelled like one is never sent.
RESERVED = {"status", "scan", "run"}


async def call(client: RomMClient, method: str, path: str, **kwargs: Any) -> Any:
    """``RomMClient.request``, typed (upstream's client module is not annotated)."""
    return await client.request(method, path, **kwargs)  # type: ignore[no-untyped-call]


def scan_body(platform_id: int) -> dict[str, object]:
    """The one request body this module sends: a quick scan of one platform."""
    if isinstance(platform_id, bool) or not isinstance(platform_id, int) or platform_id < 1:
        raise ToolError("A scan needs exactly one platform ID.")
    return {"type": QUICK, "platforms": [platform_id]}


def version_of(heartbeat: Any) -> tuple[int, ...] | None:
    system = heartbeat.get("SYSTEM") if isinstance(heartbeat, dict) else None
    text = system.get("VERSION") if isinstance(system, dict) else None
    match = re.match(r"v?(\d+)\.(\d+)", text) if isinstance(text, str) else None
    return (int(match[1]), int(match[2])) if match else None


def names(platform: dict[str, Any]) -> set[str]:
    keys = ("name", "display_name", "custom_name", "slug", "fs_slug")
    return {str(platform[k]).casefold() for k in keys if platform.get(k)}


def matches(platforms: list[Any], wanted: str) -> list[dict[str, Any]]:
    """Platforms whose ID equals ``wanted`` (digits only) or one of whose names matches exactly."""
    wanted = wanted.strip()
    found = []
    for item in platforms:
        if not isinstance(item, dict):
            continue
        if (wanted.isdigit() and item.get("id") == int(wanted)) or wanted.casefold() in names(item):
            found.append(item)
    return found


def label(platform: dict[str, Any]) -> str:
    return f"{platform.get('display_name') or platform.get('name')} (id {platform.get('id')})"


def stats(meta: Any) -> dict[str, Any] | None:
    raw = meta.get("scan_stats") if isinstance(meta, dict) else None
    if not isinstance(raw, dict):
        return None
    return {k: v for k, v in raw.items() if isinstance(v, int) and not isinstance(v, bool)}


def summary(task: Any) -> dict[str, Any]:
    """The bounded view of a RomM task: identity, status, times, and (scans) the counters."""
    if not isinstance(task, dict):
        raise ToolError("RomM returned an unexpected task shape.")
    keys = ("task_id", "task_name", "task_type", "status", "created_at", "started_at", "ended_at")
    out = {k: task[k] for k in keys if task.get(k) is not None}
    if (counters := stats(task.get("meta"))) is not None:
        out["scan_stats"] = counters
    return out


def scan_platform(ctx: Context) -> Tool:
    @tier("everyday")
    async def scan_platform(
        platform: Annotated[str, Field(min_length=1, max_length=100)],
    ) -> dict[str, object]:
        """Quick-scan one platform for new files; give its ID or exact name or slug.

        Queues RomM's quick scan, which looks for new and changed files, and returns the job ID:
        follow it with task_status. The scan type and the single platform are fixed: no argument
        starts a full, complete, or hash rescan, or a scan of the whole library. Refuses unless the
        platform resolves to exactly one, and on RomM older than 5.4. Needs ROMM_ALLOW_SCAN=true.
        """
        client = ctx.client
        version = version_of(await call(client, "GET", "heartbeat"))
        if version is None or version < MIN_VERSION:
            raise ToolError("scan_platform needs RomM 5.4 or later (POST /api/tasks/scan).")
        found = matches(await call(client, "GET", "platforms"), platform)
        if len(found) > 1:
            options = "; ".join(label(item) for item in found[:10])
            raise ToolError(f"{platform!r} matches {len(found)} platforms: {options}. Use an ID.")
        if not found:
            folders = matches(await call(client, "GET", "platforms/filesystem"), platform)
            hint = (
                " A folder with that name exists on disk but RomM has no platform for it yet;"
                " scan_platform only scans a platform RomM already has."
                if folders
                else " Use list_platforms to find the ID."
            )
            raise ToolError(f"No platform matches {platform!r}.{hint}")
        body = scan_body(found[0]["id"])
        try:
            task = await call(client, "POST", "tasks/scan", json=body)
        except ToolError as error:
            if "HTTP 409" in str(error):
                raise ToolError(
                    "A scan is already queued or running; wait for it to end."
                ) from None
            if "HTTP 503" in str(error):
                raise ToolError("RomM has no scan worker running to take the job.") from None
            raise
        return {"platform": label(found[0]), "scan_type": QUICK, "task": summary(task)}

    return Tool(
        scan_platform,
        ToolAnnotations(
            read_only_hint=False,
            destructive_hint=False,
            idempotent_hint=False,
            open_world_hint=False,
        ),
    )


def task_status(ctx: Context) -> Tool:
    @tier("read")
    async def task_status(
        task_id: Annotated[str, Field(min_length=1, max_length=128)],
    ) -> dict[str, object]:
        """Read one RomM task by its job ID (from scan_platform): status, times, scan counters.

        Read only: it calls GET /api/tasks/{task_id}. There is no list-everything form, because
        upstream classes GET /api/tasks/status as state-changing and this tool never calls it.
        Needs ROMM_ALLOW_SCAN=true, like scan_platform, whose jobs it follows.
        """
        if not JOB_ID.fullmatch(task_id) or task_id.casefold() in RESERVED:
            raise ToolError("task_id is the job ID that scan_platform returned.")
        task = await call(ctx.client, "GET", f"tasks/{quote(task_id, safe='')}")
        return summary(task)

    return Tool(
        task_status,
        ToolAnnotations(read_only_hint=True, destructive_hint=False, open_world_hint=False),
    )
