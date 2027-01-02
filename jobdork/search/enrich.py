"""
jobdork.search.enrich
=====================
Fetches the full advert for roles that arrived with only a summary.

Dealbreakers read the advert body. So does work-mode detection, and so does
resume fit scoring. A role stored with 200 characters of teaser has not been
screened so much as waved through, and the flags on it are guesses.

The reader is schema.org `JobPosting` JSON-LD, which posting pages publish for
Google's benefit and which is therefore both stable and intended for machines.
Measured against live pages: 7,341 characters from an Ashby posting, 2,033
from a Lever one, where the search index carried a fraction of that.

**Adzuna cannot be enriched, and this refuses to try.** Its links answer 403
from bot protection, and getting past that is breaking a control rather than
declining a request — a line this tool does not cross. Adzuna's 500-character
cap is permanent, which is worth knowing before you write a dealbreaker that
depends on advert text and wonder why it never fires.

A role whose advert changes is re-screened afterwards, because a dealbreaker
that could not match 200 characters may well match 7,000, and leaving the old
verdict in place would be worse than never having fetched.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field

from ..core.textutil import ld_json_blocks, to_text
from ..db import grouping
from ..db.store import Role, Store

log = logging.getLogger("jobdork.search.enrich")

# Below this, an advert is a teaser rather than a description.
THIN = 400

# Platforms whose adverts already arrive whole. Fetching them again would cost
# a request per role to learn nothing.
ALREADY_FULL = ("workable", "greenhouse", "ashby", "lever", "usajobs", "arbeitnow",
                "jobicy", "remoteok", "remotive", "workingnomads", "dynamitejobs",
                "fourdayweek", "remotefirstjobs", "remotejobs", "devitjobs")

# Platforms that cannot be read, and why. Named rather than silently skipped.
UNREACHABLE = {
    "adzuna": "links answer 403 from bot protection, which is not worked around",
    # Its search already carries the whole advert; the page would only refuse.
    "kalibrr": "pages answer 403 to scripts, and the search sends the full advert",
    "himalayas": "pages answer 403 to scripts, and the search sends the full advert",
    "weworkremotely": "pages answer 403 to scripts, and the feed sends the full advert",
}



@dataclass
class EnrichReport:
    considered: int = 0
    fetched: int = 0
    improved: int = 0
    unchanged: int = 0
    failed: int = 0
    skipped: dict[str, int] = field(default_factory=dict)
    gained: int = 0                      # characters of advert recovered
    dated: int = 0                       # posts given their posting date from the page
    rescreened_out: list[str] = field(default_factory=list)

    def lines(self) -> list[str]:
        out = [
            f"considered {self.considered}, fetched {self.fetched}, "
            f"improved {self.improved}"
        ]
        if self.improved:
            out.append(
                f"recovered {self.gained:,} characters of advert "
                f"({self.gained // max(self.improved, 1):,} average)"
            )
        if self.unchanged or self.failed:
            out.append(f"no better {self.unchanged}, could not read {self.failed}")
        if self.dated:
            out.append(f"posting date read from the page for {self.dated}")
        for platform, count in sorted(self.skipped.items()):
            why = UNREACHABLE.get(platform, "advert already complete")
            out.append(f"skipped {count} {platform}: {why}")
        if self.rescreened_out:
            out.append(
                f"{len(self.rescreened_out)} no longer pass on the fuller text: "
                + ", ".join(self.rescreened_out[:5])
            )
        return out


def _walk(node) -> list[dict]:
    """JSON-LD nests: a list, a @graph, or a bare object."""
    found: list[dict] = []
    if isinstance(node, list):
        for item in node:
            found.extend(_walk(item))
    elif isinstance(node, dict):
        if node.get("@type") == "JobPosting":
            found.append(node)
        for key in ("@graph", "mainEntity", "itemListElement"):
            if key in node:
                found.extend(_walk(node[key]))
    return found


def extract_description(html: str) -> str:
    """The longest JobPosting description on the page, as plain text.

    Longest rather than first: a page may carry a short summary block and a
    full one, and the summary is the thing already stored. Each is read whole
    (site.posting_advert): duties and requirements, not only `description`.
    """
    from ..fetch.site import posting_advert

    best = ""
    for block in ld_json_blocks(html):
        try:
            data = json.loads(block)
        except (json.JSONDecodeError, TypeError):
            continue
        for posting in _walk(data):
            advert = posting_advert(posting)
            if len(advert) > len(best):
                best = advert
    return best


def extract_posted(html: str) -> str:
    """The posting date the page states, YYYY-MM-DD, or "".

    schema.org `datePosted` first, which is the employer's own record; else a
    "Posted 3 weeks ago" in the page text (freshness.relative_posted, which
    only reads a date after the word "posted"). For posts whose board gave no
    date, so their age does not rest on when jobdork happened to see them.
    """
    from . import freshness

    for block in ld_json_blocks(html):
        try:
            data = json.loads(block)
        except (json.JSONDecodeError, TypeError):
            continue
        for posting in _walk(data):
            when = freshness.parse_date(str(posting.get("datePosted") or ""))
            if when:
                return when.isoformat()
    when = freshness.relative_posted(to_text(html or "")[:20_000])
    return when.isoformat() if when else ""


def _smartrecruiters(fetcher, row) -> tuple[str, bool]:
    """SmartRecruiters keeps the advert on the detail record, not the page.

    Its public posting page carries no schema.org data, so the generic reader
    finds nothing there. The detail endpoint splits the advert across
    `jobAd.sections`, and all of them are joined — a dealbreaker about
    qualifications lives in a different section from one about the role.
    """
    import re as _re

    match = _re.search(
        r"jobs\.smartrecruiters\.com/([^/]+)/(\d+)", row["url"] or "")
    if not match:
        return "", False
    company, posting = match.groups()
    resp = fetcher.get(
        f"https://api.smartrecruiters.com/v1/companies/{company}/postings/{posting}")
    if not resp.ok or not isinstance(resp.json, dict):
        return "", False

    sections = ((resp.json.get("jobAd") or {}).get("sections") or {})
    ordered = ("jobDescription", "qualifications", "additionalInformation",
               "companyDescription")
    parts = [(sections.get(name) or {}).get("text") or "" for name in ordered]
    return to_text("\n\n".join(p for p in parts if p)), True


def _workday(fetcher, row) -> tuple[str, bool]:
    """Workday's page is drawn by script; its advert is in the cxs record.

    A scan reads it already; this covers a Workday job stored without one,
    such as one added by hand from its posting address.
    """
    from ..fetch import workday

    info, read = workday.advert(fetcher, row["url"] or "")
    return to_text(info.get("jobDescription") or ""), read


def _oracle(fetcher, row) -> tuple[str, bool]:
    """Oracle Recruiting's page is drawn by script; the advert is in the detail record."""
    from ..fetch import oracle

    info, read = oracle.record(fetcher, row["url"] or "")
    return oracle.advert(info), read and bool(info)


def _eightfold(fetcher, row) -> tuple[str, bool]:
    """Eightfold's page is drawn by script; the advert is in position_details."""
    from ..fetch import eightfold

    info, read = eightfold.record(fetcher, row["url"] or "")
    return to_text(info.get("jobDescription") or ""), read and bool(info)


def _arbeitsagentur(fetcher, row) -> tuple[str, bool]:
    """The agency's page is drawn by script; the advert is in its detail record."""
    from ..fetch import arbeitsagentur

    info, read = arbeitsagentur.record(fetcher, row["url"] or "")
    return to_text(info.get("stellenangebotsBeschreibung") or ""), read and bool(info)


# Platforms whose advert is not on the page the role links to.
PLATFORM_READERS = {"smartrecruiters": _smartrecruiters, "workday": _workday,
                    "oracle": _oracle, "eightfold": _eightfold,
                    "arbeitsagentur": _arbeitsagentur}


def enrich(cfg, store: Store, fetcher, limit: int = 0, platform: str = "",
           thin: int = THIN, dry_run: bool = False,
           progress=None) -> EnrichReport:
    """Fetch fuller adverts for thin roles and re-screen what changes."""
    from . import screen
    from .scan import _load_resume

    report = EnrichReport()
    home = screen.home_of(cfg)
    cv = _load_resume(cfg)

    sql = [
        "SELECT r.*, COALESCE(s.status, 'new') AS status",
        "FROM roles r LEFT JOIN role_state s ON s.uid = r.uid",
        "WHERE LENGTH(COALESCE(r.description, '')) < ?",
    ]
    params: list = [thin]
    if platform:
        sql.append("AND r.platform = ?")
        params.append(platform)
    sql.append("ORDER BY r.score DESC NULLS LAST")
    if limit:
        sql.append("LIMIT ?")
        params.append(limit)

    rows = store.conn.execute("\n".join(sql), params).fetchall()
    from ..core import telemetry
    telemetry.tick(total=len(rows))

    for row in rows:
        report.considered += 1
        telemetry.tick(done=report.considered)
        source = row["platform"] or ""
        # Read now: `row` is re-read below from roles, which has no status.
        status = row["status"] or "new"

        if source in UNREACHABLE or source in ALREADY_FULL:
            report.skipped[source] = report.skipped.get(source, 0) + 1
            continue
        if not row["url"]:
            report.failed += 1
            continue

        reader = PLATFORM_READERS.get(source)
        if reader:
            description, ok = reader(fetcher, row)
            report.fetched += 1
            if not ok:
                report.failed += 1
                if progress:
                    progress(f"  {row['uid']} could not read its detail record")
                continue
        else:
            resp = fetcher.get(row["url"], expect_json=False)
            report.fetched += 1
            if not resp.ok or not resp.body:
                report.failed += 1
                if progress:
                    progress(f"  {row['uid']} could not read: "
                             f"{resp.error or resp.status}")
                continue
            description = extract_description(resp.body)
            if not row["posted_at"] and not dry_run:
                posted = extract_posted(resp.body)
                if posted:
                    # Kept whether or not the advert improved: the date alone
                    # is worth having.
                    store.conn.execute("UPDATE roles SET posted_at = ? WHERE uid = ?",
                                       (posted, row["uid"]))
                    row = store.get(row["uid"]) or row
                    report.dated += 1
        before = len(row["description"] or "")
        if len(description) <= before:
            report.unchanged += 1
            continue

        report.improved += 1
        telemetry.tick(count="improved")
        report.gained += len(description) - before
        if progress:
            progress(f"  {row['uid']} {before} -> {len(description)} chars  "
                     f"{(row['title'] or '')[:44]}")
        if dry_run:
            continue

        role = Role(
            platform=row["platform"], company=row["company"] or "",
            title=row["title"] or "", url=row["url"] or "",
            location_raw=row["location_raw"] or "", description=description,
            posted_at=row["posted_at"] or "", work_mode=row["work_mode"] or "",
            salary_min=row["salary_min"], salary_max=row["salary_max"],
            salary_currency=row["salary_currency"] or "",
            salary_period=row["salary_period"] or "",
            salary_stated=bool(row["salary_stated"]),
        )

        # Re-screened on the fuller text. A dealbreaker that could not match a
        # 200-character teaser may match 7,000 characters, and keeping the old
        # verdict would be worse than never having fetched.
        verdict = screen.screen(role, cfg, home, cv,
                                first_seen=grouping.earliest_seen(store.conn, uid=row["uid"]))
        store.upsert(role, seen=False)
        store.conn.commit()                  # each fetch is slow; do not hold a write
        # Only a post nobody has acted on: an application tracked without its
        # advert, given it here, was marked skipped when the advert missed a
        # filter, and left My applications.
        if not verdict.keep and status == "new":
            report.rescreened_out.append(row["uid"])
            store.set_status(row["uid"], "skipped",
                             f"enrich: {verdict.reasons[0]}")

    store.conn.commit()
    return report
