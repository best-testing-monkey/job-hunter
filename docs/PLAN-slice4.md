# Slice 4: several resumes through an agent

Builds on slices 2 and 3; built last. Draft for review, 2026-12-23.

## Status 2026-12-23: built, verified with Claude Code

| Requirement | State |
|---|---|
| `resume_list` with counts, no contact details | done |
| `shortlist` and `pending` for one or all | done |
| `tip_draft`, `mark_tipped` | done |
| Contact details only through web app or CLI | done |
| Skill: one resume at a time, summary per resume | done |
| Verification with two made-up resumes | done in Claude Code; other agents not tried |

## Story

From my agent: fetch once, have the top N judged for every resume, go through
them per person, and dismiss, mark Applied or send a tip.

## Before each item

Verify that the functionality is not already built: search all three repos (code,
command line options, tests, docs). If it exists in part, extend it instead of
adding a second version, and note what was found in the to-do list.

## Work

### 1. Tools
- `resume_list` returns id, label and counts, never contact details.
- `shortlist` and `pending` accept one resume or all.
- `tip_draft` returns a subject and message without a recipient, plus a link to
  the match in the web app, where the mail is opened with the address filled in.
- `mark_tipped`, only after the user says the mail was sent.
- Contact details are entered in the web app or CLI, not through the agent.

### 2. Skill
- Work through one resume at a time: read the resume once, then its postings.
  This saves tokens and avoids mixing people up.
- Every verdict and decision names the match, which belongs to one resume.
- End with a summary per resume: new, strong, decided.

### Documentation
Update the documentation in every repo touched: README, `docs/DESIGN_DOC.md`, the
skill and this plan's status. The slice is not done before that.

## Order

Tools across resumes, tip draft, skill update.

## Verification

With two made-up resumes: each gets its own verdicts and decisions, and no tool
result contains a stored email address or phone number.

## Risks

- Token use grows with resumes times N. With 5 resumes and N = 10 that is up to
  50 postings in a first run; later runs judge only new ones.
- The limits of the contact filter (slice 1) apply.
