from unittest.mock import patch

import pytest

from webapp import db, matcher, service

POSTING = "# {t}\n\n- Source: https://x/{t}\n- Location: Utrecht\n\n## Description\n\nWork on {t}."


@pytest.fixture
def world(tmp_path, monkeypatch):
    jobs = tmp_path / "jobs"
    jobs.mkdir()
    monkeypatch.setattr(matcher, "DEFAULT_JOBS_GLOB", str(jobs / "*.md"))
    scores = {"a": 0.9, "b": 0.5, "c": 0.7}
    calls = []

    def fake_match(path, jobs_glob=None, job_files=None, on_progress=None):
        calls.append([p.rsplit("-", 1)[1][:-3] for p in job_files])
        return [{"job_file": p, "score": scores[p.rsplit("-", 1)[1][:-3]]} for p in job_files]

    monkeypatch.setattr(matcher, "run_embed_match", fake_match)

    def post(name, extra=""):
        (jobs / f"pro_act-1-{name}.md").write_text(POSTING.format(t=name) + extra)

    for name in scores:
        post(name)
    conn = db.get_connection(str(tmp_path / "m.db"))
    db.init_db(conn)
    rid = db.create_resume(conn, str(tmp_path / "r"), "Jan's CV",
                           "Jan Jansen, jan@example.com. Tester.", "Jan Jansen")
    yield type("World", (), dict(conn=conn, rid=rid, calls=calls, post=staticmethod(post),
                                 resume=staticmethod(lambda: db.get_resume(conn, rid))))
    conn.close()


def titles(rows):
    return [r["title"] for r in rows]


def test_only_unscored_listings_are_scored(world):
    assert service.score_unranked(world.conn, world.resume()) == 3
    assert service.score_unranked(world.conn, world.resume()) == 0
    world.post("a", "\n\nchanged")
    assert service.score_unranked(world.conn, world.resume()) == 1
    assert world.calls[-1] == ["a"]


def test_edited_resume_is_scored_again(world):
    service.score_unranked(world.conn, world.resume())
    db.update_resume(world.conn, world.rid, "CV", "Now a developer.")
    assert service.score_unranked(world.conn, world.resume()) == 3


def test_scores_are_saved_per_batch(world, monkeypatch):
    monkeypatch.setattr(service, "BATCH", 2)
    service.score_unranked(world.conn, world.resume())
    assert [len(c) for c in world.calls] == [2, 1]


def test_shortlist_pending_verdict_decide(world):
    service.score_unranked(world.conn, world.resume())
    assert titles(service.shortlist(world.conn, world.resume(), top=2)) == ["a", "c"]
    first = service.pending(world.conn, world.resume(), top=2)[0]["match_id"]
    service.save_verdict(world.conn, first, "strong", "fits\nwell", ["Java"], "m1")
    assert titles(service.pending(world.conn, world.resume(), top=2)) == ["c"]
    shown = service.show(world.conn, first)
    assert (shown["verdict"], shown["reason"], shown["unmet"]) == ("strong", "fits well", ["Java"])
    assert service.decide(world.conn, first, "dismiss") == "Non-match"
    assert titles(service.shortlist(world.conn, world.resume(), top=2)) == ["c", "b"]
    service.decide(world.conn, first, "reopen")
    assert titles(service.shortlist(world.conn, world.resume(), top=1)) == ["a"]


def test_verdict_is_outdated_by_a_resume_edit_even_after_rescoring(world):
    service.score_unranked(world.conn, world.resume())
    match = service.shortlist(world.conn, world.resume())[0]["match_id"]
    service.save_verdict(world.conn, match, "no")
    db.update_resume(world.conn, world.rid, "CV", "Now a developer.")
    service.score_unranked(world.conn, world.resume())
    assert len(service.pending(world.conn, world.resume())) == 3
    assert service.show(world.conn, match)["verdict"] is None


def test_shown_resume_has_no_contact_details(world):
    service.score_unranked(world.conn, world.resume())
    shown = service.show(world.conn, service.shortlist(world.conn, world.resume())[0]["match_id"])
    assert shown["resume"] == "[name], [email]. Tester."
    assert service.list_resumes(world.conn)[0]["label"] == "[name]'s CV"


def test_delisted_posting_is_not_listed_or_decided(world):
    service.score_unranked(world.conn, world.resume())
    match = service.shortlist(world.conn, world.resume())[0]["match_id"]
    path = db.get_match(world.conn, match)["job_file"]
    with open(path) as f:
        text = f.read()
    with open(path, "w") as f:
        f.write(text.replace("- Location", "- Stale since: 2000-01-01\n- Location"))
    assert "a" not in titles(service.shortlist(world.conn, world.resume()))
    with pytest.raises(service.ServiceError):
        service.decide(world.conn, match, "apply")


def test_bad_values_are_rejected(world):
    service.score_unranked(world.conn, world.resume())
    match = service.shortlist(world.conn, world.resume())[0]["match_id"]
    for call in (lambda: service.save_verdict(world.conn, match, "maybe"),
                 lambda: service.decide(world.conn, match, "delete"),
                 lambda: service.show(world.conn, 999)):
        with pytest.raises(service.ServiceError):
            call()


def test_fetch_scores_even_if_a_site_fails_and_runs_once_at_a_time(world):
    with patch.object(service, "scrape", return_value=False):
        result = service.fetch(world.conn)
    assert result["scrape_ok"] is False and result["scored"] == {world.rid: 3}
    with service._lock("fetch"), pytest.raises(service.ServiceError):
        service.fetch(world.conn, skip_scrape=True)
