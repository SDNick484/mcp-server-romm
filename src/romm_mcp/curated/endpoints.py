"""The RomM endpoints each curated tool uses: the manifest the drift check reads.

One entry per ``REGISTRY`` tool, one ``Endpoint`` per ``(method, path)`` it calls, with the query
parameters and JSON body properties it sends and the switches ``Catalog.requirements()`` gives that
endpoint. Keyed on method and path, never on operation IDs: FastAPI builds those from function
names (``add_roms_to_collection_api_collections__id__roms_post``), so a rename upstream changes
them without changing the API.

Two things read this file:

- ``tests/test_endpoint_manifest.py`` fails when a curated module calls a path that its tools do not
  declare here, when a tool has no entry, and when the recorded RomM document disagrees with an
  entry (a missing route, parameter, or body property, or different gates).
- ``scripts/check_romm_api.py`` makes the same comparison against the OpenAPI document of the
  latest RomM release (``.github/workflows/romm-drift.yml``).

``gates`` is what the generic ``romm_api_*`` path would demand for the endpoint. The curated tools
do not use ``Catalog`` (they have their own, narrower switches), but a change in upstream's
path-based gating is still a signal that RomM changed what the endpoint is, so it is pinned here.

Adding a curated tool, or a call to a new endpoint, means adding it here in the same commit.
"""

from __future__ import annotations

from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any

from ..catalog import Catalog


@dataclass(frozen=True)
class Endpoint:
    method: str  # upper case
    path: str  # the OpenAPI path template, as RomM serves it
    gates: tuple[str, ...]  # Catalog.requirements() for it, sorted
    params: frozenset[str] = frozenset()  # query parameters sent
    body: frozenset[str] = frozenset()  # JSON request body properties sent


def _e(
    method: str,
    path: str,
    gates: tuple[str, ...] = (),
    params: tuple[str, ...] = (),
    body: tuple[str, ...] = (),
) -> Endpoint:
    return Endpoint(method, path, gates, frozenset(params), frozenset(body))


# What ``RomMClient.search_roms`` sends, minus ``with_filter_values``, which RomM 5.5 removed.
# Only upstream's client still sends it.
_SEARCH = (
    "limit",
    "offset",
    "with_char_index",
    "with_rom_id_index",
    "with_files",
    "with_total",
    "order_by",
    "order_dir",
    "search_term",
)

# What sync.py's game lookup sends: no sort order, no platform filter.
_SYNC_SEARCH = tuple(p for p in _SEARCH if p not in ("order_by", "order_dir"))

_COLLECTIONS = (
    _e("GET", "/api/collections"),
    _e("GET", "/api/collections/{id}"),
    _e("GET", "/api/users/me"),
    _e("GET", "/api/roms", params=(*_SEARCH, "platform_ids")),
)

MANIFEST: dict[str, tuple[Endpoint, ...]] = {
    # Collections (#8)
    "collection_add_games": (
        *_COLLECTIONS,
        _e("POST", "/api/collections/{id}/roms", ("writes",), body=("rom_ids",)),
    ),
    "collection_remove_games": (
        *_COLLECTIONS,
        _e("DELETE", "/api/collections/{id}/roms", ("writes",), body=("rom_ids",)),
    ),
    "collections_for_user": (
        _e("GET", "/api/collections"),
        _e("GET", "/api/collections/smart"),
        _e("GET", "/api/collections/virtual", params=("type",)),
        _e("GET", "/api/users/me"),
    ),
    "collection_games": (
        _e("GET", "/api/collections"),
        _e("GET", "/api/collections/smart"),
        _e("GET", "/api/collections/virtual", params=("type",)),
        _e(
            "GET",
            "/api/roms",
            params=(
                "limit",
                "offset",
                "with_char_index",
                "with_rom_id_index",
                "with_files",
                "with_total",
                "order_by",
                "order_dir",
                "collection_id",
                "smart_collection_id",
                "virtual_collection_id",
            ),
        ),
    ),
    # Scan and task status (#9)
    "scan_platform": (
        _e("GET", "/api/heartbeat"),
        _e("GET", "/api/platforms"),
        _e("GET", "/api/platforms/filesystem"),
        _e(
            "POST",
            "/api/tasks/scan",
            ("destructive", "files", "tasks", "writes"),
            body=("type", "platforms"),
        ),
    ),
    "task_status": (_e("GET", "/api/tasks/{task_id}", ("tasks",)),),
    # Library health (#10)
    "library_health": (
        _e(
            "GET",
            "/api/roms",
            params=(
                "with_total",
                "with_char_index",
                "matched",
                "missing",
                "platform_ids",
                "limit",
                "order_by",
                "order_dir",
            ),
        ),
        _e("GET", "/api/platforms"),
        _e("GET", "/api/platforms/filesystem"),
        _e("GET", "/api/platforms/supported"),
        _e("GET", "/api/firmware", params=("missing",)),
    ),
    # Devices and saves (#11)
    "devices": (
        _e("GET", "/api/devices"),
        _e("GET", "/api/devices/online"),
        _e("GET", "/api/sync/sessions", params=("device_id", "limit", "offset")),
    ),
    "save_status": (
        _e("GET", "/api/devices"),
        _e("GET", "/api/saves", params=("rom_id",)),
        _e("GET", "/api/roms/{id}/simple"),
        _e("GET", "/api/roms", params=_SYNC_SEARCH),
    ),
    "device_sync": (
        _e("GET", "/api/devices"),
        _e("GET", "/api/devices/{device_id}"),
        _e("POST", "/api/sync/devices/{device_id}/push-pull", ("tasks", "writes")),
    ),
    # Play history (#40)
    "play_history": (
        _e(
            "GET",
            "/api/play-sessions",
            params=("rom_id", "device_id", "start_after", "end_before", "limit", "offset"),
        ),
        _e("GET", "/api/devices"),
        _e("GET", "/api/heartbeat"),
        _e("GET", "/api/roms", params=(*_SYNC_SEARCH, "rom_ids")),
        _e("GET", "/api/roms/{id}/simple"),
    ),
    # Filtered browsing (#41)
    "library_filters": (
        _e("GET", "/api/roms/filter-values", params=("platform_ids", "search_term")),
        _e("GET", "/api/platforms"),
    ),
    "find_games": (
        _e(
            "GET",
            "/api/roms",
            params=(
                "limit",
                "offset",
                "with_total",
                "with_char_index",
                "with_rom_id_index",
                "with_files",
                "with_provider_metadata",
                "order_by",
                "order_dir",
                "search_term",
                "platform_ids",
                "platforms_logic",
                "genres",
                "genres_logic",
                "regions",
                "regions_logic",
                "languages",
                "languages_logic",
                "player_counts",
                "player_counts_logic",
                "tags",
                "tags_logic",
                "favorite",
                "playable",
                "last_played",
                "has_saves",
                "release_year_min",
                "release_year_max",
            ),
        ),
        _e("GET", "/api/platforms"),
    ),
}


def _body_properties(document: dict[str, Any], spec: dict[str, Any]) -> set[str]:
    """Property names of the JSON request body, following local references and ``allOf``."""

    def walk(schema: dict[str, Any], seen: frozenset[str] = frozenset()) -> set[str]:
        ref = schema.get("$ref")
        if isinstance(ref, str) and ref.startswith("#/") and ref not in seen:
            node: Any = document
            for part in ref[2:].split("/"):
                node = node[part]
            return walk(node, seen | {ref})
        names = set(schema.get("properties", {}))
        for part in schema.get("allOf", []):
            names |= walk(part, seen)
        return names

    media = spec.get("requestBody", {}).get("content", {}).get("application/json", {})
    return walk(media.get("schema", {}))


def problems(document: dict[str, Any], manifest: dict[str, tuple[Endpoint, ...]]) -> list[str]:
    """What in ``manifest`` the OpenAPI ``document`` no longer says, one line each; empty is clean.

    Checks, per tool and endpoint: the ``(method, path)`` exists; every declared query parameter and
    body property exists; and ``Catalog.requirements()`` still gives the declared gates.
    """
    try:
        catalog = Catalog(document, SimpleNamespace())  # type: ignore[no-untyped-call]
    except Exception as exc:  # a document the catalog refuses is itself the finding
        return [f"the catalog refuses this document: {exc}"]
    ops = {(op.method.upper(), op.path): op for op in catalog.operations.values()}
    found: list[str] = []
    for tool, endpoints in manifest.items():
        for ep in endpoints:
            where = f"{tool}: {ep.method} {ep.path}"
            op = ops.get((ep.method, ep.path))
            if op is None:
                found.append(f"{where} no longer exists")
                continue
            have = {p.get("name") for p in op.spec.get("parameters", []) if p.get("in") == "query"}
            if gone := sorted(ep.params - have):
                found.append(f"{where} lost query parameter(s) {', '.join(gone)}")
            if ep.body and (gone := sorted(ep.body - _body_properties(document, op.spec))):
                found.append(f"{where} lost request body propert(ies) {', '.join(gone)}")
            gates = tuple(catalog.requirements(op))  # type: ignore[no-untyped-call]
            if gates != ep.gates:
                found.append(
                    f"{where} now needs {list(gates)} from Catalog.requirements(), not {list(ep.gates)}"
                )
    return found
