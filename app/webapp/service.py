"""The slice 1 operations, shared by the web app, command line and MCP server."""

import contextlib
import fcntl
import glob
import hashlib
import json
import os
import random
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote

import jobstore
from jobstore import places
from jobstore import files

from webapp import db, jobs, matcher, resources, travel
from webapp.redact import redact

INSTANCE = Path(__file__).resolve().parents[1] / "instance"
SCRAPER_DIR = Path(__file__).resolve().parents[2] / "scraper"
BATCH = 25  # scores are saved, and can be read, after each batch
POLL = 30  # seconds between looks for new listings while the scraper runs
NEW_FOR = timedelta(days=2)  # how long a listing is marked new
VERDICTS = ("strong", "possible", "no")
TOP_PER_RESUME = 10  # on the index across resumes, unless the resume says otherwise
DECISIONS = {"dismiss": "Non-match", "apply": "Applied", "reopen": "New"}


class ServiceError(Exception):
    """A request that cannot be carried out; the message is for the user."""


def open_database():
    """(connection, resumes directory) for the configured storage."""
    INSTANCE.mkdir(exist_ok=True)
    url = jobstore.database_url()
    if url:
        from webapp.import_local import import_local

        import_local(url, INSTANCE, log=lambda m: print(m, file=sys.stderr))
        target, resumes_dir = url, "db://resumes"
    else:
        target, resumes_dir = str(INSTANCE / "matches.db"), str(INSTANCE / "resumes")
    conn = db.get_connection(target)
    db.init_db(conn)
    return conn, resumes_dir


@contextlib.contextmanager
def _lock(name: str, wait: bool = True):
    """One holder at a time on this machine, across processes and threads."""
    INSTANCE.mkdir(exist_ok=True)
    with open(INSTANCE / f"{name}.lock", "w") as handle:
        deadline = time.monotonic() + 1  # fetch_status holds it for an instant
        while True:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
                break
            except BlockingIOError:
                if time.monotonic() > deadline:
                    raise ServiceError(f"another {name} is already running") from None
                time.sleep(0.05)
        yield


def job_files() -> list[str]:
    if jobstore.is_remote():
        return sorted(str(p) for p in jobstore.path("db://jobs").glob("*.md"))
    return sorted(glob.glob(matcher.DEFAULT_JOBS_GLOB))


def resume_hash(resume) -> str:
    return hashlib.sha1((resume["content"] or "").encode()).hexdigest()


def job_hash(job_file: str) -> str | None:
    """Of the posting itself: the scraper's stale, expired and screenshot lines do not
    make it a different posting."""
    try:
        text = jobstore.path(job_file).read_text()
    except OSError:
        return None
    kept = [l for l in text.split("\n") if not l.startswith(("- Stale since:", "- Screenshot:", "- Expired:"))]
    return hashlib.sha1("\n".join(kept).encode()).hexdigest()


def get_resume(conn, resume_id: int | None = None):
    """The given resume, or the only one there is."""
    if resume_id is None:
        resumes = db.list_resumes(conn)
        if len(resumes) != 1:
            raise ServiceError(
                "no resume registered yet" if not resumes
                else "several resumes: say which one (resume id)"
            )
        return resumes[0]
    resume = db.get_resume(conn, resume_id)
    if resume is None:
        raise ServiceError(f"no resume {resume_id}")
    return resume


def redacted(resume, text: str) -> str:
    return redact(text, resume["person_name"], resume["email"], resume["phone"])


def label_for(resume) -> str:
    """The resume's name without personal details; "Resume <id>" if nothing but
    placeholders is left, so that people can still be told apart."""
    label = redacted(resume, resume["name"])
    left = re.sub(r"\[(?:name|email|phone|profile)\]", "", label)
    return label if re.search(r"\w", left) else f"Resume {resume['id']}"


def list_size(resume, resumes: int) -> int:
    """How many matches an agent gets for a resume unless it asks otherwise."""
    return resume["top_n"] or (TOP_PER_RESUME if resumes > 1 else 50)


def _location_settings(resume) -> dict | None:
    """A resume's location settings, None if the user has given none."""
    wanted = travel.settings(resume)
    return wanted if wanted["home_city"] or travel.is_set(wanted) else None


def _offset(value, name: str) -> float:
    """"+1", "-5.5", "UTC+2" or "CET" as hours from UTC."""
    text = str(value).strip()
    try:
        hours = float(text)
    except ValueError:
        ranges = places.parse_ranges(text.upper()) or places.stated_ranges(text.upper())[0]
        if len(ranges) != 1 or ranges[0][0] != ranges[0][1]:
            raise ServiceError(f"{name} must be a UTC offset such as +1 or CET") from None
        hours = ranges[0][0]
    if not -12 <= hours <= 14:
        raise ServiceError(f"{name} must be between -12 and +14")
    return hours


def _yes_no(value, name: str) -> int:
    text = str(value).strip().lower()
    if text in ("yes", "true", "1", "on"):
        return 1
    if text in ("no", "false", "0", "off"):
        return 0
    raise ServiceError(f"{name} must be yes or no")


LOCATION_SETTINGS = (
    "home_city", "max_travel_minutes", "travel_mode", "accepts_remote", "tz_min", "tz_max",
    "netherlands_or_remote",
)


def location_values(resume, home_city=None, max_travel_minutes=None, travel_mode=None,
                    accepts_remote=None, tz_min=None, tz_max=None,
                    netherlands_or_remote=None) -> dict:
    """The columns to write for these settings. None leaves one as it is and ""
    clears it. resume is the current row, or None for a new resume."""
    values = {}
    if home_city is not None:
        values["home_city"] = str(home_city).strip() or None
        if values["home_city"] and not travel.resolves(values["home_city"]):
            raise ServiceError(f"Unknown city '{values['home_city']}'.")
    if max_travel_minutes is not None:
        text = str(max_travel_minutes).strip()
        if text and not (text.isdigit() and int(text) <= 1440):
            raise ServiceError("Max travel time must be a whole number of minutes "
                               "from 0 (fully remote only) to 1440.")
        values["max_travel_minutes"] = int(text) if text else None
    if travel_mode is not None:
        values["travel_mode"] = str(travel_mode).strip() or "car"
        if values["travel_mode"] not in ("car", "transit"):
            raise ServiceError("Travel mode must be car or transit.")
    if accepts_remote is not None:
        values["accepts_remote"] = (
            _yes_no(accepts_remote, "accepts_remote") if str(accepts_remote) else 1)
    for column, value in (("tz_min", tz_min), ("tz_max", tz_max)):
        if value is not None:
            values[column] = _offset(value, column) if str(value).strip() else None
    if netherlands_or_remote is not None:
        values["nl_or_remote"] = (
            _yes_no(netherlands_or_remote, "netherlands_or_remote")
            if str(netherlands_or_remote) else 0)

    after = {**(dict(resume) if resume is not None else {}), **values}
    limit = after.get("max_travel_minutes")
    if {"home_city", "max_travel_minutes"} & values.keys() and limit and not after.get("home_city"):
        raise ServiceError("Set both home city and max travel time, or leave both blank to disable.")
    low, high = after.get("tz_min"), after.get("tz_max")
    if low is not None and high is not None and low > high:
        raise ServiceError("tz_min cannot be later than tz_max")
    return values


def set_location(conn, resume_id: int, **settings) -> dict | None:
    """Change a resume's location settings and return them. Ranking follows at once."""
    resume = get_resume(conn, resume_id)
    db.set_location_settings(conn, resume_id, location_values(resume, **settings))
    return _location_settings(get_resume(conn, resume_id))


def list_resumes(conn) -> list[dict]:
    """Id, label and counts; never contact details."""
    resumes = db.list_resumes(conn)
    result = []
    for resume in resumes:
        rows = shortlist(conn, resume, list_size(resume, len(resumes)))
        statuses = [m["status"] for m in db.get_matches(conn, resume["id"])]
        result.append({
            "id": resume["id"],
            "label": label_for(resume),
            "name_filtered": bool(resume["person_name"]),
            "location_settings": _location_settings(resume),
            "listed": len(rows),
            "new": sum(r["new"] for r in rows),
            "not_judged": sum(r["verdict"] is None for r in rows),
            **{v: sum(r["verdict"] == v for r in rows) for v in VERDICTS},
            "dismissed": statuses.count("Non-match"),
            "applied": statuses.count("Applied"),
            "tipped": statuses.count("Tipped"),
        })
    return result


def listing(conn, resume_id: int | None = None, top: int | None = None,
            unjudged: bool = False) -> list[dict]:
    """The shortlist of one resume, or of all of them one after the other. Each
    row names its resume."""
    resumes = db.list_resumes(conn)
    if not resumes:
        raise ServiceError("no resume registered yet")
    wanted = resumes if resume_id is None else [get_resume(conn, resume_id)]
    result = []
    for resume in wanted:
        label = label_for(resume)
        for row in shortlist(conn, resume, top or list_size(resume, len(resumes))):
            if not unjudged or row["verdict"] is None:
                result.append({"resume_id": resume["id"], "resume": label, **row})
    return result


def expired(conn, resume_id: int | None = None) -> list[dict]:
    """The matches whose posting has expired; no other list shows them."""
    resumes = db.list_resumes(conn)
    if not resumes:
        raise ServiceError("no resume registered yet")
    wanted = resumes if resume_id is None else [get_resume(conn, resume_id)]
    state_of = jobs.stale_checker()
    existing = set(job_files())
    result = []
    for resume in wanted:
        label = label_for(resume)
        for match in db.get_matches(conn, resume["id"]):
            if match["job_file"] not in existing or state_of(match["job_file"])[0] != "expired":
                continue
            on, reason = jobs.read_expired(match["job_file"])
            result.append({
                "resume_id": resume["id"], "resume": label, "match_id": match["id"],
                "label": "expired", "expired_on": on.isoformat(), "expired_reason": reason,
                "title": match["title"], "site": match["site"], "url": match["source_url"],
                "score": round(match["score"], 4), "status": match["status"],
                **_location_fields(match, _ranked(resume, match)),
                "verdict": match["verdict"], "reason": match["verdict_reason"],
            })
    return result


def _require_live(match) -> None:
    state = jobs.job_stale_state(match["job_file"])[0]
    if state != "live":
        raise ServiceError("this posting has expired" if state == "expired"
                           else "this posting is no longer listed")


def check_details(details: dict) -> str | None:
    """What is wrong with the given email, phone, notes and top_n, if anything."""
    email = (details.get("email") or "").strip()
    if email and not re.fullmatch(r"[^@\s,;<>?&]+@[^@\s,;<>?&]+\.[^@\s,;<>?&]+", email):
        return "That email address does not look right."
    top = str(details.get("top_n") or "").strip()
    if top and not (top.isdigit() and 1 <= int(top) <= 500):
        return "The number of matches must be between 1 and 500."
    return None


def add_resume(conn, resumes_dir: str, name: str, content: str | None = None,
               path: str | None = None, person_name: str | None = None,
               location: dict | None = None) -> int:
    """Register a resume from its text or from a markdown/text file."""
    if bool(content) == bool(path):
        raise ServiceError("give either the resume text or a path to it")
    if path:
        file = Path(path).expanduser()
        # An agent chooses the path: only documents, never keys or settings.
        if not file.is_absolute() or file.suffix.lower() not in (".md", ".markdown", ".txt"):
            raise ServiceError("path must be an absolute path to a .md or .txt file")
        try:
            content = file.read_text()
        except (OSError, UnicodeDecodeError):
            raise ServiceError(f"cannot read {path} as text") from None
    if not name.strip() or not content.strip():
        raise ServiceError("name and resume text cannot be blank")
    for resume in db.list_resumes(conn):
        if resume["content"] == content:
            raise ServiceError(f"this resume is already registered as {resume['id']}")
    values = location_values(None, **(location or {}))  # before anything is stored
    resume_id = db.create_resume(conn, resumes_dir, name, content, person_name)
    db.set_location_settings(conn, resume_id, values)
    return resume_id


def _unscored(conn, resume, digest: str) -> dict:
    """{job file: (resume hash, job hash)} of the live listings without a
    current score. Call it while holding the scoring lock."""
    scored = {
        m["job_file"]: (m["resume_hash"], m["job_hash"])
        for m in db.get_matches(conn, resume["id"])
    }
    state_of = jobs.stale_checker()
    todo = {}
    for job_file in job_files():
        current = (digest, job_hash(job_file))
        if state_of(job_file)[0] == "live" and scored.get(job_file) != current:
            todo[job_file] = current
    return todo


@contextlib.contextmanager
def _scoring():
    with _lock("scoring"):
        if jobstore.is_remote():
            files.prefetch("jobs")
        try:
            yield
        finally:
            if jobstore.is_remote():
                files.forget()


def unscored_count(conn, resume) -> int:
    with _scoring():
        return len(_unscored(conn, resume, resume_hash(resume)))


def score_unranked(conn, resume, progress=lambda message: None,
                   on_embedded=lambda done, total: None,
                   proceed=lambda: True, env: dict | None = None) -> int:
    """Embedding-score the live listings that have no current score for this
    resume, until proceed() says no before a batch. Returns how many were scored."""
    with _scoring():
        digest = resume_hash(resume)
        todo = _unscored(conn, resume, digest)
        names = list(todo)
        # Mixed order: early results cover every site, and the rate seen so
        # far (cached listings are instant) predicts the rest.
        random.Random(0).shuffle(names)
        on_embedded(0, len(names))
        done = 0
        for start in range(0, len(names), BATCH):
            if not proceed():
                break
            # The scraper may be at work: a listing can be gone by now.
            batch = [n for n in names[start:start + BATCH] if job_hash(n) is not None]
            if not batch:
                continue
            progress(f"scoring {start + 1}-{start + len(batch)} of {len(names)}")
            results = matcher.run_embed_match(
                resume["file_path"], job_files=batch,
                on_progress=lambda i, n: on_embedded(start + i, len(names)),
                **({"env": env} if env else {}),
            )
            for result in results:
                with contextlib.suppress(FileNotFoundError):  # gone meanwhile
                    _store_score(conn, resume["id"], result, todo, digest)
            done += len(batch)
        return done


def _store_score(conn, resume_id, result, todo, digest) -> None:
    job_file = result["job_file"]
    info = jobs.parse_job_file(job_file)
    db.upsert_match(
        conn,
        resume_id=resume_id,
        job_file=job_file,
        title=info.get("title"),
        site=jobs.site_name_for(job_file),
        location=info.get("location"),
        city=info.get("city"),
        country=info.get("country"),
        timezone=info.get("timezone"),
        workplace=info.get("workplace"),
        source_url=info.get("source"),
        score=result["score"],
        computed_at=datetime.now(timezone.utc).isoformat(),
        job_posted=info.get("posted"),
        resume_hash=digest,
        job_hash=todo[job_file][1] if job_file in todo else job_hash(job_file),
    )


def verdict_is_current(match, digest: str) -> bool:
    return (
        match["verdict"] is not None
        and match["verdict_resume_hash"] == digest
        and match["verdict_job_hash"] == job_hash(match["job_file"])
    )


def _location_fields(match, info: dict) -> dict:
    """What every listing handed out says about its location; None is unknown."""
    return {
        "location": match["location"],
        **{key: info[key] for key in (
            "city", "country", "timezone", "remote", "travel", "location_fit",
            "location_reason")},
        "rank_score": round(info["rank_score"], 4),
    }


def _ranked(resume, match) -> dict:
    return travel.rank(resume, [match])[0][0][1]


def shortlist(conn, resume, top: int = 50, travel_filter: bool = True,
              with_file: bool = False) -> list[dict]:
    """The best `top` live, undecided matches by rank_score: the match score minus
    the penalty for not fitting the resume's location settings."""
    state_of = jobs.stale_checker()
    existing = set(job_files())
    live = [
        m for m in db.get_matches(conn, resume["id"])
        if m["status"] == "New" and m["job_file"] in existing
        and state_of(m["job_file"])[0] == "live"
    ]
    rows, _ = travel.rank(resume, live, travel_filter)
    digest = resume_hash(resume)
    new_since = (datetime.now(timezone.utc) - NEW_FOR).isoformat()
    result = []
    for match, info in rows[:top]:
        current = verdict_is_current(match, digest)
        result.append({
            "match_id": match["id"],
            "score": round(match["score"], 4),
            "title": match["title"],
            "site": match["site"],
            **_location_fields(match, info),
            "url": match["source_url"],
            "new": (match["first_scored_at"] or "") > new_since,
            "verdict": match["verdict"] if current else None,
            "reason": match["verdict_reason"] if current else None,
        })
        if with_file:
            result[-1]["job_file"] = match["job_file"]
    return result


def overview(conn) -> list[tuple]:
    """(resume, its top rows) for every resume. A row's also_for names the other
    resumes that list the same posting."""
    lists = [
        (resume, shortlist(conn, resume, resume["top_n"] or TOP_PER_RESUME, with_file=True))
        for resume in db.list_resumes(conn)
    ]
    listed_for: dict[str, list] = {}
    for resume, rows in lists:
        for row in rows:
            listed_for.setdefault(row["job_file"], []).append(resume)
    for resume, rows in lists:
        for row in rows:
            row["also_for"] = [
                other["name"] for other in listed_for[row.pop("job_file")]
                if other["id"] != resume["id"]
            ]
    return lists


def tip(conn, match_id: int, greet_by_name: bool = True) -> dict:
    """The mail suggesting a posting to the resume's owner. Without the verdict."""
    match = _match(conn, match_id)
    resume = get_resume(conn, match["resume_id"])
    _require_live(match)
    info = jobs.parse_job_file(match["job_file"])
    first = (resume["person_name"] or "").split() if greet_by_name else []
    lines = [f"Hi {first[0]}," if first else "Hi,", "",
             "I saw this posting and thought of you.", "", match["title"]]
    remote = travel.location_info(match)["remote"]
    for label, value in (("Client", info.get("client")), ("Location", match["location"]),
                         ("Remote work", remote),
                         ("Link", info.get("source") or match["source_url"])):
        if value:
            lines.append(f"{label}: {value}")
    return {"to": resume["email"], "subject": f"Job tip: {match['title']}",
            "body": "\n".join(lines)}


def web_url() -> str:
    """Where the web app is, for links handed to an agent's user."""
    default = f"http://127.0.0.1:{os.environ.get('PORT') or 5000}"
    return (os.environ.get("JOBHUNTER_WEB_URL") or default).rstrip("/")


def tip_draft(conn, match_id: int) -> dict:
    """A tip for an agent to show: no recipient and no name. The web page it
    links to adds both."""
    mail = tip(conn, match_id, greet_by_name=False)
    match = _match(conn, match_id)
    place = travel.location_info(match)
    return {
        "match_id": match_id,
        "resume_id": match["resume_id"],
        "location": match["location"],
        **{key: place[key] for key in ("city", "country", "timezone", "remote")},
        "subject": mail["subject"],
        "message": mail["body"],
        "open_in_browser": f"{web_url()}/matches/{match_id}/tip",
        "has_email": bool(mail["to"]),
    }


def mark_tipped(conn, match_id: int) -> dict:
    """Record that the user sent the tip. Not part of decide: only after a mail."""
    match = _match(conn, match_id)
    if match["status"] == "Tipped":
        raise ServiceError(f"match {match_id} is already marked as tipped")
    _require_live(match)
    db.update_match_status(conn, match_id, "Tipped")
    return {"match_id": match_id, "resume_id": match["resume_id"], "status": "Tipped"}


def mailto(to: str, subject: str, body: str) -> str:
    body = "\r\n".join(body.splitlines())
    return f"mailto:{quote(to, safe='@')}?subject={quote(subject, safe='')}&body={quote(body, safe='')}"


def pending(conn, resume, top: int = 50) -> list[dict]:
    return [m for m in shortlist(conn, resume, top) if m["verdict"] is None]


def _match(conn, match_id: int):
    match = db.get_match(conn, match_id)
    if match is None:
        raise ServiceError(f"no match {match_id}")
    return match


def show(conn, match_id: int, include_resume: bool = True) -> dict:
    """What an agent needs to judge one match, with contact details removed."""
    match = _match(conn, match_id)
    resume = get_resume(conn, match["resume_id"])
    try:
        posting = jobstore.path(match["job_file"]).read_text()
    except OSError:
        raise ServiceError(f"the posting of match {match_id} no longer exists") from None
    current = verdict_is_current(match, resume_hash(resume))
    result = {
        "match_id": match_id,
        "resume_id": resume["id"],
        "resume": redacted(resume, resume["content"]),
        **({"location_requirement": travel.describe(resume)} if travel.describe(resume) else {}),
        **_location_fields(match, _ranked(resume, match)),
        "score": round(match["score"], 4),
        "posting": posting,
        "status": match["status"],
        "verdict": match["verdict"] if current else None,
        "reason": match["verdict_reason"] if current else None,
        "unmet": json.loads(match["unmet"] or "[]") if current else [],
    }
    on, why = jobs.read_expired(match["job_file"])
    if on:
        result.update(label="expired", expired_on=on.isoformat(), expired_reason=why)
    if not resume["person_name"]:
        result["warning"] = "No person_name set on this resume: the name is not filtered."
    if not include_resume:
        del result["resume"]
    return result


def save_verdict(conn, match_id: int, verdict: str, reason: str | None = None,
                 unmet: list[str] | None = None, model: str | None = None) -> None:
    if verdict not in VERDICTS:
        raise ServiceError(f"verdict must be one of: {', '.join(VERDICTS)}")
    match = _match(conn, match_id)
    resume = get_resume(conn, match["resume_id"])
    digest = job_hash(match["job_file"])
    if digest is None:
        raise ServiceError(f"the posting of match {match_id} no longer exists")
    db.save_verdict(
        conn, match_id, verdict, " ".join(reason.split()) if reason else None,
        json.dumps(unmet) if unmet else None, model,
        datetime.now(timezone.utc).isoformat(), resume_hash(resume), digest,
    )


def decide(conn, match_id: int, decision: str) -> str:
    if decision not in DECISIONS:
        raise ServiceError(f"decision must be one of: {', '.join(DECISIONS)}")
    match = _match(conn, match_id)
    _require_live(match)
    db.update_match_status(conn, match_id, DECISIONS[decision])
    return DECISIONS[decision]


class _Cancelled(BaseException):
    """Raised in a running fetch by SIGTERM; a BaseException, so no step swallows it."""


@contextlib.contextmanager
def _cancellable():
    if threading.current_thread() is not threading.main_thread():
        yield  # only the main thread can handle signals
        return

    def cancel(signum, frame):
        signal.signal(signal.SIGTERM, signal.SIG_IGN)  # let the cleanup finish
        raise _Cancelled

    previous = signal.signal(signal.SIGTERM, cancel)
    try:
        yield
    finally:
        signal.signal(signal.SIGTERM, previous)


def scrape(sites: list[str], refresh: bool = False, on_site=lambda site, counters: None,
           on_plan=lambda sites: None, command_name: str = "scrape",
           on_start=lambda process: None) -> bool:
    """Run the scraper; its output goes to stderr. False if a site failed."""
    uv = shutil.which("uv") or os.path.expanduser("~/.local/bin/uv")
    command = [uv, "run", "python", "-m", "job_scraper", command_name]
    for site in sites:
        command += ["--site", site]
    if refresh:
        command.append("--refresh")
    env = {k: v for k, v in os.environ.items() if k != "VIRTUAL_ENV"}
    with subprocess.Popen(command, cwd=SCRAPER_DIR, env=env, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, text=True) as process:
        try:
            on_start(process)
            for line in process.stdout:
                print(line, end="", file=sys.stderr, flush=True)
                # "sites: [planned]" first, then "<site>: {counters}" as each ends
                site, _, value = line.partition(": ")
                with contextlib.suppress(ValueError):
                    if site == "sites" and value.startswith("["):
                        on_plan(json.loads(value))
                    elif value.startswith("{"):
                        on_site(site, json.loads(value))
        except BaseException:
            process.terminate()  # uv passes this on to the scraper
            raise
    return process.returncode == 0


class _Scraping(threading.Thread):
    """scrape() beside the main thread, which keeps the database and the signals."""

    def __init__(self, *args, **kwargs):
        super().__init__(daemon=True)
        self._call = args, kwargs
        self._process, self._stopped, self._guard = None, False, threading.Lock()
        self._clean, self._error = False, None

    def _hand_over(self, process):
        with self._guard:
            self._process = process
            if self._stopped:  # cancelled before the scraper was up
                process.terminate()

    def run(self):
        try:
            self._clean = scrape(*self._call[0], on_start=self._hand_over, **self._call[1])
        except BaseException as exc:
            self._error = exc

    def stop(self):
        with self._guard:
            self._stopped = True
            if self._process is not None:
                self._process.terminate()
        self.join(30)

    def result(self) -> bool:
        self.join()
        if self._error:
            raise self._error
        return self._clean


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _write_json(name: str, value: dict) -> None:
    INSTANCE.mkdir(exist_ok=True)
    temporary = INSTANCE / f"{name}.tmp"
    temporary.write_text(json.dumps(value))
    temporary.replace(INSTANCE / name)  # a reader never sees half a file


def _write_status(status: dict) -> None:
    _write_json("fetch.json", status)


def _history() -> dict:
    """Timings of earlier fetches on this machine, for the estimates."""
    try:
        return json.loads((INSTANCE / "fetch_history.json").read_text())
    except (OSError, ValueError):
        return {}


def _since(moment: str) -> float:
    return (datetime.now(timezone.utc) - datetime.fromisoformat(moment)).total_seconds()


def _estimate(status: dict) -> dict:
    """Time left in the current stage, worked out at the moment of asking."""
    history = _history()
    eta, note = None, "no estimate yet"
    if status.get("stage") in ("scraping", "checking") and status.get("sites_planned"):
        left = [s for s in status["sites_planned"] if s not in status["sites"]]
        checking = status["stage"] == "checking"
        times = history.get("check_site_seconds" if checking else "site_seconds", {})
        timed = [times[s] for s in left if s in times]
        status["sites_progress"] = {
            "done": len(status["sites_planned"]) - len(left),
            "total": len(status["sites_planned"]),
            "current": left[0] if left else None,
        }
        if timed:
            eta = max(sum(timed) - _since(status["site_started_at"]), 0)
            unknown = len(left) - len(timed)
            note = ("rough, from the last check" if checking
                    else "scraping only; scoring follows and is estimated once it starts")
            if unknown:
                note = f"at least: {unknown} site(s) never timed here. " + note
            if status.get("parallel"):
                note = note.replace("scraping only; scoring follows and is estimated once it starts",
                                    "scraping only; scoring runs alongside")
        else:
            note = "no estimate: these sites have not been timed on this machine"
    elif status.get("stage") == "embedding" and status.get("embedding"):
        done, total = status["embedding"]["done"], status["embedding"]["total"]
        rate = history.get("seconds_per_listing")
        if done >= 3:
            eta = _since(status["stage_started_at"]) / done * (total - done)
            note = "rough, from the rate so far; this resume only"
        elif rate:
            eta = rate * (total - done)
            note = "rough, from the last fetch; this resume only"
        else:
            note = "no estimate until a few listings are scored"
    return {
        "eta_seconds": None if eta is None else round(eta),
        "eta_note": note,
        # A quarter of what is left, between one and thirty minutes.
        "check_again_seconds": 120 if eta is None else round(min(max(eta / 4, 60), 1800)),
    }


def _check_totals(sites: dict) -> dict:
    """What a status check, or the rechecks of a fetch, came to over all sites."""
    total = {"checked": 0, "expired": 0, "failed": 0, "failures": {}, "rate_limited": {}}
    for site, counters in sites.items():
        total["checked"] += counters.get("rechecked", 0)
        total["expired"] += counters.get("expired", 0)
        total["failed"] += counters.get("check_failed", 0)
        if counters.get("failures"):
            total["failures"][site] = counters["failures"]
        if counters.get("rate_limited_until"):
            total["rate_limited"][site] = counters["rate_limited_until"]
    return total


def fetch_status() -> dict:
    """The running or last fetch, whoever started it."""
    try:
        status = json.loads((INSTANCE / "fetch.json").read_text())
    except (OSError, ValueError):
        return {"state": "never"}
    if status["state"] == "running":
        with open(INSTANCE / "fetch.lock", "a") as handle:
            try:
                fcntl.flock(handle, fcntl.LOCK_SH | fcntl.LOCK_NB)
                # Nothing holds the lock. It may have ended since the read above:
                # only a status that still says running was cut off.
                status = json.loads((INSTANCE / "fetch.json").read_text())
                if status["state"] == "running":
                    status["state"] = "interrupted"
            except BlockingIOError:
                pass
    if status["state"] == "running" and "started_at" in status:
        status["elapsed_seconds"] = round(_since(status["started_at"]))
        status.update(_estimate(status))
        status["results"] = "shortlist and pending already give what has been saved"
    return status


def fetch(conn=None, sites: list[str] | None = None, refresh: bool = False,
          skip_scrape: bool = False, progress=lambda message: None,
          check_only: bool = False) -> dict:
    """Scrape, then score what is new for every resume. With check_only, only
    check whether stored postings are still open."""
    with _lock("fetch", wait=False), _cancellable():
        previous = fetch_status()
        status = {"kind": "status_check" if check_only else "fetch","state": "running", "pid": os.getpid(), "started_at": _now(),
                  "stage": "starting", "stage_started_at": _now(), "scrape_ok": None,
                  "sites_planned": [], "sites": {}, "embedding": None,
                  "scored": {}, "errors": {}}
        if check_only:  # this status replaces the last fetch's: keep its date
            status["last_fetch_finished_at"] = (
                previous.get("last_fetch_finished_at")
                if previous.get("kind") == "status_check" else previous.get("finished_at"))
        timings = "check_site_seconds" if check_only else "site_seconds"
        _write_status(status)  # before the database, which can be slow to open
        history = _history()
        guard = threading.RLock()  # the scraper's thread reports too
        overlap = False

        def write():
            with guard:
                _write_status(status)

        def stage(name, message):
            with guard:
                if status["stage"] != name:
                    status.update(stage=name, stage_started_at=_now())
                write()
            progress(message)

        def planned(site_ids):
            with guard:
                status.update(sites_planned=site_ids, site_started_at=_now())
                write()

        def site_done(site, counters):
            with guard:
                record(site, counters)

        def record(site, counters):
            status["sites"][site] = {
                k: counters[k] for k in (
                    "seen", "known", "written", "error", "rechecked", "expired",
                    "check_failed", "failures", "rate_limited_until")
                if k in counters
            }
            status["checks"] = _check_totals(status["sites"])
            if "site_started_at" in status:
                if "error" not in counters and "rate_limited_until" not in counters:
                    history.setdefault(timings, {})[site] = round(
                        _since(status["site_started_at"]), 1)
                    _write_json("fetch_history.json", history)
                status["site_started_at"] = _now()
            write()

        def score(resume, number, resumes, **limits):
            def embedded(done, total):
                with guard:
                    status["embedding"] = {
                        "resume_id": resume["id"], "resume": number,
                        "resumes": len(resumes), "done": done, "total": total,
                    }
                    if overlap:  # the stage stays "scraping"
                        write()
                        return
                    if total and done == 0:
                        status["stage_started_at"] = _now()
                    stage("embedding", f"resume {number}/{len(resumes)}: {done}/{total} scored")
                    if done == total and total >= 20:
                        history["seconds_per_listing"] = round(
                            _since(status["stage_started_at"]) / total, 2)
                        _write_json("fetch_history.json", history)

            count = score_unranked(conn, resume, progress, embedded, **limits)
            status["scored"][resume["id"]] = status["scored"].get(resume["id"], 0) + count

        def scrape_and_score(resumes):
            """Scrape in a thread; score full batches meanwhile, when there is room."""
            scraping = _Scraping(sites or ["all"], refresh, on_site=site_done, on_plan=planned)

            def room():
                ok, why = resources.fits()
                with guard:
                    if status.get("parallel") != ok:
                        progress("scoring alongside the scrape" if ok
                                 else f"not scoring alongside the scrape: {why}")
                    status.update(parallel=ok, parallel_note=why)
                    write()
                return ok

            def proceed():
                return scraping.is_alive() and room()

            scraping.start()
            try:
                while scraping.is_alive():
                    if room():
                        for number, resume in enumerate(resumes, 1):
                            try:
                                # A batch loads the model: wait for a full one.
                                if proceed() and unscored_count(conn, resume) >= BATCH:
                                    score(resume, number, resumes, proceed=proceed,
                                          env=resources.matcher_env())
                            except Exception as exc:  # the last pass tries again
                                progress(f"scoring alongside failed: {type(exc).__name__}: {exc}")
                    scraping.join(POLL)
                return scraping.result()
            except BaseException:
                scraping.stop()
                raise

        try:
            if check_only:
                stage("checking", "checking stored postings")
                clean = scrape(["all"] if not sites else sites, on_site=site_done,
                               on_plan=planned, command_name="check")
                errors = {k: v["error"] for k, v in status["sites"].items() if "error" in v}
                # A broken site does not undo the others; a run that got nowhere
                # has failed.
                if not clean and len(errors) >= len(status["sites_planned"] or [None]):
                    raise ServiceError("the status check failed on every site")
                if not clean and set(status["sites"]) != set(status["sites_planned"]):
                    raise ServiceError("the status check stopped early")
                status.update(state="finished", stage="done", errors=errors)
                return {"checks": status.get("checks", _check_totals({})), "errors": errors}
            if conn is None:
                conn, _ = open_database()
            if not skip_scrape:
                stage("scraping", "scraping")
                early = db.list_resumes(conn)
                if early and resources.fits()[0]:
                    overlap = True
                    status["scrape_ok"] = scrape_and_score(early)
                    overlap = False
                else:
                    if early:
                        status.update(parallel=False, parallel_note=resources.fits()[1])
                        write()
                    status["scrape_ok"] = scrape(sites or ["all"], refresh,
                                                 on_site=site_done, on_plan=planned)
                status.update(parallel=False, parallel_note="")
            resumes = db.list_resumes(conn)
            for number, resume in enumerate(resumes, 1):
                try:
                    score(resume, number, resumes)
                except Exception as exc:  # the other resumes still get scored
                    status["errors"][resume["id"]] = f"{type(exc).__name__}: {exc}"
            status.update(state="finished", stage="done")
        except _Cancelled:
            status["state"] = "cancelled"
        except BaseException as exc:
            status.update(state="failed", error=f"{type(exc).__name__}: {exc}")
            raise
        finally:
            status["finished_at"] = _now()
            _write_status(status)
        return {k: status[k] for k in ("scrape_ok", "scored", "errors")}


def fetch_cancel() -> dict:
    """Stop the running fetch, whoever started it. Saved results stay."""
    status = fetch_status()
    if status["state"] != "running":
        raise ServiceError("no fetch is running")
    with contextlib.suppress(ProcessLookupError):  # it just ended
        os.kill(status["pid"], signal.SIGTERM)
    deadline = time.monotonic() + 30
    while status["state"] == "running" and time.monotonic() < deadline:
        time.sleep(0.2)
        status = fetch_status()
    return status


def fetch_command(sites, refresh, skip_scrape, check_only=False) -> list[str]:
    command = [sys.executable, "-m", "webapp.cli", "status-check" if check_only else "fetch"]
    for site in sites or []:
        command += ["--site", site]
    return command + ["--refresh"] * refresh + ["--no-scrape"] * skip_scrape


def fetch_start(sites: list[str] | None = None, refresh: bool = False,
                skip_scrape: bool = False, check_only: bool = False) -> dict:
    """Start a fetch (or status check) that outlives the caller and return its
    first status."""
    if fetch_status()["state"] == "running":
        raise ServiceError("a fetch or status check is already running")
    INSTANCE.mkdir(exist_ok=True)
    with open(INSTANCE / "fetch.log", "w") as log:
        process = subprocess.Popen(
            fetch_command(sites, refresh, skip_scrape, check_only), cwd=Path(__file__).resolve().parents[1],
            stdin=subprocess.DEVNULL, stdout=log, stderr=log,
            start_new_session=True,  # survives the end of the agent's session
        )
    threading.Thread(target=process.wait, daemon=True).start()  # no zombie
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        status = fetch_status()
        if status.get("pid") == process.pid:
            return status
        if process.poll() is not None:
            tail = (INSTANCE / "fetch.log").read_text().strip().split("\n")[-3:]
            raise ServiceError("the fetch did not start: " + " | ".join(tail))
        time.sleep(0.2)
    return {"state": "starting", "pid": process.pid}
