"""The web app against a shared database instead of local files."""

import json
import sys
from pathlib import Path

import jobstore
import pytest

from webapp import create_app, db, matcher
from webapp.import_local import import_local
from webapp.routes import _run_rematch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scraper" / "jobstore" / "tests"))
import backends  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "resume-matcher"))

LISTING = "# Tester\n\n- Source: https://x/1\n- Location: Utrecht\n\n## Description\n\nTest things."
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 30


@pytest.fixture(params=["sqlite", "postgres", "libsql"])
def url(request, tmp_path, monkeypatch):
    found = backends.urls(tmp_path)
    if request.param not in found:
        pytest.skip(f"TEST_{request.param.upper()}_URL not set")
    url = found[request.param]
    monkeypatch.setenv(jobstore.ENV_URL, url)
    monkeypatch.setattr("webapp.import_local.import_local", lambda *a, **k: None)
    backends.wipe(url)
    db._initialised.clear()
    yield url
    backends.wipe(url)
    db._initialised.clear()


def test_register_rematch_and_view(url, monkeypatch):
    jobstore.files.ensure_schema(jobstore.shared())
    jobstore.path("db://jobs/pro_act-1-tester.md").write_text(LISTING)
    jobstore.path("db://screenshots/pro_act-1-tester.png").write_bytes(PNG)
    client = create_app().test_client()

    response = client.post("/resumes", data={"name": "Me", "content": "I test."})
    assert response.status_code == 302
    assert jobstore.path("db://resumes/1.md").read_text() == "I test."

    monkeypatch.setattr(matcher, "run_embed_match", lambda path, job_files=None, on_progress=None: [
        {"job_file": "db://jobs/pro_act-1-tester.md", "score": 0.9}])
    _run_rematch(1, url)

    assert "Tester" in client.get("/resumes/1").get_data(as_text=True)
    assert client.get("/").status_code == 200
    assert "Test things." in client.get("/jobs/1").get_data(as_text=True)
    assert client.get("/jobs/1/screenshot").data == PNG
    assert client.get("/resumes/1/rematch-status").json == {"running": False}

    jobstore.path("db://jobs/pro_act-1-tester.md").write_text(
        LISTING.replace("- Location", "- Stale since: 2000-01-01\n- Location"))
    assert client.get("/jobs/1").status_code == 404

    client.post("/resumes/1/delete")
    assert not jobstore.path("db://resumes/1.md").exists()


def test_import_local_merges_and_keeps_status(url, tmp_path, monkeypatch):
    instance = tmp_path / "instance"
    instance.mkdir()
    local = db.get_connection(str(instance / "matches.db"))
    db.init_db(local)
    resume_id = db.create_resume(local, str(instance / "resumes"), "Me", "I test.")
    db.upsert_match(local, resume_id, "/somewhere/jobs/a.md", "A", "S", None, None, None,
                    0.5, "2026-01-01")
    db.update_match_status(local, 1, "Applied")
    local.close()

    import_local(url, instance, log=lambda m: None)
    import_local(url, instance, log=lambda m: None)
    remote = db.get_connection(url)
    resumes = db.list_resumes(remote)
    assert [r["file_path"] for r in resumes] == [f"db://resumes/{resumes[0]['id']}.md"]
    match, = db.get_matches(remote, resumes[0]["id"])
    assert (match["job_file"], match["status"]) == ("db://jobs/a.md", "Applied")


def test_embedding_cache(url):
    import remote_store

    cache = remote_store.RemoteEmbeddingCache()
    assert cache.get("db://jobs/a.md", 0, 5, 1, "m") is None
    cache.put("db://jobs/a.md", 0, 5, 1, "m", [0.5, 0.25])
    cache.put("db://jobs/a.md", 0, 5, 2, "m", [1.0])
    fresh = remote_store.RemoteEmbeddingCache()
    assert fresh.get("db://jobs/a.md", 0, 5, 2, "m") == [1.0]
    assert fresh.get("db://jobs/a.md", 0, 5, 1, "m") is None


def test_contact_details_tips_and_index(url, monkeypatch):
    jobstore.files.ensure_schema(jobstore.shared())
    jobstore.path("db://jobs/pro_act-1-tester.md").write_text(LISTING)
    client = create_app().test_client()
    client.post("/resumes", data={"name": "Me", "content": "I test.",
                                  "email": "me@example.com", "top_n": "3"})
    monkeypatch.setattr(matcher, "run_embed_match", lambda path, job_files=None, on_progress=None: [
        {"job_file": "db://jobs/pro_act-1-tester.md", "score": 0.9}])
    _run_rematch(1, url)

    assert "Tester" in client.get("/shortlists").get_data(as_text=True)
    assert "mailto:me@example.com" in client.get("/matches/1/tip").get_data(as_text=True)
    client.post("/matches/1/status", data={"status": "Tipped"})
    match = db.get_match(jobstore.shared(), 1)
    assert match["status"] == "Tipped" and match["tipped_at"]
    assert "Tester" not in client.get("/shortlists").get_data(as_text=True)
