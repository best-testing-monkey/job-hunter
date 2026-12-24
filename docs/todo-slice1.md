# Slice 1 to-do

Plan: `PLAN-slice1.md`. Branch `slice1` in each repo touched.

Before each item: verify that the functionality is not already built (all three
repos: code, command line options, tests, docs). Extend what exists, and note the
finding here.

## Scraper
- [x] 1. Skip the detail fetch of known listings; `--refresh` fetches everything
- [x] 2. Remember excluded listings so they are not fetched again

## Core (app)
- [x] 3. Verdict, hash and `person_name` columns
- [x] 4. Contact filter
- [x] 5. Score only unranked listings; redo scores when the resume changed
- [x] 6. Service layer: shortlist, pending, show, verdict, decide
- [x] 7. `fetch`: scrape, then score
- [x] 8. Command line (`webapp/cli.py`)

## Agent access
- [x] 9. MCP server (first check that the `mcp` package installs here)
- [x] 10. `SKILL.md` with the judging rubric

## Web app
- [x] 11. Shortlist page
- [x] 12. Detail page with verdict and Dismiss / Applied

## Finish
- [x] 13. READMEs and design doc
- [x] 14. Verification run from the plan, on a copy of the data

## Findings

- 1, 2: not present before; `touch_seen` existed and is reused. A listing without
  its markdown file is fetched again. Delisting detection and source-link rewrites
  for listed, known postings now need `--refresh`. Checked on working_nomads:
  second run 4 s instead of 75 s, 36 of 36 stored listings skipped. 754 tests pass.
- 3-8: none present. Reused: travel filter, stale checks, `run_embed_match`
  (now also takes a file list), remote import (now carries the new columns).
  Departure from the plan: verdicts have their own `verdict_resume_hash` and
  `verdict_job_hash`, so rescoring cannot make an old verdict look current.
  Added `decide reopen` and `resume edit`. Real run on 3 listings: 92 s, then 0
  to score. 162 app tests pass, 6 skipped (real database servers).
- 9, 10: none present. `mcp` 2.3 installs on this machine (API differs from 1.x:
  `MCPServer`). Added a `jh` launcher that reads `.env` for both CLI and server.
  Checked with an MCP client over stdio; not yet with a real agent.
- 11, 12: the match list and detail page existed; added a shortlist page next to
  them and verdict and buttons on the detail page. "new" means first scored in
  the last 2 days. Status `Non-match` is now labelled "Dismissed".
- 14, partly done: a copy of the real database upgraded and rescored its 37
  matches from the cache in 37 s, pages rendered, the original file is unchanged.
  Command line and MCP checked with a made-up resume. Still open: judging with a
  real agent; the new columns against a real Postgres or libSQL server (those
  tests were skipped).
- 14, completed 2026-12-23: a Claude Code session on an isolated copy judged 3
  matches and dismissed one (the plan said 5). The new columns, the upgrade of a
  database made by older code and the full flow were checked against local
  Postgres and libSQL servers. A hosted database over a real network was not tried.
