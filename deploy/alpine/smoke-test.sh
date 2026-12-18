#!/bin/sh
# CI: install and run the service in a stock python:3.12-alpine container, against a fake RomM
# that answers nothing. Proves the dependencies install on musl, the install layout and
# permissions, that a reinstall keeps settings and data, that OpenRC starts and stops it, that an
# MCP session over HTTP works, and that Access settings in the env file turn the Access check on.
#   docker run --rm -v "$PWD:/src" -w /src python:3.12-alpine sh deploy/alpine/smoke-test.sh
set -eux

# On failure, say where as a GitHub annotation, with the end of the service log.
report() {
	status=$?
	if [ "$status" != 0 ]; then
		tail_log=$(tail -n 30 "${STEP_LOG:-/var/log/mcp-server-romm/server.log}" 2>/dev/null | sed ':a;N;$!ba;s/%/%25/g;s/\n/%0A/g')
		echo "::error title=Alpine smoke test failed (exit $status)::last step: ${STEP:-?}%0A$tail_log"
	fi
}
trap report EXIT

STEP='install'
apk add --no-cache openrc curl >/dev/null
sh /src/deploy/alpine/install.sh /src

PREFIX=/opt/mcp-server-romm
ETC=/etc/mcp-server-romm
STATE=/var/lib/mcp-server-romm
STEP='pytest on musl'
# The dev tools are a PEP 735 dependency group, not an extra: pip >= 25.1 installs it (install.sh upgraded pip).
"$PREFIX/venv/bin/pip" install --quiet "/src" --group /src/pyproject.toml:dev
STEP_LOG=/tmp/pytest.log
cd /src
# The tests run in the installed venv, beside the COMMIT stamp install.sh wrote; point the health
# body at a file that is not there so they see what they see in CI's plain checkout.
MCP_COMMIT_FILE=/nonexistent "$PREFIX/venv/bin/pytest" -q -p no:cacheprovider -rf >"$STEP_LOG" 2>&1 || { cat "$STEP_LOG"; false; }
tail -n 3 "$STEP_LOG"
cd /
STEP_LOG=''

STEP='file modes'
[ "$(stat -c '%a %U:%G' $ETC/env)" = "640 root:mcp-romm" ]
[ "$(stat -c '%a %U' $STATE)" = "700 mcp-romm" ]
[ "$(stat -c '%a %U' $STATE/transfer)" = "700 mcp-romm" ]
[ "$(stat -c '%a %U' /var/log/mcp-server-romm)" = "750 mcp-romm" ]

STEP='reinstall keeps settings and data'
# Re-running the installer is the upgrade path: it must not touch an edited env or the data.
echo '# smoke marker' >>"$ETC/env"
su -s /bin/sh mcp-romm -c "echo marker >$STATE/transfer/marker"
sh /src/deploy/alpine/install.sh /src
grep -q '^# smoke marker$' "$ETC/env"
[ "$(cat $STATE/transfer/marker)" = marker ]

STEP='service start'
# Nothing answers on this URL: the server starts without contacting RomM, which is all this checks.
cat >>"$ETC/env" <<'ENV'
ROMM_URL=http://127.0.0.1:9
ROMM_TOKEN=smoke-test-token
ENV
# OpenRC in a container: it needs to believe it has booted, and that the
# network (which the service `need`s) is provided by the host
printf 'rc_sys="docker"\nrc_provide="loopback net"\n' >>/etc/rc.conf
mkdir -p /run/openrc && touch /run/openrc/softlevel
rc-service mcp-server-romm start
for _ in $(seq 50); do curl -fsS http://127.0.0.1:8719/healthz && break; sleep 0.2; done
rc-service mcp-server-romm status

STEP='running commit'
# Installed from a checkout, so install.sh stamped its HEAD, and both health routes report it:
# the one under the MCP path is the one a tunnel reaches.
commit=$(git -c safe.directory=/src -C /src rev-parse HEAD)
[ "$(sed -n 1p $PREFIX/COMMIT)" = "$commit" ]
[ "$(stat -c '%a %U' $PREFIX/COMMIT)" = "644 root" ]
curl -fsS http://127.0.0.1:8719/romm/mcp/healthz | grep -q "\"commit\": \"$commit\""
curl -fsS http://127.0.0.1:8719/healthz | grep -q '"repo": "SDNick484/mcp-server-romm"'

STEP='service user'
# shellcheck disable=SC2009
pid=$(ps -o pid,args | grep '[r]omm_mcp serve --http' | awk 'NR==1 {print $1}')
[ -n "$pid" ] && [ "$(stat -c %U "/proc/$pid")" = mcp-romm ]

STEP='mcp over http'
# A real MCP session against the service: initialize, then tools/list, which needs no RomM.
URL=http://127.0.0.1:8719/romm/mcp
H='-H Content-Type:application/json -H Accept:application/json,text/event-stream'
# shellcheck disable=SC2086
SID=$(curl -fsS -D - -o /dev/null $H "$URL" -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"smoke","version":"0"}}}' \
	| tr -d '\r' | awk -F': ' 'tolower($1)=="mcp-session-id" {print $2}')
[ -n "$SID" ]
# shellcheck disable=SC2086
curl -fsS $H -H "mcp-session-id: $SID" "$URL" -d '{"jsonrpc":"2.0","method":"notifications/initialized"}' >/dev/null
# shellcheck disable=SC2086
out=$(curl -fsS $H -H "mcp-session-id: $SID" "$URL" -d '{"jsonrpc":"2.0","id":2,"method":"tools/list"}')
echo "$out" | tail -c 600
echo "$out" | grep -q 'list_platforms'

STEP='access from the env file'
# With CF_ACCESS_* in the env file, a request without an Access assertion is refused
# (nothing here can sign one: tests/test_http_tools.py covers valid ones), and the
# health check still answers, before auth.
cat >>"$ETC/env" <<'ENV'
MCP_PUBLIC_HOSTS=mcp.example.com
CF_ACCESS_TEAM_DOMAIN=example.cloudflareaccess.com
CF_ACCESS_AUD=smoke-test-aud
ENV
rc-service mcp-server-romm restart
for _ in $(seq 50); do curl -fsS http://127.0.0.1:8719/healthz && break; sleep 0.2; done
# shellcheck disable=SC2086
code=$(curl -sS -o /dev/null -w '%{http_code}' $H "$URL" -d '{"jsonrpc":"2.0","id":1,"method":"tools/list"}')
[ "$code" = 403 ]

STEP='service stop'
rc-service mcp-server-romm stop
cat /var/log/mcp-server-romm/server.log
echo "Alpine smoke test passed"
