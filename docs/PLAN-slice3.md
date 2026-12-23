# Slice 3: the whole single-user flow through an agent

Builds on slice 1; built second, before slice 2. Draft for review, 2026-12-23.

## Story

From my agent alone: add my resume, fetch listings, have the top N judged, go
through them, and dismiss or mark Applied.

## Already in slice 1

CLI, MCP server and skill with `shortlist`, `pending`, `show`, `verdict` and
`decide`.

## Status 2026-12-23: built, verified in one agent

| Requirement | State |
|---|---|
| `resume_list`, `resume_add` tools | done |
| `fetch_start`, `fetch_status`, `fetch_cancel`, one fetch at a time | done |
| Asynchronous use: returns at once, stage, progress, estimate, partial results | done (see below) |
| Skill: check the last fetch, judge, record decisions | done |
| `./jh mcp-config` and instructions per agent | done; only Claude Code tried |
| Verified in two agents | **open**: Claude Code done (add, fetch, judge, decide); Kimi or Vibe not tried |

## Asynchronous fetch

Added 2026-12-23: starting a scan can take long, so the agent must know it is a
background job.

- `fetch_start` returns within seconds (1.1 s measured); the status is written
  before the database is opened.
- `fetch_status` gives `stage` (starting, scraping, embedding), sites or listings
  done, `eta_seconds`, `eta_note` and `check_again_seconds`.
- The estimate covers the current stage only. Scraping uses earlier timings per
  site; scoring uses the rate so far. Without either it is null. A run with many
  cached listings makes the next estimate too low.
- Scores are saved every 25 listings, in mixed order, and `shortlist` works
  during the run.
- Ranking is not a stage: `shortlist` sorts the saved scores when asked.
- `fetch_cancel` stops the run (SIGTERM) with its scraper or matcher, state
  `cancelled`. Saved scores stay.

## Before each item

Verify that the functionality is not already built: search all three repos (code,
command line options, tests, docs). If it exists in part, extend it instead of
adding a second version, and note what was found in the to-do list.

## Work

### 1. Missing tools
- `resume_add` (text, or a path on the machine running the server) and
  `resume_list`.
- `fetch_start` returns at once; `fetch_status` reports progress, counts and
  errors per site. The job keeps running if the agent session ends.
- Only one fetch at a time, shared with the web app and CLI.

### 2. Skill
One loop: check the last fetch, offer a new one, judge what is pending, present
the results, record decisions.
- Present strong matches first, a few at a time, with the link.
- Judge in small batches and save each verdict at once, so an interrupted
  session loses nothing.

### 3. Setup per agent
- One command that prints the MCP configuration.
- Short instructions for each agent actually used, tested there. Where an agent
  has no MCP support, the CLI and the skill text do the same.

### Documentation
Update the documentation in every repo touched: README, `docs/DESIGN_DOC.md`, the
skill and this plan's status. The slice is not done before that.
Done 2026-12-23.

## Order

Fetch jobs, resume tools, skill loop, setup instructions.

## Verification

A fresh session in two different agents completes the flow on a copy of the data
without using the web app.

## Risks

- An agent may act on text in a posting. No tool sends anything or deletes
  anything, and `decide` can be reversed.
- Long fetches on the phone can outlast an agent session; hence start and status.
