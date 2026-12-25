# Feature request: general job requirements

**Requested:** 2026-12-24
**Status:** stub, not designed or planned
**Area:** web app, MCP server, verdicts

## Request

Create, read, update and delete general requirements that apply to every
resume, through both the web interface and the MCP server.

Examples:

- NOT salaried
- In the Netherlands

An LLM that gives verdicts through MCP should use these requirements.

## Related

The scraper stores every posting and filters nothing, so requirements like
these are applied on the job-hunter side. See also
`FEATURE-resume-requirements.md`.

## Open questions

- Free text, or structured fields?
- Do existing verdicts become outdated when a requirement changes?
