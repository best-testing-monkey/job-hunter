"""Scoring beside the scraper."""

import threading

import pytest

from webapp import create_app, db, resources, service


@pytest.fixture
def run(tmp_path, monkeypatch):
    """A fetch with a fake scraper and matcher. The scraper writes two batches of
    listings, waits for the test's say, then writes a few more."""
    conn = db.get_connection(str(tmp_path / "m.db"))
    db.init_db(conn)
    service.add_resume(conn, str(tmp_path / "r"), "A", content="Python developer.")
    jobs_dir = tmp_path / "jobs"
    jobs_dir.mkdir()
    monkeypatch.setattr(service, "job_files", lambda: sorted(str(p) for p in jobs_dir.glob("*.md")))
    monkeypatch.setattr(service, "POLL", 0.05)

    state = {"scraping": False, "batches": [], "envs": [], "room": (True, ""),
             "scored_early": threading.Event(), "wait_for_score": True, "linger": 0.5,
             "fail": None, "terminated": threading.Event()}

    def write(first, count):
        for i in range(first, first + count):
            (jobs_dir / f"site_{i:03}.md").write_text(f"# job {i}")

    class Process:
        def terminate(self):
            state["terminated"].set()

    def fake_scrape(sites, refresh=False, on_site=None, on_plan=None, on_start=lambda p: None):
        state["scraping"] = True
        on_start(Process())
        on_plan(["pro_act"])
        write(0, 2 * service.BATCH)
        if state["wait_for_score"]:
            state["scored_early"].wait(10)
        else:
            state["terminated"].wait(state["linger"])
        if state["fail"]:
            raise state["fail"]
        write(2 * service.BATCH, 3)
        on_site("pro_act", {"seen": 53, "written": 53})
        state["scraping"] = False
        return True

    def fake_match(resume_path, job_files, on_progress, env=None):
        state["batches"].append((state["scraping"], len(job_files)))
        state["envs"].append(env)
        if state["scraping"]:
            state["status_during"] = service.fetch_status()
            state["scored_early"].set()
        return [{"job_file": f, "score": 0.5} for f in job_files]

    monkeypatch.setattr(service, "scrape", fake_scrape)
    monkeypatch.setattr(service.matcher, "run_embed_match", fake_match)
    monkeypatch.setattr(service.resources, "fits", lambda: state["room"])
    return conn, state


def test_scores_while_scraping_when_there_is_room(run):
    conn, state = run
    result = service.fetch(conn)

    assert state["batches"][0] == (True, service.BATCH)
    assert state["envs"][0]["OMP_NUM_THREADS"]
    assert state["batches"][-1] == (False, 3)  # the rest, after the scrape
    assert state["envs"][-1] is None
    assert result["scored"] == {1: 53} and result["errors"] == {}
    assert len(db.get_matches(conn, 1)) == 53
    during = state["status_during"]
    assert during["stage"] == "scraping" and during["parallel"] is True
    assert during["embedding"]["total"] == 50
    assert "alongside" in during["eta_note"] or during["eta_seconds"] is None


def test_waits_for_the_scrape_when_it_does_not_fit(run):
    conn, state = run
    state.update(room=(False, "only 1.0 GB memory free"), wait_for_score=False)
    result = service.fetch(conn)

    assert not any(scraping for scraping, _ in state["batches"])
    assert result["scored"] == {1: 53}


def test_stops_passing_when_the_room_goes(run, monkeypatch):
    conn, state = run
    state["wait_for_score"] = False
    monkeypatch.setattr(service.resources, "fits",
                        lambda: (not state["batches"], "only 1.0 GB memory free"))
    service.fetch(conn)

    assert [size for scraping, size in state["batches"] if scraping] == [service.BATCH]
    assert len(db.get_matches(conn, 1)) == 53


def test_a_failing_scraper_is_reported(run):
    conn, state = run
    state["fail"] = ZeroDivisionError("boom")
    with pytest.raises(ZeroDivisionError):
        service.fetch(conn)
    assert service.fetch_status()["state"] == "failed"


def test_cancel_terminates_the_scraper(run, monkeypatch):
    conn, state = run

    def cancelled(*args, **kwargs):
        state["scored_early"].set()
        raise service._Cancelled

    monkeypatch.setattr(service.matcher, "run_embed_match", cancelled)
    state.update(wait_for_score=False, linger=30)  # a scraper only terminate() ends
    service.fetch(conn)

    assert state["terminated"].is_set()
    assert service.fetch_status()["state"] == "cancelled"


@pytest.mark.parametrize("free, cores, setting, ok", [
    (8.0, 8, "auto", True),
    (1.0, 8, "auto", False),
    (8.0, 2, "auto", False),
    (None, 8, "auto", False),
    (8.0, 8, "off", False),
])
def test_fits(monkeypatch, free, cores, setting, ok):
    monkeypatch.setenv("JOBHUNTER_PARALLEL", setting)
    monkeypatch.delenv("JOBHUNTER_PARALLEL_MIN_GB", raising=False)
    monkeypatch.setattr(resources, "free_gb", lambda: free)
    monkeypatch.setattr(resources, "cores", lambda: cores)
    fits, why = resources.fits()
    assert fits is ok
    assert bool(why) is not ok


def test_free_memory_is_read_from_meminfo(tmp_path, monkeypatch):
    meminfo = tmp_path / "meminfo"
    meminfo.write_text("MemTotal: 8388608 kB\nMemAvailable:    2097152 kB\n")
    monkeypatch.setattr(resources, "MEMINFO", meminfo)
    assert resources.free_gb() == 2.0


def test_web_starts_cancels_and_reports_a_run(tmp_path, monkeypatch):
    app = create_app()
    app.config["DATABASE"] = str(tmp_path / "w.db")
    client = app.test_client()
    calls = []

    def refuse():
        raise service.ServiceError("a fetch or status check is already running")

    monkeypatch.setattr(service, "fetch_start", lambda: calls.append("start"))
    monkeypatch.setattr(service, "fetch_cancel", lambda: calls.append("cancel"))

    assert client.post("/fetch").status_code == 302
    assert client.post("/fetch/cancel").status_code == 302
    assert calls == ["start", "cancel"]
    assert client.get("/fetch/status").get_json() == {"state": "never"}
    assert "Run scrape and scoring" in client.get("/").get_data(as_text=True)

    monkeypatch.setattr(service, "fetch_start", refuse)
    page = client.post("/fetch", follow_redirects=True).get_data(as_text=True)
    assert "already running" in page
