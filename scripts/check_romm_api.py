#!/usr/bin/env python3
"""Check the endpoints the curated tools use against a RomM OpenAPI document.

    uv run python scripts/check_romm_api.py --schema openapi.json [--report report.md]

``--schema`` is the document of the RomM release to check, as ``GET /openapi.json`` returns it
(``.github/workflows/romm-drift.yml`` starts that release's container to get it; the recipe is in
``tests/fixtures/README.md``). This script reads a file and never touches the network, so it is
deterministic: the same document always gives the same answer.

What it compares is ``romm_mcp.curated.endpoints.MANIFEST``: for each curated tool, every
``(method, path)`` it calls must exist, with the query parameters and request body properties it
sends, and ``Catalog.requirements()`` must still give the switches the manifest records.

Exit status: 0 no drift, 1 drift (the report says what), 2 the document could not be read.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from romm_mcp.curated.endpoints import MANIFEST, problems

CLEAN, DRIFT, UNREADABLE = 0, 1, 2
TESTED = Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "romm-5.5.2-openapi.json"


def report(version: str, found: list[str]) -> str:
    endpoints = sum(len(v) for v in MANIFEST.values())
    head = f"RomM {version}: {len(MANIFEST)} curated tools, {endpoints} endpoint declarations. "
    if not found:
        return head + "No drift.\n"
    lines = [head + f"{len(found)} drifted:", ""]
    lines += [f"- {line}" for line in found]
    lines += [
        "",
        "Each line is a curated tool whose endpoint no longer matches `src/romm_mcp/curated/endpoints.py`.",
        "Fix the tool and the manifest together, then record the new release's document "
        "(`tests/fixtures/README.md`).",
    ]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--schema", type=Path, default=TESTED, help="OpenAPI document (JSON)")
    parser.add_argument("--report", type=Path, help="also write the report here (Markdown)")
    args = parser.parse_args(argv)
    try:
        document = json.loads(args.schema.read_text())
        version = str(document["info"]["version"])
        document["paths"]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"cannot read an OpenAPI document from {args.schema}: {exc}", file=sys.stderr)
        return UNREADABLE
    found = problems(document, MANIFEST)
    text = report(version, found)
    print(text, end="")
    if args.report:
        args.report.write_text(text)
    return DRIFT if found else CLEAN


if __name__ == "__main__":
    sys.exit(main())
