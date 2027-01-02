"""
DevITjobs: US and Canadian tech roles from its public XML feed, with Canadian
regions recognised despite `<country>United States</country>` on the feed.
The sample matches the live XML shape (checked 2026-12-31) with invented
employers; nothing goes online.

    python tests/test_devitjobs.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from jobdork.core.config import Config, Locations
from jobdork.fetch import devitjobs
from jobdork.fetch.http import Response


def _item(n, title="Software Engineer", city="Austin", region="Texas",
          location="Congress Ave 100, Austin", salary="$120,000 - 150,000 per year",
          jobtype="Full-Time", pubdate="30.12.2026"):
    return f"""<job id="id-{n}" category="IT">
  <title><![CDATA[{title}]]></title>
  <url><![CDATA[https://devitjobs.com/jobs/Acme-{n}-Role]]></url>
  <country><![CDATA[United States]]></country>
  <region><![CDATA[{region}]]></region>
  <location><![CDATA[{location}]]></location>
  <city><![CDATA[{city}]]></city>
  <salary><![CDATA[{salary}]]></salary>
  <company><![CDATA[Acme {n}]]></company>
  <jobtype><![CDATA[{jobtype}]]></jobtype>
  <pubdate><![CDATA[{pubdate}]]></pubdate>
  <description><![CDATA[<p>Build <b>distributed</b> services.</p>]]></description>
</job>"""


class _Fetcher:
    def __init__(self, body):
        self.body, self.asked = body, 0

    def get(self, url, **_):
        self.asked += 1
        return Response(url=url, status=200, body=self.body)


def _cfg(countries=("US",), titles=("software engineer",)):
    return Config(titles_include=list(titles),
                  locations=Locations(cities=[], radius="any", countries=list(countries)))


def test_us_remote_and_canadian_roles_map_cleanly():
    xml = _item(1, location="Full Remote")
    remote = devitjobs.to_role(devitjobs._jobs(xml)[0])
    assert remote.platform == "devitjobs" and remote.company == "Acme 1"
    assert remote.work_mode == "remote" and "remote, open to United States" in remote.flags
    assert (remote.salary_min, remote.salary_max, remote.salary_currency, remote.salary_period) == \
        (120000.0, 150000.0, "USD", "year")
    assert remote.posted_at == "2026-12-30" and "distributed" in remote.description

    ca_xml = _item(2, city="Toronto", region="Canada", location="Yonge Street 220, Toronto",
                   salary="$95,000 - 125,000 per year", jobtype="Contract")
    ca = devitjobs.to_role(devitjobs._jobs(ca_xml)[0])
    assert ca.location_raw == "Toronto, Canada" and ca.work_mode == ""
    assert (ca.salary_min, ca.salary_max, ca.salary_currency) == (95000.0, 125000.0, "CAD")
    assert "contract" in ca.flags


def test_country_filter_separates_us_and_canada_and_skips_other_regions():
    feed = "<jobs>" + _item(1) + _item(2, city="Toronto", region="Canada") + \
           _item(3, title="Product Designer") + "</jobs>"
    us_only = devitjobs.fetch(_Fetcher(feed), _cfg(countries=("US",)))
    assert [r.company for r in us_only.roles] == ["Acme 1"]

    ca_only = devitjobs.fetch(_Fetcher(feed), _cfg(countries=("CA",)))
    assert [r.company for r in ca_only.roles] == ["Acme 2"]

    de_only = devitjobs.fetch(_Fetcher(feed), _cfg(countries=("DE",)))
    assert de_only.skipped and not de_only.requests_made

    empty = devitjobs.fetch(_Fetcher("<jobs></jobs>"), _cfg(countries=("US",)))
    assert empty.suspect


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
