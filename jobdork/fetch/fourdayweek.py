"""
jobdork.fetch.fourdayweek
=========================
4 Day Week's public Jobs API (4dayweek.io/api/v2/jobs): onsite, hybrid and
remote jobs across North America and worldwide, with 23,000+ listings in the
United States, Canada and Mexico. No key, no account.

    GET https://4dayweek.io/api/v2/jobs?q=nurse&country=United+States&limit=100

Checked 2026-12-31 against its robots.txt (`Allow: /api/v2`) and terms
(4dayweek.io/terms, "Licence to Use API and MCP Results"). The terms let any
product or AI assistant use and display API results as long as 4dayweek.io
is credited and each job links to its 4dayweek.io page, without bulk-copying
the database: the stored link is the 4dayweek.io listing, the source shows as
4 Day Week, and each scan reads at most MAX_PAGES pages per query.

  - `q` searches by title and description; results are still checked against
    your titles here so broad matches do not flood the list.
  - `country` requires the spelled-out country name ("United States",
    "Canada", "Mexico"). Two-letter codes other than "US" silently match only
    worldwide rows (121 instead of 2,245 for Canada).
  - `work_arrangement` takes "remote", "hybrid" or "onsite" (jobdork's
    "office"). Sent when your work_modes names one mode; otherwise all modes
    are read.
  - **Salaries are in minor currency units (cents)**: 9000000 USD year is
    $90,000/yr and 3200 USD hour is $32/hr. Divided by 100 here.
  - `description` arrives whole. `expires_at` is checked and recorded for
    "still open"; job pages return 200 when open and 404 when gone.
"""

from __future__ import annotations

from datetime import date, datetime, timezone

from ..core.textutil import to_text
from ..db.store import Role
from ..search import geo
from . import SourceResult, number, register
from .boards import clean, normalise_interval

API = "https://4dayweek.io/api/v2/jobs"
PAGE_SIZE = 100
MAX_PAGES = 3
_MODE_OUT = {"remote": "remote", "hybrid": "hybrid", "office": "onsite"}
_MODE_IN = {"remote": "remote", "hybrid": "hybrid", "onsite": "office"}


def _pick_location(locations: list[dict], countries: set[str], mode: str,
                   company: dict) -> tuple[str, list[str]]:
    """Choose the best location string and remote-scope flags from `locations`."""
    entries = [loc for loc in (locations or []) if isinstance(loc, dict)]
    chosen = None
    if countries:
        for loc in entries:
            code = geo.country_code(str(loc.get("country") or ""))
            if code and code in countries:
                chosen = loc
                break
    if chosen is None:
        chosen = next((loc for loc in entries if loc.get("is_primary")), None)
    if chosen is None and entries:
        chosen = entries[0]

    flags: list[str] = []
    if chosen:
        parts = [clean(str(chosen.get(k) or "")) for k in ("city", "state", "country")]
        where = ", ".join(p for p in parts if p)
        if mode == "remote":
            country_names = []
            for loc in entries:
                c = clean(str(loc.get("country") or ""))
                if c and c not in country_names:
                    country_names.append(c)
            if company.get("hires_worldwide") and not country_names:
                flags.append("remote worldwide")
            elif country_names:
                flags.append("remote, open to " + ", ".join(country_names[:4]))
            return (where or "Remote"), flags
        return where, flags

    if mode == "remote":
        flags.append("remote worldwide")
        return "Remote", flags
    return clean(str(company.get("country") or "")), flags


def _location_allows(locations: list[dict], countries: set[str], company: dict) -> bool:
    """Keep jobs whose listed countries overlap yours, or worldwide ones."""
    if not countries:
        return True
    entries = [loc for loc in (locations or []) if isinstance(loc, dict)]
    codes = {geo.country_code(str(loc.get("country") or "")) for loc in entries}
    codes.discard("")
    if not codes:
        if company.get("hires_worldwide"):
            return True
        comp = geo.country_code(str(company.get("country") or ""))
        return not comp or comp in countries
    return bool(codes & countries)


def to_role(job: dict, today: date, countries: set[str] | None = None) -> Role | None:
    url = str(job.get("url") or "").strip()
    title = clean(str(job.get("title") or ""))
    if not url or not title:
        return None
    ends = str(job.get("expires_at") or "")[:10]
    if ends and ends < today.isoformat():
        return None
    company = job.get("company") if isinstance(job.get("company"), dict) else {}
    raw_mode = str(job.get("work_arrangement") or "").strip().lower()
    mode = _MODE_IN.get(raw_mode, "")
    loc_raw, flags = _pick_location(job.get("locations") or [], countries or set(), mode, company)
    if str(job.get("schedule_type") or "") == "4_day_week":
        flags.append("4-day week")
    if ends:
        flags.append(f"applications close {ends}")

    raw_lo, raw_hi = number(job.get("salary_min")), number(job.get("salary_max"))
    # The API reports every salary (yearly and hourly) in minor units (cents).
    lo = round(raw_lo / 100, 2) if raw_lo and raw_lo > 0 else None
    hi = round(raw_hi / 100, 2) if raw_hi and raw_hi > 0 else None
    currency = str(job.get("salary_currency") or "").strip().upper()
    stated = bool(currency and (lo or hi))
    period = normalise_interval(str(job.get("salary_period") or "")) if stated else ""
    posted = str(job.get("posted_at") or "")[:10]
    return Role(
        platform="fourdayweek",
        company=clean(str(company.get("name") or "")),
        title=title,
        url=url,
        location_raw=loc_raw,
        description=to_text(str(job.get("description") or "")),
        posted_at=posted,
        work_mode=mode,
        salary_min=lo if stated else None,
        salary_max=hi if stated else None,
        salary_currency=currency if stated else "",
        salary_period=period,
        salary_stated=stated,
        flags=flags,
    )


@register("fourdayweek")
def fetch(fetcher, cfg, today: date | None = None, **_) -> SourceResult:
    from ..search.screen import title_verdict

    today = today or datetime.now(timezone.utc).date()
    countries = {c.upper() for c in cfg.locations.countries}
    # Spelled-out country names: two-letter codes other than "US" are ignored.
    query_countries = [geo.country_name(c) for c in cfg.locations.countries] or [""]
    arrangement = (_MODE_OUT.get(cfg.locations.work_modes[0], "")
                   if len(cfg.locations.work_modes) == 1 else "")

    result = SourceResult(source="fourdayweek")
    seen: set[str] = set()
    listed = 0
    for title in cfg.titles_include:
        for country_label in query_countries:
            for page in range(1, MAX_PAGES + 1):
                params: dict = {"q": title, "limit": PAGE_SIZE, "page": page}
                if country_label:
                    params["country"] = country_label
                if arrangement:
                    params["work_arrangement"] = arrangement
                resp = fetcher.get(API, params=params)
                result.requests_made += 1
                if not resp.ok:
                    result.errors.append(f"{title!r} {country_label}: {resp.error}")
                    break
                payload = resp.json if isinstance(resp.json, dict) else {}
                jobs = payload.get("data") or []
                listed += len(jobs)
                for job in jobs:
                    if not isinstance(job, dict):
                        continue
                    company = job.get("company") if isinstance(job.get("company"), dict) else {}
                    if not _location_allows(job.get("locations") or [], countries, company):
                        continue
                    if not title_verdict(str(job.get("title") or ""), cfg)[0]:
                        continue
                    role = to_role(job, today, countries)
                    if role and role.uid not in seen:
                        seen.add(role.uid)
                        result.roles.append(role)
                if not jobs or not payload.get("has_more"):
                    break
    if result.requests_made and not listed and not result.errors:
        result.suspect = True
    return result
