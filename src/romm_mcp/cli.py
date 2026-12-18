"""mcp-server-romm: an MCP server for a self-hosted RomM library.

Commands:
  serve      run the MCP server (the default): stdio, or --http for Streamable HTTP on
             127.0.0.1:8719/romm/mcp, behind Cloudflare Access when published (shared remote.py)
"""

from __future__ import annotations

import argparse
import sys

from . import __version__

PROG = "mcp-server-romm"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=PROG,
        description=(__doc__ or "").split("\n\n")[0],
        epilog=f"`{PROG} serve --help` lists the server's options. "
        "With no command, the arguments go to serve.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="cmd", metavar="COMMAND")
    sub.add_parser(
        "serve", help="run the MCP server: stdio (the default) or --http", add_help=False
    )
    return parser


def main(argv: list[str] | None = None) -> None:
    args = list(sys.argv[1:] if argv is None else argv)
    if args[:1] == ["serve"]:
        args = args[1:]
    elif args and (args[0] in ("-h", "--help", "--version") or not args[0].startswith("-")):
        # Prints the help or the version, or refuses an unknown command; either way it exits.
        build_parser().parse_args(args)
    from .server import main as serve  # imported late: --version and --help don't need the server

    serve(args, prog=f"{PROG} serve")
