"""
jobdork.fetch.remotefirstjobs
=============================
Remote First Jobs' public Jobs API: remote roles across engineering, product,
operations, healthcare, design, sales and support, heavily North America
(United States and Canada) plus worldwide. No key, no account.

    GET https://remotefirstjobs.com/api/search-jobs?query=nurse&page=0

Checked 2026-12-31 against its robots.txt (allows `/api/search-jobs`), the
API's own `_README_` notice and remotefirstjobs.com/jobs-api. The free plan
allows any app to display the jobs with full descriptions as long as Remote
First Jobs is credited as the source and each job links to its page on
remotefirstjobs.com: the stored link is that page, and the source shows as
Remote First Jobs.

  - `query` searches server-side, 100 jobs a page, 0-based `page` up to 5
    pages (MAX_PAGES = 3 keeps scans fast). Broad matches are still filtered
    against your titles here.
  - `locations` lists countries ("United States", "Canada") or is empty for
    worldwide roles; filtered to your countries through `region_allows`.
  - `salary_min` / `salary_max` are annual USD figures (0 when unstated),
    converted to USD even for non-US listings.
  - `description` arrives whole, as HTML.
"""

from __future__ import annotations

from ..core.textutil import to_text
from ..db.store import Role
from . import SourceResult, number, register
from .boards import clean
from .weworkremotely import region_allows

API = "https://remotefirstjobs.com/api/search-jobs"
PAGE_SIZE = 100
MAX_PAGES = 3


def to_role(job: dict) -> Role | None:
    url = str(job.get("url") or "").strip()
    title = clean(str(job.get("title") or ""))
    if not url or not title:
        return None
    locs = [clean(str(loc)) for loc in (job.get("locations") or []) if str(loc).strip()]
    flags = ["remote worldwide" if not locs
             else "remote, open to " + ", ".join(locs[:4])]
    lo, hi = number(job.get("salary_min")), number(job.get("salary_max"))
    lo = lo if lo and lo > 0 else None
    hi = hi if hi and hi > 0 else None
    stated = bool(lo or hi)
    posted = str(job.get("published_at") or "")[:10]
    return Role(
        platform="remotefirstjobs",
        company=clean(str(job.get("company_name") or "")),
        title=title,
        url=url,
        location_raw="Remote",
        description=to_text(str(job.get("description") or "")),
        posted_at=posted,
        work_mode="remote",
        salary_min=lo if stated else None,
        salary_max=hi if stated else None,
        salary_currency="USD" if stated else "",
        salary_period="year" if stated else "",
        salary_stated=stated,
        flags=flags,
    )


@register("remotefirstjobs")
def fetch(fetcher, cfg, **_) -> SourceResult:
    from ..search.screen import title_verdict

    if cfg.locations.work_modes and "remote" not in cfg.locations.work_modes:
        return SourceResult(source="remotefirstjobs",
                            skipped="remote jobs only, and locations.work_modes "
                                    "does not include remote")
    countries = {c.upper() for c in cfg.locations.countries}
    result = SourceResult(source="remotefirstjobs")
    seen: set[str] = set()
    listed = 0
    for title in cfg.titles_include:
        for page in range(MAX_PAGES):
            resp = fetcher.get(API, params={"query": title, "page": page})
            result.requests_made += 1
            if not resp.ok:
                result.errors.append(f"{title!r} page {page + 1}: {resp.error}")
                break
            payload = resp.json if isinstance(resp.json, dict) else {}
            jobs = payload.get("jobs") or []
            listed += len(jobs)
            for job in jobs:
                if not isinstance(job, dict):
                    continue
                locs = [str(loc).strip() for loc in (job.get("locations") or []) if str(loc).strip()]
                if not region_allows(", ".join(locs), countries):
                    continue
                if not title_verdict(str(job.get("title") or ""), cfg)[0]:
                    continue
                role = to_role(job)
                if role and role.uid not in seen:
                    seen.add(role.uid)
                    result.roles.append(role)
            if len(jobs) < PAGE_SIZE:
                break
    if result.requests_made and not listed and not result.errors:
        result.suspect = True
    return result
