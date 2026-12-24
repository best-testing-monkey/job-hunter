import json
from pathlib import Path

import pytest

from tests.test_slice4 import call, world  # noqa: F401  (fixture)
from webapp import create_app, db, jobs, service


@pytest.fixture
def expired(world):  # noqa: F811
    """Posting "alpha", judged strong for resume 1, is found expired."""
    first = service.listing(world, 1)[0]
    service.save_verdict(world, first["match_id"], "strong", "fits")
    file = Path(service.job_files()[0])
    before = service.job_hash(str(file))
    file.write_text(file.read_text().replace(
        "\n\n## Description", "\n- Expired: 2026-01-02 (http 404)\n\n## Description"))
    assert service.job_hash(str(file)) == before  # so the verdict stays current
    return first["match_id"]


def test_expired_is_hidden_for_every_resume(world, expired):  # noqa: F811
    assert [r["title"] for r in service.listing(world)] == ["beta", "beta"]
    assert [r["title"] for r in service.listing(world, unjudged=True)] == ["beta", "beta"]
    assert all(r["listed"] == 1 for r in service.list_resumes(world))
    assert jobs.job_stale_state(service.job_files()[0])[0] == "expired"


def test_explicit_query_labels_it_and_keeps_the_verdict(world, expired):  # noqa: F811
    rows = service.expired(world, 1)
    assert [(r["match_id"], r["label"], r["expired_reason"], r["verdict"], r["status"])
            for r in rows] == [(expired, "expired", "http 404", "strong", "New")]
    assert len(service.expired(world)) == 2
    assert json.loads(call("expired", resume_id=1))["match_id"] == expired
    assert service.show(world, expired)["label"] == "expired"


def test_no_decision_or_tip_on_an_expired_posting(world, expired):  # noqa: F811
    for action in (lambda: service.decide(world, expired, "apply"),
                   lambda: service.tip_draft(world, expired),
                   lambda: service.mark_tipped(world, expired)):
        with pytest.raises(service.ServiceError, match="expired"):
            action()
    assert db.get_match(world, expired)["status"] == "New"


def test_web_pages(world, expired, monkeypatch):  # noqa: F811
    monkeypatch.setattr("webapp.routes.get_db", lambda: world)
    client = create_app().test_client()
    hidden = client.get("/resumes/1").get_data(as_text=True)
    assert "1 expired posting hidden" in hidden and 'id="expired-table"' not in hidden
    assert "expired 2026-01-02" in client.get("/resumes/1?expired=1").get_data(as_text=True)
    assert "alpha" not in client.get("/resumes/1/shortlist").get_data(as_text=True)
    detail = client.get(f"/jobs/{expired}").get_data(as_text=True)
    assert "Found expired on 2026-01-02" in detail and "Dismiss" not in detail
    assert client.post(f"/matches/{expired}/status", data={"status": "Applied"}).status_code == 409
