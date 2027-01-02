"""
4 Day Week: onsite, hybrid and remote jobs from its public v2 API, kept to
your countries and titles, with salaries converted from minor units (cents).
The sample matches the live API shape (checked 2026-12-31) with invented
employers; nothing goes online.

    python tests/test_fourdayweek.py
"""

from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from jobdork.core.config import Config, Locations
from jobdork.fetch import fourdayweek
from jobdork.fetch.http import Response

TODAY = date(2026, 12, 31)


def _job(n, title="Registered Nurse", mode="onsite", country="United States",
         city="Chicago", state="Illinois", pay=(9_000_000, 11_000_000),
         period="year", currency="USD", schedule="flexible_hours",
         expires="2027-03-31T00:00:00Z", worldwide=False):
    locs = ([{"city": city, "state": state, "country": country,
              "continent": "North America", "work_arrangement": mode, "is_primary": True}]
            if country else [])
    job = {
        "id": f"id-{n}",
        "slug": f"role-{n}",
        "title": title,
        "description": "<p>Care for patients in <b>acute</b> units.</p>",
        "url": f"https://4dayweek.io/job/role-{n}",
        "work_arrangement": mode,
        "schedule_type": schedule,
        "locations": locs,
        "posted_at": "2026-12-29T10:00:00Z",
        "expires_at": expires,
        "company": {"name": f"Northbridge {n}", "country": country or "United States",
                    "hires_worldwide": worldwide},
    }
    if pay:
        job["salary_min"], job["salary_max"] = pay
        job["salary_currency"], job["salary_period"] = currency, period
    return job


class _Fetcher:
    def __init__(self, pages):
        self.pages, self.asked = pages, []

    def get(self, url, params=None, **_):
        self.asked.append(dict(params or {}))
        jobs, has_more = self.pages[len(self.asked) - 1]
        return Response(url=url, status=200, json={"data": jobs, "has_more": has_more})


def _cfg(countries=("US",), modes=(), titles=("registered nurse",)):
    return Config(titles_include=list(titles),
                  locations=Locations(cities=[], radius="any", countries=list(countries),
                                      work_modes=list(modes)))


def test_salaries_convert_from_cents_and_fields_map_cleanly():
    yearly = fourdayweek.to_role(_job(1, schedule="4_day_week"), TODAY, {"US"})
    assert yearly.platform == "fourdayweek" and yearly.company == "Northbridge 1"
    assert yearly.url == "https://4dayweek.io/job/role-1"
    assert yearly.work_mode == "office" and yearly.location_raw == "Chicago, Illinois, United States"
    assert (yearly.salary_min, yearly.salary_max, yearly.salary_currency, yearly.salary_period) == \
        (90000.0, 110000.0, "USD", "year")
    assert "4-day week" in yearly.flags and "applications close 2027-03-31" in yearly.flags
    assert "acute" in yearly.description and "<b>" not in yearly.description

    hourly = fourdayweek.to_role(
        _job(2, mode="remote", city="", state="", pay=(3200, 3800), period="hour"),
        TODAY, {"US"})
    assert hourly.work_mode == "remote"
    assert (hourly.salary_min, hourly.salary_max, hourly.salary_period) == (32.0, 38.0, "hour")
    assert "remote, open to United States" in hourly.flags

    expired = fourdayweek.to_role(_job(3, expires="2026-12-01T00:00:00Z"), TODAY, {"US"})
    assert expired is None


def test_spelled_out_countries_work_modes_and_filtering():
    fetcher = _Fetcher([
        ([_job(1, country="United States"),
          _job(2, country="Germany", city="Berlin", state=""),
          _job(3, title="Staff Backend Engineer", country="United States")], True),
        ([_job(4, country="United States", mode="hybrid")], False),
        ([_job(5, country="Canada", city="Toronto", state="Ontario")], False),
    ])
    res = fourdayweek.fetch(fetcher, _cfg(countries=("US", "CA"), modes=("office",)), today=TODAY)
    assert fetcher.asked == [
        {"q": "registered nurse", "limit": 100, "page": 1,
         "country": "United States", "work_arrangement": "onsite"},
        {"q": "registered nurse", "limit": 100, "page": 2,
         "country": "United States", "work_arrangement": "onsite"},
        {"q": "registered nurse", "limit": 100, "page": 1,
         "country": "Canada", "work_arrangement": "onsite"},
    ]
    assert sorted(r.company for r in res.roles) == ["Northbridge 1", "Northbridge 4", "Northbridge 5"]


def test_empty_answer_is_marked_suspect():
    res = fourdayweek.fetch(_Fetcher([([], False)]), _cfg(), today=TODAY)
    assert res.suspect and not res.roles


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
