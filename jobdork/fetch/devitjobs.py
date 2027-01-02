"""
jobdork.fetch.devitjobs
=======================
DevITjobs' public XML job feed (devitjobs.com/job_feed.xml): US and Canadian
IT and software roles with transparent salaries and full descriptions. No key,
no account.

    GET https://devitjobs.com/job_feed.xml

Checked 2026-12-31 against its robots.txt (allows `/job_feed.xml`) and terms
(devitjobs.com/terms). Runs only when your countries include US or CA (or are
empty), reading the feed in one request per scan and filtering by title and
country here.

  - Every item sets `<country>` to "United States", even for Canadian roles;
    Canadian roles put "Canada" in `<region>` (Toronto, Montréal, Vancouver,
    Mississauga). Country detection checks `<region>` first so Canadian posts
    keep country CA instead of US.
  - `<location>` is "Full Remote" for remote roles, or a street address for
    onsite/hybrid ones (left empty as work_mode so screening reads hybrid
    from the advert).
  - `<salary>` is plain text ("$70,000 - 100,000 per year"); parsed here into
    USD/CAD amounts when stated.
  - `<pubdate>` is DD.MM.YYYY; converted to ISO YYYY-MM-DD.
"""

from __future__ import annotations

import re

from ..core.textutil import to_text
from ..db.store import Role
from . import SourceResult, register
from .boards import clean, normalise_interval
from .site import _field

FEED = "https://devitjobs.com/job_feed.xml"
MAX_FEED = 15_000_000          # characters; the full feed is ~6 MB
NORTH_AMERICA = frozenset({"US", "CA"})
_SALARY_RE = re.compile(
    r"([$£€]|USD|CAD)?\s*([\d,]+(?:\.\d+)?)\s*(?:-|to|\u2013|\u2014)\s*"
    r"(?:[$£€]|USD|CAD)?\s*([\d,]+(?:\.\d+)?)\s*(?:per\s+|/\s*)?(year|hour|month|week|day)?",
    re.IGNORECASE,
)
_PUBDATE_RE = re.compile(r"^(\d{2})\.(\d{2})\.(\d{4})$")


def _jobs(xml: str) -> list[str]:
    """Each <job ...>…</job>, found by str.find to avoid regex backtracking."""
    out, at = [], 0
    while True:
        start = xml.find("<job ", at)
        if start < 0:
            return out
        open_end = xml.find(">", start)
        end = xml.find("</job>", start)
        if open_end < 0 or end < 0:
            return out
        out.append(xml[open_end + 1:end])
        at = end + 6


def _country_code(item: str) -> str:
    """DevITjobs puts 'Canada' in <region> while leaving <country> as US."""
    region = clean(_field(item, "region"))
    if region.lower() == "canada":
        return "CA"
    return "US"


def _parse_date(text: str) -> str:
    m = _PUBDATE_RE.match(text.strip())
    return f"{m.group(3)}-{m.group(2)}-{m.group(1)}" if m else ""


def _parse_salary(text: str, country: str) -> tuple[float | None, float | None, str, str]:
    m = _SALARY_RE.search(text or "")
    if not m:
        return None, None, "", ""
    try:
        lo = float(m.group(2).replace(",", ""))
        hi = float(m.group(3).replace(",", ""))
    except ValueError:
        return None, None, "", ""
    if lo <= 0 and hi <= 0:
        return None, None, "", ""
    sym = (m.group(1) or "").upper()
    currency = "CAD" if sym == "CAD" or (sym == "$" and country == "CA") else "USD"
    period = normalise_interval(m.group(4) or "year") or "year"
    return (lo if lo > 0 else None), (hi if hi > 0 else None), currency, period


def to_role(item: str) -> Role | None:
    url = (_field(item, "url") or _field(item, "link")).strip()
    title = clean(_field(item, "title") or _field(item, "name"))
    if not url or not title:
        return None
    code = _country_code(item)
    city = clean(_field(item, "city"))
    region = clean(_field(item, "region"))
    loc_field = clean(_field(item, "location"))
    is_remote = "remote" in loc_field.lower()

    flags: list[str] = []
    if is_remote:
        work_mode = "remote"
        country_label = "Canada" if code == "CA" else "United States"
        location_raw = f"Remote, {city}, {region}" if city and region and code == "US" else f"Remote, {country_label}"
        flags.append(f"remote, open to {country_label}")
    else:
        work_mode = ""
        if code == "CA":
            location_raw = f"{city}, Canada" if city else "Canada"
        else:
            parts = [p for p in (city, region, "United States") if p]
            location_raw = ", ".join(parts)

    jobtype = clean(_field(item, "jobtype")).lower()
    if "contract" in jobtype:
        flags.append("contract")

    lo, hi, currency, period = _parse_salary(clean(_field(item, "salary")), code)
    stated = bool(currency and (lo or hi))
    return Role(
        platform="devitjobs",
        company=clean(_field(item, "company") or _field(item, "company-name")),
        title=title,
        url=url,
        location_raw=location_raw,
        description=to_text(_field(item, "description")),
        posted_at=_parse_date(clean(_field(item, "pubdate"))),
        work_mode=work_mode,
        salary_min=lo if stated else None,
        salary_max=hi if stated else None,
        salary_currency=currency if stated else "",
        salary_period=period if stated else "",
        salary_stated=stated,
        flags=flags,
    )


@register("devitjobs")
def fetch(fetcher, cfg, **_) -> SourceResult:
    from ..search.screen import title_verdict

    countries = {c.upper() for c in cfg.locations.countries}
    if countries and not (countries & NORTH_AMERICA):
        return SourceResult(source="devitjobs",
                            skipped="US and Canadian postings only, and neither US nor CA "
                                    "is in locations.countries")
    result = SourceResult(source="devitjobs")
    resp = fetcher.get(FEED, expect_json=False)
    result.requests_made = 1
    if not resp.ok:
        result.errors.append(str(resp.error))
        return result
    seen: set[str] = set()
    listed = 0
    for item in _jobs((resp.body or "")[:MAX_FEED]):
        listed += 1
        if countries and _country_code(item) not in countries:
            continue
        title = clean(_field(item, "title") or _field(item, "name"))
        if not title_verdict(title, cfg)[0]:
            continue
        role = to_role(item)
        if role and role.uid not in seen:
            seen.add(role.uid)
            result.roles.append(role)
    if not listed and not result.errors:
        result.suspect = True
    return result
