"""One-time import of this machine's web app data into the remote database."""

import uuid
from pathlib import Path

from jobstore import files, importer

from webapp import db

_MATCH_COLUMNS = (
    "resume_id", "job_file", "title", "site", "location", "workplace",
    "source_url", "score", "computed_at", "status", "job_posted", *db.MATCH_TEXT_COLUMNS,
)
# A newer score wins; a status the user set (anything but New) is never lost.
_NEWER = "excluded.computed_at > matches.computed_at"
_MERGE = ", ".join(
    # A verdict is never blanked by a row that has none.
    f"{c} = COALESCE(excluded.{c}, matches.{c})" if c in db.MATCH_TEXT_COLUMNS
    else f"{c} = CASE WHEN {_NEWER} THEN excluded.{c} ELSE matches.{c} END"
    for c in _MATCH_COLUMNS[2:] if c != "status"
)


def import_local(url: str, instance_dir: str | Path, log=print) -> None:
    """Import instance/matches.db and the resume files it refers to."""
    source = Path(instance_dir) / "matches.db"
    if not source.is_file():
        return
    remote = db.get_connection(url)
    importer.ensure_schema(remote)
    db.init_db(remote)
    if importer.done(remote, source):
        return

    existing = {(r["name"], r["content"]): r["id"] for r in db.list_resumes(remote)}
    ids, paths = {}, []
    for row in importer.read_sqlite(source, "SELECT * FROM resumes"):
        file = Path(row["file_path"])
        content = row.get("content")
        if content is None and file.is_file():
            content = file.read_text()
        new_id = existing.get((row["name"], content))
        if new_id is None:
            new_id = remote.execute(
                "INSERT INTO resumes (name, file_path, created_at, content, home_city, "
                "max_travel_minutes, travel_mode, person_name, email, phone, notes, top_n, "
                "nl_or_remote, accepts_remote, tz_min, tz_max) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) RETURNING id",
                (row["name"], f"importing-{uuid.uuid4()}", row["created_at"], content,
                 row.get("home_city"), row.get("max_travel_minutes"),
                 row.get("travel_mode") or "car", row.get("person_name"),
                 *(row.get(c) for c in (*db.CONTACT_COLUMNS, "top_n")),
                 row.get("nl_or_remote") or 0,
                 1 if row.get("accepts_remote") is None else row["accepts_remote"],
                 row.get("tz_min"), row.get("tz_max")),
            ).fetchone()[0]
            existing[(row["name"], content)] = new_id
        ref = f"db://resumes/{new_id}.md"
        remote.execute("UPDATE resumes SET file_path = ? WHERE id = ?", (ref, new_id))
        if content is not None:
            # The local mtime keeps cached embeddings of this resume valid.
            mtime_ns = file.stat().st_mtime_ns if file.is_file() else None
            files.write("resumes", f"{new_id}.md", content.encode(), mtime_ns)
        paths.append((str(file.resolve()), ref))
        ids[row["id"]] = new_id

    matches = []
    for values in importer.read_sqlite(source, "SELECT * FROM matches"):
        if values["resume_id"] not in ids:
            continue
        values["resume_id"] = ids[values["resume_id"]]
        if not values["job_file"].startswith("db://"):
            values["job_file"] = f"db://jobs/{Path(values['job_file']).name}"
        matches.append(tuple(values.get(c) for c in _MATCH_COLUMNS))
    remote.executemany(
        f"INSERT INTO matches ({', '.join(_MATCH_COLUMNS)}) "
        f"VALUES ({', '.join('?' * len(_MATCH_COLUMNS))}) "
        f"ON CONFLICT (resume_id, job_file) DO UPDATE SET {_MERGE}, "
        "status = CASE WHEN matches.status = 'New' THEN excluded.status ELSE matches.status END",
        matches,
    )
    importer.record_paths(remote, paths)
    importer.mark(remote, source)
    log(f"import: {len(ids)} resumes and {len(matches)} matches from {source}")
