"""
jobdork.fetch.remotejobs
========================
RemoteJobs.org's public Jobs API (remotejobs.org/api/v1/jobs): remote jobs
across software, healthcare, finance, legal, design, operations, sales and
support, with 11,000+ US, 2,100+ Canada and 1,400+ Mexico listings. No key,
no account.

    GET https://remotejobs.org/api/v1/jobs?q=nurse&country=US&limit=50

Checked 2026-12-31 against its robots.txt (`Allow: /`) and developer docs
(remotejobs.org/developers/api). The free API requires no signup or key;
attribution asks to credit RemoteJobs.org and keep each job's link intact:
the stored link is the RemoteJobs.org listing and the source shows as
RemoteJobs.org.

  - `q` searches server-side; `country` takes a two-letter ISO code (`US`,
    `CA`, `MX`). Results are still checked against your titles and ISO
    `location_normalization.allowed_countries` here.
  - Up to 50 jobs per request (`limit=50`), paged via `offset` while
    `pagination.has_more` is true (capped at MAX_PAGES per query).
  - Structured `salary_min`, `salary_max`, `salary_currency`, `salary_period`
    when stated, and full HTML `description` inline.
"""

from __future__ import annotations

from ..core.textutil import to_text
from ..db.store import Role
from . import SourceResult, number, register
from .boards import clean, normalise_interval
from .weworkremotely import region_allows

API = "https://remotejobs.org/api/v1/jobs"
PAGE_SIZE = 50
MAX_PAGES = 3


def _allowed_countries(job: dict) -> list[str]:
    norm = job.get("location_normalization")
    if isinstance(norm, dict):
        codes = [str(c).strip().upper() for c in (norm.get("allowed_countries") or [])
                 if str(c).strip()]
        if codes:
            return codes
    return []


def _job_allows(job: dict, countries: set[str]) -> bool:
    if not countries:
        return True
    norm = job.get("location_normalization")
    if isinstance(norm, dict):
        excluded = {str(c).strip().upper() for c in (norm.get("excluded_countries") or [])}
        if countries <= excluded:
            return False
        allowed = _allowed_countries(job)
        if allowed:
            return bool(countries & set(allowed))
        if str(norm.get("scope") or "").lower() == "worldwide":
            return True
    return region_allows(str(job.get("location") or ""), countries)


def to_role(job: dict) -> Role | None:
    url = str(job.get("url") or "").strip()
    title = clean(str(job.get("title") or ""))
    if not url or not title:
        return None
    company = job.get("company") if isinstance(job.get("company"), dict) else {}
    where = clean(str(job.get("location") or ""))
    allowed = _allowed_countries(job)
    norm = job.get("location_normalization") if isinstance(job.get("location_normalization"), dict) else {}
    if str(norm.get("scope") or "").lower() == "worldwide" or (not where and not allowed):
        flags = ["remote worldwide"]
    elif where:
        flags = [f"remote, open to {where}"]
    else:
        flags = ["remote, open to " + ", ".join(allowed[:4])]
    job_type = str(job.get("type") or "").strip().lower()
    if "contract" in job_type or "freelance" in job_type:
        flags.append("contract")

    lo, hi = number(job.get("salary_min")), number(job.get("salary_max"))
    lo = lo if lo and lo > 0 else None
    hi = hi if hi and hi > 0 else None
    currency = str(job.get("salary_currency") or "").strip().upper()
    stated = bool(currency and (lo or hi))
    period = normalise_interval(str(job.get("salary_period") or "")) if stated else ""
    posted = str(job.get("posted_at") or "")[:10]
    return Role(
        platform="remotejobs",
        company=clean(str(company.get("name") or "")),
        title=title,
        url=url,
        location_raw="Remote",
        description=to_text(str(job.get("description") or "")),
        posted_at=posted,
        work_mode="remote",
        salary_min=lo if stated else None,
        salary_max=hi if stated else None,
        salary_currency=currency if stated else "",
        salary_period=period,
        salary_stated=stated,
        flags=flags,
    )


@register("remotejobs")
def fetch(fetcher, cfg, **_) -> SourceResult:
    from ..search.screen import title_verdict

    if cfg.locations.work_modes and "remote" not in cfg.locations.work_modes:
        return SourceResult(source="remotejobs",
                            skipped="remote jobs only, and locations.work_modes "
                                    "does not include remote")
    countries = {c.upper() for c in cfg.locations.countries}
    query_countries = list(cfg.locations.countries) or [""]
    result = SourceResult(source="remotejobs")
    seen: set[str] = set()
    listed = 0
    for title in cfg.titles_include:
        for country in query_countries:
            for page in range(MAX_PAGES):
                params: dict = {"q": title, "limit": PAGE_SIZE, "offset": page * PAGE_SIZE}
                if country:
                    params["country"] = country.upper()
                resp = fetcher.get(API, params=params)
                result.requests_made += 1
                if not resp.ok:
                    result.errors.append(f"{title!r} {country}: {resp.error}")
                    break
                payload = resp.json if isinstance(resp.json, dict) else {}
                jobs = payload.get("data") or []
                listed += len(jobs)
                for job in jobs:
                    if not isinstance(job, dict):
                        continue
                    if not _job_allows(job, countries):
                        continue
                    if not title_verdict(str(job.get("title") or ""), cfg)[0]:
                        continue
                    role = to_role(job)
                    if role and role.uid not in seen:
                        seen.add(role.uid)
                        result.roles.append(role)
                pag = payload.get("pagination") if isinstance(payload.get("pagination"), dict) else {}
                if not jobs or not pag.get("has_more"):
                    break
    if result.requests_made and not listed and not result.errors:
        result.suspect = True
    return result
