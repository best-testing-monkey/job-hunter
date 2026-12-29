import socket
import sqlite3
import uuid
from datetime import datetime, timezone

import jobstore

_SQLITE_TYPES = jobstore.Database.types
_initialised: set[str] = set()
# resume_hash/job_hash: what the score was computed from; verdict_*: what was judged.
MATCH_TEXT_COLUMNS = (
    "resume_hash", "job_hash", "verdict", "verdict_reason", "unmet",
    "verdict_model", "verdict_at", "verdict_resume_hash", "verdict_job_hash",
    "first_scored_at", "tipped_at", "city", "country", "timezone",
)
# Optional details of a resume's owner: never sent to an agent. top_n is the
# number of matches listed for this resume.
CONTACT_COLUMNS = ("email", "phone", "notes")


def get_connection(db_path: str) -> sqlite3.Connection:
    """A sqlite3 connection for a file path, or for a database URL the shared
    jobstore connection, which offers the same execute() and row access."""
    if "://" in db_path:
        jobstore.configure(db_path)
        return jobstore.shared()
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    # A rematch writes from a background thread while the request thread (or
    # a page reload) may hold a read connection open on the same file —
    # without this, SQLite raises "database is locked" immediately instead
    # of waiting, which silently truncates an in-progress rematch's writes.
    conn.execute("PRAGMA busy_timeout = 5000")
    return conn


def init_db(conn: sqlite3.Connection) -> None:
    remote = isinstance(conn, jobstore.Database)
    if remote and jobstore.database_url() in _initialised:
        return  # every statement is a network round trip: once per process
    types = conn.types if remote else _SQLITE_TYPES
    conn.execute("""
        CREATE TABLE IF NOT EXISTS resumes (
            id {pk},
            name TEXT NOT NULL,
            file_path TEXT NOT NULL UNIQUE,
            created_at TEXT NOT NULL,
            content TEXT,
            rematch_running INTEGER NOT NULL DEFAULT 0
        )
    """.format(**types))
    conn.execute("""
        CREATE TABLE IF NOT EXISTS matches (
            id {pk},
            resume_id {bigint} NOT NULL REFERENCES resumes(id),
            job_file TEXT NOT NULL,
            title TEXT NOT NULL,
            site TEXT NOT NULL,
            location TEXT,
            workplace TEXT,
            source_url TEXT,
            score REAL NOT NULL,
            computed_at TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'New',
            job_posted TEXT,
            UNIQUE(resume_id, job_file)
        )
    """.format(**types))
    if remote:
        existing = conn.columns("resumes")
    else:
        existing = {row["name"] for row in conn.execute("PRAGMA table_info(resumes)")}
    for column, ddl in (
        ("home_city", "home_city TEXT"),
        ("max_travel_minutes", "max_travel_minutes INTEGER"),
        ("travel_mode", "travel_mode TEXT DEFAULT 'car'"),
        ("rematch_host", "rematch_host TEXT"),
        ("person_name", "person_name TEXT"),
        *((c, f"{c} TEXT") for c in CONTACT_COLUMNS),
        ("top_n", "top_n INTEGER"),
        ("nl_or_remote", "nl_or_remote INTEGER DEFAULT 0"),
        ("accepts_remote", "accepts_remote INTEGER DEFAULT 1"),
        # UTC offsets accepted for fully remote work; NULL is any.
        ("tz_min", "tz_min REAL"),
        ("tz_max", "tz_max REAL"),
    ):
        if column not in existing:
            conn.execute(f"ALTER TABLE resumes ADD COLUMN {ddl}")
    if remote:
        existing = conn.columns("matches")
    else:
        existing = {row["name"] for row in conn.execute("PRAGMA table_info(matches)")}
    for column in MATCH_TEXT_COLUMNS:
        if column not in existing:
            conn.execute(f"ALTER TABLE matches ADD COLUMN {column} TEXT")
    conn.commit()
    if remote:
        _initialised.add(jobstore.database_url())


def get_travel_settings(conn: sqlite3.Connection, resume_id: int) -> dict | None:
    row = get_resume(conn, resume_id)
    if row is None:
        return None
    return {
        "home_city": row["home_city"],
        "max_travel_minutes": row["max_travel_minutes"],
        "travel_mode": row["travel_mode"] or "car",
    }


def set_travel_settings(
    conn: sqlite3.Connection,
    resume_id: int,
    home_city: str | None,
    max_travel_minutes: int | None,
    travel_mode: str = "car",
) -> None:
    if travel_mode not in ("car", "transit"):
        raise ValueError(f"Invalid travel mode: {travel_mode}")
    conn.execute(
        "UPDATE resumes SET home_city = ?, max_travel_minutes = ?, travel_mode = ? WHERE id = ?",
        (home_city, max_travel_minutes, travel_mode, resume_id),
    )
    conn.commit()


LOCATION_COLUMNS = (
    "home_city", "max_travel_minutes", "travel_mode", "accepts_remote", "tz_min", "tz_max",
    "nl_or_remote",
)


def set_location_settings(conn, resume_id: int, values: dict) -> None:
    """Set the given location columns; a None value clears one."""
    for column, value in values.items():
        if column not in LOCATION_COLUMNS:
            raise ValueError(f"Unknown location setting: {column}")
        conn.execute(f"UPDATE resumes SET {column} = ? WHERE id = ?", (value, resume_id))
    conn.commit()


def get_resume(conn: sqlite3.Connection, resume_id: int) -> sqlite3.Row | None:
    cursor = conn.execute("SELECT * FROM resumes WHERE id = ?", (resume_id,))
    return cursor.fetchone()


def list_resumes(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    cursor = conn.execute("SELECT * FROM resumes")
    return cursor.fetchall()


def upsert_match(
    conn: sqlite3.Connection,
    resume_id: int,
    job_file: str,
    title: str,
    site: str,
    location: str | None,
    workplace: str | None,
    source_url: str | None,
    score: float,
    computed_at: str,
    job_posted: str | None = None,
    resume_hash: str | None = None,
    job_hash: str | None = None,
    city: str | None = None,
    country: str | None = None,
    timezone: str | None = None,
) -> None:
    conn.execute(
        """
        INSERT INTO matches (resume_id, job_file, title, site, location, workplace, source_url, score, computed_at, job_posted, resume_hash, job_hash, first_scored_at, city, country, timezone)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(resume_id, job_file) DO UPDATE SET
            title=excluded.title,
            site=excluded.site,
            location=excluded.location,
            workplace=excluded.workplace,
            source_url=excluded.source_url,
            score=excluded.score,
            computed_at=excluded.computed_at,
            job_posted=excluded.job_posted,
            resume_hash=excluded.resume_hash,
            job_hash=excluded.job_hash,
            city=excluded.city,
            country=excluded.country,
            timezone=excluded.timezone
        """,
        (resume_id, job_file, title, site, location, workplace, source_url, score, computed_at, job_posted, resume_hash, job_hash, computed_at, city, country, timezone),
    )
    conn.commit()


def get_matches(
    conn: sqlite3.Connection,
    resume_id: int,
    order_by: str = "score",
) -> list[sqlite3.Row]:
    allowed_columns = {"score", "title", "site"}
    if order_by not in allowed_columns:
        order_by = "score"

    query = f"SELECT * FROM matches WHERE resume_id = ? ORDER BY {order_by}"
    if order_by == "score":
        query += " DESC"

    cursor = conn.execute(query, (resume_id,))
    return cursor.fetchall()


def get_match(conn: sqlite3.Connection, match_id: int) -> sqlite3.Row | None:
    cursor = conn.execute("SELECT * FROM matches WHERE id = ?", (match_id,))
    return cursor.fetchone()


def update_match_status(conn: sqlite3.Connection, match_id: int, status: str) -> None:
    valid_statuses = {"New", "Non-match", "Applied", "Done", "Tipped"}
    if status not in valid_statuses:
        raise ValueError(f"Invalid status: {status}")
    conn.execute(
        "UPDATE matches SET status = ? WHERE id = ?",
        (status, match_id),
    )
    if status == "Tipped":  # kept when the status later moves on
        conn.execute(
            "UPDATE matches SET tipped_at = ? WHERE id = ?",
            (datetime.now(timezone.utc).isoformat(), match_id),
        )
    conn.commit()


def save_verdict(conn, match_id: int, verdict: str, reason, unmet, model,
                 at: str, resume_hash: str, job_hash: str) -> None:
    conn.execute(
        "UPDATE matches SET verdict = ?, verdict_reason = ?, unmet = ?, verdict_model = ?, "
        "verdict_at = ?, verdict_resume_hash = ?, verdict_job_hash = ? WHERE id = ?",
        (verdict, reason, unmet, model, at, resume_hash, job_hash, match_id),
    )
    conn.commit()


def create_resume(
    conn: sqlite3.Connection,
    resumes_dir: str,
    name: str,
    content: str,
    person_name: str | None = None,
) -> int:
    created_at = datetime.now(timezone.utc).isoformat()
    # file_path is unique and not yet known: a throwaway value, so two
    # creators sharing a database cannot collide.
    resume_id = conn.execute(
        "INSERT INTO resumes (name, file_path, created_at, content, person_name) "
        "VALUES (?, ?, ?, ?, ?) RETURNING id",
        (name, f"new-{uuid.uuid4()}", created_at, content, (person_name or "").strip() or None),
    ).fetchall()[0][0]
    conn.commit()

    directory = jobstore.path(resumes_dir)
    directory.mkdir(parents=True, exist_ok=True)
    file_path = str(directory / f"{resume_id}.md")
    jobstore.path(file_path).write_text(content)

    conn.execute(
        "UPDATE resumes SET file_path = ? WHERE id = ?",
        (file_path, resume_id),
    )
    conn.commit()

    return resume_id


def update_resume(
    conn: sqlite3.Connection,
    resume_id: int,
    name: str,
    content: str,
    person_name: str | None = None,
) -> None:
    """person_name None leaves it unchanged; an empty string clears it."""
    conn.execute(
        "UPDATE resumes SET name = ?, content = ? WHERE id = ?",
        (name, content, resume_id),
    )
    if person_name is not None:
        conn.execute(
            "UPDATE resumes SET person_name = ? WHERE id = ?",
            (person_name.strip() or None, resume_id),
        )
    conn.commit()

    cursor = conn.execute("SELECT file_path FROM resumes WHERE id = ?", (resume_id,))
    row = cursor.fetchone()
    if row:
        file_path = row["file_path"]
        jobstore.path(file_path).write_text(content)


def set_resume_details(conn, resume_id: int, **details) -> None:
    """email, phone, notes and top_n. None leaves a value unchanged; an empty
    string clears it."""
    for column, value in details.items():
        if column not in (*CONTACT_COLUMNS, "top_n"):
            raise ValueError(f"Unknown resume detail: {column}")
        if value is None:
            continue
        value = str(value).strip() or None
        if column == "top_n" and value is not None:
            value = int(value)
        conn.execute(f"UPDATE resumes SET {column} = ? WHERE id = ?", (value, resume_id))
    conn.commit()


def delete_resume(
    conn: sqlite3.Connection,
    resume_id: int,
) -> None:
    cursor = conn.execute("SELECT file_path FROM resumes WHERE id = ?", (resume_id,))
    row = cursor.fetchone()
    file_path = row["file_path"] if row else None

    conn.execute("DELETE FROM matches WHERE resume_id = ?", (resume_id,))
    conn.execute("DELETE FROM resumes WHERE id = ?", (resume_id,))
    conn.commit()

    if file_path:
        jobstore.path(file_path).unlink(missing_ok=True)


def set_rematch_running(conn: sqlite3.Connection, resume_id: int, running: bool) -> None:
    value = 1 if running else 0
    conn.execute(
        "UPDATE resumes SET rematch_running = ?, rematch_host = ? WHERE id = ?",
        (value, socket.gethostname() if running else None, resume_id),
    )
    conn.commit()
