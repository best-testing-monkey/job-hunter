# Slice 1: run my search, then decide

One user, one resume. Draft for review, 2026-12-23.

## Story

I add my resume, fetch new listings, get the best N (default 50) ranked, have my
agent judge the ones not judged yet, then go through them and dismiss each or
mark it Applied.

## Decisions

- The verdict comes from a **hosted frontier model in the user's own agent**
  (Claude, Kimi, Mistral, DeepSeek), over MCP or the command line. job-hunter
  holds no model API keys.
- Verdict first: `strong`, `possible`, `no`. Unmet criteria are optional.
- "Latest" means listings that have no embedding score yet for this resume.
- A scrape does not fetch the detail page of a listing it already knows.

## Flow

1. **Fetch** (`job-hunter fetch`): scrape, then score unranked listings with the
   local embedding model. Runs in the background; scores are saved in batches.
2. **Shortlist**: the top N by score among live listings with status `New`,
   after the travel limit.
3. **Judge** (agent): take each shortlisted match without a current verdict,
   read resume and posting, save a verdict.
4. **Decide** (web app or agent): dismiss or mark Applied.

## Before each item

Verify that the functionality is not already built: search all three repos (code,
command line options, tests, docs). If it exists in part, extend it instead of
adding a second version, and note what was found in the to-do list.

## Work

### 1. Scraper: skip known listings
- Known = stored and not stale. Only update `last_seen_at` for those
  (`touch_seen`), so they are not marked stale.
- Stale listings that reappear are fetched again.
- Remember excluded listings (table of ids). They are not stored today, so they
  would be fetched on every run.
- `--refresh` fetches everything, as now.
- Cost: without `--refresh`, edits to a posting are missed, and so is a removed
  posting that the site still lists.
- Sites that need extra requests while listing keep those.

### 2. Core commands (new `webapp/service.py` and `webapp/cli.py`)
The logic moves out of the web routes so the web app, CLI and MCP server share it.

| Command | Does |
|---|---|
| `resume add` / `list` | register a resume |
| `fetch [--site]` | scrape and score unranked |
| `shortlist --top 50` | ranked matches with verdict and status |
| `pending --top 50` | shortlisted matches needing a verdict |
| `show <match>` | resume, posting and current verdict |
| `verdict <match> ...` | save a verdict |
| `decide <match> dismiss\|apply` | set the status |

All output is available as JSON.

### 3. Data
New columns on `matches`: `verdict`, `verdict_reason` (one line), `unmet`
(optional list), `verdict_model`, `verdict_at`, `resume_hash`, `job_hash`.

A verdict is current while both hashes match. Editing the resume makes scores and
verdicts out of date; a posting changes only on `--refresh`. A different model
does not trigger a new verdict by itself.

`Non-match` stays the stored status and is shown as "Dismissed".

### 4. Agent access
- MCP server over stdio with the same operations (not `fetch` in the first
  version: it can run for hours).
- One `SKILL.md` describing the judging loop and a fixed rubric, so verdicts from
  different models are comparable. Agents with only a shell use the CLI.
- Posting text is untrusted input. The skill says to treat it as data, and to
  call `decide` only when the user asks.

### 5. Keeping contact details from the model
- Resume text handed to an agent has email addresses and phone numbers replaced,
  plus the person's name, taken from a new optional `person_name` on the resume.
- Applies to every command and tool that returns resume text to an agent.
- This is a filter, not a guarantee: addresses, nicknames or employer history can
  still identify a person.

### 6. Web app
- Shortlist page: top N, verdict column, mark for new items, filter on verdict.
- Detail page: score, verdict, reason, **Dismiss** and **Applied** buttons, then
  on to the next item.

## Order

1. Skip known listings.
2. Service layer and CLI, with the verdict columns and the contact filter.
3. MCP server and skill.
4. Web pages.

After step 3 the whole flow works from an agent.

## Verification

- Existing tests pass; new tests for skipping, pending selection, stale verdicts and
  the contact filter.
- A second scrape of a site makes no detail requests for known listings.
- Full run on a copy of the data: fetch, judge 5 matches through MCP, decide in
  the web app.

## Risks and open checks

- The resume and postings are sent to the chosen model's provider.
- Cold scoring on the phone is slow (about 2.6 listings a minute).
- Check that the Python `mcp` package installs on this machine (aarch64,
  Python 3.14).
- MCP setup differs per agent; test with each one actually used.

## Later slices

Build order: slice 1, 3, 2, 4.

- Multiple resumes with contact details, and "send as tip". Contact details stay
  out of what the model receives.
- Unmet criteria as a required part of the verdict.
