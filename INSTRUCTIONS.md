# job-suite: how to use it

You work with job-suite by talking to an AI agent (Claude Code). The agent uses the
`job-hunter` MCP server to do the work. You only need a terminal for the one-time setup.

In each chapter, **Say** is what you type to the agent.

| Part | What it does |
|---|---|
| `job-scraper` | Collects job postings from the job sites |
| `resume-matcher` | Scores postings against a resume, on your own machine |
| `job-hunter` | Web app, MCP server, and the record of what you decided |

**Rule for shared databases:** if several machines use the same database, run a fetch or
rematch on only one of them at a time.

---

## Once per system: Setup

You need Linux, or Windows with WSL (the launcher scripts are bash), plus `git`, `curl`,
Python 3.10 or newer, [`uv`](https://docs.astral.sh/uv/) and Claude Code.

You can ask the agent to do steps 1 to 5. Do step 3 yourself.

### 1. Clone and link

```bash
mkdir -p ~/job-suite && cd ~/job-suite
git clone -b main https://github.com/best-testing-monkey/job-hunter.git
git clone -b all-postings-and-sltn https://github.com/best-testing-monkey/job-scraper.git
git clone -b main https://github.com/best-testing-monkey/resume-matcher.git

ln -s ~/job-suite/job-scraper    job-hunter/scraper
ln -s ~/job-suite/resume-matcher job-hunter/resume-matcher
ln -s job-hunter/start.sh   start.sh
ln -s job-hunter/restart.sh restart.sh
```

- The `job-scraper` branch matters. Its default branch, `main`, is not the one to use.
- If git asks you to log in, run `gh auth login`.

### 2. Create the matcher's Python environment

It must be at `~/.venvs/resume-matcher`. The app looks there and nowhere else.

```bash
uv venv --seed --python 3.12 ~/.venvs/resume-matcher
~/.venvs/resume-matcher/bin/pip install torch transformers accelerate
```

On a machine without an NVIDIA GPU, install the CPU build of torch first:

```bash
~/.venvs/resume-matcher/bin/pip install torch --index-url https://download.pytorch.org/whl/cpu
```

The download is large. The GPU version of the environment takes several GB of disk.

### 3. Add your settings (only for a remote database)

Skip this step to keep everything on this machine. Otherwise create `job-hunter/.env`:

```bash
JOBHUNTER_DATABASE_URL=libsql://name-org.turso.io     # or postgresql://user:password@host/dbname
JOBHUNTER_DATABASE_TOKEN=...                          # libSQL / Turso only
```

```bash
chmod 600 ~/job-suite/job-hunter/.env
```

- Keep the token on **one line**. A pasted token that wraps makes every database request fail.
- This file holds passwords. Do not paste it into a chat or commit it.

### 4. Check and start

```bash
cd ~/job-suite/job-hunter
./start.sh --check    # changes nothing
./start.sh --fix      # offers to fix what is missing
./start.sh            # starts the web app and the HTTP MCP server
```

`--fix` may offer to run a small scrape when it finds no jobs. Answer **no** if another
machine already fills your database.

### 5. Connect the agent

```bash
claude mcp add --scope user job-hunter -- ~/job-suite/job-hunter/jh mcp
claude mcp get job-hunter     # should say Connected
```

Then start a new Claude Code session, so it loads the tools.

This MCP server runs on your own machine, and needs no token or running web app. The web
app at http://127.0.0.1:5000 is optional: use it to browse results or to send tips.

**Say:** *"List my resumes."* If you get an answer, the setup works.

---

## Hunt for new listings

This scrapes the job sites and scores the new postings against every resume. It runs in the
background and can take hours.

**Say:**
- *"Start a fetch."*
- *"How is the fetch going?"*, or *"Give me an update every 30 minutes."*
- *"Fetch only circle8 and sevenstars."* (much faster than all sites)
- *"Only score, don't scrape."*
- *"Stop the fetch."* (scores already saved are kept)

What the agent does: `fetch_start`, then `fetch_status`, and `fetch_cancel` if you ask.

Good to know:
- There is no time estimate until the sites have been timed on this machine once.
- Results can be read while it runs, but the ranking is not complete yet.
- The fetch keeps running if you close the session. Periodic updates do not.
- A site can fail (for example a network error) while the others go on. Ask the agent which failed.
- To only check whether stored postings are still open, say *"Run a status check."*

---

## Adding a new worker profile

A profile is one person's resume plus where that person can work.

**Before you start:**
- Get the person's agreement. Their resume goes to the database and to the AI provider.
- Save the resume as a `.md` or `.txt` file. 500 tokens (about 220 words) or more scores reliably.

**Say:** *"Add a new worker profile from /full/path/to/resume.md."*

The agent asks you for:

| Question | Example |
|---|---|
| Name of the profile | "Alex, test automation" |
| Person's name, to hide it from the AI | the full name as written in the resume |
| Home city | Utrecht |
| Maximum travel time to the office, one way, in minutes (0 = remote only) | 90 |
| Car or public transport | public transport |
| Is fully remote fine? | yes |
| Accepted timezones for remote work | CET, or UTC-1 to +3 |
| Office work only in the Netherlands? | yes |

What the agent does: `resume_add` with the file **path**, so the contact details are read by
job-hunter and not by the agent. Then, if you agree, a score-only fetch.

**Say:** *"Score the listings for the new profile, without scraping."*

Good to know:
- Always give the person's name. Without it, the name is not filtered out.
- Filtering removes names, email addresses and phone numbers. It is no guarantee of anonymity.
- Location **lowers** the rank of a posting that does not fit. It never hides one.
- To change it later: *"Set the travel time for Alex to 60 minutes."* This applies at once.
- Email and phone (needed for tips) are entered by you, in the web app or with `./jh resume edit`.

---

## Hunting for the right job!

This finds the best recent matches and has the agent judge them.

**Say:** *"Judge the top 150 for Alex, then show me the new matches that are strong or possible."*

The steps:

1. **Fresh data.** *"When was the last fetch?"* If it is more than a day old, start one.
2. **Judge.** The agent reads each unjudged posting and marks it **strong**, **possible** or
   **no**, with a reason. Verdicts are saved, so nothing is judged twice unless the resume or
   the posting changes.
3. **Look.** *"Show only new strong and possible matches."* Each listing comes with city,
   remote work, reason and link.
4. **Check.** *"Are these still open?"* runs a status check. Check closing dates yourself too.
5. **Decide.**
   - *"Dismiss 123 and 456."*
   - *"I applied to 789."*
   - *"Reopen 123."*
6. **Tip someone.** *"Draft a tip for 789."* You open the mail from the web app and send it
   yourself. Then say *"I sent it."*

What the agent does: `shortlist`, `pending`, `show`, `verdict`, then `decide`, `tip_draft`
and `mark_tipped` only when you say so.

Good to know:
- "New" is the flag job-hunter puts on a listing. It is not a date filter.
- A **remote** job listed abroad may not accept someone in your country. Ask the employer.
- A posting marked remote may still ask for office days. Read the text.
- If many postings ask for a skill you have but your resume does not mention, add it and judge again.

---

## When something goes wrong

| Problem | What to do |
|---|---|
| Agent has no job-hunter tools | Run `claude mcp get job-hunter`, then start a new session |
| Database errors, or `--check` warns that there are no jobs | Check `.env`: URL correct, token on one line |
| Web page does not load | `~/job-suite/start.sh` |
| Something seems stuck | `~/job-suite/job-hunter/jh fetch-status`, log in `job-hunter/app/instance/fetch.log` |
| Stop the servers | `~/job-suite/start.sh --stop` (does not stop a fetch) |
| Restart everything | `~/job-suite/restart.sh` (also stops a running fetch) |
| Update to the newest version | `./start.sh --fix`, then `restart.sh` |
