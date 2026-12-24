# Finding: MCP does not tell agents to leave open/expired checks to the scraper

**Reported:** 2026-12-24
**Area:** MCP server (instructions and tools)

## Summary

Nothing in the MCP connection says who checks whether a posting is still open.
An agent therefore opens posting pages itself. That is the scraper's job: it has
the access and the measures against rate limiting that the agent lacks.

Two changes:

1. Say so in the MCP server instructions.
2. Offer the status check as its own MCP command, limited to once per 24 hours.

## Current behaviour

- The server instructions cover judging, decisions, tips and asynchronous
  fetching. They say nothing about checking whether a posting is open.
- There is no command to check posting status without starting a fetch. A fetch
  also scrapes and scores, and can take hours.

Example, 2026-12-24: while judging matches, the agent opened posting pages
itself. Several attempts failed:

| Site | Result |
|---|---|
| Sevenstars | HTTP 429 (too many requests), twice |
| Ictergezocht | HTTP 401 |
| Wearedevelopers | HTTP 403 |

So the check was unreliable, and it added requests to sites the scraper also
has to visit.

## Expected

### 1. Server instructions

Add to the instructions in `app/webapp/mcp_server.py`, for example:

> Never open a posting's page yourself to check whether it is still open or
> expired: that is the scraper's job. Rely on what job hunter returns. If the
> user doubts a posting is still open, offer a status check.

### 2. Separate status check command

- A command (for example `status_check_start`) rechecks the open stored
  postings for 404/410, redirects to an overview page and expiry messages.
  It does not look for new listings and does not score.
- It runs in the background, like `fetch_start`. `fetch_status`, or a matching
  status command, reports progress, how many postings were checked, how many
  expired and which checks failed.
- The server allows **one run per 24 hours**. An earlier request is refused,
  with the time of the last run and the time the next one is allowed. The limit
  is enforced by the server, not left to the agent.
- It runs only when explicitly triggered, and only when the user asks.
- Expired postings are handled as described in
  `BUG-rescan-expired-postings.md`.

## Acceptance criteria

- [ ] The server instructions tell agents not to check posting pages themselves.
- [ ] The status check can be started without scraping for new listings or
      scoring.
- [ ] A second request within 24 hours is refused and states when the next run
      is allowed.
- [ ] The limit still holds after the MCP server restarts.
- [ ] A check that fails (timeout, block, 401/403/429) leaves the posting
      unchanged and is reported.

## Open questions

- Should a new scrape still recheck stored postings, or should rechecking happen
  only through the new command? Keeping both means a posting must still be
  checked at most once per 24 hours.
- Does a run that fails or is cancelled count towards the limit?
