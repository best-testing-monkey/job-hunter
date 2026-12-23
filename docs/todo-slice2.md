# Slice 2 to-do

Plan: `PLAN-slice2.md`. Branch `slice2` (on top of `slice1`), job-hunter only.

Before each item: verify that the functionality is not already built (all three
repos: code, command line options, tests, docs). Extend what exists, and note the
finding here.

Checked before starting: no email, phone, notes or tip handling exists anywhere.
Already there: fetch scores every resume, a shortlist page per resume,
`person_name`, deleting a resume deletes its matches, the posting's client is
parsed.

- [x] 1. Columns: `resumes.email`, `phone`, `notes`, `top_n`; `matches.tipped_at`;
      status `Tipped`; import of the new columns
- [x] 2. Contact details in the web forms and `resume add` / `edit`
- [x] 3. Contact filter also replaces the stored email and phone
- [x] 4. One resume failing does not stop the fetch for the others
- [x] 5. Index across resumes: top N per resume, verdict filter, shared listings
      marked, actions per resume
- [x] 6. Tips: prefilled mail, Mark as tipped
- [x] 7. Tests, including upgrade of an existing database
- [x] 8. Verification with two made-up resumes, also on Postgres and libSQL
- [x] 9. Documentation: README, `docs/DESIGN_DOC.md`, skill, plan status

## Findings
- 4: an unexpected error (not a matcher failure) stopped the other resumes; fixed.
- 8: two made-up resumes, real matcher, pages checked in a browser, on a database
  left by slice 1. Tests also pass on Postgres and libSQL. The `mailto:` link was
  checked, not opened in a mail program. Fixed on the way: unstyled email and
  phone fields; rank and score ran together in the tables.
