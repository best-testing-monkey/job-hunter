"""Location, travel time and remote work: how listings rank for a resume.

Nothing is hidden. A listing that does not fit a resume's location settings
loses a penalty from its match score, and one that cannot be told loses half.
"""
import os
import sys
from pathlib import Path

from jobstore import places

_RESUME_MATCHER_DIR = Path(__file__).resolve().parents[2] / "resume-matcher"
if str(_RESUME_MATCHER_DIR) not in sys.path:
    sys.path.insert(0, str(_RESUME_MATCHER_DIR))
import geo  # noqa: E402

FITS, UNKNOWN, MISFIT = "fits", "unknown", "misfit"
DEFAULT_PENALTY = 0.15
# Scraped workplace value -> remote work.
_REMOTE = {"fully remote": "full", "remote": "full", "hybrid": "partial", "on-site": "no"}


def penalty() -> float:
    try:
        return float(os.environ.get("JOBHUNTER_LOCATION_PENALTY") or DEFAULT_PENALTY)
    except ValueError:
        return DEFAULT_PENALTY


def _get(row, key):
    """row[key] of a dict or database row, None when it has no such column."""
    try:
        return row[key]
    except (KeyError, IndexError):
        return None


def _place(match) -> places.Place:
    text, country = _get(match, "location"), _get(match, "country")
    if text and country:
        text = f"{text}, {country}"  # picks between cities of one name
    return places.locate(text or country, stated_timezone=_get(match, "timezone"))


def location_info(match) -> dict:
    """What is known about a listing's location; None means unknown. What the
    scraper stored wins; older listings are derived from the location text."""
    stored = _get(match, "country")
    place = _place(match)
    return {
        "city": _get(match, "city") or place.city,
        "country": stored or place.country,
        "timezone": place.timezone,
        "remote": _REMOTE.get((_get(match, "workplace") or "").strip().lower()),
    }


def settings(resume) -> dict:
    """A resume's location settings."""
    accepts = _get(resume, "accepts_remote")
    return {
        "home_city": (_get(resume, "home_city") or "").strip() or None,
        "max_travel_minutes": _get(resume, "max_travel_minutes"),
        "travel_mode": _get(resume, "travel_mode") or "car",
        "accepts_remote": accepts is None or bool(accepts),
        "tz_min": _get(resume, "tz_min"),
        "tz_max": _get(resume, "tz_max"),
        "netherlands_or_remote": bool(_get(resume, "nl_or_remote")),
    }


def is_set(wanted: dict) -> bool:
    return bool(
        (wanted["home_city"] and wanted["max_travel_minutes"] is not None)
        or wanted["max_travel_minutes"] == 0
        or not wanted["accepts_remote"]
        or wanted["tz_min"] is not None or wanted["tz_max"] is not None
        or wanted["netherlands_or_remote"]
    )


def timezone_text(wanted: dict) -> str | None:
    """The accepted timezones for fully remote work, None for any."""
    low, high = wanted["tz_min"], wanted["tz_max"]
    if low is None and high is None:
        return None
    low = -12 if low is None else low
    high = 14 if high is None else high
    return places.format_ranges([(low, high)])


def describe(resume) -> str | None:
    """The location requirement in words, for whoever judges a posting."""
    wanted = settings(resume)
    if not is_set(wanted):
        return None
    home, limit = wanted["home_city"], wanted["max_travel_minutes"]
    if limit == 0:
        office = "No office or hybrid work: fully remote only."
    elif home and limit is not None:
        office = (f"Office or hybrid work within {limit} minutes by {wanted['travel_mode']} "
                  f"of {home}.")
    else:
        office = "Office or hybrid work: no travel limit."
    if wanted["netherlands_or_remote"]:
        office += " Office work only in the Netherlands."
    if not wanted["accepts_remote"]:
        remote = "Fully remote work is not wanted."
    else:
        zones = timezone_text(wanted)
        remote = "Fully remote work is accepted" + (f" in {zones}." if zones else ".")
    return f"{office} {remote}"


def _city(text: str, place=None):
    """geo's City for a name, preferring geo's own (it has better transit times)."""
    place = place or places.locate(text)
    known = geo.resolve_location(text)
    if known and not known.far and known.kind == "city":
        if place.lat is None or (abs(known.lat - place.lat) < 0.1 and abs(known.lon - place.lon) < 0.15):
            return known
    if place.lat is None:
        return None
    return geo.City(place.city, place.lat, place.lon, place.country)


def resolves(home_city: str) -> bool:
    return _city(home_city) is not None


def _minutes(wanted: dict, listing, place) -> int | None:
    home = _city(wanted["home_city"]) if wanted["home_city"] else None
    if home is None or not listing["city"]:
        return None
    job = _city(listing["city"], place)
    if job is None:
        return None
    estimate = geo.transit_minutes if wanted["travel_mode"] == "transit" else geo.car_minutes
    return estimate(home, job)


def fit(wanted: dict, match) -> tuple[str, str, dict]:
    """(fits | unknown | misfit, why, listing info) for one listing."""
    listing = location_info(match)
    place = _place(match)
    remote, country = listing["remote"], listing["country"]
    limit = wanted["max_travel_minutes"]
    minutes = _minutes(wanted, listing, place)
    info = {**listing, "minutes": minutes}

    def result(verdict, why):
        return verdict, why, info

    if remote == "full":
        if not wanted["accepts_remote"]:
            return result(MISFIT, "fully remote not wanted")
        zones = places.parse_ranges(listing["timezone"])
        if zones and timezone_text(wanted):
            low = -12 if wanted["tz_min"] is None else wanted["tz_min"]
            high = 14 if wanted["tz_max"] is None else wanted["tz_max"]
            if not any(a <= high and b >= low for a, b in zones):
                return result(MISFIT, "outside accepted timezones")
        return result(FITS, "remote")

    if wanted["netherlands_or_remote"] and country and country != "NL":
        return result(MISFIT, "abroad")
    if limit == 0:
        if remote:
            return result(MISFIT, "not fully remote")
        return result(UNKNOWN, "remote work unknown")
    home = places.locate(wanted["home_city"]) if wanted["home_city"] else places.Place()
    limited = limit is not None and home.country is not None
    if not limited:
        return result(FITS, "no travel limit")
    if minutes is not None:
        if minutes <= limit:
            return result(FITS, f"{minutes} min")
        # Without a stated remote type it may still be a remote job.
        return result(MISFIT if remote else UNKNOWN, f"{minutes} min")
    if remote and country and country not in {home.country} | places.neighbours(home.country):
        return result(MISFIT, "abroad")
    return result(UNKNOWN, "unknown location")


def rank(resume, matches, enabled: bool = True) -> tuple[list[tuple], str | None]:
    """([(match, info)], warning), best rank_score first. info is location_info
    plus location_fit, location_reason, travel (display text), minutes and
    rank_score. `enabled` False ranks by the match score alone."""
    wanted = settings(resume)
    active = enabled and is_set(wanted)
    warning = None
    if wanted["home_city"] and not resolves(wanted["home_city"]):
        warning = f"Home city '{wanted['home_city']}' could not be resolved; travel times are off."
    weights = {FITS: 0, UNKNOWN: penalty() / 2, MISFIT: penalty()}
    rows = []
    for match in matches:
        if is_set(wanted):
            verdict, why, info = fit(wanted, match)
        else:
            verdict, why, info = None, None, {**location_info(match), "minutes": None}
        label = why
        if info["remote"] == "full" and verdict == FITS:
            label = "Remote"
        info.update(
            location_fit=verdict, location_reason=why, travel=label,
            rank_score=(_get(match, "score") or 0) - (weights.get(verdict, 0) if active else 0),
        )
        rows.append((match, info))
    rows.sort(key=lambda row: -row[1]["rank_score"])
    return rows, warning
