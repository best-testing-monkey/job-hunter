# Slice 4 to-do

Plan: `PLAN-slice4.md`. Branch `slice4` (on top of `slice2`), job-hunter only.

Before each item: verify that the functionality is not already built (all three
repos: code, command line options, tests, docs). Extend what exists, and note the
finding here.

Checked before starting: one fetch already scores every resume; `resume_list`
returns id and label without counts; `shortlist` and `pending` take one resume;
there is no `tip_draft` or `mark_tipped`; `decide` cannot set `Tipped`; the tip
mail itself exists (`service.tip`, slice 2).

- [x] 1. `resume_list` with counts per resume
- [x] 2. `shortlist` and `pending` for one resume or all
- [x] 3. `show` names the resume and can leave its text out
- [x] 4. `tip_draft` and `mark_tipped`
- [x] 5. The same on the command line
- [x] 6. Skill: one resume at a time, tips, summary per resume
- [x] 7. Tests: two made-up resumes, no stored contact detail in any tool result
- [x] 8. Verification with a real agent over MCP
- [x] 9. Documentation: README, `docs/DESIGN_DOC.md`, skill, plan status

## Findings
- 2: an agent would have got 50 per resume while the web index showed 10; the
  default now follows the resume's `top_n`.
- 8: two Claude Code sessions over MCP on two made-up resumes: each resume read
  once, one dismissal as asked, a tip drafted and marked only after "sent". No
  stored contact detail in the session log. A label that was only a name showed
  as `[name]`; now `Resume <id>`.
