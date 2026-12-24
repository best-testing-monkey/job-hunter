import pytest

from webapp import mcp_server, service


@pytest.fixture
def scraper(monkeypatch):
    """Stands in for `job_scraper check`: records calls, reports one site."""
    calls = []
    outcome = {"ok": True, "counters": {
        "seen": 0, "known": 0, "rechecked": 4, "expired": 1, "check_failed": 1,
        "failures": {"http 403": 1}}}

    def scrape(sites, refresh=False, on_site=None, on_plan=None, command_name="scrape"):
        calls.append((command_name, sites))
        on_plan(["pro_act"])
        if isinstance(outcome["counters"], BaseException):
            raise outcome["counters"]
        on_site("pro_act", outcome["counters"])
        return outcome["ok"]

    def nothing(*args, **kwargs):
        raise AssertionError("a status check neither opens resumes nor scores")

    monkeypatch.setattr(service, "scrape", scrape)
    monkeypatch.setattr(service, "open_database", nothing)
    monkeypatch.setattr(service, "score_unranked", nothing)
    return calls, outcome


def test_checks_only_and_reports(scraper):
    calls, _ = scraper
    result = service.fetch(check_only=True)
    assert calls == [("check", ["all"])]
    assert result["checks"] == {"checked": 4, "expired": 1, "failed": 1,
                                "failures": {"pro_act": {"http 403": 1}}, "rate_limited": {}}
    status = service.fetch_status()
    assert (status["kind"], status["state"]) == ("status_check", "finished")


def test_runs_are_not_limited(scraper):
    calls, _ = scraper
    service.fetch(check_only=True)
    service.fetch(check_only=True)
    assert len(calls) == 2  # only each posting is, by the scraper


@pytest.mark.parametrize("problem", [RuntimeError("boom"), service._Cancelled(),
                                     {"error": "every page failed"}])
def test_failed_and_cancelled_runs_say_so(scraper, problem):
    _, outcome = scraper
    outcome.update(counters=problem, ok=False)
    try:
        service.fetch(check_only=True)
    except (RuntimeError, service.ServiceError):
        pass
    assert service.fetch_status()["state"] in ("failed", "cancelled")


def test_rate_limited_site_is_reported(scraper):
    _, outcome = scraper
    outcome["counters"] = {"rate_limited_until": "2026-01-01T13:00:00"}
    result = service.fetch(check_only=True)
    assert result["checks"]["rate_limited"] == {"pro_act": "2026-01-01T13:00:00"}


def test_mcp_tool_and_instructions(scraper):
    assert "Never open a posting's page yourself" in mcp_server.server.instructions
