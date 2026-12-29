"""job-hunter on the command line: python -m webapp.cli <command>.

Results are printed as JSON on stdout; progress goes to stderr.
"""

import argparse
import json
import sys
from pathlib import Path

from webapp import db, service

LAUNCHER = Path(__file__).resolve().parents[2] / "jh"


def mcp_config() -> str:
    server = {"command": str(LAUNCHER), "args": ["mcp"]}
    return (
        "Claude Code:\n"
        f"  claude mcp add job-hunter -- {LAUNCHER} mcp\n\n"
        "Kimi Code CLI:\n"
        f"  kimi mcp add --transport stdio job-hunter -- {LAUNCHER} mcp\n\n"
        "Mistral Vibe (~/.vibe/config.toml):\n"
        "  [[mcp_servers]]\n"
        '  name = "job-hunter"\n'
        '  transport = "stdio"\n'
        f"  command = {json.dumps(str(LAUNCHER))}\n"
        '  args = ["mcp"]\n\n'
        "Agents configured with JSON:\n"
        f"{json.dumps({'mcpServers': {'job-hunter': server}}, indent=2)}\n\n"
        "Over HTTP, for a client that only reaches this machine over localhost:\n"
        "  start ./start.sh, which shows the address and the token.\n\n"
        "Other agents: see README.md. The MCP server gives the agent its instructions."
    )


def parser() -> argparse.ArgumentParser:
    top = argparse.ArgumentParser(prog="webapp.cli", description=__doc__)
    commands = top.add_subparsers(dest="command", required=True)

    resume = commands.add_parser("resume", help="add, edit or list resumes")
    actions = resume.add_subparsers(dest="action", required=True)
    add = actions.add_parser("add")
    add.add_argument("--name", required=True, help="label for this resume")
    add.add_argument("--file", required=True, help="resume in markdown or text")
    add.add_argument("--person-name", help="removed from what an agent sees")
    edit = actions.add_parser("edit")
    edit.add_argument("--resume", type=int)
    edit.add_argument("--name")
    edit.add_argument("--file")
    edit.add_argument("--person-name")
    for action in (add, edit):
        action.add_argument("--email", help="for tips; removed from what an agent sees")
        action.add_argument("--phone")
        action.add_argument("--notes")
        action.add_argument("--top", type=int, help="matches listed for this resume")
        # Location: "" clears a value.
        action.add_argument("--home-city")
        action.add_argument("--max-travel-minutes", help="to the office; 0 = fully remote only")
        action.add_argument("--travel-mode", help="car or transit")
        action.add_argument("--accepts-remote", help="yes or no")
        action.add_argument("--tz-min", help="earliest UTC offset for remote work, e.g. -1")
        action.add_argument("--tz-max", help="latest UTC offset for remote work, e.g. +3")
        action.add_argument("--netherlands-or-remote", help="office work only in NL: yes or no")
    actions.add_parser("list")

    fetch = commands.add_parser("fetch", help="scrape, then score new listings")
    fetch.add_argument("--site", action="append", help="repeatable; default all")
    fetch.add_argument("--refresh", action="store_true", help="re-fetch known listings")
    fetch.add_argument("--no-scrape", action="store_true", help="only score")
    fetch.add_argument("--background", action="store_true",
                       help="return at once; follow with fetch-status")
    check = commands.add_parser(
        "status-check", help="only check whether stored postings are still open")
    check.add_argument("--site", action="append", help="repeatable; default all")
    check.add_argument("--background", action="store_true",
                       help="return at once; follow with fetch-status")
    commands.add_parser("fetch-status", help="the running or last fetch")
    commands.add_parser("fetch-cancel", help="stop the running fetch")
    commands.add_parser("mcp-config", help="how to connect an agent")

    for name, text in (("shortlist", "best undecided matches"),
                       ("pending", "shortlisted matches without a verdict")):
        command = commands.add_parser(name, help=text)
        command.add_argument("--resume", type=int, help="default: all")
        command.add_argument("--top", type=int, help="per resume")

    gone = commands.add_parser("expired", help="matches whose posting has expired")
    gone.add_argument("--resume", type=int, help="default: all")

    show = commands.add_parser("show", help="resume, posting and verdict of a match")
    show.add_argument("match", type=int)
    show.add_argument("--no-resume", action="store_true", help="leave the resume text out")
    for name, text in (("tip-draft", "message suggesting a match to the resume's owner"),
                       ("mark-tipped", "record that the tip was sent")):
        commands.add_parser(name, help=text).add_argument("match", type=int)
    verdict = commands.add_parser("verdict", help="save a verdict")
    verdict.add_argument("match", type=int)
    verdict.add_argument("verdict", choices=service.VERDICTS)
    verdict.add_argument("--reason")
    verdict.add_argument("--unmet", action="append", help="repeatable")
    verdict.add_argument("--model", help="model that judged")
    decide = commands.add_parser("decide", help="dismiss, mark applied or reopen")
    decide.add_argument("match", type=int)
    decide.add_argument("decision", choices=list(service.DECISIONS))
    return top


def run(args, conn, resumes_dir):
    if args.command == "resume":
        if args.action == "list":
            return service.list_resumes(conn)
        details = {"email": args.email, "phone": args.phone, "notes": args.notes,
                   "top_n": args.top}
        if error := service.check_details(details):
            raise service.ServiceError(error)
        location = {name: getattr(args, name) for name in service.LOCATION_SETTINGS
                    if getattr(args, name) is not None}
        if args.action == "add":
            resume_id = service.add_resume(
                conn, resumes_dir, args.name, path=str(Path(args.file).resolve()),
                person_name=args.person_name, location=location)
            db.set_resume_details(conn, resume_id, **details)
            return {"id": resume_id}
        content = Path(args.file).read_text() if args.file else None
        if content is not None and not content.strip():
            raise service.ServiceError(f"{args.file} is empty")
        resume = service.get_resume(conn, args.resume)
        service.location_values(resume, **location)  # fail before changing anything
        db.update_resume(
            conn, resume["id"], args.name or resume["name"],
            content if content is not None else resume["content"], args.person_name,
        )
        db.set_resume_details(conn, resume["id"], **details)
        service.set_location(conn, resume["id"], **location)
        return {"id": resume["id"]}
    if args.command in ("shortlist", "pending"):
        return service.listing(conn, args.resume, args.top, args.command == "pending")
    if args.command == "expired":
        return service.expired(conn, args.resume)
    if args.command == "show":
        return service.show(conn, args.match, not args.no_resume)
    if args.command == "tip-draft":
        return service.tip_draft(conn, args.match)
    if args.command == "mark-tipped":
        return service.mark_tipped(conn, args.match)
    if args.command == "verdict":
        service.save_verdict(conn, args.match, args.verdict, args.reason, args.unmet, args.model)
        return {"saved": args.match}
    return {"status": service.decide(conn, args.match, args.decision)}


def main(argv: list[str] | None = None) -> None:
    args = parser().parse_args(argv)
    try:
        # These need no database, so they work while it is unreachable or busy.
        if args.command == "mcp-config":
            print(mcp_config())
            return
        if args.command == "fetch-status":
            print(json.dumps(service.fetch_status(), indent=2))
            return
        if args.command == "fetch-cancel":
            print(json.dumps(service.fetch_cancel(), indent=2))
            return
        if args.command == "status-check" and args.background:
            print(json.dumps(service.fetch_start(args.site, check_only=True), indent=2))
            return
        if args.command == "fetch" and args.background:
            started = service.fetch_start(args.site, args.refresh, args.no_scrape)
            print(json.dumps(started, indent=2))
            return
        if args.command == "fetch":  # opens the database itself, after its status
            result = service.fetch(
                None, args.site, args.refresh, args.no_scrape,
                progress=lambda m: print(m, file=sys.stderr, flush=True),
            )
        elif args.command == "status-check":
            result = service.fetch(
                sites=args.site, check_only=True,
                progress=lambda m: print(m, file=sys.stderr, flush=True),
            )
        else:
            result = run(args, *service.open_database())
        print(json.dumps(result, indent=2))
    except (service.ServiceError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
