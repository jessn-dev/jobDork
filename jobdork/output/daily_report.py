"""
jobdork.output.daily_report
===========================
A daily report of newly published, active job posts matching your target
titles, location, and pay.

Design rules:
- Active postings only: settled statuses and closed listings are excluded.
- Strict time window: default is the last 24 hours (configurable 1 to 168).
  Uses `posted_at` when published, falling back to `first_seen` only when the
  employer left the posting date blank (and flagging that fact).
- Deduplicated, employer career pages first: duplicate listings are collapsed
  into one entry, preferring a live copy on the employer's own career board
  (`ownboard.OWN_BOARDS`) over third-party job boards, and listing direct
  employer career pages before third-party boards.
- Explicit unverified flags: missing pay, missing work arrangement, missing
  posting date, short advert text, aggregator posts missing from the
  employer's own board, staffing agency posts, and flagged AI claims are all
  called out so nothing unverified slips through quietly.
"""

from __future__ import annotations

import html as html_mod
import json
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

from ..core.textutil import cap, platform_name, web_href
from ..db import grouping
from ..search import agency, credentials, directory, ownboard
from ..search.resume import flag_label, skill_name
from .render import CSS as BASE_CSS
from .render import flags_of

# Advert shorter than this is usually a teaser summary rather than a full post.
THIN_ADVERT_CHARS = 400
REPORT_PREFIX = "daily-report-"

_STAFFING_BOARDS: set[str] | None = None


def _staffing_boards() -> set[str]:
    global _STAFFING_BOARDS
    if _STAFFING_BOARDS is None:
        _STAFFING_BOARDS = {
            b.name.casefold() for b in directory.load()
            if b.industry == "staffing"
        }
    return _STAFFING_BOARDS


def _parse_dt(text: str) -> tuple[datetime | None, bool]:
    """Parse an ISO timestamp or YYYY-MM-DD date into UTC-aware datetime.

    Returns `(dt, date_only)`. Date-only values have no hour component, so
    window checks compare calendar dates instead of falsely dropping posts from
    earlier today because of timezone offsets.
    """
    raw = (text or "").strip()
    if not raw:
        return None, False
    if len(raw) == 10 and raw[4] == "-" and raw[7] == "-":
        try:
            dt = datetime.strptime(raw, "%Y-%m-%d").replace(tzinfo=timezone.utc)
            return dt, True
        except ValueError:
            return None, False
    cleaned = raw[:-1] + "+00:00" if raw.endswith("Z") else raw
    try:
        dt = datetime.fromisoformat(cleaned)
    except ValueError:
        # Try leading YYYY-MM-DD if the trailing time format is unusual.
        if len(raw) >= 10 and raw[4] == "-" and raw[7] == "-":
            try:
                dt = datetime.strptime(raw[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc)
                return dt, True
            except ValueError:
                return None, False
        return None, False
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    else:
        dt = dt.astimezone(timezone.utc)
    return dt, False


def _within_window(posted_at: str, first_seen: str, cutoff: datetime,
                   now: datetime) -> tuple[bool, bool]:
    """Whether a posting falls inside `[cutoff, now]`.

    Returns `(included, date_unverified)`. When `posted_at` is present, it is
    authoritative (so an old listing seen for the first time today is excluded).
    When `posted_at` is missing, `first_seen` is checked and `date_unverified`
    is set so the report flags the unstated posting date.
    """
    p_dt, p_date_only = _parse_dt(posted_at)
    if p_dt is not None:
        if p_date_only:
            return cutoff.date() <= p_dt.date() <= (now + timedelta(days=1)).date(), False
        return cutoff <= p_dt <= (now + timedelta(days=1)), False

    f_dt, f_date_only = _parse_dt(first_seen)
    if f_dt is not None:
        if f_date_only:
            return cutoff.date() <= f_dt.date() <= (now + timedelta(days=1)).date(), True
        return cutoff <= f_dt <= (now + timedelta(days=1)), True

    return False, True


def _row_group_key(row: sqlite3.Row) -> str:
    """Same grouping key as `db/grouping.key_sql()` for an sqlite3.Row."""
    company = grouping._sql_lower((row["company"] or "").strip(" "))
    title = grouping._sql_lower((row["title"] or "").strip(" "))
    work_mode = row["work_mode"] or ""
    city = row["city"] or ""
    state = row["state"] or ""
    location_raw = (row["location_raw"] or "").strip(" ")
    if work_mode == "remote":
        place = "remote"
    elif city:
        place = grouping._sql_lower(city) + "," + grouping._sql_lower(state)
    else:
        place = grouping._sql_lower(location_raw)
    return f"{company}|{title}|{place}"


def _format_salary(row: sqlite3.Row) -> tuple[str, bool]:
    if not row["salary_stated"]:
        return "Not stated", False
    lo, hi = row["salary_min"], row["salary_max"]
    cur = (row["salary_currency"] or "").strip()
    prefix = f"{cur} " if cur else ""
    if lo and hi and lo != hi:
        return f"{prefix}{lo:,.0f} - {hi:,.0f}", True
    val = hi or lo
    if val:
        return f"{prefix}{val:,.0f}", True
    return "Not stated", False


def _format_location(row: sqlite3.Row) -> str:
    raw = (row["location_raw"] or "").strip()
    city = (row["city"] or "").strip()
    state = (row["state"] or "").strip()
    country = (row["country"] or "").strip()
    mode = (row["work_mode"] or "").strip()
    place = raw or ", ".join(p for p in (city, state, country) if p)
    if mode and place and mode.lower() not in place.lower():
        return f"{place} ({cap(mode)})"
    if place:
        return place
    if mode:
        return cap(mode)
    return "Location not stated"


def _parse_json_obj(raw) -> dict:
    if isinstance(raw, dict):
        return raw
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {}
    except (json.JSONDecodeError, TypeError):
        return {}


def _parse_json_list(raw) -> list:
    if isinstance(raw, list):
        return raw
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, list) else []
    except (json.JSONDecodeError, TypeError):
        return []


def _extract_qualifications(row: sqlite3.Row, cfg, resume_text: str) -> list[str]:
    """Key qualifications: the licenses an advert names, skills, and AI notes."""
    items: list[str] = []
    desc = row["description"] or ""

    # Required / preferred certifications and licenses from the advert.
    held = list(getattr(cfg, "credentials", ()) or ()) if cfg else []
    creds = credentials.find(desc, resume_text=resume_text, held=held)
    req_creds: list[str] = []
    pref_creds: list[str] = []
    for c in creds:
        names = c.get("names") or []
        label = ", ".join(names) if names else c.get("line", "")
        if not label:
            continue
        if c.get("need") == "preferred":
            if label not in pref_creds:
                pref_creds.append(label)
        else:
            if label not in req_creds:
                req_creds.append(label)
    if req_creds:
        items.append("Credentials required: " + "; ".join(req_creds[:4]))
    if pref_creds:
        items.append("Credentials preferred: " + "; ".join(pref_creds[:3]))

    # Matched and missing skills from fit scoring.
    has_skills: list[str] = []
    wants_skills: list[str] = []
    for part in _parse_json_list(row["score_parts"]):
        if not isinstance(part, dict) or part.get("part") != "fit":
            continue
        for term in part.get("matched") or part.get("has") or ():
            name = skill_name(str(term))
            if name not in has_skills:
                has_skills.append(name)
        for term in part.get("missing") or part.get("wants") or ():
            name = skill_name(str(term))
            if name not in wants_skills:
                wants_skills.append(name)

    # Fall back to stored fit flag when older rows lack structured skill lists.
    if not has_skills and not wants_skills:
        for flag in flags_of(row):
            if str(flag).startswith("fit: "):
                for chunk in str(flag)[5:].split("; "):
                    word, _, terms = chunk.partition(" ")
                    names = [skill_name(t.strip()) for t in terms.split(",") if t.strip()]
                    if word == "has":
                        has_skills.extend(names)
                    elif word == "wants":
                        wants_skills.extend(names)

    if has_skills:
        items.append("Matched skills: " + ", ".join(has_skills[:8]))
    if wants_skills:
        items.append("Listed skills not on your resume: " + ", ".join(wants_skills[:6]))

    # AI judgement reasons when the model has already reviewed this job post.
    ai = _parse_json_obj(row["llm_judgement"])
    for reason in (ai.get("reasons") or [])[:2]:
        text = str(reason or "").strip()
        if text:
            items.append(f"AI note: {text}")

    return items


def _extract_unverified(
    row: sqlite3.Row,
    salary_stated: bool,
    date_unverified: bool,
    own_board_state: str,
) -> list[str]:
    """Explicitly list every detail that could not be verified."""
    notes: list[str] = []
    if not salary_stated:
        notes.append("Salary range not stated in the posting")
    if not (row["work_mode"] or "").strip():
        notes.append("Work arrangement (remote, hybrid, or on-site) not stated")
    if not (row["location_raw"] or row["city"] or row["country"] or "").strip() and (
        (row["work_mode"] or "").strip().lower() != "remote"
    ):
        notes.append("Location not stated in the posting")
    if date_unverified:
        notes.append("Posting date not stated; included based on first-seen time")

    desc = row["description"] or ""
    if len(desc.strip()) <= THIN_ADVERT_CHARS:
        notes.append("Short advert text; full requirements could not be verified")

    if own_board_state == "missing":
        company = (row["company"] or "the employer").strip()
        notes.append(f"Not found on {company}'s own career page (verify it is still open)")

    company = row["company"] or ""
    flags = flags_of(row)
    poster = agency.classify(
        company,
        desc,
        "staffing" if company.casefold() in _staffing_boards() else "",
        flags,
    )
    if poster.agency:
        why = f" ({poster.why})" if poster.why else ""
        notes.append(f"Posted by a staffing or recruitment agency{why}; confirm the hiring employer")

    ai = _parse_json_obj(row["llm_judgement"])
    guard_info = ai.get("guard") if isinstance(ai.get("guard"), dict) else {}
    unsupported = guard_info.get("unsupported") or []
    if unsupported:
        notes.append("AI claim check flagged unverified details in the summary")
    for concern in (ai.get("concerns") or [])[:2]:
        text = str(concern or "").strip()
        if text:
            notes.append(f"Check: {text}")

    for flag in flags:
        text = str(flag or "")
        low = text.lower()
        # Skip flags already captured above so we don't repeat them.
        if (low.startswith("fit: ") or "unconfirmed salary" in low
                or "not on " in low or "staffing" in low or "recruiter" in low):
            continue
        label = flag_label(text)
        if label and label not in notes:
            notes.append(label)

    return notes


@dataclass
class Entry:
    uid: str
    company: str
    title: str
    url: str
    platform: str
    source_name: str
    is_direct_employer: bool
    salary: str
    salary_stated: bool
    posted_at: str
    first_seen: str
    location: str
    work_mode: str
    score: float | None = None
    fit: float | None = None
    ai_score: float | None = None
    ai_verdict: str = ""
    ai_summary: str = ""
    qualifications: list[str] = field(default_factory=list)
    unverified: list[str] = field(default_factory=list)
    also_at: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "uid": self.uid,
            "company": self.company,
            "title": self.title,
            "url": self.url,
            "platform": self.platform,
            "source_name": self.source_name,
            "is_direct_employer": self.is_direct_employer,
            "salary": self.salary,
            "salary_stated": self.salary_stated,
            "posted_at": self.posted_at,
            "first_seen": self.first_seen,
            "location": self.location,
            "work_mode": self.work_mode,
            "score": self.score,
            "fit": self.fit,
            "ai_score": self.ai_score,
            "ai_verdict": self.ai_verdict,
            "ai_summary": self.ai_summary,
            "qualifications": list(self.qualifications),
            "unverified": list(self.unverified),
            "also_at": list(self.also_at),
        }


@dataclass
class Report:
    generated_at: str
    date: str
    hours: int
    target_titles: list[str] = field(default_factory=list)
    location_summary: str = ""
    min_salary: str = ""
    direct: list[Entry] = field(default_factory=list)
    boards: list[Entry] = field(default_factory=list)
    duplicates_excluded: int = 0
    markdown: str = ""
    html: str = ""

    @property
    def total(self) -> int:
        return len(self.direct) + len(self.boards)

    @property
    def empty(self) -> bool:
        return self.total == 0

    def to_dict(self) -> dict:
        return {
            "generated_at": self.generated_at,
            "date": self.date,
            "hours": self.hours,
            "target_titles": list(self.target_titles),
            "location_summary": self.location_summary,
            "min_salary": self.min_salary,
            "total": self.total,
            "direct_count": len(self.direct),
            "boards_count": len(self.boards),
            "duplicates_excluded": self.duplicates_excluded,
            "direct": [e.to_dict() for e in self.direct],
            "boards": [e.to_dict() for e in self.boards],
            "markdown": self.markdown,
        }


def _criteria_summary(cfg) -> tuple[list[str], str, str]:
    if not cfg:
        return [], "Anywhere", "Not set"
    titles = list(cfg.titles_include or [])
    loc = cfg.locations
    where = loc.where_text() or "Anywhere"
    modes = ", ".join(cap(m) for m in (loc.work_modes or ()))
    loc_summary = f"{where} ({modes})" if modes else where
    if loc.countries:
        loc_summary += f" | {', '.join(loc.countries)}"
    floor = cfg.salary.floor
    cur = cfg.salary.currency or "USD"
    min_salary = f"{cur} {floor:,.0f}+" if floor else "No minimum set"
    return titles, loc_summary, min_salary


def _read_resume_text(cfg) -> str:
    if not cfg or not getattr(cfg, "resume_path", ""):
        return ""
    try:
        from ..search import resume as resume_mod
        path = Path(cfg.resume_path).expanduser()
        if path.is_file():
            return resume_mod.read_text(path)
    except Exception:
        return ""
    return ""


def _own_board_map(store, rows: list[sqlite3.Row]) -> dict[str, str]:
    """Check aggregator posts against employer boards that jobdork read."""
    agg = [
        (r["uid"], r["company"] or "", r["title"] or "", r["last_seen"] or "")
        for r in rows
        if (r["platform"] or "").lower() in ownboard.AGGREGATORS
    ]
    if not agg:
        return {}
    try:
        return ownboard.states(agg, store.own_board_jobs(), store.board_reads())
    except Exception:
        return {}


def _copy_rank(row: sqlite3.Row) -> tuple:
    """Prefer direct employer career pages, fuller adverts, then higher score."""
    plat = (row["platform"] or "").lower()
    is_direct = 1 if plat in ownboard.OWN_BOARDS else 0
    desc_len = len((row["description"] or "").strip())
    full_advert = 1 if desc_len > THIN_ADVERT_CHARS else 0
    ai = row["llm_score"] if row["llm_score"] is not None else -1.0
    score = row["score"] if row["score"] is not None else -1.0
    return (is_direct, full_advert, ai, score, desc_len)


def _entry_sort_key(entry: Entry) -> tuple:
    return (
        entry.ai_score if entry.ai_score is not None else -1.0,
        entry.score if entry.score is not None else -1.0,
        entry.fit if entry.fit is not None else -1.0,
        entry.posted_at if entry.posted_at != "Not stated" else "",
        entry.first_seen,
    )


def build(store, cfg, hours: int | None = None,
          now: datetime | None = None) -> Report:
    """Build today's daily job report from active roles in the database."""
    win_hours = int(hours if hours is not None else getattr(
        getattr(cfg, "daily_report", None), "hours", 24))
    win_hours = max(1, min(168, win_hours))

    now_dt = now or datetime.now(timezone.utc)
    if now_dt.tzinfo is None:
        now_dt = now_dt.replace(tzinfo=timezone.utc)
    else:
        now_dt = now_dt.astimezone(timezone.utc)
    cutoff = now_dt - timedelta(hours=win_hours)

    # Pull every non-settled copy so we can deduplicate with employer-board
    # preference before picking one canonical link per vacancy.
    all_rows = store.list_roles(collapse_duplicates=False)
    active_rows = [
        r for r in all_rows
        if (r["listing_state"] or "").strip().lower() != "closed"
    ]

    groups: dict[str, list[sqlite3.Row]] = {}
    for row in active_rows:
        groups.setdefault(_row_group_key(row), []).append(row)

    chosen: list[tuple[sqlite3.Row, bool, list[str]]] = []
    duplicates_excluded = 0

    for copies in groups.values():
        # A group qualifies if any copy was published (or first seen with no
        # posted date) within the requested window.
        qualifying: list[tuple[sqlite3.Row, bool]] = []
        for row in copies:
            ok, date_unverified = _within_window(
                row["posted_at"] or "",
                row["first_seen"] or "",
                cutoff,
                now_dt,
            )
            if ok:
                qualifying.append((row, date_unverified))
        if not qualifying:
            continue

        duplicates_excluded += len(copies) - 1
        # Choose the best live copy in the whole group (preferring a direct
        # employer career page even when the aggregator copy arrived later).
        best_row = max(copies, key=_copy_rank)
        best_unverified = not bool(_parse_dt(best_row["posted_at"] or "")[0])
        other_platforms = sorted({
            platform_name(r["platform"] or "")
            for r in copies
            if r["uid"] != best_row["uid"] and (r["platform"] or "") != (best_row["platform"] or "")
        })
        chosen.append((best_row, best_unverified, other_platforms))

    chosen_rows = [row for row, _, _ in chosen]
    board_states = _own_board_map(store, chosen_rows)
    resume_text = _read_resume_text(cfg)

    direct: list[Entry] = []
    boards: list[Entry] = []

    for row, date_unverified, also_at in chosen:
        plat = (row["platform"] or "").lower()
        is_direct = plat in ownboard.OWN_BOARDS
        salary, salary_stated = _format_salary(row)
        posted_raw = (row["posted_at"] or "").strip()
        posted_display = posted_raw[:10] if posted_raw else "Not stated"
        first_seen_display = (row["first_seen"] or "")[:10]

        ai = _parse_json_obj(row["llm_judgement"])
        entry = Entry(
            uid=row["uid"],
            company=(row["company"] or "Unknown employer").strip(),
            title=(row["title"] or "Untitled role").strip(),
            url=(row["url"] or "").strip(),
            platform=plat,
            source_name=platform_name(plat),
            is_direct_employer=is_direct,
            salary=salary,
            salary_stated=salary_stated,
            posted_at=posted_display,
            first_seen=first_seen_display,
            location=_format_location(row),
            work_mode=(row["work_mode"] or "").strip(),
            score=row["score"],
            fit=row["fit"],
            ai_score=row["llm_score"],
            ai_verdict=str(ai.get("verdict") or "").strip(),
            ai_summary=str(ai.get("summary") or "").strip(),
            qualifications=_extract_qualifications(row, cfg, resume_text),
            unverified=_extract_unverified(
                row,
                salary_stated=salary_stated,
                date_unverified=date_unverified,
                own_board_state=board_states.get(row["uid"], ""),
            ),
            also_at=also_at,
        )
        if is_direct:
            direct.append(entry)
        else:
            boards.append(entry)

    direct.sort(key=_entry_sort_key, reverse=True)
    boards.sort(key=_entry_sort_key, reverse=True)

    titles, loc_summary, min_salary = _criteria_summary(cfg)
    report = Report(
        generated_at=now_dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
        # The day on your own clock: by UTC, an evening in the US is tomorrow.
        date=now_dt.astimezone().strftime("%Y-%m-%d"),
        hours=win_hours,
        target_titles=titles,
        location_summary=loc_summary,
        min_salary=min_salary,
        direct=direct,
        boards=boards,
        duplicates_excluded=duplicates_excluded,
    )
    report.markdown = render_markdown(report)
    report.html = render_html(report)
    return report


def _entry_markdown(entry: Entry, index: int) -> list[str]:
    scores = []
    if entry.ai_score is not None:
        verdict = f" ({entry.ai_verdict})" if entry.ai_verdict else ""
        scores.append(f"AI {entry.ai_score:.0f}{verdict}")
    if entry.score is not None:
        scores.append(f"Match {entry.score:.0f}")
    if entry.fit is not None:
        scores.append(f"Fit {entry.fit:.0f}")
    score_line = f" | {' / '.join(scores)}" if scores else ""

    source_tag = (
        f"Employer career page ({entry.source_name})"
        if entry.is_direct_employer
        else f"Job board ({entry.source_name})"
    )
    lines = [
        f"### {index}. {entry.title} at {entry.company}",
        f"- Source: {source_tag}{score_line}",
        f"- Location: {entry.location}",
        f"- Salary: {entry.salary}",
        f"- Posted: {entry.posted_at}",
        f"- Direct link: {entry.url}" if entry.url else "- Direct link: Not provided",
    ]
    if entry.also_at:
        lines.append(f"- Duplicates excluded from: {', '.join(entry.also_at)}")
    if entry.ai_summary:
        lines.append(f"- Summary: {entry.ai_summary}")
    if entry.qualifications:
        lines.append("- Key qualifications:")
        for q in entry.qualifications:
            lines.append(f"  - {q}")
    else:
        lines.append("- Key qualifications: Open the posting to read the full requirements.")
    if entry.unverified:
        lines.append("- Unverified / check before applying:")
        for note in entry.unverified:
            lines.append(f"  - {note}")
    lines.append("")
    return lines


def render_markdown(report: Report) -> str:
    titles_text = ", ".join(report.target_titles) if report.target_titles else "All configured titles"
    lines = [
        f"# Daily Job Report ({report.date})",
        "",
        f"Active job posts published in the last {report.hours} hours.",
        "",
        f"- Target titles: {titles_text}",
        f"- Location / remote: {report.location_summary}",
        f"- Minimum salary: {report.min_salary}",
        f"- Results: {report.total} active job posts "
        f"({len(report.direct)} direct from employer career pages, "
        f"{len(report.boards)} from job boards, "
        f"{report.duplicates_excluded} duplicates excluded)",
        "",
    ]

    if report.empty:
        lines.append(
            f"No active job posts matching your criteria were published in the "
            f"last {report.hours} hours."
        )
        lines.append("")
        return "\n".join(lines)

    idx = 1
    if report.direct:
        lines += ["## Direct from employer career pages", ""]
        for entry in report.direct:
            lines.extend(_entry_markdown(entry, idx))
            idx += 1

    if report.boards:
        lines += ["## From job boards", ""]
        for entry in report.boards:
            lines.extend(_entry_markdown(entry, idx))
            idx += 1

    return "\n".join(lines)


def _entry_html(entry: Entry) -> str:
    e = html_mod.escape
    href = web_href(entry.url)
    title_html = (
        f'<a href="{e(href)}" target="_blank" rel="noopener">{e(entry.title)}</a>'
        if href else e(entry.title)
    )
    badge = (
        f'<span class="pill" style="background:#15803d">Employer page: {e(entry.source_name)}</span>'
        if entry.is_direct_employer
        else f'<span class="pill" style="background:#4b5563">Job board: {e(entry.source_name)}</span>'
    )
    scores = []
    if entry.ai_score is not None:
        scores.append(f"AI {entry.ai_score:.0f}")
    if entry.score is not None:
        scores.append(f"Match {entry.score:.0f}")
    if entry.fit is not None:
        scores.append(f"Fit {entry.fit:.0f}")
    score_html = f'<span class="score">{e(" / ".join(scores))}</span>' if scores else ""

    quals = "".join(f"<li>{e(q)}</li>" for q in entry.qualifications)
    quals_html = (
        f"<div class='meta'><strong>Key qualifications</strong></div><ul>{quals}</ul>"
        if quals else ""
    )
    flags = "".join(f'<span class="flag">{e(u)}</span>' for u in entry.unverified)
    flags_html = f'<div class="flags">{flags}</div>' if flags else ""
    also = (
        f'<div class="meta">Duplicates excluded from: {e(", ".join(entry.also_at))}</div>'
        if entry.also_at else ""
    )
    summary = f'<div class="meta">{e(entry.ai_summary)}</div>' if entry.ai_summary else ""

    return (
        '<div class="role">'
        f'<div class="role-head">{score_html}<span class="title">{title_html}</span>'
        f'<span class="company">at {e(entry.company)}</span>{badge}</div>'
        f'<div class="meta"><span>{e(entry.location)}</span>'
        f'<span>Salary: {e(entry.salary)}</span>'
        f'<span>Posted: {e(entry.posted_at)}</span></div>'
        f"{summary}{also}{quals_html}{flags_html}"
        "</div>"
    )


def render_html(report: Report) -> str:
    e = html_mod.escape
    titles_text = ", ".join(report.target_titles) if report.target_titles else "All configured titles"
    sections: list[str] = []
    if report.empty:
        sections.append(
            f'<p class="empty">No active job posts matching your criteria were '
            f'published in the last {report.hours} hours.</p>'
        )
    else:
        if report.direct:
            cards = "\n".join(_entry_html(item) for item in report.direct)
            sections.append(f"<h2>Direct from employer career pages ({len(report.direct)})</h2>{cards}")
        if report.boards:
            cards = "\n".join(_entry_html(item) for item in report.boards)
            sections.append(f"<h2>From job boards ({len(report.boards)})</h2>{cards}")

    return (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
        f"<title>Daily Job Report ({e(report.date)})</title>"
        f"<style>{BASE_CSS} ul {{ margin:.35rem 0 .25rem 1.25rem; font-size:.88rem; }} "
        "h2 { font-size:1.1rem; margin:1.25rem 0 .6rem; }</style></head><body>"
        '<div class="wrap">'
        f"<h1>Daily Job Report ({e(report.date)})</h1>"
        f'<p class="sub">Active job posts from the last {report.hours} hours. '
        f"Titles: {e(titles_text)} | {e(report.location_summary)} | "
        f"Min salary: {e(report.min_salary)}</p>"
        '<div class="stats">'
        f"<span><b>{report.total}</b> active job posts</span>"
        f"<span><b>{len(report.direct)}</b> direct from employer pages</span>"
        f"<span><b>{len(report.boards)}</b> from job boards</span>"
        f"<span><b>{report.duplicates_excluded}</b> duplicates excluded</span>"
        "</div>"
        f"{''.join(sections)}"
        f"<footer>Generated by jobdork at {e(report.generated_at)}. "
        "Always check flagged unverified details on the employer's posting before applying."
        "</footer></div></body></html>"
    )


def write(report: Report, cfg) -> tuple[Path, Path]:
    """Write Markdown and HTML copies of the daily report to the output folder."""
    out_dir = Path(getattr(getattr(cfg, "output", None), "dir", "out") or "out")
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = f"{REPORT_PREFIX}{report.date}"
    md_path = out_dir / f"{stem}.md"
    html_path = out_dir / f"{stem}.html"
    md_path.write_text(report.markdown, encoding="utf-8")
    html_path.write_text(report.html, encoding="utf-8")
    return md_path, html_path


def latest(cfg) -> dict | None:
    """Return metadata and Markdown text for the newest saved daily report."""
    out_dir = Path(getattr(getattr(cfg, "output", None), "dir", "out") or "out")
    if not out_dir.is_dir():
        return None
    files = sorted(out_dir.glob(f"{REPORT_PREFIX}*.md"), reverse=True)
    if not files:
        return None
    md_path = files[0]
    date = md_path.stem.removeprefix(REPORT_PREFIX)
    html_path = md_path.with_suffix(".html")
    stat = md_path.stat()
    updated_at = datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )
    return {
        "date": date,
        "path": str(md_path),
        "html_path": str(html_path) if html_path.is_file() else "",
        "updated_at": updated_at,
        "markdown": md_path.read_text(encoding="utf-8"),
    }


def send_email(report: Report, to_address: str) -> str:
    """Send the daily report via Resend using the same credentials as digest."""
    from . import digest as digest_mod

    built = digest_mod.Digest(
        subject=(
            f"jobdork daily report ({report.date}): {report.total} active job posts"
            if report.total
            else f"jobdork daily report ({report.date}): no new matches"
        ),
        text=report.markdown,
        html=report.html,
    )
    return digest_mod.send(built, to_address)
