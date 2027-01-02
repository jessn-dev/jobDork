"""
RemoteJobs.org: remote jobs from its public v1 API, kept to your countries
and titles. The sample matches the live API shape (checked 2026-12-31) with
invented employers; nothing goes online.

    python tests/test_remotejobs.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from jobdork.core.config import Config, Locations
from jobdork.fetch import remotejobs
from jobdork.fetch.http import Response


def _job(n, title="AI Compiler Engineer", allowed=("US", "CA"), excluded=(),
         scope="restricted", location="Canada, United States",
         pay=(190000, 255000), currency="USD", period="year", kind="Full-time"):
    return {
        "id": f"id-{n}",
        "title": title,
        "url": f"https://remotejobs.org/remote-jobs/role-{n}",
        "company": {"name": f"Acme {n}"},
        "location": location,
        "location_normalization": {
            "scope": scope,
            "allowed_countries": list(allowed),
            "excluded_countries": list(excluded),
        },
        "salary_min": pay[0] if pay else None,
        "salary_max": pay[1] if pay else None,
        "salary_currency": currency if pay else None,
        "salary_period": period if pay else None,
        "type": kind,
        "description": "<p>Build <b>compilers</b> for inference.</p>",
        "posted_at": "2026-12-28T20:57:22+00:00",
    }


class _Fetcher:
    def __init__(self, pages):
        self.pages, self.asked = pages, []

    def get(self, url, params=None, **_):
        self.asked.append(dict(params or {}))
        jobs, has_more = self.pages[len(self.asked) - 1]
        return Response(url=url, status=200,
                        json={"data": jobs, "pagination": {"has_more": has_more}})


def _cfg(countries=("US",), modes=(), titles=("compiler engineer",)):
    return Config(titles_include=list(titles),
                  locations=Locations(cities=[], radius="any", countries=list(countries),
                                      work_modes=list(modes)))


def test_a_job_is_read_with_pay_flags_and_link():
    role = remotejobs.to_role(_job(1, kind="Contract"))
    assert role.platform == "remotejobs" and role.company == "Acme 1"
    assert role.url == "https://remotejobs.org/remote-jobs/role-1"
    assert (role.salary_min, role.salary_max, role.salary_currency, role.salary_period) == \
        (190000.0, 255000.0, "USD", "year")
    assert role.flags == ["remote, open to Canada, United States", "contract"]
    assert role.posted_at == "2026-12-28" and "compilers" in role.description

    worldwide = remotejobs.to_role(_job(2, allowed=(), scope="worldwide", location="", pay=None))
    assert not worldwide.salary_stated and worldwide.flags == ["remote worldwide"]


def test_pages_use_iso_countries_and_filter_excluded_and_titles():
    fetcher = _Fetcher([
        ([_job(1, allowed=("US",)),
          _job(2, allowed=("GB",), location="United Kingdom"),
          _job(3, allowed=(), excluded=("US",), scope="restricted", location="Worldwide"),
          _job(4, title="Account Executive", allowed=("US",))], True),
        ([_job(5, allowed=("CA", "US"))], False),
    ])
    res = remotejobs.fetch(fetcher, _cfg(countries=("US",)))
    assert fetcher.asked == [
        {"q": "compiler engineer", "limit": 50, "offset": 0, "country": "US"},
        {"q": "compiler engineer", "limit": 50, "offset": 50, "country": "US"},
    ]
    assert sorted(r.company for r in res.roles) == ["Acme 1", "Acme 5"]


def test_remote_only_and_empty_answer_is_suspect():
    assert remotejobs.fetch(_Fetcher([]), _cfg(modes=("office",))).skipped
    assert remotejobs.fetch(_Fetcher([([], False)]), _cfg()).suspect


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
