"""Housekeeping used by start.sh: python -m webapp.admin <command>.

Works on the configured remote database, or on instance/matches.db without one.
"""

import argparse
import socket
from pathlib import Path

import jobstore

from webapp import db

INSTANCE = Path(__file__).resolve().parents[1] / "instance"


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="webapp.admin", description=__doc__)
    parser.add_argument(
        "command", choices=["resume-ids", "clear-stale-flags", "job-count", "import-local"]
    )
    command = parser.parse_args(argv).command
    url = jobstore.database_url()

    if command == "job-count":
        if url:
            jobstore.files.ensure_schema(jobstore.shared())
            print(len(jobstore.files.names("jobs")))
        else:
            print(len(list((INSTANCE.parents[1] / "scraper" / "jobs").glob("*.md"))))
        return
    if command == "import-local":
        if not url:
            parser.error(f"set {jobstore.ENV_URL}")
        from webapp.import_local import import_local

        import_local(url, INSTANCE)
        return

    target = url or str(INSTANCE / "matches.db")
    if not url and not Path(target).is_file():
        return
    conn = db.get_connection(target)
    db.init_db(conn)
    if command == "resume-ids":
        print(*[r["id"] for r in db.list_resumes(conn)])
    else:
        # No server runs on this host, so a rematch it started died with it.
        count = conn.execute(
            "UPDATE resumes SET rematch_running = 0 WHERE rematch_running = 1 "
            "AND (rematch_host IS NULL OR rematch_host = ?)",
            (socket.gethostname(),),
        ).rowcount
        conn.commit()
        if count:
            print(f"cleared stale rematch flag on {count} resume(s) (left over from a killed server)")


if __name__ == "__main__":
    main()
