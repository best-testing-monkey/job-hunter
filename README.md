# job-hunter

A personal tool for matching resumes against scraped job postings and
tracking results over time. Storage is local by default; a
[remote database](#remote-database-optional) is optional.

## Layout

This repo (`job-hunter/`) holds the web app. Two sibling directories are
separate projects with their own git history and remotes — **not**
submodules of this repo yet (see `docs/DESIGN_DOC.md`'s Problem section):

- `scraper/` — scrapes job postings into `scraper/jobs/*.md`. Own repo,
  own README, own `uv`-managed venv.
- `resume-matcher/` — scores a resume against job postings (`job_matcher.py`).
  Own repo, own README, own **dedicated venv at `~/.venvs/resume-matcher`**
  (heavy ML dependencies: torch, transformers, llama-cpp-python — see
  `resume-matcher/README.md` for how that venv was set up).
- `app/` — this project's own code: a Flask app that reads job postings from
  `scraper/jobs/` (or the remote database), shells out to `resume-matcher/job_matcher.py` (via its
  dedicated venv) to compute matches, and persists results in SQLite (or the remote database) so they
  survive across runs instead of one-off report files.

`app/` has its **own** lightweight `uv`-managed venv (Flask, Markdown and the
`jobstore` storage package from `scraper/jobstore/` — no ML dependencies).
It never imports torch/transformers directly; it calls `resume-matcher`'s venv
as a subprocess. See `docs/DESIGN_DOC.md` for the full architecture.

## Prerequisites

1. `scraper/` must be a job-scraper checkout that contains `jobstore/`; `uv sync`
   in `app/` fails without it. Update both repositories together.
   `scraper/jobs/*.md` (or listings in the remote database) must already
   exist — run a scrape first if not (see `scraper/README.md`).
2. `resume-matcher`'s dedicated venv must exist at `~/.venvs/resume-matcher`
   with its dependencies installed (see `resume-matcher/README.md`'s
   Requirements section — GPU or CPU install, both work). `app/` calls this
   venv's interpreter directly by path; it is not managed by this repo.
3. [`uv`](https://docs.astral.sh/uv/) installed, for `app/`'s own venv.

## Quick start (`start.sh`)

```bash
./start.sh            # check the environment, then start the web app (:5000) and MCP server (:8765)
./start.sh --fix      # full check; offers to install/update/correct anything missing
./start.sh --check    # full check only, changes nothing (exit 1 if a required item fails)
./start.sh --rematch  # also rematch every registered resume (resumes from the embedding cache)
./start.sh --scrape   # also scrape all sites in the background
./restart.sh          # stop everything (also a running fetch or scrape), start the servers again
./start.sh --status | --stop   # --stop ends both servers, not a running fetch
```

It checks python/git/curl/uv, the `scraper/` and `resume-matcher/` checkouts
(offering to clone and symlink them next to this repo), `uv sync` for the app and
scraper, the matcher venv and its torch/transformers imports, headless Chromium,
scraped jobs, and whether any of the three repos is behind `origin`. `-y` accepts
every offered fix. Pids and logs go to `run/` (git-ignored). Once everything runs
it shows the web address and how to connect an agent, including the MCP token.

## Running the app

```bash
cd app
uv sync                          # installs Flask into app/'s own venv
uv run flask --app webapp run    # http://127.0.0.1:5000
```

Then, in the browser:

1. Go to `/` and register a resume (a name + the resume text in markdown).
2. Open the resume's page and click **Rematch**. This runs in the
   background (via `resume-matcher`'s venv) — reload the page after it
   finishes (only new or changed postings are scored; a cold run over ~1000 takes hours on a phone CPU,
   seconds if the embedding cache is warm) to see the scored match list.

**Run scrape and scoring** on the front page starts a full fetch (see below) and
shows its progress; **Cancel run** stops it.

## Shortlist: run a search, then decide

```bash
./jh resume add --name "My CV" --file cv.md --person-name "Your Name"   # or use the web app
./jh fetch                      # scrape all sites, then score only what is new
./jh fetch --background         # the same, returns at once
./jh fetch-status               # running or last fetch
./jh fetch-cancel               # stop it; saved scores stay
./jh pending                    # shortlisted matches without a verdict
./jh shortlist --top 50         # best undecided matches, with verdicts
./jh show 12                    # resume, posting and verdict of one match
./jh verdict 12 strong --reason "..." --model <name>
./jh decide 12 dismiss          # or apply, reopen
./jh expired                    # matches whose posting has expired
./jh status-check --background  # only check what is still open
./jh tip-draft 12               # message and link for a tip
./jh mark-tipped 12             # after you sent it
```

The shortlist is the best 50 live matches by embedding score that you have not
dismissed or applied to, ranked with location taken into account (below). In the web app, open a resume
and click **Shortlist**; a match's page has **Dismiss** and **Applied**.

**Location.** Each resume can say where its owner can work: home city, maximum
travel minutes to the office (car or transit estimate; `0` = fully remote only),
whether fully remote is fine, the UTC offsets accepted for remote work, and
optionally office work in the Netherlands only. Set it on the resume's page, with
the `resume_location` MCP tool, or:

```bash
./jh resume edit --resume 1 --home-city Almere --max-travel-minutes 45 --tz-min 0 --tz-max 2
```

Nothing is hidden for location. The order is the match score minus 0.15 for a
posting that does not fit, and 0.075 when that cannot be told (set the first with
`JOBHUNTER_LOCATION_PENALTY`). A change applies at once, without a fetch. Every
listing shows city, country, timezone and remote work (no / partial / full) where
known.

A fetch with scraping also checks stored postings again (see the scraper's
README). Expired ones leave every list, for every resume; `./jh expired`, the
`expired` MCP tool and the **show** link on a resume's page list them, and their
verdicts and decisions are kept.

**Status check.** `./jh status-check` (MCP `status_check_start`) does only that
recheck: no new listings, no scoring. Follow it with `./jh fetch-status`, stop it
with `./jh fetch-cancel`. You can run it, and fetches, as often as you like: only
the recheck of one posting is limited to once per 24 hours, and a failed check
does not count. A site that answers "too many
requests" is left alone for a while, in fetches too.

Scores are recomputed when the resume or a posting changes. A verdict is shown
only while both are unchanged. `--resume <id>` is needed when there are several
resumes. Only one `fetch` runs at a time.

A fetch scores listings while the scraper is still running when the machine has
room: at least 4 CPU cores and 3 GB of free memory, checked before every batch
of 25. Otherwise scoring follows the scrape. `JOBHUNTER_PARALLEL=off` always
does the latter; `JOBHUNTER_PARALLEL_MIN_GB` changes the memory needed.

### Several resumes, and tips

Each resume can hold its owner's email, phone, notes and a number of matches to
list (default 10). Set them on the resume's edit page or with
`./jh resume add|edit --email ... --phone ... --notes ... --top 10`. All are
optional; a tip needs the email.

**Shortlists** (top of each page) shows every resume's best matches together,
marks a posting that is listed for several people, filters on verdict and lets
you dismiss or mark Applied for that person only.

**Send tip** on a match's page prepares a mail with the title, client, location,
link and your own note, and opens it in your mail program. The verdict is not
included. job-hunter sends nothing: after sending, click **Mark as tipped**. The
match then leaves the shortlist and can later be set to Applied.

You are storing other people's personal data: get their agreement, also for
sending their resume to a model provider or a remote database.

### Using an AI agent

job-hunter calls no language model itself: your own agent judges, with its own
model. The agent can add a resume, start a fetch and follow it, judge the
shortlist and record your decisions. With several resumes it goes through them one
at a time, keeps verdicts and decisions per person, and drafts tips. A tip draft
has no recipient or name: it links to the match's **Send tip** page, where you
open the mail, and the agent marks it as tipped only after you say you sent it.
Set `JOBHUNTER_WEB_URL` if the web app is not at `http://127.0.0.1:5000` (or
`PORT`).

**1. Connect the MCP server.** There are two ways.

*Over HTTP*, when the agent can only reach this machine over localhost, for
example from another VM on the same device. `./start.sh` starts the server on
`http://127.0.0.1:8765/job-hunter-mcp` (`JOBHUNTER_MCP_PORT` changes the port) and shows the
address, the token and the command for Claude Code. Every request needs the
header `Authorization: Bearer <token>`. The token is `JOBHUNTER_MCP_TOKEN` in
`.env`; without one, `start.sh` generates it and saves it there. To replace it,
delete that line, then `./start.sh --stop` and `./start.sh`.

```bash
claude mcp add --transport http job-hunter http://127.0.0.1:8765/job-hunter-mcp \
  --header "Authorization: Bearer <token>"
```

With HTTP, a path given to `resume_add` is read on the machine job-hunter runs
on, not on the agent's. The token guards only the MCP server: the web app has no
login, so whatever reaches localhost can use it.

*Over stdio*, for an agent on the same machine; no token or running server is
needed. `./jh mcp-config` prints these with the real path.

| Agent | Setup |
|---|---|
| Claude Code | `claude mcp add job-hunter -- /path/to/jh mcp` |
| Kimi Code CLI | `kimi mcp add --transport stdio job-hunter -- /path/to/jh mcp` |
| Mistral Vibe | an `[[mcp_servers]]` table in `~/.vibe/config.toml`: `name = "job-hunter"`, `transport = "stdio"`, `command = "/path/to/jh"`, `args = ["mcp"]` |
| Others with MCP | `{"mcpServers": {"job-hunter": {"command": "/path/to/jh", "args": ["mcp"]}}}` |

DeepSeek models can be used through any of these that lets you choose the model.

The server gives the agent its instructions: the `guide` tool returns the steps
and the judging rubric, so there is nothing else to install. If you linked the
former skill into `~/.claude/skills`, remove that link.

An agent with a shell and no MCP can follow `app/webapp/agent_guide.md` with the
`./jh` commands (`./jh --help`).

**Fetching from an agent** is asynchronous: it runs as a separate process, which
continues after the session ends. `fetch_start` returns at once. `fetch_status`
(or `./jh fetch-status`) gives the stage, the progress, a rough time left for
that stage and when to check again. Scores are saved every 25 listings, so the
shortlist can be read while it runs. Output is in `app/instance/fetch.log`. Only
one fetch runs at a time. `fetch_cancel` (or `./jh fetch-cancel`) stops it, keeping
the saved scores.

**What the model sees.** The resume and postings go to your agent's model
provider. Email addresses, phone numbers, profile links, the resume's
`person_name` and its stored email and phone are replaced first; stored notes are
never sent. This is a filter, not a guarantee: addresses,
nicknames or employer history can still identify you. Set the person's name on
each resume, or the name is not filtered.

## Tests

```bash
cd app
uv run pytest tests/ -q
```

The remote-database tests use SQLite, and also real servers when
`TEST_POSTGRES_URL` / `TEST_LIBSQL_URL` are set. **Those databases are wiped.**

## Project docs

- `docs/DESIGN_DOC.md` — current layout, data model and pages, visual design
  tokens, and the history of how the app grew.
- `docs/PLAN-slice1.md` to `PLAN-slice4.md`, with `docs/todo-slice*.md` — the
  shortlist and agent work: stories, decisions and what was checked.
- `app/webapp/agent_guide.md` — instructions and judging rubric for an agent.
- `docs/todo.md` / `docs/tickets/` — the story breakdown of the earlier web app
  and scraper work (`/breakdown` + `/run-stories`).

## Remote database (optional)

Without configuration the app uses local files, as above. To share listings,
resumes, matches, screenshots and embeddings between machines, put the
following in `.env` next to `start.sh` (git-ignored; `chmod 600` it):

```bash
JOBHUNTER_DATABASE_URL=postgresql://user:password@host/dbname
# or libsql://name-org.turso.io together with:
# JOBHUNTER_DATABASE_TOKEN=...
```

Then run `./start.sh --fix` once, which installs `jobstore` into the matcher
venv. `start.sh` reads `.env`; when running `flask` or the scraper by hand,
export the variables yourself.

On first start the local data of this machine is uploaded (scraper data, then
resumes and matches; cached embeddings on the first rematch). Nothing local is
changed or deleted. Importing from a second machine merges: newer files and
rows win, and a match status you set is kept. After the import, changes made to
the local files are not picked up again.

Run only one rematch per resume at a time across machines.
