"""Curated tools: task-shaped tools, listed after upstream's compact tools and before the generic
``romm_api_*`` ones. ``REGISTRY`` below is the one place they are registered.

How a curated tool registers
----------------------------
1. In its module, ``src/romm_mcp/curated/<module>.py``, write a factory named after the tool. It
   takes a ``Context`` and returns a ``Tool``: the tool function, with ``@tier`` directly on it, and
   its MCP annotations. The function's docstring is the tool's description.
2. Add one ``Curated(<tool name>, <module>, <switch>)`` line to ``REGISTRY``, under its issue's
   heading. ``switch`` is the one ``Settings`` field the tool needs (``"allow_scan"``), or ``None``
   for a tool that needs none.
3. Add its line to ``CURATED`` in ``tests/test_tool_names.py``, a row to the README's tool table,
   a CHANGELOG bullet, and its endpoints to ``MANIFEST`` in ``endpoints.py`` (a test fails on a
   call that is not declared there). Nothing else: the server and the tool-list tests read this registry.

For example, ``curated/scan.py``::

    from mcp.types import ToolAnnotations

    from ..remote import tier
    from . import Context, Tool

    def scan_platform(ctx: Context) -> Tool:
        @tier("everyday")
        async def scan_platform(platform_id: int) -> dict[str, object]:
            \"\"\"Quick-scan one platform for new files.\"\"\"
            client = ctx.client  # refuses unless ROMM_ALLOW_SCAN=true
            return await client.request("POST", "tasks/scan", json={...})

        return Tool(scan_platform, ToolAnnotations(read_only_hint=False, ...))

and its line in ``REGISTRY``::

    Curated("scan_platform", "scan", "allow_scan"),

What the server enforces
------------------------
- A tool whose switch is off is not registered: it is absent from ``list_tools``, as upstream does
  for its write tools. ``Context.client`` and ``Context.settings`` check the switch again on every
  call, so a tool refuses at call time too. Reach RomM only through ``ctx.client``.
- The narrow switches, ``allow_scan`` and ``allow_sync``, are read here and nowhere else: never in
  ``Catalog.requirements()`` or ``sockets.py``, so they cannot unlock a generic operation or a socket
  event (``tests/test_switches.py``). Give each one only to the tool it was made for.
- Order: upstream's compact tools (``search_roms`` and the rest, curated in spirit) list first,
  then these in ``REGISTRY`` order, then the generic tools.
- ``confirm=true`` guards the destructive generic operations (``romm_api_write``, the socket
  ``scan``). No curated tool planned so far is destructive (docs/UPSTREAM-AUDIT.md, #6); one that
  is takes ``confirm: bool = False`` and refuses without it, the way ``romm_api_write`` does.
"""

from __future__ import annotations

import importlib
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

if TYPE_CHECKING:
    from mcp.server import MCPServer

    from ..client import RomMClient
    from ..server import Settings


@dataclass(frozen=True)
class Curated:
    """One registry line: the tool's name, its module under ``romm_mcp.curated``, its switch."""

    name: str
    module: str
    switch: str | None

    def __post_init__(self) -> None:
        if not self.name.isidentifier() or not self.module.isidentifier():
            raise ValueError(f"{self.name!r}: the tool name and module must be identifiers")
        if self.switch is not None and not self.switch.startswith("allow_"):
            raise ValueError(f"{self.name}: a switch is a Settings field, allow_<name>")

    def enabled(self, settings: Settings) -> bool:
        if self.switch is None:
            return True
        value = getattr(settings, self.switch, None)
        if not isinstance(value, bool):  # a misspelt switch fails startup instead of hiding a tool
            raise ValueError(f"{self.name}: {self.switch} is not a Settings switch")
        return value


REGISTRY: tuple[Curated, ...] = (
    # Collections (#8)
    Curated("collection_add_games", "collections", "allow_writes"),
    Curated("collection_remove_games", "collections", "allow_writes"),
    Curated("collections_for_user", "collections", None),
    Curated("collection_games", "collections", None),
    # Scan and task status (#9)
    Curated("scan_platform", "scan", "allow_scan"),
    Curated("task_status", "scan", "allow_scan"),
    # Library health (#10)
    Curated("library_health", "health", None),
    # Devices and saves (#11)
    Curated("devices", "sync", None),
    Curated("save_status", "sync", None),
    Curated("device_sync", "sync", "allow_sync"),
    # Play history (#40)
    Curated("play_history", "play", None),
    # Filtered browsing (#41)
    Curated("library_filters", "browse", None),
    Curated("find_games", "browse", None),
)


@dataclass(frozen=True)
class Tool:
    """What a factory returns: the tool function (``@tier`` on it) and its MCP annotations."""

    fn: Callable[..., Awaitable[Any]]
    annotations: ToolAnnotations


class Context:
    """What a curated tool may use, bound to its registry entry. Every access checks its switch."""

    def __init__(self, entry: Curated, settings: Settings, holder: Mapping[str, Any]) -> None:
        self._entry = entry
        self._settings = settings
        self._holder = holder  # filled by the server's lifespan, after registration

    def require(self) -> None:
        """Refuse unless the entry's switch is on (read now, not when the tool was registered)."""
        if not self._entry.enabled(self._settings):
            switch = "ROMM_" + (self._entry.switch or "").upper()
            raise ToolError(f"Set {switch}=true to enable {self._entry.name}.")

    @property
    def settings(self) -> Settings:
        self.require()
        return self._settings

    @property
    def client(self) -> RomMClient:
        """The server's RomM client (fixed routes, the configured token)."""
        self.require()
        client = self._holder.get("client")
        if client is None:
            raise ToolError("The server has not started its RomM client.")
        return client  # type: ignore[no-any-return]


def enabled(settings: Settings, registry: Sequence[Curated] | None = None) -> list[Curated]:
    """The entries whose switch is on, in registry order."""
    return [
        entry for entry in (REGISTRY if registry is None else registry) if entry.enabled(settings)
    ]


def register(
    mcp: MCPServer,
    settings: Settings,
    holder: Mapping[str, Any],
    registry: Sequence[Curated] | None = None,
) -> list[str]:
    """Add every enabled curated tool to ``mcp``, in registry order; return their names."""
    names = []
    for entry in enabled(settings, registry):
        factory = getattr(importlib.import_module(f"{__name__}.{entry.module}"), entry.name)
        tool = factory(Context(entry, settings, holder))
        mcp.add_tool(tool.fn, name=entry.name, annotations=tool.annotations)
        names.append(entry.name)
    return names
