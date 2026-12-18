"""The endpoint manifest (``romm_mcp.curated.endpoints``) against the code and the recorded RomM.

Three guarantees, none needing a network:

- every curated tool has a manifest entry, and every curated module's literal RomM request
  (``client.request("GET", "devices")``, ``_call(ctx, "GET", f"roms/{game}/simple")``, ...) is an
  endpoint some tool of that module declares, so a new call cannot ship undeclared;
- the manifest still holds against the full RomM 5.5.2 document: each ``(method, path)`` exists with
  the query parameters and body properties declared, and ``Catalog.requirements()`` gives the
  declared gates (so a change to upstream's path-based gating fails here, not only a removed route);
- the comparison itself notices each kind of drift, so a clean result means something. The weekly
  and pull-request job (``.github/workflows/romm-drift.yml``) runs the same comparison against the
  latest release's document.

The call scan reads source with ``ast``, so it sees literal paths only. Requests made through a
``RomMClient`` method (``search_roms``, ``update_collection_roms``) are declared by hand from that
method's code; the drift check still verifies those declarations against RomM.
"""

import ast
import copy
import importlib
import re
from pathlib import Path

import pytest

from romm_mcp.curated import REGISTRY
from romm_mcp.curated.endpoints import MANIFEST, Endpoint, problems
from romm_schema import load_document

METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE"}
# Calls that send a request: bare helpers (``_call(ctx, "GET", path)``, ``get(client, path)``, the
# ``call`` helper of scan.py) and the client's ``.request``. A ``.get(...)`` is a dict lookup.
HELPERS = {"call", "_call", "get", "_get"}


def template(path: str) -> str:
    """``/api/roms/{id}/simple`` and ``roms/{game}/simple`` compare equal: ``roms/{}/simple``."""
    return re.sub(r"\{[^}]*\}", "{}", path.removeprefix("/api/").lstrip("/"))


def requests_in(source: str) -> set[tuple[str, str]]:
    """The literal ``(method, path template)`` pairs a module's request calls make."""
    found: set[tuple[str, str]] = set()
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if not (
            (isinstance(func, ast.Name) and func.id in HELPERS)
            or (isinstance(func, ast.Attribute) and func.attr == "request")
        ):
            continue
        method, path = "GET", None
        for arg in node.args:
            if isinstance(arg, ast.Constant) and arg.value in METHODS:
                method = str(arg.value)
            elif path is None and isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                path = arg.value
            elif path is None and isinstance(arg, ast.JoinedStr):
                path = "".join(
                    str(part.value) if isinstance(part, ast.Constant) else "{}"
                    for part in arg.values
                )
        if path is not None:
            found.add((method, template(path)))
    return found


def declared(module: str) -> set[tuple[str, str]]:
    return {
        (ep.method, template(ep.path))
        for entry in REGISTRY
        if entry.module == module
        for ep in MANIFEST[entry.name]
    }


def source_of(module: str) -> str:
    imported = importlib.import_module(f"romm_mcp.curated.{module}")
    assert imported.__file__ is not None
    return Path(imported.__file__).read_text()


MODULES = sorted({entry.module for entry in REGISTRY})


def test_every_curated_tool_has_a_manifest_entry_and_nothing_else_does():
    assert list(MANIFEST) == [entry.name for entry in REGISTRY]
    assert all(MANIFEST[name] for name in MANIFEST)


def test_entries_are_well_formed():
    for name, endpoints in MANIFEST.items():
        keys = [(ep.method, ep.path) for ep in endpoints]
        assert len(keys) == len(set(keys)), f"{name} declares an endpoint twice"
        for ep in endpoints:
            assert ep.method in METHODS and ep.path.startswith("/api/"), (name, ep)
            assert list(ep.gates) == sorted(ep.gates), (name, ep)


@pytest.mark.parametrize("module", MODULES)
def test_a_module_calls_only_endpoints_its_tools_declare(module):
    used = requests_in(source_of(module))
    assert used, f"the scan found no request in curated/{module}.py: has the call style changed?"
    undeclared = used - declared(module)
    assert not undeclared, (
        f"curated/{module}.py calls {sorted(undeclared)}, which none of its tools declares in "
        "src/romm_mcp/curated/endpoints.py: add the endpoint (method, path, params, body, gates)"
    )


def test_the_scan_sees_an_undeclared_call():
    source = (
        "async def tool(client, ctx, game):\n"
        '    await client.request("POST", "tasks/scan", json={})\n'
        '    await _call(ctx, "GET", f"roms/{game}/simple")\n'
        '    await get(client, "platforms")\n'
        '    row.get("platforms")\n'  # a dict lookup, not a request
    )
    assert requests_in(source) == {
        ("POST", "tasks/scan"),
        ("GET", "roms/{}/simple"),
        ("GET", "platforms"),
    }


# --- the manifest against the recorded document ---------------------------------------------------


@pytest.fixture
def document():
    return copy.deepcopy(load_document())


def test_the_manifest_holds_against_the_recorded_552_document():
    assert problems(load_document(), MANIFEST) == []


def test_a_removed_route_is_drift(document):
    del document["paths"]["/api/devices/online"]
    assert problems(document, MANIFEST) == ["devices: GET /api/devices/online no longer exists"]


def test_a_removed_query_parameter_is_drift(document):
    get = document["paths"]["/api/sync/sessions"]["get"]
    get["parameters"] = [p for p in get["parameters"] if p["name"] != "device_id"]
    assert problems(document, MANIFEST) == [
        "devices: GET /api/sync/sessions lost query parameter(s) device_id"
    ]


def test_a_removed_body_property_is_drift(document):
    schema = document["components"]["schemas"]["CollectionRomsPayload"]
    del schema["properties"]["rom_ids"]
    found = problems(document, MANIFEST)
    assert found == [
        "collection_add_games: POST /api/collections/{id}/roms lost request body propert(ies) rom_ids",
        "collection_remove_games: DELETE /api/collections/{id}/roms lost request body propert(ies) rom_ids",
    ]


def test_a_changed_operation_id_is_not_drift(document):
    # The manifest is keyed on (method, path): FastAPI renames operation IDs with its functions.
    document["paths"]["/api/devices"]["get"]["operationId"] = "list_all_devices_renamed"
    assert problems(document, MANIFEST) == []


def test_a_change_in_the_catalogs_gating_is_drift(document, monkeypatch):
    from romm_mcp.catalog import Catalog

    real = Catalog.requirements

    def requirements(self, op, query=None):  # upstream's gating, as if it started to gate this
        gates = real(self, op, query)
        return sorted({*gates, "admin"}) if op.path == "/api/platforms/supported" else gates

    monkeypatch.setattr(Catalog, "requirements", requirements)
    assert problems(document, MANIFEST) == [
        "library_health: GET /api/platforms/supported now needs ['admin'] from "
        "Catalog.requirements(), not []"
    ]


def test_a_document_the_catalog_refuses_is_drift(document):
    document["paths"]["/api/%2e%2e/x"] = {"get": {}}
    [line] = problems(document, MANIFEST)
    assert line.startswith("the catalog refuses this document")


def test_problems_checks_the_manifest_it_is_given(document):
    extra = {"made_up": (Endpoint("GET", "/api/nope", ()),)}
    assert problems(document, extra) == ["made_up: GET /api/nope no longer exists"]
