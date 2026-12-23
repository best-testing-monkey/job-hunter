import html
import sqlite3
from urllib.parse import parse_qs, urlsplit

import pytest

from webapp import cli, create_app, db, service
from webapp.redact import redact


@pytest.fixture
def app(tmp_path, monkeypatch):
    """Two made-up people and three listings, both scored for all of them."""
    app = create_app()
    app.config["DATABASE"] = str(tmp_path / "t.db")
    app.config["RESUMES_DIR"] = str(tmp_path / "r")
    client = app.test_client()
    client.post("/resumes", data={"name": "Sam CV", "content": "Tester.", "person_name": "Sam Example",
                                  "email": "sam@example.com", "top_n": "2"})
    client.post("/resumes", data={"name": "Kim CV", "content": "Developer."})
    conn = db.get_connection(app.config["DATABASE"])
    files = []
    for i, name in enumerate(("alpha", "beta", "gamma"), 1):
        path = tmp_path / f"pro_act-{i}-{name}.md"
        path.write_text(f"# {name}\n\n- Source: https://x/{i}\n- Client: Acme & Co\n\n## Description\n\nT.")
        files.append(str(path))
        for resume in db.list_resumes(conn):
            db.upsert_match(conn, resume["id"], str(path), name, "Pro Act", "Utrecht", None,
                            f"https://x/{i}", 1 - i / 10, "2000-01-01T00:00:00+00:00",
                            resume_hash=service.resume_hash(resume))
    monkeypatch.setattr(service, "job_files", lambda: files)
    yield client, conn
    conn.close()


def listed(conn):
    return {r["name"]: [row["title"] for row in rows] for r, rows in service.overview(conn)}


def match_id(conn, resume_id, title):
    return next(m["id"] for m in db.get_matches(conn, resume_id) if m["title"] == title)


def test_index_shows_top_n_per_resume_and_shared_listings(app):
    client, conn = app
    assert listed(conn) == {"Sam CV": ["alpha", "beta"], "Kim CV": ["alpha", "beta", "gamma"]}
    rows = {r["name"]: rows for r, rows in service.overview(conn)}
    assert rows["Sam CV"][0]["also_for"] == ["Kim CV"]
    assert rows["Kim CV"][2]["also_for"] == []
    page = client.get("/shortlists").get_data(as_text=True)
    assert "also listed for Kim CV" in page


def test_dismissing_for_one_person_keeps_it_for_the_other(app):
    client, conn = app
    response = client.post(f"/matches/{match_id(conn, 1, 'alpha')}/status",
                           data={"status": "Non-match", "then": "overview"})
    assert response.headers["Location"].endswith("/shortlists")
    assert listed(conn)["Sam CV"] == ["beta", "gamma"]
    assert listed(conn)["Kim CV"][0] == "alpha"


def test_index_filters_on_verdict(app):
    client, conn = app
    service.save_verdict(conn, match_id(conn, 2, "beta"), "strong", "fits well")
    page = client.get("/shortlists?verdict=strong").get_data(as_text=True)
    assert "fits well" in page and "gamma" not in page


def test_tip_is_prefilled_without_the_verdict(app):
    client, conn = app
    mid = match_id(conn, 1, "alpha")
    service.save_verdict(conn, mid, "no", "secret reason")
    page = client.get(f"/matches/{mid}/tip").get_data(as_text=True)
    link = html.unescape(page.split('id="tip-link" class="btn-accent" href="')[1].split('"')[0])
    parts = urlsplit(link)
    query = parse_qs(parts.query)
    assert (parts.scheme, parts.path) == ("mailto", "sam@example.com")
    assert query["subject"] == ["Job tip: alpha"]
    body = query["body"][0]
    assert body.startswith("Hi Sam,\r\n") and "Client: Acme & Co" in body and "https://x/1" in body
    assert "secret" not in page


def test_marking_as_tipped(app):
    client, conn = app
    mid = match_id(conn, 1, "alpha")
    client.post(f"/matches/{mid}/status", data={"status": "Tipped", "then": "next"})
    tipped = db.get_match(conn, mid)
    assert tipped["status"] == "Tipped" and tipped["tipped_at"]
    assert listed(conn)["Sam CV"] == ["beta", "gamma"]
    assert "(tipped " in client.get(f"/jobs/{mid}").get_data(as_text=True)
    assert 'value="Tipped" selected' in client.get("/resumes/1").get_data(as_text=True)
    client.post(f"/matches/{mid}/status", data={"status": "Applied"})
    assert db.get_match(conn, mid)["tipped_at"] == tipped["tipped_at"]


def test_no_tip_without_an_email_address(app):
    client, conn = app
    page = client.get(f"/matches/{match_id(conn, 2, 'alpha')}/tip").get_data(as_text=True)
    assert "no email address" in page and "mailto:" not in page


@pytest.mark.parametrize("data", [{"email": "not an address"}, {"email": "a@b.com?cc=x@y.com"},
                                  {"top_n": "0"}, {"top_n": "many"}])
def test_wrong_details_are_refused(app, data):
    client, conn = app
    response = client.post("/resumes/1/edit", data={"name": "New", "content": "Tester.", **data})
    assert 'class="error"' in response.get_data(as_text=True)
    assert db.get_resume(conn, 1)["name"] == "Sam CV"


def test_details_are_edited_and_cleared(app):
    client, conn = app
    client.post("/resumes/1/edit", data={"name": "Sam CV", "content": "Tester.", "email": "",
                                         "phone": "06 12345678", "notes": "n", "top_n": ""})
    resume = db.get_resume(conn, 1)
    assert (resume["email"], resume["phone"], resume["notes"], resume["top_n"]) == (
        None, "06 12345678", "n", None)


def test_deleting_a_resume_removes_its_details_and_matches(app):
    client, conn = app
    client.post("/resumes/1/delete")
    assert db.get_resume(conn, 1) is None and db.get_matches(conn, 1) == []
    assert "sam@example.com" not in "\n".join(conn.iterdump())


def test_agent_never_sees_stored_details(app):
    _, conn = app
    db.update_resume(conn, 1, "Sam CV", "Call 0031 6 1234 5678 or sam at SAM@example.com.")
    db.set_resume_details(conn, 1, phone="+31612345678", notes="private note")
    shown = str(service.show(conn, match_id(conn, 1, "alpha"))) + str(service.list_resumes(conn))
    for secret in ("1234", "example.com", "private note"):
        assert secret not in shown


@pytest.mark.parametrize("written", ["+31 6 12345678", "06-12345678", "(06) 1234 5678", "0612345678"])
def test_stored_phone_is_found_however_written(written):
    assert redact(f"Tel: {written}.", phone="06 12 34 56 78") == "Tel: [phone]."


def test_stored_phone_leaves_other_numbers():
    assert redact("Project 87654321 in 2019.", phone="0612345678") == "Project 87654321 in 2019."


def test_command_line_takes_details(tmp_path):
    conn = db.get_connection(str(tmp_path / "c.db"))
    db.init_db(conn)
    cv = tmp_path / "cv.md"
    cv.write_text("Tester.")
    run = lambda *argv: cli.run(cli.parser().parse_args(argv), conn, str(tmp_path / "r"))
    run("resume", "add", "--name", "A", "--file", str(cv), "--email", "a@example.com", "--top", "5")
    run("resume", "edit", "--notes", "hello")
    resume = db.get_resume(conn, 1)
    assert (resume["email"], resume["top_n"], resume["notes"]) == ("a@example.com", 5, "hello")
    with pytest.raises(service.ServiceError):
        run("resume", "edit", "--email", "nope")


def test_one_failing_resume_does_not_stop_the_fetch(app, monkeypatch):
    _, conn = app

    def score(conn, resume, *args):
        if resume["id"] == 1:
            raise ValueError("broken")
        return 3

    monkeypatch.setattr(service, "score_unranked", score)
    result = service.fetch(conn, skip_scrape=True)
    assert result["scored"] == {2: 3} and "broken" in result["errors"][1]


def test_a_database_from_before_the_slices_is_upgraded(tmp_path):
    path = str(tmp_path / "old.db")
    old = sqlite3.connect(path)
    old.executescript("""
        CREATE TABLE resumes (id INTEGER PRIMARY KEY, name TEXT NOT NULL, file_path TEXT NOT NULL UNIQUE,
            created_at TEXT NOT NULL, content TEXT, rematch_running INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE matches (id INTEGER PRIMARY KEY, resume_id INTEGER NOT NULL, job_file TEXT NOT NULL,
            title TEXT NOT NULL, site TEXT NOT NULL, location TEXT, workplace TEXT, source_url TEXT,
            score REAL NOT NULL, computed_at TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'New',
            job_posted TEXT, UNIQUE(resume_id, job_file));
        INSERT INTO resumes VALUES (1, 'Old', 'x.md', '2026', 'text', 0);
        INSERT INTO matches VALUES (1, 1, 'a.md', 'A', 'S', NULL, NULL, NULL, 0.5, '2026', 'Applied', NULL);
    """)
    old.commit()
    old.close()
    conn = db.get_connection(path)
    db.init_db(conn)
    db.set_resume_details(conn, 1, email="a@example.com", top_n=3)
    db.update_match_status(conn, 1, "Tipped")
    assert db.get_resume(conn, 1)["top_n"] == 3 and db.get_match(conn, 1)["tipped_at"]
