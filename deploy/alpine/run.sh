#!/bin/sh
# What the OpenRC service runs (as user mcp-romm). Loads the environment file, then replaces
# itself with the server, so supervise-daemon watches the server process itself. With no
# arguments it's `serve --http`; any arguments replace that (`run.sh --version`).
# Run it by hand to see exactly what the service does:
#   su -s /bin/sh mcp-romm -c /opt/mcp-server-romm/run.sh
set -eu
ENV_FILE="${MCP_ROMM_ENV:-/etc/mcp-server-romm/env}"
if [ -r "$ENV_FILE" ]; then
	set -a  # export every variable the file sets
	# shellcheck disable=SC1090
	. "$ENV_FILE"
	set +a
fi
# The venv beside this script: /opt/mcp-server-romm/venv after install.sh, or the release's own
# under ha-deploy's release mode, where this is /opt/mcp-server-romm/current/run.sh (a link to the
# running release, hence readlink). `python -m`, not the venv's mcp-server-romm script: that
# script names the interpreter by the path the venv was built at, and a release is built in one
# place and run from another.
here=$(dirname "$(readlink -f "$0")")
BIN="$here/venv/bin/python"
if [ "$#" -gt 0 ]; then
	exec "$BIN" -m romm_mcp "$@"
fi
# MCP_SERVE_ARGS is split into words on purpose
# shellcheck disable=SC2086
exec "$BIN" -m romm_mcp serve --http ${MCP_SERVE_ARGS:-}
