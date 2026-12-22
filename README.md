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
./start.sh            # check the environment, then start the web app on :5000
./start.sh --fix      # full check; offers to install/update/correct anything missing
./start.sh --check    # full check only, changes nothing (exit 1 if a required item fails)
./start.sh --rematch  # also rematch every registered resume (resumes from the embedding cache)
./start.sh --scrape   # also scrape all sites in the background
./start.sh --status | --stop
```

It checks python/git/curl/uv, the `scraper/` and `resume-matcher/` checkouts
(offering to clone and symlink them next to this repo), `uv sync` for the app and
scraper, the matcher venv and its torch/transformers imports, headless Chromium,
scraped jobs, and whether any of the three repos is behind `origin`. `-y` accepts
every offered fix. Pids and logs go to `run/` (git-ignored).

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
   finishes (a full run against ~1000 postings takes a few minutes cold, or
   seconds if the embedding cache is warm) to see the scored match list.

## Tests

```bash
cd app
uv run pytest tests/ -q
```

The remote-database tests use SQLite, and also real servers when
`TEST_POSTGRES_URL` / `TEST_LIBSQL_URL` are set. **Those databases are wiped.**

## Project docs

- `docs/DESIGN_DOC.md` — architecture, data model, visual design tokens.
- `docs/todo.md` / `docs/tickets/` — the story breakdown this first slice
  was built from (`/breakdown` + `/run-stories`).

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
