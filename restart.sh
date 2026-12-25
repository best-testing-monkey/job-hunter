#!/usr/bin/env bash
# Restart the web and MCP servers, e.g. after an update. A running fetch or
# scrape is left alone. Takes the options of ./start.sh, such as --rematch.
set -uo pipefail
ROOT="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)"

"$ROOT/start.sh" --stop || exit 1
# The old servers need a moment to let go of their ports.
for _ in $(seq 1 20); do
  pgrep -f 'flask --app webapp|webapp.mcp_server --http' >/dev/null || break
  sleep 0.5
done
exec "$ROOT/start.sh" "$@"
