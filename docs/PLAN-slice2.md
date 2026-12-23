# Slice 2: several resumes, with tips

Web app. Builds on slice 1; built after slice 3. Draft for review, 2026-12-23.

## Story

I add several resumes with their owners' contact details, fetch listings once,
get the best N (default 10) per resume judged, and for each either dismiss it,
mark it Applied, or send it to that person as a tip.

## Status 2026-12-23: built

| Requirement | State |
|---|---|
| Contact details (web and CLI), removed with the resume | done |
| Fetch scores every resume; one failure does not stop the others | done |
| Index across resumes: top N, verdict filter, shared listings, actions | done |
| Tips: prefilled mail, Mark as tipped | done; not tried with a real mail program |
| Contact filter covers the stored email and phone | done |
| Documentation | done |

Judging per resume uses the slice 3 tools with a `resume_id`.

## Already there

Several resumes, and matches, status and travel limit per resume.
From slice 1: `person_name`, the shortlist page per resume, and `fetch` already
scores every resume. So work item 2 only needs checking, and item 3 builds on the
existing page.

## Before each item

Verify that the functionality is not already built: search all three repos (code,
command line options, tests, docs). If it exists in part, extend it instead of
adding a second version, and note what was found in the to-do list.

## Work

### 1. Contact details
- New columns on `resumes`: `email`, `phone`, `notes` (`person_name` comes from
  slice 1). All optional, except that a tip needs `email`.
- Fields on the new and edit resume pages; `resume add` / `edit` on the CLI.
- Deleting a resume also deletes its contact details, matches and tips.

### 2. Fetch for all resumes
- Scrape once, then score every resume. Listing embeddings are cached, so an
  extra resume costs little.
- One resume failing does not stop the others.

### 3. Index across resumes
- One page with each resume's top N, grouped by resume, filter on verdict.
- N is set per resume (default 10).
- A listing that appears for several people is marked as such.
- Actions apply to that resume only.

### 4. Tips
- **Send tip** on the detail page opens a prefilled mail (`mailto:`) in the
  user's own mail program: title, client, location, link and an editable note.
  The verdict is not included.
- The app cannot see whether the mail was sent, so the user confirms with
  **Mark as tipped**. That sets status `Tipped` and `tipped_at`.
- `Tipped` leaves the shortlist, like `Dismissed` and `Applied`. A tipped match
  can later be set to `Applied`.
- The app holds no mail password and sends nothing itself.

### 5. Contact filter
- The filter from slice 1 also replaces the stored email and phone.

### 6. Documentation
Update the documentation in every repo touched: README, `docs/DESIGN_DOC.md`, the
skill and this plan's status. The slice is not done before that.

## Order

Contact details and filter, fetch for all, index, tips.

## Verification

- Existing tests pass; filtering, per-resume shortlist and status changes tested.
- Two test resumes with made-up details: one listing dismissed for one stays
  visible for the other.

## Risks

- This stores other people's personal data. Get their agreement, including for
  sending the resume to a model provider and to a remote database if used.
- The repositories are public: test data must be made up.

## Out of scope

Through an agent, for several resumes (slice 4):
- tools across all resumes at once (`shortlist` and `pending` for "all", counts
  in `resume_list`);
- `tip_draft` and `mark_tipped`; the agent's `decide` does not learn to set
  `Tipped`;
- skill changes for working through resumes one by one.

Through an agent, for one resume (slice 3): adding a resume and fetching.

In no planned slice:
- sending mail from the app;
- tracking replies or what the person did with a tip;
- separate logins, or access for the people whose resumes these are.

What slice 1 already gives an agent stays as it is: `resume_list`, and the other
tools with a `resume_id`.
