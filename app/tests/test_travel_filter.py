import sqlite3
from webapp import create_app, db

OLD_SCHEMA = """
CREATE TABLE resumes (
    id INTEGER PRIMARY KEY, name TEXT NOT NULL, file_path TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL, content TEXT, rematch_running INTEGER NOT NULL DEFAULT 0
)"""


def test_migration_from_old_schema(tmp_path):
    path = str(tmp_path / "old.db")
    raw = sqlite3.connect(path)
    raw.execute(OLD_SCHEMA)
    raw.execute("INSERT INTO resumes (name, file_path, created_at) VALUES ('r', 'f', 't')")
    raw.commit()
    raw.close()
    conn = db.get_connection(path)
    db.init_db(conn)
    db.init_db(conn)  # idempotent
    s = db.get_travel_settings(conn, 1)
    assert s == {"home_city": None, "max_travel_minutes": None, "travel_mode": "car"}
    db.set_travel_settings(conn, 1, "Almere", 90, "transit")
    assert db.get_travel_settings(conn, 1)["travel_mode"] == "transit"


def _setup(tmp_path, home="Almere", max_min=90):
    app = create_app()
    app.config["DATABASE"] = str(tmp_path / "t.db")
    app.config["RESUMES_DIR"] = str(tmp_path / "resumes")
    conn = db.get_connection(app.config["DATABASE"])
    db.init_db(conn)
    rid = db.create_resume(conn, app.config["RESUMES_DIR"], "R", "content")
    if home:
        db.set_travel_settings(conn, rid, home, max_min, "car")
    for title, loc, wp in [
        ("SpainJob", "Barcelona, Spain", "On-site"),
        ("NearJob", "Amsterdam", "On-site"),
        ("RemoteJob", "Madrid, Spain", "Fully Remote"),
        ("MysteryJob", None, None),
    ]:
        db.upsert_match(conn, rid, f"/nonexistent/{title}.md", title, "site", loc, wp, None, 0.9, "t")
    conn.close()
    return app.test_client(), rid


def _page(client, rid, q=""):
    r = client.get(f"/resumes/{rid}{q}")
    assert r.status_code == 200
    return r.data.decode()


def _order(html):
    titles = ("SpainJob", "NearJob", "RemoteJob", "MysteryJob")
    return sorted(titles, key=lambda t: html.index(f">{t}</a>"))


def test_misfits_rank_at_the_bottom_and_nothing_is_hidden(tmp_path):
    client, rid = _setup(tmp_path)
    html = _page(client, rid)
    assert _order(html)[2:] == ["MysteryJob", "SpainJob"]  # half penalty, then full
    assert "Remote</span>" in html
    assert "unknown location" in html
    assert " min</span>" in html
    assert "2 jobs ranked lower for location" in html


def test_toggle_off_ranks_by_score(tmp_path):
    client, rid = _setup(tmp_path)
    html = _page(client, rid, "?travel_filter=0")
    assert "Ranked without location" in html
    assert 'data-score="0.75"' not in html and 'data-score="0.9"' in html


def test_no_settings_no_penalty(tmp_path):
    client, rid = _setup(tmp_path, home=None)
    html = _page(client, rid)
    assert "SpainJob" in html and "ranked lower" not in html
    assert 'data-score="0.75"' not in html


def test_unresolvable_home_city_warns_no_crash(tmp_path):
    client, rid = _setup(tmp_path, home="Qwertyville Nowhere")
    html = _page(client, rid)
    assert "could not be resolved" in html
    assert "SpainJob" in html


def test_save_settings_and_validation(tmp_path):
    client, rid = _setup(tmp_path, home=None)
    url = f"/resumes/{rid}/travel"
    for bad in [
        {"home_city": "Almere", "max_travel_minutes": "abc", "travel_mode": "car"},
        {"home_city": "", "max_travel_minutes": "30", "travel_mode": "car"},
        {"home_city": "Almere", "max_travel_minutes": "", "travel_mode": "car"},
        {"home_city": "Zzzzzz", "max_travel_minutes": "60", "travel_mode": "car"},
        {"home_city": "Almere", "max_travel_minutes": "60", "travel_mode": "plane"},
        {"home_city": "", "max_travel_minutes": "", "tz_min": "3", "tz_max": "1"},
    ]:
        assert client.post(url, data=bad).status_code == 400
    r = client.post(url, data={"home_city": "Almere", "max_travel_minutes": "90", "travel_mode": "car"})
    assert r.status_code == 302
    assert _order(_page(client, rid))[-1] == "SpainJob"
    # 0 is fully remote only, and needs no home city
    r = client.post(url, data={"home_city": "", "max_travel_minutes": "0",
                               "accepts_remote": "no", "tz_min": "0", "tz_max": "2"})
    assert r.status_code == 302
    html = _page(client, rid)
    assert "not fully remote" in html and "fully remote not wanted" in html
    r = client.post(url, data={"home_city": "", "max_travel_minutes": "", "travel_mode": "car",
                               "accepts_remote": ["no", "yes"], "tz_min": "", "tz_max": ""})
    assert r.status_code == 302
    assert "ranked lower" not in _page(client, rid)
    assert client.post("/resumes/999/travel", data={}).status_code == 404


def test_list_page_counts_use_rank_score(tmp_path):
    import re, json
    client, rid = _setup(tmp_path)
    def scores(q=""):
        html = client.get("/" + q).data.decode()
        data = json.loads(re.search(r'id="resume-match-data">(.*?)</script>', html, re.S).group(1))
        return sorted(round(m["score"], 3) for m in data[str(rid)])
    assert scores() == [0.75, 0.825, 0.9, 0.9]
    assert scores("?travel_filter=0") == [0.9] * 4


def test_failed_save_rerenders_matches_and_form(tmp_path):
    client, rid = _setup(tmp_path)
    r = client.post(f"/resumes/{rid}/travel",
                    data={"home_city": "Almere", "max_travel_minutes": "abc", "travel_mode": "transit"})
    html = r.data.decode()
    assert r.status_code == 400
    assert "whole number" in html
    assert "NearJob" in html and "No matches yet" not in html
    assert 'value="abc"' in html and 'value="Almere"' in html
    assert '<option value="transit" selected>' in html
