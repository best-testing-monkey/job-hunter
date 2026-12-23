import sys
import time

import pytest

from webapp import cli, db, service


@pytest.fixture
def conn(tmp_path):
    conn = db.get_connection(str(tmp_path / "m.db"))
    db.init_db(conn)
    yield conn
    conn.close()


def test_resume_from_text_or_file(conn, tmp_path):
    file = tmp_path / "cv.md"
    file.write_text("From a file.")
    assert service.add_resume(conn, str(tmp_path / "r"), "A", path=str(file)) == 1
    assert service.add_resume(conn, str(tmp_path / "r"), "B", content="Pasted.") == 2
    assert db.get_resume(conn, 1)["content"] == "From a file."


@pytest.mark.parametrize("kwargs", [
    {},
    {"content": "x", "path": "/tmp/cv.md"},
    {"path": "cv.md"},
    {"path": "/home/someone/.env"},
    {"path": "/no/such/cv.md"},
    {"content": "   "},
])
def test_refused_resumes(conn, tmp_path, kwargs):
    with pytest.raises(service.ServiceError):
        service.add_resume(conn, str(tmp_path / "r"), "A", **kwargs)


def test_same_resume_is_not_added_twice(conn, tmp_path):
    service.add_resume(conn, str(tmp_path / "r"), "A", content="Same.")
    with pytest.raises(service.ServiceError, match="already registered as 1"):
        service.add_resume(conn, str(tmp_path / "r"), "B", content="Same.")


def test_status_of_a_fetch(conn, monkeypatch):
    assert service.fetch_status() == {"state": "never"}
    seen = []

    def fake_scrape(sites, refresh=False, on_site=None, on_plan=None):
        on_plan(["pro_act", "other"])
        on_site("pro_act", {"seen": 3, "known": 2, "written": 1, "gone": 0})
        seen.append(service.fetch_status())
        return True

    monkeypatch.setattr(service, "scrape", fake_scrape)
    service.fetch(conn)
    assert seen[0]["state"] == "running" and seen[0]["stage"] == "scraping"
    assert seen[0]["sites_progress"] == {"done": 1, "total": 2, "current": "other"}
    assert seen[0]["eta_seconds"] is None  # "other" was never timed
    done = service.fetch_status()
    assert done["state"] == "finished" and done["scrape_ok"] is True
    assert done["sites"] == {"pro_act": {"seen": 3, "known": 2, "written": 1}}


def test_failed_and_interrupted_fetches_are_reported(conn, monkeypatch):
    monkeypatch.setattr(service, "scrape", lambda *a, **k: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        service.fetch(conn)
    assert service.fetch_status()["state"] == "failed"
    service._write_status({"state": "running", "pid": 1})
    assert service.fetch_status()["state"] == "interrupted"


def _child(tmp_body):
    return lambda *a: [sys.executable, "-c", tmp_body]


def test_fetch_start_returns_while_the_fetch_runs(monkeypatch):
    body = (
        "import fcntl, json, os, sys, time; from pathlib import Path\n"
        f"d = Path({str(service.INSTANCE)!r})\n"
        "lock = open(d / 'fetch.lock', 'w'); fcntl.flock(lock, fcntl.LOCK_EX)\n"
        "(d / 'fetch.json').write_text(json.dumps({'state': 'running', 'pid': os.getpid()}))\n"
        "time.sleep(3)\n"
    )
    monkeypatch.setattr(service, "fetch_command", _child(body))
    started = time.monotonic()
    assert service.fetch_start()["state"] == "running"
    assert time.monotonic() - started < 3
    with pytest.raises(service.ServiceError, match="already running"):
        service.fetch_start()


def test_fetch_start_says_why_it_could_not_start(monkeypatch):
    monkeypatch.setattr(service, "fetch_command", _child("raise SystemExit('no database')"))
    with pytest.raises(service.ServiceError, match="no database"):
        service.fetch_start()


def test_config_needs_no_database(monkeypatch, capsys):
    monkeypatch.setattr(service, "open_database", lambda: pytest.fail("opened"))
    cli.main(["mcp-config"])
    assert "claude mcp add job-hunter" in capsys.readouterr().out


def _status_while_locked(status):
    service._write_status({"state": "running", "started_at": service._now(), **status})
    with service._lock("fetch"):
        return service.fetch_status()


def test_scraping_estimate_uses_earlier_timings():
    service._write_json("fetch_history.json", {"site_seconds": {"a": 100, "b": 500}})
    got = _status_while_locked({"stage": "scraping", "sites_planned": ["a", "b"],
                                "sites": {"a": {}}, "site_started_at": service._now()})
    assert 495 <= got["eta_seconds"] <= 500
    assert 60 <= got["check_again_seconds"] <= 130


def test_embedding_estimate_follows_the_rate_so_far():
    then = (service.datetime.now(service.timezone.utc)
            - service.timedelta(seconds=100)).isoformat()
    got = _status_while_locked({"stage": "embedding", "stage_started_at": then,
                                "embedding": {"done": 10, "total": 40}})
    assert 295 <= got["eta_seconds"] <= 310
    fresh = _status_while_locked({"stage": "embedding", "stage_started_at": then,
                                  "embedding": {"done": 0, "total": 40}})
    assert fresh["eta_seconds"] is None


def test_embedding_progress_reaches_the_status(conn, tmp_path, monkeypatch):
    service.add_resume(conn, str(tmp_path / "r"), "A", content="Python developer.")
    listings = [tmp_path / f"site_{i}.md" for i in range(30)]
    for f in listings:
        f.write_text(f"# {f.stem}")
    monkeypatch.setattr(service, "job_files", lambda: [str(f) for f in listings])
    seen = []

    def fake_match(resume_path, job_files, on_progress):
        for i in range(1, len(job_files) + 1):
            on_progress(i, len(job_files))
        seen.append(service.fetch_status()["embedding"]["done"])
        seen.append(len(service.shortlist(conn, db.get_resume(conn, 1))))
        return [{"job_file": f, "score": 0.5} for f in job_files]

    monkeypatch.setattr(service.matcher, "run_embed_match", fake_match)
    service.fetch(conn, skip_scrape=True)
    # two batches; the first one's results are readable during the second
    assert seen == [25, 0, 30, 25]


def test_nothing_to_cancel():
    with pytest.raises(service.ServiceError, match="no fetch is running"):
        service.fetch_cancel()


@pytest.mark.parametrize("stage", ["scraping", "embedding"])
def test_cancel_stops_the_fetch_and_its_subprocess(tmp_path, monkeypatch, stage):
    app = str(service.Path(service.__file__).resolve().parents[1])
    pid_file = tmp_path / "worker.pid"
    worker = (f"import os, sys, time; open({str(pid_file)!r}, 'w').write(str(os.getpid())); "
              "print('embedded 1/9', file=sys.stderr, flush=True); time.sleep(60)")
    body = f"""
import subprocess, sys
from pathlib import Path
sys.path.insert(0, {app!r})
from webapp import db, matcher, service
service.INSTANCE = Path({str(service.INSTANCE)!r})
conn = db.get_connection({str(tmp_path / "m.db")!r})
db.init_db(conn)
command = [sys.executable, "-c", {worker!r}]
if {stage!r} == "scraping":
    real = subprocess.Popen
    service.subprocess.Popen = lambda c, **kw: real(command, **{{**kw, "cwd": None}})
    service.fetch(conn)
else:
    db.create_resume(conn, {str(tmp_path / "r")!r}, "A", "text")
    service.score_unranked = lambda *a: matcher._run_reporting(
        command, Path("."), lambda i, n: None)
    service.fetch(conn, skip_scrape=True)
"""
    monkeypatch.setattr(service, "fetch_command", _child(body))
    service.fetch_start()
    deadline = time.monotonic() + 20
    while not (pid_file.exists() and pid_file.read_text()):
        assert time.monotonic() < deadline
        time.sleep(0.1)
    assert service.fetch_cancel()["state"] == "cancelled"
    worker_pid = int(pid_file.read_text())
    while service.Path(f"/proc/{worker_pid}").exists():
        assert time.monotonic() < deadline
        time.sleep(0.1)
    with service._lock("fetch", wait=False):
        pass  # released: a new fetch can start
