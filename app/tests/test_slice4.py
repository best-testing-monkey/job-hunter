"""Several resumes through the agent's tools."""

import asyncio
import json

import pytest

from webapp import cli, db, mcp_server, service

SECRETS = ("sam@example.com", "kim@example.org", "12345678", "87654321",
           "Sam", "Example", "Kim", "Sample", "private note")


@pytest.fixture
def world(tmp_path, monkeypatch):
    path = str(tmp_path / "m.db")
    conn = db.get_connection(path)
    db.init_db(conn)
    for name, mail, phone in (("Sam Example", "sam@example.com", "+31612345678"),
                              ("Kim Sample", "kim@example.org", "0687654321")):
        text = f"{name}\n{mail}, {phone}\nTester."
        i = db.create_resume(conn, str(tmp_path / "r"), f"{name} CV", text, name)
        db.set_resume_details(conn, i, email=mail, phone=phone, notes="private note")
    files = []
    for n, title in enumerate(("alpha", "beta"), 1):
        file = tmp_path / f"pro_act-{n}-{title}.md"
        file.write_text(f"# {title}\n\n- Source: https://x/{n}\n\n## Description\n\nT.")
        files.append(str(file))
        for resume in db.list_resumes(conn):
            db.upsert_match(conn, resume["id"], str(file), title, "Pro Act", "Utrecht", None,
                            f"https://x/{n}", 1 - n / 10, "2000-01-01T00:00:00+00:00",
                            resume_hash=service.resume_hash(resume))
    monkeypatch.setattr(service, "job_files", lambda: files)
    monkeypatch.setattr(service, "open_database",
                        lambda: (db.get_connection(path), str(tmp_path / "r")))
    yield conn
    conn.close()


def call(name, **arguments):
    result = asyncio.run(mcp_server.server.call_tool(name, arguments))
    return "".join(c.text for c in result.content)


def test_listing_covers_all_resumes_or_one(world):
    rows = service.listing(world)
    assert [(r["resume_id"], r["title"]) for r in rows] == [
        (1, "alpha"), (1, "beta"), (2, "alpha"), (2, "beta")]
    assert {r["resume_id"] for r in service.listing(world, 2)} == {2}
    db.set_resume_details(world, 1, top_n=1)
    assert [r["resume_id"] for r in service.listing(world)] == [1, 2, 2]
    assert len(service.listing(world, 1, top=2)) == 2


def test_several_resumes_get_ten_each_and_one_gets_fifty(world):
    resume = db.get_resume(world, 1)
    assert (service.list_size(resume, 2), service.list_size(resume, 1)) == (10, 50)


def test_counts_and_decisions_stay_per_resume(world):
    first = service.listing(world, 1)[0]["match_id"]
    service.save_verdict(world, first, "strong", "fits")
    assert [r["match_id"] for r in service.listing(world, 1, unjudged=True)] != [first]
    one, two = service.list_resumes(world)
    assert (one["listed"], one["strong"], one["not_judged"]) == (2, 1, 1)
    service.decide(world, first, "dismiss")
    one, two = service.list_resumes(world)
    assert (one["listed"], one["dismissed"], two["listed"], two["dismissed"]) == (1, 0 + 1, 2, 0)


def test_tip_draft_has_no_recipient_and_links_to_the_page(world, monkeypatch):
    monkeypatch.setenv("PORT", "5055")
    draft = service.tip_draft(world, 1)
    assert draft["subject"] == "Job tip: alpha" and draft["message"].startswith("Hi,\n")
    assert draft["open_in_browser"] == "http://127.0.0.1:5055/matches/1/tip"
    assert draft["has_email"] and "to" not in draft


def test_mark_tipped_once_and_not_through_decide(world):
    assert service.mark_tipped(world, 1) == {"match_id": 1, "resume_id": 1, "status": "Tipped"}
    with pytest.raises(service.ServiceError, match="already"):
        service.mark_tipped(world, 1)
    with pytest.raises(service.ServiceError):
        service.decide(world, 1, "tipped")
    assert service.list_resumes(world)[0]["tipped"] == 1


def test_resume_text_can_be_left_out(world):
    assert "resume" not in service.show(world, 1, include_resume=False)
    assert service.show(world, 1)["resume_id"] == 1


def test_no_tool_result_contains_a_stored_contact_detail_or_name(world):
    results = [call("resume_list"), call("shortlist"), call("pending"),
               call("shortlist", resume_id=2), call("show", match_id=1),
               call("show", match_id=2, include_resume=False), call("tip_draft", match_id=1),
               call("verdict", match_id=1, verdict="possible", reason="fine"),
               call("decide", match_id=2, decision="dismiss"), call("mark_tipped", match_id=1),
               call("resume_list")]
    for secret in SECRETS:
        assert not [r for r in results if secret in r], secret


def test_command_line(world, tmp_path):
    run = lambda *argv: cli.run(cli.parser().parse_args(argv), world, str(tmp_path))
    assert len(run("shortlist")) == 4 and len(run("pending", "--resume", "2")) == 2
    assert "resume" not in run("show", "1", "--no-resume")
    assert run("tip-draft", "1")["match_id"] == 1
    assert run("mark-tipped", "1")["status"] == "Tipped"
    assert json.dumps(run("resume", "list"))


def test_a_label_that_is_only_the_name_becomes_the_id(world):
    db.update_resume(world, 1, "Sam Example", "Tester.", None)
    assert [r["label"] for r in service.list_resumes(world)] == ["Resume 1", "[name] CV"]
