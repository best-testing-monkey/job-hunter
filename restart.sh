#!/usr/bin/env bash
# Stop everything, then start the web and MCP servers again, e.g. after an update.
# Running fetches, status checks, scrapes and embedding are stopped, also ones
# that ./start.sh did not launch; they are not started again. Saved results stay.
# Takes the options of ./start.sh, such as --rematch or --scrape.
set -uo pipefail
ROOT="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)"

# Command lines of job-hunter's processes. Each must begin with the Python
# interpreter, so that a shell or editor that merely mentions one of these names
# is not stopped. The "uv run" parents end with their Python child.
PY='^[^ ]*python[0-9.]*'
PATTERNS=(
  "$PY"' -m webapp\.cli (fetch|status-check)'
  "$PY"' -m job_scraper (scrape|check|screenshots)'
  "$PY"' job_matcher\.py .*--mode embed'
  "$PY"' [^ ]*flask --app webapp run'
  "$PY"' -m webapp\.mcp_server --http'
)
ALL="$(IFS='|'; echo "${PATTERNS[*]}")"

# gone SECONDS: wait until nothing matches any more.
gone() {
  for _ in $(seq 1 $(($1 * 2))); do
    pgrep -f -- "$ALL" >/dev/null || return 0
    sleep 0.5
  done
  return 1
}

# A fetch is asked to stop first, so that it can close off its status.
"$ROOT/jh" fetch-cancel >/dev/null 2>&1 && echo "running fetch cancelled"
"$ROOT/start.sh" --stop || exit 1
if ! gone 2; then
  echo "stopping what is still running:"
  pgrep -af -- "$ALL" | cut -c1-120
  pkill -TERM -f -- "$ALL"
  gone 10 || { pkill -KILL -f -- "$ALL"; gone 5; } || { echo "could not stop everything"; exit 1; }
fi
exec "$ROOT/start.sh" "$@"
