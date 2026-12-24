#!/usr/bin/env bash
# job-hunter launcher: checks the environment, offers to fix what is missing, starts the web app.
#
#   ./start.sh                 quick check, then start the web server and the MCP server
#   ./start.sh --rematch       ...and rematch every registered resume (resumes from the embedding cache)
#   ./start.sh --scrape        ...and scrape all sites in the background
#   ./start.sh --check         full check only (no prompts, nothing changed); exit 1 if a required item fails
#   ./start.sh --fix           full check, offering to install / update / correct each problem
#   ./start.sh --status        show what is running
#   ./start.sh --stop          stop the web and MCP servers (not a scrape or fetch)
#
# Options (combine with the above):  -y / --yes   accept every offered fix
#                                    --skip-checks  start without checking
# Env: PORT (default 5000), JOB_SCRAPER_REPO / RESUME_MATCHER_REPO (clone URLs),
#      MATCHER_VENV (default ~/.venvs/resume-matcher; the app hardcodes this path).
#      JOBHUNTER_DATABASE_URL (+ _TOKEN): use a remote Postgres / libSQL database
#      instead of local files. These may also go in ./.env (git-ignored).
#      JOBHUNTER_MCP_PORT (default 8765), JOBHUNTER_MCP_TOKEN: MCP over HTTP on
#      localhost. A missing token is generated and saved in ./.env.
#
# Layout it expects (and can create):
#   job-hunter/scraper         -> a job-scraper checkout   (symlink or real dir)
#   job-hunter/resume-matcher  -> a resume-matcher checkout (symlink or real dir)
# Processes are detached (setsid + nohup) and log to ./run/.
set -uo pipefail

ROOT="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)"
RUN="$ROOT/run"
PORT="${PORT:-5000}"
URL="http://127.0.0.1:$PORT"
MATCHER_VENV="${MATCHER_VENV:-$HOME/.venvs/resume-matcher}"
SCRAPER_REPO="${JOB_SCRAPER_REPO:-https://github.com/best-testing-monkey/job-scraper.git}"
MATCHER_REPO="${RESUME_MATCHER_REPO:-https://github.com/best-testing-monkey/resume-matcher.git}"
export PATH="$HOME/.local/bin:$PATH"
mkdir -p "$RUN"
# Optional remote database (JOBHUNTER_DATABASE_URL, JOBHUNTER_DATABASE_TOKEN).
if [[ -f "$ROOT/.env" ]]; then set -a; . "$ROOT/.env"; set +a; fi
MCP_PORT="${JOBHUNTER_MCP_PORT:-8765}"
MCP_URL="http://127.0.0.1:$MCP_PORT/job-hunter-mcp"

YES=0; SKIP=0; MODE=""
for a in "$@"; do
  case "$a" in
    -y|--yes) YES=1 ;;
    --skip-checks) SKIP=1 ;;
    --stop|--status|--scrape|--rematch|--check|--fix) MODE="$a" ;;
    -h|--help) sed -n '2,23p' "$0"; exit 0 ;;
    *) echo "unknown option: $a"; sed -n '2,23p' "$0"; exit 2 ;;
  esac
done

# ---------------------------------------------------------------- output / prompts
if [[ -t 1 ]]; then G=$'\e[32m'; Y=$'\e[33m'; R=$'\e[31m'; N=$'\e[0m'; else G=; Y=; R=; N=; fi
ok()   { echo "  ${G}ok${N}    $*"; }
warn() { echo "  ${Y}warn${N}  $*"; }
bad()  { echo "  ${R}FAIL${N}  $*"; }
FAILS=0; WARNS=0
INTERACTIVE=1
[[ "$MODE" == "--check" || ! -t 0 ]] && [[ $YES -eq 0 ]] && INTERACTIVE=0

ask() {  # ask "question" -> 0 if the user (or --yes) agrees
  [[ $YES -eq 1 ]] && { echo "  -> $1 (yes)"; return 0; }
  [[ $INTERACTIVE -eq 1 ]] || return 1
  local r; read -r -p "  ?     $1 [y/N] " r; [[ "$r" =~ ^[Yy] ]]
}

# ensure LABEL REQUIRED(1|0) CHECK_FN FIX_DESC FIX_FN
ensure() {
  local label="$1" req="$2" chk="$3" desc="$4" fix="$5"
  if $chk >/dev/null 2>&1; then ok "$label"; return 0; fi
  [[ $req -eq 1 ]] && bad "$label" || warn "$label"
  if [[ -n "$fix" ]] && ask "Fix: $desc?"; then
    if $fix && $chk >/dev/null 2>&1; then ok "$label (fixed)"; return 0; fi
    echo "  fix did not resolve it"
  elif [[ -n "$desc" && $INTERACTIVE -eq 0 ]]; then
    echo "        fix: $desc   (run ./start.sh --fix)"
  fi
  [[ $req -eq 1 ]] && FAILS=$((FAILS+1)) || WARNS=$((WARNS+1))
  return 1
}

# ---------------------------------------------------------------- checks and fixes
chk_python() { python3 -c 'import sys; sys.exit(sys.version_info < (3,10))'; }
chk_git()    { command -v git; }
chk_curl()   { command -v curl; }
chk_uv()     { command -v uv; }
fix_uv()     { python3 -m pip install --user -q uv || python3 -m pip install --user --break-system-packages -q uv; hash -r; }

# link_or_clone LINK CLONE_DIR REPO: ensure ../CLONE_DIR is a checkout, then symlink ROOT/LINK to it
link_or_clone() {
  local link="$1" dir="$2" repo="$3" target
  target="$(dirname "$ROOT")/$dir"
  [[ -d "$target/.git" ]] || git clone "$repo" "$target" || return 1
  [[ -L "$ROOT/$link" || ! -e "$ROOT/$link" ]] || { echo "$ROOT/$link exists and is not a symlink; not touching it"; return 1; }
  ln -sfn "$target" "$ROOT/$link"
}
chk_scraper()  { [[ -f "$ROOT/scraper/pyproject.toml" ]]; }
fix_scraper()  { link_or_clone scraper job-scraper "$SCRAPER_REPO"; }
chk_matcher()  { [[ -f "$ROOT/resume-matcher/job_matcher.py" ]]; }
fix_matcher()  { link_or_clone resume-matcher resume-matcher "$MATCHER_REPO"; }

chk_app_deps()     { (cd "$ROOT/app" && uv sync --check -q); }
fix_app_deps()     { (cd "$ROOT/app" && uv sync -q); }
chk_scraper_deps() { (cd "$ROOT/scraper" && uv sync --check -q); }
fix_scraper_deps() { (cd "$ROOT/scraper" && uv sync -q); }

chk_venv()  { [[ -x "$MATCHER_VENV/bin/python" ]]; }
fix_venv()  { mkdir -p "$(dirname "$MATCHER_VENV")" && python3 -m venv --system-site-packages "$MATCHER_VENV"; }
chk_ml()    { (cd "$ROOT/resume-matcher" && "$MATCHER_VENV/bin/python" -I -c 'import sys; sys.path.insert(0,"."); import torch, transformers, job_matcher'); }
fix_ml()    { "$MATCHER_VENV/bin/python" -m pip install torch transformers accelerate; }

chk_chromium() { (cd "$ROOT/scraper" && uv run python -c '
from playwright.sync_api import sync_playwright
with sync_playwright() as p:
    b = p.chromium.launch(); b.close()'); }
fix_chromium() { (cd "$ROOT/scraper" && uv run playwright install chromium && { sudo -n true 2>/dev/null || [[ -t 0 ]]; } && sudo env "PATH=$PATH" uv run playwright install-deps chromium); }

# admin CMD: run a web app housekeeping command against the configured database
admin() { (cd "$ROOT/app" && uv run -q python -m webapp.admin "$1"); }

chk_jobs()  {
  if [[ -n "${JOBHUNTER_DATABASE_URL:-}" ]]; then [[ "$(admin job-count)" -gt 0 ]]
  else compgen -G "$ROOT/scraper/jobs/*.md" >/dev/null; fi
}
chk_jobstore() { "$MATCHER_VENV/bin/python" -c 'import jobstore, psycopg'; }
fix_jobstore() { "$MATCHER_VENV/bin/python" -m pip install -q -e "$ROOT/scraper/jobstore[postgres]"; }
fix_jobs()  { (cd "$ROOT/scraper" && uv run python -m job_scraper scrape --site working_nomads --no-screenshots); }

chk_port() {  # free, or already ours
  alive "$RUN/flask.pid" "$WEB_PAT" && return 0
  ! python3 -c "import socket,sys; s=socket.socket(); s.settimeout(1); sys.exit(0 if s.connect_ex(('127.0.0.1',$PORT))==0 else 1)"
}

check_updates() {  # for each repo: fetch, offer fast-forward if behind
  local d name br behind
  for d in "$ROOT" "$ROOT/scraper" "$ROOT/resume-matcher"; do
    [[ -e "$d/.git" ]] || continue
    name="$(basename "$(readlink -f "$d")")"
    br="$(git -C "$d" symbolic-ref -q --short HEAD)" || { warn "$name: detached HEAD, skipping update check"; continue; }
    if ! timeout 20 git -C "$d" fetch -q origin 2>/dev/null; then warn "$name: could not reach origin (offline?)"; continue; fi
    behind="$(git -C "$d" rev-list --count "HEAD..origin/$br" 2>/dev/null || echo 0)"
    if [[ "$behind" -eq 0 ]]; then ok "$name up to date ($br)"; continue; fi
    warn "$name is $behind commit(s) behind origin/$br"
    if ask "Update $name (git pull --ff-only origin $br)?"; then
      git -C "$d" pull -q --ff-only origin "$br" && ok "$name updated" || { warn "$name: pull failed (local changes?)"; WARNS=$((WARNS+1)); }
    else WARNS=$((WARNS+1)); fi
  done
}

run_checks() {  # run_checks full|quick
  local full=0; [[ "$1" == full ]] && full=1
  echo "Environment:"
  ensure "python3 >= 3.10" 1 chk_python "" ""
  ensure "git"  1 chk_git  "install git (e.g. sudo apt install git)" ""
  ensure "curl" 1 chk_curl "install curl (e.g. sudo apt install curl)" ""
  ensure "uv" 1 chk_uv "pip install --user uv" fix_uv
  echo "Projects:"
  ensure "scraper/ (job-scraper checkout)" 1 chk_scraper "clone $SCRAPER_REPO next to this repo and symlink it" fix_scraper
  ensure "resume-matcher/ checkout" 1 chk_matcher "clone $MATCHER_REPO next to this repo and symlink it" fix_matcher
  echo "Dependencies:"
  command -v uv >/dev/null && {
    ensure "app deps (uv sync)" 1 chk_app_deps "uv sync in app/" fix_app_deps
    chk_scraper && ensure "scraper deps (uv sync)" 1 chk_scraper_deps "uv sync in scraper/" fix_scraper_deps
  }
  ensure "matcher venv ($MATCHER_VENV)" 1 chk_venv "create it (python3 -m venv --system-site-packages)" fix_venv
  if [[ $full -eq 1 ]] && chk_venv && chk_matcher; then
    ensure "matcher imports (torch, transformers, job_matcher)" 1 chk_ml "pip install torch transformers accelerate into the venv (large download)" fix_ml
  fi
  if [[ -n "${JOBHUNTER_DATABASE_URL:-}" ]] && chk_venv && chk_scraper; then
    ensure "jobstore in matcher venv (remote database)" 1 chk_jobstore "pip install scraper/jobstore into the venv" fix_jobstore
  fi
  ensure "port $PORT free" 1 chk_port "" ""
  if [[ $full -eq 1 ]]; then
    echo "Optional:"
    ensure "headless Chromium for browser scrapers / screenshots" 0 chk_chromium "playwright install chromium + system libs (uses sudo)" fix_chromium
    ensure "scraped jobs present (scraper/jobs/*.md)" 0 chk_jobs "run a small scrape (working_nomads)" fix_jobs
    echo "Updates:"
    check_updates
  fi
  echo
  if [[ $FAILS -gt 0 ]]; then echo "${R}$FAILS required check(s) failed${N}, $WARNS warning(s)."; return 1; fi
  echo "${G}All required checks passed${N} ($WARNS warning(s))."
}

# ---------------------------------------------------------------- run control
resume_ids() { admin resume-ids 2>/dev/null || true; }
# alive PIDFILE PATTERN: the pid exists AND its command line contains PATTERN (a recycled pid
# belonging to some other program does not count). A pidfile that fails this is stale: removed.
alive() {
  local pid; pid="$(cat "$1" 2>/dev/null)" || return 1
  if [[ "$pid" =~ ^[0-9]+$ ]] && kill -0 "$pid" 2>/dev/null \
     && tr '\0' ' ' <"/proc/$pid/cmdline" 2>/dev/null | grep -q -- "$2"; then return 0; fi
  rm -f "$1"; return 1
}
WEB_PAT="flask --app webapp"
SCRAPE_PAT="job_scraper scrape"
MCP_PAT="webapp.mcp_server --http"
# strays PATTERN PIDFILE: pids of matching processes other than the one in PIDFILE (started outside this script)
strays() {
  local own; own="$(cat "$2" 2>/dev/null || true)"
  pgrep -f -- "$1" | grep -v -x -- "${own:-none}" | grep -v -x -- "$$" | tr '\n' ' '
}

status() {
  local x
  if alive "$RUN/flask.pid" "$WEB_PAT"; then echo "web:    running (pid $(cat "$RUN/flask.pid")) $URL"; else echo "web:    stopped"; fi
  x="$(strays "$WEB_PAT" "$RUN/flask.pid")"; [[ -n "$x" ]] && echo "        ${Y}other flask process(es) not started by this script: $x${N}"
  if alive "$RUN/mcp.pid" "$MCP_PAT"; then echo "mcp:    running (pid $(cat "$RUN/mcp.pid")) $MCP_URL"; else echo "mcp:    stopped"; fi
  if alive "$RUN/scrape.pid" "$SCRAPE_PAT"; then echo "scrape: running (pid $(cat "$RUN/scrape.pid"))"; else echo "scrape: not running"; fi
  x="$(strays "$SCRAPE_PAT" "$RUN/scrape.pid")"; [[ -n "$x" ]] && echo "        ${Y}other scrape process(es) not started by this script: $x${N}"
  echo "jobs:   $(admin job-count 2>/dev/null) listings"
  if curl -sf -m 2 "$URL/health" >/dev/null; then
    for id in $(resume_ids); do echo "resume $id rematch: $(curl -s -m 2 "$URL/resumes/$id/rematch-status")"; done
  fi
}

stop() {
  if alive "$RUN/flask.pid" "$WEB_PAT"; then stop_group "$RUN/flask.pid" && echo "web server stopped"; else echo "web server not running"; fi
  rm -f "$RUN/flask.pid"
  if alive "$RUN/mcp.pid" "$MCP_PAT"; then stop_group "$RUN/mcp.pid" && echo "MCP server stopped"; else echo "MCP server not running"; fi
  rm -f "$RUN/mcp.pid"
}

# launch PIDFILE LOG DIR CMD...: run detached in its own session; the pidfile gets the real
# process (a session/group leader, so stop_group can take the whole tree down).
launch() {
  local pf="$1" log="$2" dir="$3"; shift 3
  ( cd "$dir" || exit 1; setsid nohup "$@" >"$log" 2>&1 & echo $! >"$pf" )
}
stop_group() { kill -- "-$(cat "$1")" 2>/dev/null || kill "$(cat "$1")"; rm -f "$1"; }

# No server is running at this point, so any rematch still marked "running" was killed with it.
clear_stale_rematch_flags() { admin clear-stale-flags 2>/dev/null || true; }

# Remote database only: upload local scraper data once (later runs do nothing).
import_scraper_data() {
  [[ -n "${JOBHUNTER_DATABASE_URL:-}" ]] || return 0
  (cd "$ROOT/scraper" && uv run -q python -m job_scraper import-local)
}

start_web() {
  if alive "$RUN/flask.pid" "$WEB_PAT"; then echo "web already running (pid $(cat "$RUN/flask.pid"))"; return 0; fi
  local x; x="$(strays "$WEB_PAT" "$RUN/flask.pid")"
  if [[ -n "$x" ]]; then echo "another flask app is already running (pid $x), not started by this script; stop it first"; return 1; fi
  clear_stale_rematch_flags
  launch "$RUN/flask.pid" "$RUN/flask.log" "$ROOT/app" uv run flask --app webapp run --port "$PORT"
  for _ in $(seq 1 "${START_TIMEOUT:-30}"); do curl -sf -m 1 "$URL/health" >/dev/null && { echo "web up: $URL"; return 0; }; sleep 1; done
  echo "web did not come up; see $RUN/flask.log"; return 1
}

# The token for MCP over HTTP: reuse the configured one, else generate and keep it in .env.
ensure_mcp_token() {
  if [[ -z "${JOBHUNTER_MCP_TOKEN:-}" ]]; then
    local token
    token="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')" || return 1
    ( umask 077
      [[ -s "$ROOT/.env" && -n "$(tail -c1 "$ROOT/.env")" ]] && echo >>"$ROOT/.env"
      echo "JOBHUNTER_MCP_TOKEN=$token" >>"$ROOT/.env" ) || return 1
    JOBHUNTER_MCP_TOKEN="$token"
    echo "generated an MCP token and saved it in $ROOT/.env"
  fi
  export JOBHUNTER_MCP_TOKEN JOBHUNTER_MCP_PORT="$MCP_PORT"
}

start_mcp() {
  ensure_mcp_token || { echo "could not save an MCP token in $ROOT/.env"; return 1; }
  if alive "$RUN/mcp.pid" "$MCP_PAT"; then echo "MCP server already running (pid $(cat "$RUN/mcp.pid"))"; return 0; fi
  if curl -s -o /dev/null -m 1 "$MCP_URL"; then echo "port $MCP_PORT is in use; set JOBHUNTER_MCP_PORT to another one"; return 1; fi
  launch "$RUN/mcp.pid" "$RUN/mcp.log" "$ROOT/app" uv run python -m webapp.mcp_server --http
  for _ in $(seq 1 "${START_TIMEOUT:-30}"); do
    alive "$RUN/mcp.pid" "$MCP_PAT" || break
    [[ "$(curl -s -o /dev/null -w '%{http_code}' -m 1 "$MCP_URL")" == 401 ]] && { echo "MCP server up: $MCP_URL"; return 0; }
    sleep 1
  done
  echo "MCP server did not come up; see $RUN/mcp.log"; return 1
}

start_scrape() {
  if alive "$RUN/scrape.pid" "$SCRAPE_PAT"; then echo "scrape already running (pid $(cat "$RUN/scrape.pid"))"; return 0; fi
  local x; x="$(strays "$SCRAPE_PAT" "$RUN/scrape.pid")"
  if [[ -n "$x" ]]; then echo "a scrape is already running (pid $x), not started by this script; two at once would collide on the DB"; return 1; fi
  launch "$RUN/scrape.pid" "$RUN/scrape.log" "$ROOT/scraper" uv run python -m job_scraper scrape --site all
  echo "scrape started (log: $RUN/scrape.log)"
}

rematch_all() {  # the matcher is not thread-safe and CPU-bound: the app runs them one at a time
  local ids; ids=$(resume_ids)
  [[ -z "$ids" ]] && { echo "no registered resumes (register one in the web UI first)"; return 0; }
  for id in $ids; do
    if curl -s -m 2 "$URL/resumes/$id/rematch-status" | grep -q '"running":true'; then echo "rematch already running for resume $id"; continue; fi
    curl -s -o /dev/null -X POST "$URL/resumes/$id/rematch" && echo "rematch started for resume $id"
  done
}

# What to do next, shown once everything asked for has started.
welcome() {
  local B=
  [[ -t 1 ]] && B=$'\e[1m'
  local agent auth="Authorization: Bearer ${JOBHUNTER_MCP_TOKEN:-}"
  if [[ "${MCP_UP:-0}" -eq 1 ]]; then
    agent="${B}Connect an AI agent over HTTP${N} (also from another VM that shares localhost)
  Address:       $MCP_URL
  Header:        $auth
  Claude Code:   claude mcp add --transport http job-hunter $MCP_URL --header \"$auth\"
  As JSON:       {\"mcpServers\": {\"job-hunter\": {\"type\": \"http\", \"url\": \"$MCP_URL\", \"headers\": {\"Authorization\": \"Bearer ${JOBHUNTER_MCP_TOKEN:-}\"}}}}
  The token is a password: keep it private.

${B}Agent on this machine${N} (no token needed)
  claude mcp add job-hunter -- $ROOT/jh mcp   (more: jh mcp-config)

${B}Agent instructions${N}   $ROOT/skills/job-hunter/SKILL.md"
  else
    agent="${B}The MCP server did not start${N}; see $RUN/mcp.log"
  fi
  cat <<EOF

${B}job-hunter is running.${N}
It scrapes job sites, ranks the postings against your resumes, and keeps track of
what you dismissed, applied to or sent as a tip. An AI agent can do the judging.

${B}Web interface${N}   $URL

${B}New matches${N}     $ROOT/jh fetch --background   (progress: jh fetch-status)

$agent

${B}Stop both servers${N}   $ROOT/start.sh --stop
EOF
}

# ---------------------------------------------------------------- main
[[ "${BASH_SOURCE[0]}" == "$0" ]] || return 0   # sourced (tests): functions only
case "$MODE" in
  --stop)   stop; exit 0 ;;
  --status) status; exit 0 ;;
  --check)  run_checks full; exit $? ;;
  --fix)    run_checks full; exit $? ;;
esac

if [[ $SKIP -eq 0 ]]; then run_checks quick || { echo "Fix the above (./start.sh --fix offers to), or use --skip-checks."; exit 1; }; fi
import_scraper_data || { echo "could not import local scraper data into the remote database"; exit 1; }
start_web || exit 1
if start_mcp; then MCP_UP=1; else MCP_UP=0; fi
case "$MODE" in
  --scrape)  start_scrape || exit 1 ;;
  --rematch) rematch_all ;;
esac
welcome
