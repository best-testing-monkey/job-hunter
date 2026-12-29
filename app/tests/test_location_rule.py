import pytest

from webapp import travel

HOME = {"home_city": "Almere", "max_travel_minutes": 60, "travel_mode": "car"}


def _fit(resume, location=None, workplace=None, **extra):
    match = {"location": location, "workplace": workplace, "score": 0.5, **extra}
    return travel.rank(resume, [match])[0][0][1]["location_fit"]


@pytest.mark.parametrize("location, workplace, expected", [
    ("Amsterdam", "On-site", "fits"),
    ("Amsterdam", None, "fits"),
    ("Maastricht", "Hybrid", "misfit"),
    ("Maastricht", None, "unknown"),  # it may be a remote job
    ("Spain", "Hybrid", "misfit"),
    ("Germany", "Hybrid", "unknown"),  # a neighbour: could be close enough
    ("NL", "On-site", "unknown"),
    ("Berlin, Deutschland", "Fully Remote", "fits"),
    ("", None, "unknown"),
])
def test_fit_with_a_travel_limit(location, workplace, expected):
    assert _fit(HOME, location, workplace) == expected


def test_zero_minutes_is_fully_remote_only():
    resume = {"max_travel_minutes": 0}
    assert _fit(resume, "Amsterdam", "Hybrid") == "misfit"
    assert _fit(resume, "Amsterdam", "Fully Remote") == "fits"
    assert _fit(resume, "Amsterdam") == "unknown"


def test_remote_timezones():
    resume = {"tz_min": 0, "tz_max": 2}
    assert _fit(resume, "USA", "Fully Remote") == "misfit"
    assert _fit(resume, "Time zone: CET (+/- 3 hours)", "Fully Remote") == "fits"
    assert _fit(resume, "Europe, Latin America", "Fully Remote") == "fits"
    assert _fit(resume, "", "Fully Remote") == "fits"  # no restriction stated
    assert _fit(resume, "Amsterdam", "Fully Remote", timezone="UTC-5") == "misfit"


def test_remote_not_wanted():
    assert _fit({"accepts_remote": 0}, "Amsterdam", "Fully Remote") == "misfit"
    assert _fit({"accepts_remote": 0}, "Amsterdam", "Hybrid") == "fits"


@pytest.mark.parametrize("location, workplace, expected", [
    ("London", None, "misfit"),
    ("Delft", None, "fits"),
    ("Berlin, Deutschland", "Fully Remote", "fits"),
])
def test_netherlands_or_remote(location, workplace, expected):
    assert _fit({"nl_or_remote": 1}, location, workplace) == expected


def test_order_and_penalties(monkeypatch):
    matches = [
        {"location": "Maastricht", "workplace": "Hybrid", "score": 0.6},
        {"location": "", "workplace": None, "score": 0.55},
        {"location": "Amsterdam", "workplace": "Hybrid", "score": 0.5},
    ]
    rows, _ = travel.rank(HOME, matches)
    assert [round(i["rank_score"], 3) for _, i in rows] == [0.5, 0.475, 0.45]
    assert [m["score"] for m, _ in rows] == [0.5, 0.55, 0.6]
    monkeypatch.setenv("JOBHUNTER_LOCATION_PENALTY", "0")
    assert [m["score"] for m, _ in travel.rank(HOME, matches)[0]] == [0.6, 0.55, 0.5]


def test_requirement_in_words():
    assert travel.describe({}) is None
    text = travel.describe({**HOME, "tz_min": 0, "tz_max": 2})
    assert "within 60 minutes by car of Almere" in text and "UTC+0..UTC+2" in text
    assert "fully remote only" in travel.describe({"max_travel_minutes": 0})
