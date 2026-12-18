#!/bin/sh
# Install mcp-server-romm as an OpenRC service on Alpine (e.g. a Proxmox LXC).
#
#   sh deploy/alpine/install.sh [SOURCE]      # SOURCE: a checkout dir or a pip spec
#
# Never asks a question, so it runs the same by hand, from a script, or in a container.
#
# Layout (each part owned so the service can read its settings, keep its data to itself, and
# change nothing else):
#   /opt/mcp-server-romm/venv     the code                    root:root         0755
#   /opt/mcp-server-romm/run.sh   the service command         root:root         0755
#   /opt/mcp-server-romm/COMMIT   the installed commit, if any root:root        0644
#   /etc/mcp-server-romm/env      RomM, HTTP, Access settings root:mcp-romm     0640
#   /var/lib/mcp-server-romm/     the service user's home     mcp-romm          0700
#     transfer/                   ROMM_TRANSFER_DIRECTORY     mcp-romm          0700
#   /var/log/mcp-server-romm/     server.log                  mcp-romm          0750
#   /etc/init.d/mcp-server-romm   the OpenRC script (MCP over HTTP)
# The RomM token is in env (or a file it names), so env is readable by the service user alone.
# Re-running upgrades the code and the init script, and keeps your settings and data: an existing
# /etc/mcp-server-romm/env is never touched, and nothing under /var/lib/mcp-server-romm is.
# COMMIT (the SHA installed, and this repo) is what /healthz and /romm/mcp/healthz report; the
# default SOURCE is pinned to main's current commit first, so the stamp names what pip installed.
set -eu

SRC="${1:-git+https://github.com/SDNick484/mcp-server-romm}"
USER_NAME=mcp-romm
PREFIX=/opt/mcp-server-romm
ETC=/etc/mcp-server-romm
STATE=/var/lib/mcp-server-romm
HERE=$(cd "$(dirname "$0")" && pwd)

[ "$(id -u)" = 0 ] || { echo "run as root" >&2; exit 1; }

# python3 and its venv module; every compiled dependency ships a musl wheel, so no compiler is
# needed. git is for pinning main and for pip's git+https source.
apk add --no-cache python3 py3-pip openrc git >/dev/null

if ! id "$USER_NAME" >/dev/null 2>&1; then
	addgroup -S "$USER_NAME"
	adduser -S -D -H -h "$STATE" -s /sbin/nologin -G "$USER_NAME" "$USER_NAME"
fi

# Which commit SOURCE is, worked out before pip (commit.sh, shared with the sibling servers)
. "$HERE/commit.sh"
REPO=SDNick484/mcp-server-romm
pinned=$(commit_source "$SRC" "$REPO")
SRC=$(printf '%s\n' "$pinned" | sed -n 1p)
COMMIT=$(printf '%s\n' "$pinned" | sed -n 2p)

mkdir -p "$PREFIX"
python3 -m venv "$PREFIX/venv"
"$PREFIX/venv/bin/pip" install --quiet --upgrade pip
"$PREFIX/venv/bin/pip" install --quiet --upgrade "$SRC"
# Only now that pip succeeded (set -e stops before this otherwise), so COMMIT never names code that isn't installed
write_commit "$PREFIX" "$COMMIT" "$REPO"
install -m 0755 "$HERE/run.sh" "$PREFIX/run.sh"

install -d -m 0750 -o root -g "$USER_NAME" "$ETC"
[ -e "$ETC/env" ] || install -m 0640 -o root -g "$USER_NAME" "$HERE/env.example" "$ETC/env"
install -d -m 0700 -o "$USER_NAME" -g "$USER_NAME" "$STATE"
install -d -m 0700 -o "$USER_NAME" -g "$USER_NAME" "$STATE/transfer"
install -d -m 0750 -o "$USER_NAME" -g "$USER_NAME" /var/log/mcp-server-romm
install -m 0755 "$HERE/mcp-server-romm.initd" /etc/init.d/mcp-server-romm

echo "Installed $("$PREFIX/venv/bin/python" -m romm_mcp --version)."
echo "Next: set ROMM_URL and ROMM_TOKEN (or ROMM_TOKEN_FILE) in $ETC/env, then start it:"
echo "  vim $ETC/env"
echo "  rc-update add mcp-server-romm default && rc-service mcp-server-romm start"
echo "It listens on 127.0.0.1:8719/romm/mcp, with every ROMM_ALLOW_* switch off. For a Claude"
echo "connector, see the README's 'Remote access' section (CF_ACCESS_* and MCP_PUBLIC_HOSTS in $ETC/env)."
