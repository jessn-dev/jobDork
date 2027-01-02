"""
Remote First Jobs: remote jobs from its public search API, kept to your
countries and titles, with USD yearly pay. The sample matches the live API
shape (checked 2026-12-31) with invented employers; nothing goes online.

    python tests/test_remotefirstjobs.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from jobdork.core.config import Config, Locations
from jobdork.fetch import remotefirstjobs
from jobdork.fetch.http import Response


def _job(n, title="Senior Data Engineer", locations=("United States",),
         pay=(140000, 175000)):
    return {
        "id": f"data-eng-{n}",
        "url": f"https://remotefirstjobs.com/companies/acme-{n}/jobs/data-eng-{n}",
        "company_name": f"Acme {n}",
        "title": title,
        "category": "data",
        "seniority": "senior",
        "description": "<h3>Role</h3><p>Build <b>pipelines</b> for analytics.</p>",
        "salary_min": pay[0] if pay else 0,
        "salary_max": pay[1] if pay else 0,
        "locations": list(locations),
        "published_at": "2026-12-30T18:00:00",
    }


class _Fetcher:
    def __init__(self, pages):
        self.pages, self.asked = pages, []

    def get(self, url, params=None, **_):
        self.asked.append(dict(params or {}))
        jobs = self.pages[len(self.asked) - 1]
        return Response(url=url, status=200, json={"page": len(self.asked) - 1,
                                                   "jobs_count": len(jobs), "jobs": jobs})


def _cfg(countries=("US",), modes=(), titles=("data engineer",)):
    return Config(titles_include=list(titles),
                  locations=Locations(cities=[], radius="any", countries=list(countries),
                                      work_modes=list(modes)))


def test_a_job_is_read_with_usd_pay_locations_and_link():
    role = remotefirstjobs.to_role(_job(1, locations=("United States", "Canada")))
    assert role.platform == "remotefirstjobs" and role.company == "Acme 1"
    assert role.url == "https://remotefirstjobs.com/companies/acme-1/jobs/data-eng-1"
    assert (role.salary_min, role.salary_max, role.salary_currency, role.salary_period) == \
        (140000.0, 175000.0, "USD", "year")
    assert role.flags == ["remote, open to United States, Canada"]
    assert role.posted_at == "2026-12-30" and "pipelines" in role.description
    assert "<b>" not in role.description

    worldwide = remotefirstjobs.to_role(_job(2, locations=(), pay=None))
    assert not worldwide.salary_stated and worldwide.flags == ["remote worldwide"]


def test_search_filters_by_country_and_title_and_pages():
    page0 = [_job(i) for i in range(1, 100)] + [_job(100, locations=("United Kingdom",))]
    page1 = [_job(101, locations=("Canada",)), _job(102, title="Account Executive")]
    fetcher = _Fetcher([page0, page1])
    res = remotefirstjobs.fetch(fetcher, _cfg(countries=("US", "CA")))
    assert fetcher.asked == [{"query": "data engineer", "page": 0},
                             {"query": "data engineer", "page": 1}]
    names = {r.company for r in res.roles}
    assert "Acme 1" in names and "Acme 101" in names
    assert "Acme 100" not in names and "Acme 102" not in names


def test_remote_only_and_empty_answer_is_suspect():
    assert remotefirstjobs.fetch(_Fetcher([]), _cfg(modes=("office",))).skipped
    assert remotefirstjobs.fetch(_Fetcher([[]]), _cfg()).suspect


if __name__ == "__main__":
    failures = 0
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and callable(f)]
    for name, fn in tests:
        try:
            fn()
            print(f"ok   {name}")
        except BaseException as exc:
            failures += 1
            print(f"FAIL {name}: {type(exc).__name__}: {exc}")
    print(f"{len(tests) - failures}/{len(tests)} passed")
    raise SystemExit(1 if failures else 0)
