import asyncio

import pytest

from webapp import create_app, db, mcp_server, service


@pytest.fixture
def app(tmp_path, monkeypatch):
    app = create_app()
    app.config["DATABASE"] = str(tmp_path / "t.db")
    app.config["RESUMES_DIR"] = str(tmp_path / "r")
    client = app.test_client()
    client.post("/resumes", data={"name": "CV", "content": "Tester.", "person_name": "Sam"})
    conn = db.get_connection(app.config["DATABASE"])
    files = []
    for i, name in enumerate(("alpha", "beta"), 1):
        path = tmp_path / f"pro_act-{i}-{name}.md"
        path.write_text(f"# {name}\n\n- Source: https://x/{i}\n\n## Description\n\nTest.")
        files.append(str(path))
        db.upsert_match(conn, 1, str(path), name, "Pro Act", "Utrecht", None, "https://x", 1 - i / 10,
                        "2000-01-01T00:00:00+00:00", resume_hash=service.resume_hash(db.get_resume(conn, 1)))
    monkeypatch.setattr(service, "job_files", lambda: files)
    service.save_verdict(conn, 1, "strong", "fits", ["Java"], "model-x")
    yield client, conn
    conn.close()


def test_person_name_is_saved_from_the_form(app):
    client, conn = app
    assert db.get_resume(conn, 1)["person_name"] == "Sam"
    client.post("/resumes/1/edit", data={"name": "CV", "content": "Tester.", "person_name": ""})
    assert db.get_resume(conn, 1)["person_name"] is None


def test_shortlist_shows_verdicts_and_filters(app):
    client, _ = app
    page = client.get("/resumes/1/shortlist").get_data(as_text=True)
    assert "alpha" in page and "beta" in page and "fits" in page and "not judged" in page
    filtered = client.get("/resumes/1/shortlist?verdict=strong").get_data(as_text=True)
    assert "alpha" in filtered and "beta" not in filtered


def test_decision_moves_on_to_the_next_match(app):
    client, conn = app
    page = client.get("/jobs/1").get_data(as_text=True)
    assert "model-x" in page and "Java" in page and "Dismiss" in page
    response = client.post("/matches/1/status", data={"status": "Non-match", "then": "next"})
    assert response.headers["Location"].endswith("/jobs/2")
    response = client.post("/matches/2/status", data={"status": "Applied", "then": "next"})
    assert response.headers["Location"].endswith("/resumes/1/shortlist")
    assert db.get_match(conn, 1)["status"] == "Non-match"


def test_mcp_offers_the_operations():
    names = {t.name for t in asyncio.run(mcp_server.server.list_tools())}
    assert names == {"resume_list", "resume_add", "fetch_start", "fetch_status", "fetch_cancel",
                     "shortlist", "pending", "show", "verdict", "decide", "tip_draft", "mark_tipped", "expired", "status_check_start", "guide", "resume_location"}
    assert "## Rubric" in mcp_server.guide()
