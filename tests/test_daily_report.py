"""
Tests for the automated daily job report: config toggle, 24h filtering,
deduplication prioritizing employer career pages, key qualifications,
unverified flags, Markdown/HTML rendering, notifications, CLI, and API.
"""

from __future__ import annotations

import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from jobdork import cli  # noqa: E402
from jobdork.core import config, notify, setup  # noqa: E402
from jobdork.db.store import Role, Store  # noqa: E402
from jobdork.output import daily_report  # noqa: E402
from jobdork.web import api  # noqa: E402


def _make_cfg(tmp_path: Path, *, enabled: bool = False, hours: int = 24) -> config.Config:
    cfg_path = tmp_path / "config.yaml"
    db_path = tmp_path / "jobdork.db"
    out_dir = tmp_path / "out"
    cfg_path.write_text(
        "titles:\n"
        "  include: [Security Engineer, Platform Engineer]\n"
        "locations:\n"
        "  city: Austin\n"
        "  state: TX\n"
        "  countries: [US]\n"
        "  work_modes: [remote, hybrid]\n"
        "salary:\n"
        "  floor: 150000\n"
        "  currency: USD\n"
        f"db: {db_path}\n"
        "output:\n"
        f"  dir: {out_dir}\n"
        "daily_report:\n"
        f"  enabled: {'true' if enabled else 'false'}\n"
        f"  hours: {hours}\n",
        encoding="utf-8",
    )
    return config.load(str(cfg_path))


def _insert_role(
    store: Store,
    *,
    platform: str,
    company: str,
    title: str,
    url: str,
    posted_at: str = "",
    first_seen: str = "",
    last_seen: str = "",
    location_raw: str = "Austin, TX",
    city: str = "Austin",
    state: str = "TX",
    country: str = "US",
    work_mode: str = "remote",
    salary_stated: bool = True,
    salary_min: float | None = 160000,
    salary_max: float | None = 190000,
    salary_currency: str = "USD",
    description: str = "",
    score: float = 82.0,
    fit: float | None = 78.0,
    score_parts: list | None = None,
    llm_score: float | None = None,
    llm_judgement: dict | None = None,
    listing_state: str = "",
    flags: list[str] | None = None,
    status: str = "new",
) -> str:
    role = Role(
        platform=platform,
        company=company,
        title=title,
        url=url,
        location_raw=location_raw,
        city=city,
        state=state,
        country=country,
        work_mode=work_mode,
        salary_stated=salary_stated,
        salary_min=salary_min,
        salary_max=salary_max,
        salary_currency=salary_currency,
        description=description or ("Build cloud security tooling with Python and AWS. " * 15),
        posted_at=posted_at,
        score=score,
        fit=fit,
        score_parts=score_parts or [],
        flags=flags or [],
    )
    store.upsert(role)
    uid = role.uid
    if first_seen:
        store.conn.execute("UPDATE roles SET first_seen = ? WHERE uid = ?", (first_seen, uid))
    if last_seen:
        store.conn.execute("UPDATE roles SET last_seen = ? WHERE uid = ?", (last_seen, uid))
    if listing_state:
        store.conn.execute(
            "UPDATE roles SET listing_state = ? WHERE uid = ?", (listing_state, uid)
        )
    if llm_score is not None or llm_judgement is not None:
        store.conn.execute(
            "UPDATE roles SET llm_score = ?, llm_judgement = ? WHERE uid = ?",
            (llm_score, json.dumps(llm_judgement or {}), uid),
        )
    if status != "new":
        store.set_status(uid, status)
    store.conn.commit()
    return uid


def test_config_daily_report_defaults_off_and_toggles(tmp_path: Path):
    cfg = _make_cfg(tmp_path, enabled=False, hours=24)
    assert cfg.daily_report.enabled is False
    assert cfg.daily_report.hours == 24
    assert cfg.daily_report.email == ""

    setup.write(cfg.path, {"daily_report": {"enabled": True, "hours": 48, "email": "me@example.com"}})
    reloaded = config.load(cfg.path)
    assert reloaded.daily_report.enabled is True
    assert reloaded.daily_report.hours == 48
    assert reloaded.daily_report.email == "me@example.com"

    setup.write(cfg.path, {"daily_report": {"enabled": False}})
    disabled = config.load(cfg.path)
    assert disabled.daily_report.enabled is False
    assert disabled.daily_report.hours == 48


def test_config_daily_report_validation(tmp_path: Path):
    bad = tmp_path / "bad.yaml"
    bad.write_text("daily_report:\n  enabled: true\n  hours: 999\n", encoding="utf-8")
    with pytest.raises(config.ConfigError, match="between 1 and 168"):
        config.load(str(bad))

    bad_bool = tmp_path / "bad_bool.yaml"
    bad_bool.write_text("daily_report:\n  enabled: yes_please\n", encoding="utf-8")
    with pytest.raises(config.ConfigError, match="true or false"):
        config.load(str(bad_bool))


def test_build_filters_24h_excludes_closed_and_prioritizes_employer_pages(tmp_path: Path):
    cfg = _make_cfg(tmp_path, enabled=True, hours=24)
    now = datetime(2027, 1, 2, 14, 0, 0, tzinfo=timezone.utc)
    recent_ts = (now - timedelta(hours=6)).strftime("%Y-%m-%dT%H:%M:%SZ")
    old_ts = (now - timedelta(hours=50)).strftime("%Y-%m-%dT%H:%M:%SZ")

    with Store(cfg.db_path) as store:
        # Duplicate pair: aggregator copy + direct employer Greenhouse copy.
        # Employer page MUST win and appear under `direct`, with 1 duplicate excluded.
        _insert_role(
            store,
            platform="adzuna",
            company="Acme Cloud",
            title="Senior Security Engineer",
            url="https://adzuna.example/jobs/1",
            posted_at=recent_ts,
            first_seen=recent_ts,
            score=95.0,
            description="Short summary only.",
        )
        gh_uid = _insert_role(
            store,
            platform="greenhouse",
            company="Acme Cloud",
            title="Senior Security Engineer",
            url="https://boards.greenhouse.io/acme/jobs/123",
            posted_at=recent_ts,
            first_seen=recent_ts,
            score=88.0,
            description=(
                "Requirements:\n- CISSP certification required\n- AWS Certified preferred\n"
                + ("Build security automation across cloud accounts. " * 15)
            ),
            score_parts=[{"part": "fit", "has": ["python", "aws"], "wants": ["kubernetes"]}],
            llm_score=91.0,
            llm_judgement={
                "verdict": "strong",
                "summary": "Direct cloud security match with strong Python overlap.",
                "reasons": ["Matches AWS and Python background"],
                "concerns": ["Kubernetes listed as required"],
            },
        )

        # Third-party board posting with missing salary, work mode, and posted_at -> unverified flags!
        board_uid = _insert_role(
            store,
            platform="remotive",
            company="Beta Systems",
            title="Platform Engineer",
            url="https://remotive.example/jobs/9",
            posted_at="",
            first_seen=recent_ts,
            work_mode="",
            salary_stated=False,
            salary_min=None,
            salary_max=None,
            description="Brief summary.",
            score=75.0,
        )

        # Older than 24h -> must be excluded.
        _insert_role(
            store,
            platform="greenhouse",
            company="Old Corp",
            title="Security Engineer",
            url="https://boards.greenhouse.io/old/jobs/1",
            posted_at=old_ts,
            first_seen=old_ts,
        )

        # Closed listing -> must be excluded.
        _insert_role(
            store,
            platform="greenhouse",
            company="Closed Corp",
            title="Security Engineer",
            url="https://boards.greenhouse.io/closed/jobs/1",
            posted_at=recent_ts,
            first_seen=recent_ts,
            listing_state="closed",
        )

        # Settled status (rejected) -> must be excluded.
        _insert_role(
            store,
            platform="lever",
            company="Rejected Corp",
            title="Security Engineer",
            url="https://jobs.lever.co/rejected/1",
            posted_at=recent_ts,
            first_seen=recent_ts,
            status="rejected",
        )

        rep = daily_report.build(store, cfg, now=now)

    assert rep.total == 2
    assert len(rep.direct) == 1
    assert len(rep.boards) == 1
    assert rep.duplicates_excluded == 1

    # Employer career page won the duplicate group.
    direct = rep.direct[0]
    assert direct.uid == gh_uid
    assert direct.is_direct_employer is True
    assert direct.url == "https://boards.greenhouse.io/acme/jobs/123"
    assert direct.salary == "USD 160,000 - 190,000"
    assert direct.posted_at == "2027-01-02"
    assert "Adzuna" in direct.also_at
    assert any("CISSP" in q for q in direct.qualifications)
    assert any("Matched skills:" in q and "Python" in q for q in direct.qualifications)
    assert any("Kubernetes" in q for q in direct.qualifications)
    assert any("Kubernetes" in u for u in direct.unverified)

    # Third-party board posting flags all unverified details.
    board = rep.boards[0]
    assert board.uid == board_uid
    assert board.is_direct_employer is False
    assert board.salary == "Not stated"
    assert board.posted_at == "Not stated"
    assert any("Salary range not stated" in u for u in board.unverified)
    assert any("Work arrangement" in u for u in board.unverified)
    assert any("Posting date not stated" in u for u in board.unverified)
    assert any("Short advert text" in u for u in board.unverified)

    # Markdown and HTML place Direct from employer career pages before From job boards.
    assert rep.markdown.index("## Direct from employer career pages") < rep.markdown.index(
        "## From job boards"
    )
    assert rep.html.index("Direct from employer career pages") < rep.html.index("From job boards")

    md_path, html_path = daily_report.write(rep, cfg)
    assert md_path.is_file() and md_path.name == "daily-report-2027-01-02.md"
    assert html_path.is_file() and html_path.name == "daily-report-2027-01-02.html"

    latest = daily_report.latest(cfg)
    assert latest is not None
    assert latest["date"] == "2027-01-02"
    assert "Acme Cloud" in latest["markdown"]


def test_notification_recorded_and_cli_respects_enable_disable(
    tmp_path: Path, monkeypatch
):
    monkeypatch.setenv("JOBDORK_NOTIFY", "off")
    cfg = _make_cfg(tmp_path, enabled=False, hours=24)
    now = datetime.now(timezone.utc)
    recent_ts = (now - timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ")

    with Store(cfg.db_path) as store:
        _insert_role(
            store,
            platform="greenhouse",
            company="Northstar",
            title="Security Engineer",
            url="https://boards.greenhouse.io/northstar/jobs/1",
            posted_at=recent_ts,
            first_seen=recent_ts,
        )

    # Disabled: scheduled scan does not write a daily report.
    assert not list(Path(cfg.output.dir).glob("daily-report-*.md"))

    # CLI --enable turns it on and generates the report + notification.
    args = SimpleNamespace(
        config=cfg.path,
        db="",
        out="",
        enable=True,
        disable=False,
        hours=24,
        weekdays_8am=False,
        notify=True,
        email="",
        print_md=False,
    )
    rc = cli.cmd_report(args)
    assert rc == 0
    assert config.load(cfg.path).daily_report.enabled is True
    assert list(Path(cfg.output.dir).glob("daily-report-*.md"))

    with Store(cfg.db_path) as store:
        notes = store.notifications()
    assert any(n["kind"] == "report" and "Daily job report ready" in n["title"] for n in notes)

    # CLI --disable turns it back off cleanly.
    args_off = SimpleNamespace(
        config=cfg.path,
        db="",
        out="",
        enable=False,
        disable=True,
        hours=0,
        weekdays_8am=False,
        notify=False,
        email="",
        print_md=False,
    )
    assert cli.cmd_report(args_off) == 0
    assert config.load(cfg.path).daily_report.enabled is False


def test_web_api_daily_report_get_and_run(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("JOBDORK_NOTIFY", "off")
    cfg = _make_cfg(tmp_path, enabled=True, hours=24)
    recent_ts = (datetime.now(timezone.utc) - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")

    with Store(cfg.db_path) as store:
        _insert_role(
            store,
            platform="ashby",
            company="Summit Tech",
            title="Platform Engineer",
            url="https://jobs.ashbyhq.com/summit/1",
            posted_at=recent_ts,
            first_seen=recent_ts,
        )

    before = api.daily_report_get(cfg)
    assert before["enabled"] is True
    assert before["hours"] == 24
    assert before["latest"] is None

    ran = api.daily_report_run(cfg, notify_user=True)
    assert ran["total"] == 1
    assert ran["direct_count"] == 1
    assert Path(ran["path"]).is_file()

    after = api.daily_report_get(cfg)
    assert after["latest"] is not None
    assert "Summit Tech" in after["latest"]["markdown"]

    # Notify helper returns False when JOBDORK_NOTIFY=off but still saves to DB.
    assert notify.daily_report_ready(cfg, 1, 1, 24) is False
    assert os.environ.get("JOBDORK_NOTIFY") == "off"


def test_scheduled_scan_honors_daily_report_toggle_and_agency_flag(
    tmp_path: Path, monkeypatch
):
    monkeypatch.setenv("JOBDORK_NOTIFY", "off")
    cfg = _make_cfg(tmp_path, enabled=False, hours=24)
    recent_ts = (datetime.now(timezone.utc) - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")

    with Store(cfg.db_path) as store:
        _insert_role(
            store,
            platform="remotive",
            company="Robert Half",
            title="Security Engineer",
            url="https://remotive.example/jobs/rh-1",
            posted_at=recent_ts,
            first_seen=recent_ts,
        )

    def _fake_run(*_args, **_kwargs):
        return cli.scan_mod.ScanReport(fetched=1, kept=1, newly_seen=1)

    def _noop(*_args, **_kwargs):
        return None

    monkeypatch.setattr(cli.scan_mod, "run", _fake_run)
    monkeypatch.setattr(cli, "_log_scheduled", _noop)
    monkeypatch.setattr(cli, "_summary", _noop)

    scan_args = SimpleNamespace(
        config=cfg.path,
        db="",
        out="",
        scheduled=True,
        fresh=False,
        yes=False,
        limit=0,
        quiet=True,
        email="",
        even_if_empty=False,
        csv_attachment=False,
    )

    # Off: scheduled scan must NOT write a daily report or add a report notification.
    assert cli.cmd_scan(scan_args) == 0
    assert not list(Path(cfg.output.dir).glob("daily-report-*.md"))
    with Store(cfg.db_path) as store:
        assert not any(n["kind"] == "report" for n in store.notifications())

    # On: scheduled scan writes the daily report, flags agency post, and records notification.
    setup.write(cfg.path, {"daily_report": {"enabled": True}})
    assert cli.cmd_scan(scan_args) == 0
    files = list(Path(cfg.output.dir).glob("daily-report-*.md"))
    assert len(files) == 1
    md = files[0].read_text(encoding="utf-8")
    assert "Robert Half" in md
    assert "staffing or recruitment agency" in md
    with Store(cfg.db_path) as store:
        assert any(n["kind"] == "report" for n in store.notifications())


    # A report that cannot be written does not fail the scan that is saved.
    def _full_disk(*_args, **_kwargs):
        raise OSError("No space left on device")

    monkeypatch.setattr(daily_report, "write", _full_disk)
    assert cli.cmd_scan(scan_args) == 0


def test_cli_refuses_a_window_it_would_not_use(tmp_path: Path, capsys):
    cfg = _make_cfg(tmp_path)
    assert cli.main(["--config", cfg.path, "report", "--hours", "500"]) == 2
    assert "1 to 168" in capsys.readouterr().err
    assert not Path(cfg.output.dir).exists()


@pytest.mark.skipif(not hasattr(time, "tzset"), reason="Windows cannot change it in a test")
def test_the_report_is_dated_by_your_own_clock(tmp_path: Path, monkeypatch):
    cfg = _make_cfg(tmp_path)
    monkeypatch.setenv("TZ", "America/Chicago")
    time.tzset()
    try:
        with Store(cfg.db_path) as store:
            built = daily_report.build(
                store, cfg, now=datetime(2027, 1, 2, 3, 0, tzinfo=timezone.utc))
        assert built.date == "2027-01-01"
    finally:
        monkeypatch.undo()
        time.tzset()
