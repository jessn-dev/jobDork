"""
jobdork.core.config
===================
Loads and validates `config.yaml`.

Rules this file exists to enforce:

  - The config is validated when it loads. A broken dealbreaker regex or a
    resume path that no longer exists stops the run, rather than silently
    filtering nothing and looking like a quiet day on the market.
  - Secrets never live in `config.yaml`. API keys are read from the
    environment or `.env`, which is gitignored. A key written into the YAML
    is accepted but warned about.
  - Every key has a default. A config that only sets `titles.include` works.

`config.local.yaml` is read in preference to `config.yaml` when present, so a
machine-specific override never has to be merged back.

In a container with no config at all, the image's `config.example.yaml` is
copied to `data/config.yaml` on first start and used from then on. `data/` is
the volume that is kept, so the dashboard's saves survive a new container, and
a NAS needs one folder mapped rather than a file prepared by hand first.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

# ── Accepted values ────────────────────────────────────────────────────────────

WORK_MODES = ("remote", "hybrid", "office")

# Words that change the job rather than reword it. Overridable via
# `screening.blockers`; these are the defaults that were hardcoded.
DEFAULT_BLOCKERS = ("product", "business", "program", "programme", "project",
                    "sales", "account")

# Any ISO 3166-1 alpha-2 country the geocoder recognises. There is no built-in
# region: a reader in Manila, Munich or Melbourne configures their own
# countries and everything else follows from that.
def _known_countries() -> tuple[str, ...]:
    from ..search.geo import ALL_COUNTRY_CODES
    return tuple(sorted(ALL_COUNTRY_CODES))


# "exact" means the posting's city and region must match the anchor after
# normalisation. Anything else is a distance in `locations.units`.
RADIUS_EXACT = "exact"
UNITS = ("mi", "km")

# Accepted spellings, mapped to the one the writers actually key on. Every
# entry here needs a writer in cli.py; a format that validates and then writes
# nothing is exactly the silent failure the rest of this file exists to stop.
OUTPUT_FORMATS = {
    "html": "html",
    "json": "json",
    "md": "md", "markdown": "md",
    "csv": "csv",
}

# Statuses a role can hold. The last four are settled: a role in one of them
# is hidden from results rather than shown again.
# The pipeline, in order. `viewed` sits between new and interested because
# "I have read this and not decided" is a real state: without it, a role you
# have looked at is indistinguishable from one you have never opened, which is
# the whole thing a scanner is supposed to remember for you.
STATUSES = (
    "new", "viewed", "interested", "applied", "submitted", "interviewing",
    "offer", "rejected", "withdrawn", "skipped", "closed",
)
SETTLED_STATUSES = ("rejected", "withdrawn", "skipped", "closed")
# Never removed by an age cleanup: these are jobs you are pursuing.
PURSUING_STATUSES = ("applied", "submitted", "interviewing", "offer")

# Sources that need no credential. These are what a fresh install runs.
KEYLESS_SOURCES = (
    "workable",         # jobs.workable.com keyword search, no token needed
    "greenhouse",       # per-employer board, needs a token in sources.companies
    "ashby",
    "lever",
    "smartrecruiters",
    "breezy",
    "kalibrr",          # Kalibrr's own search; Philippine and Indonesian jobs
    "himalayas",        # remote jobs worldwide, filtered to your countries and hours
    "weworkremotely",   # We Work Remotely's RSS: remote jobs in every field, kept to your countries
    "jobicy",           # Jobicy's API: remote jobs of the last 7 days, kept to your countries
    "remoteok",         # Remote OK's API: the newest remote jobs, kept to your countries
    "remotive",         # Remotive's API: remote jobs, read four times a day at most
    "workingnomads",    # Working Nomads' JSON feed: the newest remote jobs it collects
    "dynamitejobs",     # Dynamite Jobs' job pages, through its sitemap; ops, support, sales
    "fourdayweek",      # 4 Day Week's API: onsite, hybrid and remote jobs across NA and worldwide
    "remotefirstjobs",  # Remote First Jobs' API: remote jobs across NA and worldwide
    "remotejobs",       # RemoteJobs.org's API: remote jobs across fields in NA and worldwide
    "devitjobs",        # DevITjobs' XML feed: US and Canadian tech roles with transparent pay
    "workday",          # per-employer board; token tenant/dc/site, from discover
    "oracle",           # per-employer board on Oracle Recruiting Cloud; token host/site
    "eightfold",        # per-employer board on Eightfold; token host/domain
    "taleo",            # per-employer board on Taleo Business Edition; token host/path/org/cws
    "site",             # an employer's own careers site: sitemap + schema.org postings
    "arbeitsagentur",   # Germany's Federal Employment Agency; runs when DE is a country
    "arbeitnow",        # jobs in Europe; runs when a European country is yours
)

# Sources that are registered but dormant until a key is present.
KEYED_SOURCES = ("usajobs", "adzuna")

ALL_SOURCES = KEYLESS_SOURCES + KEYED_SOURCES

CONFIG_CANDIDATES = ("config.local.yaml", "config.yaml", "data/config.yaml")

# Where a first run writes its config: beside the code on your own machine,
# and in the kept volume in a container, where anything else is lost with the
# container. Both conditions, as for binding beyond loopback in web.serve: the
# variable is set by the Dockerfile, the marker file by the runtime.
CONTAINER_ENV = "JOBDORK_IN_CONTAINER"

# The words that turn an environment switch off (JOBDORK_NOTIFY,
# JOBDORK_UPDATE_CHECK): one list, so every switch reads them the same way.
OFF_WORDS = ("off", "0", "no", "false")


def env_off(name: str) -> bool:
    """Whether the environment variable `name` says off."""
    return os.environ.get(name, "").strip().lower() in OFF_WORDS
CONTAINER_MARKERS = ("/.dockerenv", "/run/.containerenv")
NEW_CONFIG = "config.yaml"
NEW_CONFIG_IN_CONTAINER = "data/config.yaml"

# Currencies a floor can be stated in. A salary in any other currency is kept
# and flagged "not compared", never converted.
CURRENCIES = (
    "USD", "CAD", "EUR", "GBP", "AUD", "NZD", "SGD", "PHP", "INR", "JPY",
    "CNY", "HKD", "TWD", "KRW", "MYR", "IDR", "THB", "VND", "CHF", "SEK",
    "NOK", "DKK", "PLN", "CZK", "HUF", "RON", "BGN", "ILS", "AED", "SAR",
    "ZAR", "NGN", "KES", "EGP", "BRL", "MXN", "ARS", "CLP", "COP", "PEN",
    "TRY", "UAH", "PKR", "BDT", "LKR",
)

# ── Errors ─────────────────────────────────────────────────────────────────────


class ConfigError(Exception):
    """Raised when the config cannot be trusted. Always fatal."""


# ── .env ───────────────────────────────────────────────────────────────────────

def load_dotenv(path: str | Path = ".env") -> None:
    """Read KEY="value" lines into os.environ without overwriting real ones.

    Deliberately tolerant: a malformed line is skipped rather than fatal,
    because a broken .env should not stop a keyless scan that never needed it.
    """
    env_path = Path(path)
    if not env_path.is_file():
        return
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


# Job-source keys typed into the app (setup, the Sources page) are held in
# this process's memory, and kept in the computer's keychain when you chose
# remember_keys (core/keystore.py). Never in a file: 0.15.1 and before kept
# them in this one, plain text beside the database, which is now read only to
# move its keys out (legacy_keys_file). The environment and .env win.
SOURCE_KEYS_FILE = "source-keys.env"
SOURCE_KEY_NAMES = ("ADZUNA_APP_ID", "ADZUNA_APP_KEY", "USAJOBS_API_KEY", "USAJOBS_EMAIL")
_EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")


def source_keys_path(cfg: Config) -> Path:
    return Path(cfg.db_path).parent / SOURCE_KEYS_FILE


# The job-source keys this run holds because they were typed into the app or
# loaded from the keychain or an old keys file, as opposed to the real
# environment or .env, which the app does not change.
APP_KEYS: set[str] = set()


def check_source_key(name: str, value: str) -> None:
    """Refuse what cannot be a job-source key. The message never repeats
    what was typed."""
    if name not in SOURCE_KEY_NAMES:
        raise ConfigError(f"{name} is not a job-source key")
    value = str(value or "").strip()
    # "=" is allowed: USAJOBS keys are base64 and end in "=" padding, and
    # both readers split a line at its first "=" only. A line break would
    # start another line; quotes are stripped from the ends when read.
    # Spaces too: no key has one, and a sentence pasted by mistake does
    # (2026-10-23: an error message was saved as the USAJOBS key).
    if any(c.isspace() or c in "\"'" for c in value):
        raise ConfigError(f"{name} has a space, line break or quote in it, "
                          "which a key never has. Copy it again")
    if value and name.endswith("_EMAIL") and not _EMAIL.fullmatch(value):
        raise ConfigError(f"{name} is not an email address")


def write_source_keys(cfg: Config, values: dict[str, str]) -> None:
    """Set (or, given "", remove) job-source keys: in memory, and in the
    keychain when remember_keys is on. Never in a file.

    Only the four known names, each checked before any is kept, so one bad
    value leaves the others as they were. Raises keystore.KeystoreError when
    the keychain will not keep one; memory has it either way.
    """
    from . import keystore

    for name, value in values.items():
        check_source_key(name, value)
    refused = ""
    for name, value in values.items():
        value = str(value or "").strip()
        if value:
            os.environ[name] = value
            APP_KEYS.add(name)
            if cfg.remember_keys:
                try:
                    keystore.save(name, value)
                except keystore.KeystoreError as exc:
                    refused = str(exc)
        else:
            os.environ.pop(name, None)
            APP_KEYS.discard(name)
            keystore.delete(name)
    if refused:
        raise keystore.KeystoreError(refused)


def _keys_into_memory(cfg: Config) -> None:
    """At start: the keys kept in the keychain (when chosen), and an old
    source-keys.env's, into memory. The environment wins over both."""
    from . import keystore

    keystore.remembering = cfg.remember_keys
    old = source_keys_path(cfg)
    if old.is_file():
        before = {n for n in SOURCE_KEY_NAMES if os.environ.get(n)}
        load_dotenv(old)                     # this run only; moved or dropped later
        APP_KEYS.update(n for n in SOURCE_KEY_NAMES if os.environ.get(n) and n not in before)
        cfg.legacy_keys_file = str(old)
    if cfg.remember_keys:
        APP_KEYS.update(n for n in keystore.load_into_memory() if n in SOURCE_KEY_NAMES)


def settle_legacy_keys(cfg: Config, keep: bool) -> list[str]:
    """Where an old source-keys.env's keys go: into the keychain (`keep`,
    which also turns remember_keys on for them), or nowhere. Either way the
    plain file is deleted. Returns the names moved."""
    from . import keystore

    path = source_keys_path(cfg)
    moved = []
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            key, sep, value = line.partition("=")
            key, value = key.strip(), value.strip().strip("\"'")
            if sep and key in SOURCE_KEY_NAMES and value and keep:
                keystore.save(key, value)
                moved.append(key)
        path.unlink()
    cfg.legacy_keys_file = ""
    return moved


# ── Dataclasses ────────────────────────────────────────────────────────────────


@dataclass
class Dealbreaker:
    """Words, or a regex, read against the job description, not the title.

    `words` are plain phrases ("security clearance", "us citizen"), matched
    the ways adverts write them (search/dealbreakers.py). `pattern` is a
    regular expression, for whoever wants one. `hard` hides the role;
    otherwise it is shown with a warning, because plenty of things that
    would put you off are worth seeing anyway.
    """
    name: str
    pattern: str = ""
    hard: bool = True
    words: list[str] = field(default_factory=list)
    regex: re.Pattern | None = None
    # A dealbreaker that is itself a negation ("no visa sponsorship"), so a
    # "not" before a match does not cancel it.
    negations_count: bool = False


# Where a config that does not say is taken to be. Only a missing key takes
# these: cities written as [] (or the older anchor as "") is no city, and
# countries written as [] is every country, as the docs promise.
DEFAULT_ANCHOR = "Naperville, IL"
DEFAULT_COUNTRIES = ("US",)


@dataclass
class Locations:
    # Where you would work: any of these cities, within the radius of one,
    # or anywhere in one of these regions. Neither is the whole country.
    # 0.15.3 and earlier had one city, `anchor`, which still reads as one.
    cities: list[str] = field(default_factory=list)     # "Austin, TX, United States"
    regions: list[str] = field(default_factory=list)    # codes in `country`: "TX", "15"
    country: str = ""                               # the one you live in: "US", "PH"
    radius: str | float = 25                        # "exact" or a distance
    units: str = ""                                 # mi | km; blank picks by country
    countries: list[str] = field(default_factory=list)
    work_modes: list[str] = field(default_factory=list)   # empty means all three
    exclude: list[str] = field(default_factory=list)

    def where_text(self) -> str:
        """The places in words, for a report: "" when there are none."""
        from ..search import geo

        named = [geo.region_label(self.country, r) for r in self.regions]
        return "; ".join([*self.cities, *named])


@dataclass
class Screening:
    """Heuristics that were hardcoded, now overridable.

    Defaults are the values that were in `screen.py`, so a config that says
    nothing behaves exactly as before. These are exposed because they encode
    judgements about a job market — "program" changes an engineering manager
    role into a different job in the US, and may not elsewhere — and a
    judgement baked into source is one nobody can disagree with.
    """
    # Words that change the job rather than reword it, blocking a loose title
    # match: "Engineering Program Manager" is not an engineering manager.
    # lambda: default_factory needs a callable, so each config gets its own
    # copy of the list; a shared list would leak edits between configs.
    blockers: list[str] = field(default_factory=lambda: list(DEFAULT_BLOCKERS))
    # How many unrelated words may sit between the words of a title phrase
    # before the loose pass stops believing it is the same title.
    loose_gap: int = 2
    # Extra patterns for reading the arrangement off an advert, merged with
    # the built-in ones rather than replacing them.
    remote_patterns: list[str] = field(default_factory=list)
    hybrid_patterns: list[str] = field(default_factory=list)
    office_patterns: list[str] = field(default_factory=list)


@dataclass
class Freshness:
    """How a post's age counts (search/freshness.py). Days, and score points.

    Tiers: new up to `new_days`, first week up to `week_days`, older up to
    `older_days`, stale beyond, and past `ghost_days` a ghost, dropped.
    `ghost_days: 0` never drops for age.

    `show_days` is how old a post Job posts shows: older ones not yet acted
    on are hidden, never deleted, and "Show older" brings them back. `0`
    shows every age. It does not change scanning or the score.
    """
    new_days: int = 2
    week_days: int = 7
    older_days: int = 21
    ghost_days: int = 90
    show_days: int = 0
    new_points: float = 5.0
    older_points: float = -5.0
    stale_points: float = -15.0


@dataclass
class Salary:
    floor: float | None = None
    currency: str = "USD"


@dataclass
class Company:
    """One employer board to read. `token` is the board id, not the name.

    Tokens rarely match company names, so this is written by
    `jobdork discover` rather than guessed.
    """
    name: str
    platform: str
    token: str


@dataclass
class Directory:
    """The employer boards jobdork ships with (data/boards.csv).

    On by default: a fresh install should read named employers without
    anyone running `discover` first. Empty `countries` follows
    `locations.countries`; empty `industries` is every industry.
    """
    enabled: bool = True
    countries: list[str] = field(default_factory=list)
    industries: list[str] = field(default_factory=list)
    # Boards switched off one by one, by the employer's name as boards.csv
    # writes it (the Sources page's list): a board that keeps listing jobs
    # you never want, or one you already read from `companies` under
    # another token.
    skip: list[str] = field(default_factory=list)


@dataclass
class Sources:
    # lambda: default_factory needs a callable that makes a fresh list per
    # instance.
    keyless: list[str] = field(default_factory=lambda: list(KEYLESS_SOURCES))
    # Sources switched off by name (`sources.disabled`; not "off", which
    # YAML reads as false). Every other no-credential source runs:
    # a config that listed its own `keyless` missed every board added after
    # it was written, and Job posts showed fewer sources than it could
    # (2026-11-13). The list is still read and checked, but leaving a name
    # out no longer turns it off.
    disabled: list[str] = field(default_factory=list)
    companies: list[Company] = field(default_factory=list)
    directory: Directory = field(default_factory=Directory)
    usajobs_key: str = ""
    usajobs_email: str = ""
    adzuna_app_id: str = ""
    adzuna_app_key: str = ""
    # Empty means "follow locations.countries". Defaulting this to ["us"]
    # made every reader search the American index no matter where they live.
    adzuna_countries: list[str] = field(default_factory=list)

    def usajobs_ready(self) -> bool:
        return bool(self.usajobs_key and self.usajobs_email)

    def adzuna_ready(self) -> bool:
        return bool(self.adzuna_app_id and self.adzuna_app_key)


@dataclass
class Output:
    dir: str = "out"
    # lambda: default_factory needs a callable that makes a fresh list per
    # instance.
    formats: list[str] = field(default_factory=lambda: ["html", "json"])


@dataclass
class Fetch:
    concurrency: int = 8
    timeout: int = 20
    retries: int = 2
    user_agent: str = (
        "jobdork/0.2 (+https://github.com/jessn-dev/jobDork) "
        "personal job search"
    )


@dataclass
class Notifications:
    """The system's notifications (core/notify.py): shown, with a sound, and
    whether follow-ups due are among them (core/reminders.py)."""
    enabled: bool = True
    sound: bool = True
    reminders: bool = True


@dataclass
class DailyReport:
    """Automated daily job report (output/daily_report.py): off until enabled.

    When enabled, each scheduled scan writes a report of active job posts from
    the last `hours` hours (default 24), prioritizing direct employer career
    pages and flagging unverified details, and sends a notification.
    """
    enabled: bool = False
    hours: int = 24
    email: str = ""


# At most this many AI readers; setup offers the first SETUP_MAX_READERS of
# them, and the AI page the rest.
MAX_READERS = 6
SETUP_MAX_READERS = 3


@dataclass
class Reader:
    """One AI reader: a provider and model, and for Ollama its address
    ("" is llm.ollama_url). The same provider may be listed with other models."""

    provider: str
    model: str = ""
    ollama_url: str = ""
    # For Ollama behind a gatekeeper: send it the Ollama key (llm.OLLAMA_KEY).
    ollama_key: bool = False

    def key(self) -> tuple[str, str, str]:
        return (self.provider, self.model, self.ollama_url)


@dataclass
class Llm:
    """Which model reads adverts, and when. Never a key: keys stay in memory.

    Empty `provider` means off. Both uses are opt-in, and `judge_top` bounds
    what a scan can spend on a paid API.

    `readers` are the models in the order they are asked: the first does the
    work, and when it cannot answer (no key, not reachable, rate limited, an
    error) the next one does (ai/llm.py). `provider` and `model` are always
    the first reader's, as they were before there could be more than one.
    """
    provider: str = ""              # ollama | anthropic | gemini | openai | groq
    model: str = ""
    readers: list[Reader] = field(default_factory=list)
    ollama_url: str = "http://localhost:11434"
    judge_on_scan: bool = False     # judge the best new roles after each scan
    judge_top: int = 25
    read_pages: bool = False        # ask it about posting pages that are unclear
    # Check each verdict and draft for claims its sources do not support
    # (guard.py). Two more model calls per output.
    guard: bool = True
    # A verdict with claims the check flagged is rewritten once by its
    # reader, from the sources only, and checked again (judging.rewrite).
    # One more reader call and one more check per flagged verdict.
    rewrite: bool = True
    # Tokens an Ollama model may use per call (llm.DEFAULT_CONTEXT). Ignored
    # by hosted models, which size themselves.
    context: int = 16_384
    # Second models that check the readers' work (ai/guard.py), in the order
    # they are tried, like `readers`: they run the claim checks on everything
    # a reader writes or judges, and score each judged job post themselves.
    # None chosen: another reader checks, when one is listed. `checker_provider`
    # and `checker_model` are always the first checker's.
    checkers: list[Reader] = field(default_factory=list)
    checker_provider: str = ""
    checker_model: str = ""
    # A free key's daily limit, as AI Studio or the Groq console shows it:
    # {gemini: 250}. Background work stops short of it (ai/limits.py). None
    # set: jobdork learns it from the provider's own refusal, or Groq's count.
    daily_limits: dict[str, int] = field(default_factory=dict)


@dataclass
class Config:
    titles_include: list[str] = field(default_factory=list)
    titles_exclude: list[str] = field(default_factory=list)
    locations: Locations = field(default_factory=Locations)
    salary: Salary = field(default_factory=Salary)
    screening: Screening = field(default_factory=Screening)
    freshness: Freshness = field(default_factory=Freshness)
    dealbreakers: list[Dealbreaker] = field(default_factory=list)
    # Employers whose posts are dropped wherever they come from (a past
    # employer, a staffing agency that floods results), compared without
    # case or "Inc", "LLC" and the like (search/screen.py).
    skip_employers: list[str] = field(default_factory=list)
    resume_path: str = ""
    # "master" or "regular" as you said (search/master.py), or "" for jobdork's guess.
    resume_kind: str = ""
    # The typeface of the resumes jobdork writes (PDF and Word): "sans"
    # (Arial, Helvetica) or "serif" (Georgia, Times); "" for jobdork's
    # choice by industry (resume_font).
    resume_font: str = ""
    # Certifications and licenses you hold, as you write them ("RN",
    # "IAT I"): an advert's are checked against these as well as the resume.
    credentials: list[str] = field(default_factory=list)
    sources: Sources = field(default_factory=Sources)
    output: Output = field(default_factory=Output)
    fetch: Fetch = field(default_factory=Fetch)
    llm: Llm = field(default_factory=Llm)
    db_path: str = "data/jobdork.db"
    # Ask GitHub once a day whether a newer jobdork is out (core/updates.py).
    # Settings → Updates switches it; JOBDORK_UPDATE_CHECK=off wins.
    update_check: bool = True
    # Keys you chose to keep in this computer's keychain (core/keystore.py);
    # off, every key is held in memory only and asked for after a restart.
    remember_keys: bool = False
    # The keyed job sources you gave keys for (adzuna, usajobs): names only,
    # so the page can ask for those keys again after a restart.
    key_sources: list[str] = field(default_factory=list)
    # An old source-keys.env (0.15.1 and before kept job-source keys in a
    # plain file): read for this run, until you say where its keys go.
    legacy_keys_file: str = ""
    notifications: Notifications = field(default_factory=Notifications)
    daily_report: DailyReport = field(default_factory=DailyReport)
    # The scan schedule as it was when it was turned off ({every, at, day}),
    # so Settings can turn it back on; the system's scheduler holds the one
    # that is on (core/schedule.py).
    schedule_saved: dict = field(default_factory=dict)
    # Closing the desktop app with a scan scheduled asks whether to keep it.
    ask_on_close: bool = True
    path: str = ""          # where this config was read from, or will be written
    # The first-run step still to do; empty once set up. See core.setup.
    setup_step: str = ""

    # Warnings collected during load. Not fatal, but worth printing once.
    warnings: list[str] = field(default_factory=list)

    def radius_miles(self) -> float | None:
        """The radius in miles, whatever units it was written in.

        None means 'exact match only', not 'no limit'. Distances are computed
        in miles internally and converted back for anything you read.
        """
        if self.locations.radius == "exact":
            return None
        from ..search.geo import to_miles
        return to_miles(float(self.locations.radius), self.locations.units)

    def country_prefs(self) -> tuple[str, ...]:
        """Configured countries, used to settle ambiguous region codes.

        WA is Washington to a reader in Seattle and Western Australia to one
        in Perth, and only this can tell them apart.
        """
        home = self.locations.country.upper()
        return tuple(dict.fromkeys([*([home] if home else []), *self.locations.countries]))

    def usajobs_in_scope(self) -> bool:
        """US federal postings only, so it is off outside the US."""
        return not self.locations.countries or "US" in self.locations.countries

    def active_sources(self) -> list[str]:
        """Keyless sources, plus keyed ones that will actually run.

        "Will actually run" matters: reporting USAJOBS as active for a Berlin
        reader and then having the adapter skip itself is the report and the
        behaviour disagreeing, which is the thing `sources` exists to prevent.
        """
        active = [s for s in self.sources.keyless if s in ALL_SOURCES]
        if self.sources.usajobs_ready() and self.usajobs_in_scope():
            active.append("usajobs")
        if self.sources.adzuna_ready():
            active.append("adzuna")
        return active

    def dormant_sources(self) -> list[str]:
        """Keyed sources that are registered but will not run, and why."""
        dormant = []
        if not self.sources.usajobs_ready() or not self.usajobs_in_scope():
            dormant.append("usajobs")
        if not self.sources.adzuna_ready():
            dormant.append("adzuna")
        return dormant


# ── Loading ────────────────────────────────────────────────────────────────────

def find_config(explicit: str = "") -> Path | None:
    """Resolution order: --config, $JOBDORK_CONFIG, config.local.yaml, config.yaml."""
    if explicit:
        p = Path(explicit).expanduser()
        if not p.is_file():
            raise ConfigError(f"No config at {p}")
        return p
    env = os.environ.get("JOBDORK_CONFIG", "")
    if env:
        p = Path(env).expanduser()
        if not p.is_file():
            raise ConfigError(f"JOBDORK_CONFIG points at {p}, which does not exist")
        return p
    for name in CONFIG_CANDIDATES:
        p = Path(name)
        if p.is_file():
            return p
    return None


def in_container() -> bool:
    return (os.environ.get(CONTAINER_ENV) == "1"
            and any(Path(m).exists() for m in CONTAINER_MARKERS))


def new_config_path() -> str:
    """Where a first run writes the config it builds."""
    env = os.environ.get("JOBDORK_CONFIG", "")
    if env:
        return str(Path(env).expanduser())
    return NEW_CONFIG_IN_CONTAINER if in_container() else NEW_CONFIG


def load(explicit: str = "", require: bool = True) -> Config:
    """Read, validate and return the config. Raises ConfigError on anything wrong.

    With no config file and `require` off, the result is a config waiting for
    first-run setup: defaults, `setup_step` at the first step, and `path`
    where setup will write it.
    """
    load_dotenv()
    if not explicit and not require and not _configured():
        cfg = _build({})
        cfg.path = new_config_path()
        cfg.setup_step = "welcome"
        _keys_into_memory(cfg)
        _apply_env_secrets(cfg)
        _validate(cfg)
        return cfg
    path = find_config(explicit)
    if path is None:
        raise ConfigError(
            "No config found. Run `jobdork setup` to answer a few questions "
            "in the terminal, or `jobdork serve` to do it in the browser."
        )

    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        raise ConfigError(f"{path} is not valid YAML: {exc}") from exc
    if not isinstance(raw, dict):
        raise ConfigError(f"{path} must be a mapping at the top level")

    cfg = _build(raw)
    cfg.path = str(path)
    _keys_into_memory(cfg)
    _apply_env_secrets(cfg)
    _validate(cfg)
    return cfg


def _configured() -> bool:
    """A config file exists where find_config looks, $JOBDORK_CONFIG included."""
    env = os.environ.get("JOBDORK_CONFIG", "")
    if env:
        return Path(env).expanduser().is_file()
    return find_config() is not None


def require_set_up(cfg: Config) -> None:
    """Refuse a command that needs the answers first-run setup collects."""
    if cfg.setup_step:
        from .setup import title
        raise ConfigError(
            f"Setup is not finished (next: {title(cfg.setup_step)}). Finish it "
            "with `jobdork setup`, or in the browser with `jobdork serve`."
        )


def apply_overrides(cfg: Config, **overrides: Any) -> Config:
    """Apply command-line overrides, then validate the result.

    Re-validating matters: `--radius 25` with no anchor anywhere, or
    `--country ZZ`, has to fail the same way it would in the file. An override
    that skipped validation would be a second, looser way in.

    Clearing units when countries change is deliberate — a reader who says
    `--country DE` means kilometres, and carrying miles over from a config
    written for Chicago would silently search 2.6x the intended area.
    """
    if overrides.get("titles"):
        cfg.titles_include = list(overrides["titles"])
    if overrides.get("exclude_titles"):
        cfg.titles_exclude = list(overrides["exclude_titles"])
    if overrides.get("anchor") is not None:
        # One place to measure from, the CLI's --anchor, replaces them all.
        cfg.locations.cities = [overrides["anchor"]] if overrides["anchor"].strip() else []
        cfg.locations.regions = []
    if overrides.get("countries"):
        cfg.locations.countries = [c.upper() for c in overrides["countries"]]
        if not overrides.get("units"):
            from ..search.geo import default_units
            cfg.locations.units = default_units(cfg.locations.countries)
        # A pinned `adzuna_countries` in the file would otherwise beat the
        # override, so `--country DE` would search Germany with the American
        # index. Clearing it lets Adzuna follow the countries just asked for.
        cfg.sources.adzuna_countries = []
    if overrides.get("units"):
        cfg.locations.units = overrides["units"]
    if overrides.get("radius") is not None:
        cfg.locations.radius = overrides["radius"]
    if overrides.get("work_modes"):
        cfg.locations.work_modes = [m.lower() for m in overrides["work_modes"]]
    if overrides.get("salary_floor") is not None:
        cfg.salary.floor = float(overrides["salary_floor"])
    if overrides.get("currency"):
        cfg.salary.currency = overrides["currency"].upper()
    if overrides.get("resume") is not None:
        cfg.resume_path = overrides["resume"]
    if overrides.get("db"):
        cfg.db_path = overrides["db"]
    if overrides.get("output_dir"):
        cfg.output.dir = overrides["output_dir"]

    _validate(cfg)
    return cfg


def _daily_limits(raw) -> dict[str, int]:
    """llm.daily_limits: {provider: requests a day}, each a whole number."""
    from ..ai.limits import FREE_TIER

    if raw in (None, ""):
        return {}
    if not isinstance(raw, dict):
        raise ConfigError("llm.daily_limits must be a mapping, e.g. {gemini: 250}")
    out = {}
    for provider, n in raw.items():
        provider = str(provider).strip().lower()
        if provider not in FREE_TIER:
            raise ConfigError(f"llm.daily_limits: {provider!r} has no free tier to "
                              f"keep to; it takes {', '.join(FREE_TIER)}")
        try:
            n = int(n or 0)
        except (TypeError, ValueError):
            raise ConfigError(f"llm.daily_limits.{provider} must be a whole number") from None
        if n < 0:
            raise ConfigError(f"llm.daily_limits.{provider} cannot be negative")
        if n:
            out[provider] = n
    return out


def _build(raw: dict[str, Any]) -> Config:
    cfg = Config()

    titles = raw.get("titles") or {}
    cfg.titles_include = _str_list(titles.get("include"), "titles.include")
    cfg.titles_exclude = _str_list(titles.get("exclude"), "titles.exclude")

    loc = raw.get("locations") or {}
    countries = ([c.upper() for c in
                  _str_list(loc.get("countries"), "locations.countries")]
                 if "countries" in loc else list(DEFAULT_COUNTRIES))
    if "cities" in loc or "regions" in loc:
        cities = _str_list(loc.get("cities"), "locations.cities")
    elif "anchor" in loc:                           # 0.15.3 and earlier: one city
        cities = [a for a in [str(loc.get("anchor") or "").strip()] if a]
    else:
        cities = [DEFAULT_ANCHOR]
    cfg.locations = Locations(
        cities=[c.strip() for c in cities if c.strip()],
        regions=[r.strip().upper() for r in
                 _str_list(loc.get("regions"), "locations.regions") if r.strip()],
        country=str(loc.get("country") or "").strip().upper(),
        radius=loc.get("radius", 25),
        units=str(loc.get("units") or "").strip().lower(),
        countries=countries,
        work_modes=[m.lower() for m in _str_list(loc.get("work_modes"), "locations.work_modes")],
        exclude=_str_list(loc.get("exclude"), "locations.exclude"),
    )

    sal = raw.get("salary") or {}
    floor = sal.get("floor")
    cfg.salary = Salary(
        floor=float(floor) if floor not in (None, "") else None,
        currency=str(sal.get("currency") or "USD").upper(),
    )

    for i, entry in enumerate(raw.get("dealbreakers") or []):
        cfg.dealbreakers.append(_dealbreaker(i, entry))
    cfg.skip_employers = [n.strip() for n in _str_list(raw.get("skip_employers"), "skip_employers")
                          if n.strip()]

    scr = raw.get("screening") or {}
    cfg.screening = Screening(
        blockers=[b.lower() for b in
                  _str_list(scr.get("blockers"), "screening.blockers")]
        or list(DEFAULT_BLOCKERS),
        loose_gap=int(scr.get("loose_gap", 2)),
        remote_patterns=_str_list(scr.get("remote_patterns"),
                                  "screening.remote_patterns"),
        hybrid_patterns=_str_list(scr.get("hybrid_patterns"),
                                  "screening.hybrid_patterns"),
        office_patterns=_str_list(scr.get("office_patterns"),
                                  "screening.office_patterns"),
    )

    fr = raw.get("freshness") or {}
    pts = fr.get("points") or {}
    try:
        cfg.freshness = Freshness(
            new_days=int(fr.get("new_days", 2)), week_days=int(fr.get("week_days", 7)),
            older_days=int(fr.get("older_days", 21)),
            ghost_days=int(fr.get("ghost_days", 90)),
            show_days=int(fr.get("show_days") or 0),
            new_points=float(pts.get("new", 5)), older_points=float(pts.get("older", -5)),
            stale_points=float(pts.get("stale", -15)))
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"freshness needs whole days and numeric points: {exc}") from exc

    resume = raw.get("resume") or {}
    cfg.resume_path = str(resume.get("path") or "").strip()
    cfg.resume_kind = str(resume.get("kind") or "").strip().lower()
    if cfg.resume_kind not in ("", "master", "regular"):
        raise ConfigError(f"resume.kind is {cfg.resume_kind!r}: master, regular, "
                          "or leave it out for jobdork to guess")
    cfg.resume_font = str(resume.get("font") or "").strip().lower()
    if cfg.resume_font not in ("", "sans", "serif"):
        raise ConfigError(f"resume.font is {cfg.resume_font!r}: sans, serif, or leave it "
                          "out for jobdork to choose")

    src = raw.get("sources") or {}
    companies = []
    for i, entry in enumerate(src.get("companies") or []):
        if not isinstance(entry, dict):
            raise ConfigError(f"sources.companies[{i}] must be a mapping")
        companies.append(
            Company(
                name=str(entry.get("name") or "").strip(),
                platform=str(entry.get("platform") or "").strip().lower(),
                token=str(entry.get("token") or "").strip(),
            )
        )
    listed = [s.lower() for s in _str_list(src.get("keyless"), "sources.keyless")]
    off = [s.lower() for s in _str_list(src.get("disabled"), "sources.disabled")]
    cfg.sources = Sources(
        # Every source jobdork knows, then any other name listed (checked
        # below), less the ones switched off.
        keyless=[s for s in dict.fromkeys([*KEYLESS_SOURCES, *listed]) if s not in off],
        disabled=off,
        companies=companies,
        usajobs_key=str(src.get("usajobs_key") or ""),
        usajobs_email=str(src.get("usajobs_email") or ""),
        adzuna_app_id=str(src.get("adzuna_app_id") or ""),
        adzuna_app_key=str(src.get("adzuna_app_key") or ""),
        adzuna_countries=[c.lower() for c in
                          _str_list(src.get("adzuna_countries"),
                                    "sources.adzuna_countries")],
        directory=_directory(src.get("directory")),
    )

    out = raw.get("output") or {}
    cfg.output = Output(
        dir=str(out.get("dir") or "out"),
        formats=[f.lower() for f in _str_list(out.get("formats"), "output.formats")]
        or ["html", "json"],
    )

    fet = raw.get("fetch") or {}
    cfg.fetch = Fetch(
        concurrency=int(fet.get("concurrency", 8)),
        timeout=int(fet.get("timeout", 20)),
        retries=int(fet.get("retries", 2)),
        user_agent=str(fet.get("user_agent") or Fetch().user_agent),
    )

    ai = raw.get("llm") or {}
    if not isinstance(ai, dict):
        raise ConfigError("llm must be a mapping")
    for secret in ("key", "api_key", "token"):
        if ai.get(secret):
            raise ConfigError(
                f"llm.{secret} is set in the config. API keys are never read "
                "from a file: type it on the dashboard's AI page (held in "
                "memory only) or set it in the environment.")
    cfg.llm = Llm(
        provider=str(ai.get("provider") or "").strip().lower(),
        model=str(ai.get("model") or "").strip(),
        ollama_url=str(ai.get("ollama_url") or Llm().ollama_url).strip(),
        judge_on_scan=bool(ai.get("judge_on_scan", False)),
        judge_top=int(ai.get("judge_top", 25)),
        read_pages=bool(ai.get("read_pages", False)),
        guard=bool(ai.get("guard", True)),
        rewrite=bool(ai.get("rewrite", True)),
        context=_context(ai.get("context")),
        checker_provider=str(ai.get("checker_provider") or "").strip().lower(),
        checker_model=str(ai.get("checker_model") or "").strip(),
        readers=_readers(ai),
        checkers=_readers(ai, "checkers"),
        daily_limits=_daily_limits(ai.get("daily_limits")),
    )
    if cfg.llm.readers:
        # The first reader is `provider` and `model`, whatever they said.
        cfg.llm.provider = cfg.llm.readers[0].provider
        cfg.llm.model = cfg.llm.readers[0].model
    first = cfg.llm.checkers[0] if cfg.llm.checkers else Reader("")
    cfg.llm.checker_provider, cfg.llm.checker_model = first.provider, first.model

    cfg.db_path = str(raw.get("db") or "data/jobdork.db")
    check = raw.get("update_check", True)
    if not isinstance(check, bool):
        raise ConfigError("update_check must be true or false")
    cfg.update_check = check
    remember = raw.get("remember_keys", False)
    if not isinstance(remember, bool):
        raise ConfigError("remember_keys must be true or false")
    cfg.remember_keys = remember
    ask = raw.get("ask_on_close", True)
    if not isinstance(ask, bool):
        raise ConfigError("ask_on_close must be true or false")
    cfg.ask_on_close = ask
    saved = raw.get("schedule_saved") or {}
    if isinstance(saved, dict) and str(saved.get("every") or "") in (
            "daily", "weekdays", "weekly"):
        cfg.schedule_saved = {k: str(saved.get(k) or "") for k in ("every", "at", "day")}
    elif saved:
        # Only ever written by jobdork; one it cannot read is dropped, not fatal.
        cfg.warnings.append("schedule_saved is not a schedule jobdork wrote; ignored")
    asked = raw.get("key_sources") or []
    if not isinstance(asked, list) or not set(map(str, asked)) <= {"adzuna", "usajobs"}:
        raise ConfigError("key_sources lists adzuna and usajobs only")
    cfg.key_sources = [str(s) for s in asked]
    note = raw.get("notifications") or {}
    if isinstance(note, bool):
        note = {"enabled": note}
    if not isinstance(note, dict) or not all(isinstance(note.get(k, True), bool)
                                             for k in ("enabled", "sound", "reminders")):
        raise ConfigError("notifications must be {enabled: true|false, sound: true|false, "
                          "reminders: true|false}")
    cfg.notifications = Notifications(enabled=note.get("enabled", True),
                                      sound=note.get("sound", True),
                                      reminders=note.get("reminders", True))
    rep = raw.get("daily_report")
    if rep is None:
        rep = {}
    elif isinstance(rep, bool):
        rep = {"enabled": rep}
    if not isinstance(rep, dict):
        raise ConfigError("daily_report must be true, false, or a mapping "
                          "{enabled, hours, email}")
    rep_enabled = rep.get("enabled", False)
    if not isinstance(rep_enabled, bool):
        raise ConfigError("daily_report.enabled must be true or false")
    rep_hours = rep.get("hours", 24)
    if isinstance(rep_hours, bool):
        raise ConfigError("daily_report.hours must be a whole number from 1 to 168")
    try:
        rep_hours_int = int(rep_hours)
    except (TypeError, ValueError):
        raise ConfigError("daily_report.hours must be a whole number from 1 to 168") from None
    if not 1 <= rep_hours_int <= 168:
        raise ConfigError("daily_report.hours must be between 1 and 168")
    cfg.daily_report = DailyReport(
        enabled=rep_enabled,
        hours=rep_hours_int,
        email=str(rep.get("email") or "").strip(),
    )
    cfg.credentials = _str_list(raw.get("credentials"), "credentials")
    setup = raw.get("setup") or {}
    if not isinstance(setup, dict):
        raise ConfigError("setup must be a mapping, such as {step: resume}")
    cfg.setup_step = str(setup.get("step") or "").strip()
    # Pay and the job sources were two steps until 2026-10-03.
    if cfg.setup_step == "sources":
        cfg.setup_step = "pay"
    return cfg


def _context(value) -> int:
    """`llm.context`: a whole number of tokens between 4,096 and 131,072."""
    if value in (None, ""):
        return Llm().context
    try:
        tokens = int(value)
    except (TypeError, ValueError):
        raise ConfigError(f"llm.context is {value!r}; give a number of tokens, "
                          "such as 16384") from None
    if not 4_096 <= tokens <= 131_072:
        raise ConfigError(f"llm.context is {tokens}; use 4096 to 131072. Too small "
                          "and Ollama drops the start of a long prompt.")
    return tokens


def _apply_env_secrets(cfg: Config) -> None:
    """Environment wins over YAML, and a key in the YAML earns a warning.

    `config.yaml` is a file people commit or paste into issues. The
    environment is the right home for a credential, so a key found in the
    YAML is used but called out.
    """
    pairs = (
        ("usajobs_key", "USAJOBS_API_KEY"),
        ("usajobs_email", "USAJOBS_EMAIL"),
        ("adzuna_app_id", "ADZUNA_APP_ID"),
        ("adzuna_app_key", "ADZUNA_APP_KEY"),
    )
    for attr, env_name in pairs:
        env_value = os.environ.get(env_name, "")
        yaml_value = getattr(cfg.sources, attr)
        if env_value:
            setattr(cfg.sources, attr, env_value)
        elif yaml_value and attr.endswith(("_key", "_id")):
            cfg.warnings.append(
                f"sources.{attr} is set in {cfg.path or 'config.yaml'}. "
                f"Move it to .env as {env_name}. YAML files get committed."
            )


# ── Validation ─────────────────────────────────────────────────────────────────

# What a model's name may hold: Ollama's ("gemma4:26b",
# "hf.co/org/model:Q4_K_M") and the providers' ("claude-opus-5-5"). A name
# reaches the page's HTML; one from a remote Ollama's list or a connection
# code is not trusted to be only that (Claude Security F4, 2026-11-06).
MODEL_NAME = re.compile(r"^[A-Za-z0-9._:/@+-]{1,200}$")


def _validate(cfg: Config) -> None:
    from .setup import STEP_NAMES
    if cfg.setup_step and cfg.setup_step not in STEP_NAMES:
        raise ConfigError(
            f"setup.step is {cfg.setup_step!r}. Accepted: {', '.join(STEP_NAMES)}; "
            "remove the setup section once set up."
        )
    # Titles are asked for partway through setup, so a half-set-up config
    # has none yet; require_set_up keeps it from being scanned.
    if not cfg.titles_include and not cfg.setup_step:
        raise ConfigError(
            "titles.include is empty. Without it there is nothing to search for, "
            "and every keyword source needs a term to expand."
        )

    loc = cfg.locations
    if isinstance(loc.radius, str) and loc.radius.strip().lower() != RADIUS_EXACT:
        try:
            loc.radius = float(loc.radius)
        except ValueError:
            raise ConfigError(
                f"locations.radius is {loc.radius!r}. Accepted: "
                f"'{RADIUS_EXACT}', or a distance such as 25."
            ) from None
    if loc.radius != RADIUS_EXACT and float(loc.radius) <= 0:
        raise ConfigError("locations.radius must be positive")
    # No city is allowed: the radius then has nothing to measure from, and
    # the regions (or, with none, the whole country) are where you would work.
    if loc.regions and not loc.country:
        raise ConfigError(
            "locations.regions needs locations.country, the country they are "
            "in, e.g. country: US with regions: [TX, CA].")

    known = _known_countries()
    for country in loc.countries:
        if country not in known:
            raise ConfigError(
                f"locations.countries has {country!r}, which is not an ISO "
                "3166-1 alpha-2 code the geocoder knows. Add it to "
                "geo.COUNTRY_CODES if the country is missing."
            )

    if loc.units and loc.units not in UNITS:
        raise ConfigError(
            f"locations.units is {loc.units!r}. Accepted: {', '.join(UNITS)}."
        )
    if not loc.units:
        from ..search.geo import default_units
        loc.units = default_units([loc.country] if loc.country else loc.countries)
    for mode in loc.work_modes:
        if mode not in WORK_MODES:
            raise ConfigError(
                f"locations.work_modes has {mode!r}. Accepted: "
                f"{', '.join(WORK_MODES)}. Empty keeps all three. "
                "'unstated' is refused: a posting that names no arrangement is "
                "always kept and flagged, because about half of them name none."
            )
    if loc.country and loc.country not in known:
        raise ConfigError(
            f"locations.country is {loc.country!r}, which is not an ISO "
            "3166-1 alpha-2 code the geocoder knows.")

    if cfg.salary.currency not in CURRENCIES:
        raise ConfigError(
            f"salary.currency is {cfg.salary.currency!r}. Accepted: "
            f"{', '.join(CURRENCIES)}. Other currencies are never converted."
        )
    if cfg.salary.floor is not None and cfg.salary.floor < 0:
        raise ConfigError("salary.floor cannot be negative")

    f = cfg.freshness
    if not 0 <= f.new_days < f.week_days < f.older_days:
        raise ConfigError(
            "freshness days must rise: new_days < week_days < older_days "
            f"(got {f.new_days}, {f.week_days}, {f.older_days})")
    if f.ghost_days and f.ghost_days <= f.older_days:
        raise ConfigError(
            f"freshness.ghost_days ({f.ghost_days}) must be past older_days "
            f"({f.older_days}), or 0 to never drop a post for its age")
    if f.show_days < 0:
        raise ConfigError("freshness.show_days cannot be negative; 0 shows every age")

    if cfg.screening.loose_gap < 0:
        raise ConfigError("screening.loose_gap cannot be negative")
    for group in ("remote_patterns", "hybrid_patterns", "office_patterns"):
        for pattern in getattr(cfg.screening, group):
            try:
                re.compile(pattern, re.IGNORECASE)
            except re.error as exc:
                raise ConfigError(
                    f"screening.{group} has a broken pattern {pattern!r}: {exc}. "
                    "Left alone it would match nothing and look like a clean run."
                ) from exc

    from ..search import dealbreakers as phrases

    for db in cfg.dealbreakers:
        if not db.pattern and not db.words:
            raise ConfigError(f"dealbreaker {db.name!r} has no words. Give the words "
                              "to look for, as in `words: [security clearance]`.")
        if db.words:
            db.regex = phrases.compile_words(db.words)
            db.negations_count = phrases.negates(db.words)
            continue
        try:
            db.regex = re.compile(db.pattern, re.IGNORECASE)
        except re.error as exc:
            raise ConfigError(
                f"dealbreaker {db.name!r} has a broken pattern: {exc}. "
                "Left alone it would match nothing and look like a clean run."
            ) from exc
        # A pattern is taken as written: whoever wrote one meant every match.
        db.negations_count = True

    # Checked on every load on purpose: a resume you moved should fail loudly
    # rather than quietly producing a document about a career you did not have.
    if cfg.resume_path:
        from . import storage
        p = Path(cfg.resume_path).expanduser()
        if not p.is_file() and storage.is_temporary(p):
            # A resume uploaded into the temporary folder is meant to go when
            # the container stops. That is not a mistake to stop the run for.
            cfg.warnings.append(
                "the resume was in the temporary folder and is gone; "
                "upload it again on the Resume page")
            cfg.resume_path = ""
        elif not p.is_file():
            raise ConfigError(
                f"resume.path points at {p}, which is not a file. "
                "Fix the path or clear the setting."
            )
        else:
            cfg.resume_path = str(p)

    for key, names in (("keyless", cfg.sources.keyless), ("disabled", cfg.sources.disabled)):
        for name in names:
            if name not in ALL_SOURCES:
                raise ConfigError(
                    f"sources.{key} has {name!r}. Known sources: "
                    f"{', '.join(ALL_SOURCES)}."
                )

    for i, company in enumerate(cfg.sources.companies):
        if not company.name or not company.platform or not company.token:
            raise ConfigError(
                f"sources.companies[{i}] needs name, platform and token. "
                "Use `jobdork discover <employer>` to find the token; board "
                "tokens rarely match company names."
            )
        if company.platform not in KEYLESS_SOURCES:
            raise ConfigError(
                f"sources.companies[{i}] platform is {company.platform!r}. "
                f"Employer boards: {', '.join(KEYLESS_SOURCES)}."
            )

    # Normalised, not merely validated: 'markdown' and 'md' must not reach the
    # writer as two different strings, or one of them silently writes nothing.
    normalised: list[str] = []
    for fmt in cfg.output.formats:
        canonical = OUTPUT_FORMATS.get(fmt)
        if canonical is None:
            raise ConfigError(
                f"output.formats has {fmt!r}. Accepted: "
                f"{', '.join(sorted(set(OUTPUT_FORMATS.values())))}."
            )
        if canonical not in normalised:
            normalised.append(canonical)
    cfg.output.formats = normalised

    if cfg.fetch.concurrency < 1:
        raise ConfigError("fetch.concurrency must be at least 1")
    if cfg.fetch.concurrency > 64:
        cfg.warnings.append(
            f"fetch.concurrency {cfg.fetch.concurrency} capped to 64. "
            "That limit is about your own sockets, not their servers."
        )
        cfg.fetch.concurrency = 64
    if cfg.fetch.timeout < 1:
        raise ConfigError("fetch.timeout must be at least 1 second")
    if cfg.fetch.retries < 0:
        raise ConfigError("fetch.retries cannot be negative")

    from ..ai.llm import AGENT, AGENTS, PROVIDERS
    if cfg.llm.provider and cfg.llm.provider not in (*PROVIDERS, AGENT):
        raise ConfigError(
            f"llm.provider is {cfg.llm.provider!r}. Accepted: "
            f"{', '.join(PROVIDERS)}, {AGENT}, or empty for off.")
    # A coding agent is a reader or a checker, never both: as both it would
    # mark its own writing. Two different agents may be one each (Claude
    # Code writing, Codex checking); an agent line naming none means any
    # agent, so it leaves no agent for the other list.
    agents = {name: [r.model for r in listed if r.provider == AGENT]
              for name, listed in (("readers", cfg.llm.readers),
                                   ("checkers", cfg.llm.checkers))}
    for model in agents["readers"]:
        for other in agents["checkers"]:
            if not model or not other or model == other:
                who = AGENTS.get(model or other, "any coding agent")
                raise ConfigError(
                    f"{who} is a reader and a checker (llm.readers, llm.checkers); a "
                    "coding agent can be a reader or a checker, not both. Name another "
                    "agent as the checker, or choose a model")
    for name, listed in (("readers", cfg.llm.readers), ("checkers", cfg.llm.checkers)):
        for i, reader in enumerate(listed, 1):
            # A coding agent: on one line of the list at most, naming one of
            # AGENTS or none (any agent).
            if reader.provider == AGENT:
                if sum(r.provider == AGENT for r in listed[:i]) > 1:
                    raise ConfigError(f"llm.{name} entry {i}: a coding agent ({AGENT}) "
                                      "is listed once")
                if reader.model and reader.model not in AGENTS:
                    raise ConfigError(f"llm.{name} entry {i}: coding agent {reader.model!r} "
                                      f"is not one of {', '.join(AGENTS)}, or empty for any")
                continue
            if reader.provider not in PROVIDERS:
                raise ConfigError(f"llm.{name} entry {i} has provider {reader.provider!r}. "
                                  f"Accepted: {', '.join(PROVIDERS)}")
            if reader.ollama_url and not re.match(r"https?://[^\s/]+", reader.ollama_url):
                raise ConfigError(f"llm.{name} entry {i}: ollama_url must be an http(s) address")
            if reader.model and not MODEL_NAME.match(reader.model):
                raise ConfigError(f"llm.{name} entry {i}: {reader.model[:60]!r} is not a model "
                                  "name (letters, digits and . _ : / @ + - only)")
    if not re.match(r"https?://[^\s/]+", cfg.llm.ollama_url):
        raise ConfigError("llm.ollama_url must be an http(s) address")
    if not 1 <= cfg.llm.judge_top <= 500:
        raise ConfigError("llm.judge_top must be between 1 and 500")


# Fields where a classic serif face is the usual choice on a resume (law,
# finance, academia, government); everywhere else a clean sans serif.
SERIF_FIELDS = ("law", "legal", "finance", "financial", "banking", "accounting",
                "academ", "university", "education", "government", "public sector")


def resume_font(cfg) -> str:
    """"sans" or "serif" for the resumes jobdork writes: the one chosen
    (resume.font), else serif when every industry chosen in the search is
    one where serif is the usual choice, else sans. Both are fonts every
    Word and every applicant tracking system has (asked 2026-11-09)."""
    if cfg.resume_font in ("sans", "serif"):
        return cfg.resume_font
    chosen = [i.lower() for i in getattr(getattr(cfg.sources, "directory", None),
                                         "industries", []) or []]
    if chosen and all(any(f in i for f in SERIF_FIELDS) for i in chosen):
        return "serif"
    return "sans"


def _dealbreaker(i: int, entry) -> Dealbreaker:
    """A phrase, `{name, words, hard}`, or `{name, pattern, hard}`.

    A bare phrase ("security clearance") is the whole dealbreaker: its name,
    its words, and whether it hides the post as the catalog has it.
    """
    from ..search import dealbreakers as catalog

    if isinstance(entry, str):
        known = catalog.known(entry)
        return Dealbreaker(name=known.name if known else entry.strip(),
                           words=[entry.strip()], hard=known.hard if known else True)
    if not isinstance(entry, dict):
        raise ConfigError(f"dealbreakers[{i}] must be a phrase, or a mapping with "
                          "name and words (or pattern)")
    words = entry.get("words") or []
    if isinstance(words, str):
        words = words.split(",")
    words = [str(w).strip() for w in words if str(w).strip()]
    name = str(entry.get("name") or (words[0] if words else "") or f"dealbreaker {i}")
    return Dealbreaker(name=name, words=words, pattern=str(entry.get("pattern") or ""),
                       hard=bool(entry.get("hard", True)))


def _readers(ai: dict, name: str = "readers") -> list[Reader]:
    """`llm.readers` (or `llm.checkers`), a list of {provider, model,
    ollama_url}; or, in a config from before there could be several, the one
    `provider` and `model` (`checker_provider` and `checker_model`)."""
    raw = ai.get(name)
    if raw is None:
        prefix = "checker_" if name == "checkers" else ""
        provider = str(ai.get(prefix + "provider") or "").strip().lower()
        return [Reader(provider, str(ai.get(prefix + "model") or "").strip())] if provider else []
    if not isinstance(raw, list):
        raise ConfigError(f"llm.{name} must be a list of {{provider, model}}")
    if len(raw) > MAX_READERS:
        raise ConfigError(f"llm.{name} lists {len(raw)}; at most {MAX_READERS}")
    readers: list[Reader] = []
    for i, entry in enumerate(raw, 1):
        if not isinstance(entry, dict):
            raise ConfigError(f"llm.{name} entry {i} must be a mapping with provider and model")
        reader = Reader(provider=str(entry.get("provider") or "").strip().lower(),
                        model=str(entry.get("model") or "").strip(),
                        ollama_url=str(entry.get("ollama_url") or "").strip().rstrip("/"),
                        ollama_key=bool(entry.get("ollama_key")) and
                        str(entry.get("provider") or "").strip().lower() == "ollama")
        if not reader.provider:
            raise ConfigError(f"llm.{name} entry {i} has no provider")
        if any(r.key() == reader.key() for r in readers):
            raise ConfigError(f"llm.{name} lists {reader.provider} {reader.model or '(no model)'} "
                              "twice; a second one needs another model or provider")
        readers.append(reader)
    return readers


def _directory(raw) -> Directory:
    """`sources.directory`: a mapping, or `false` to switch it off."""
    if raw is None:
        return Directory()
    if isinstance(raw, bool):
        return Directory(enabled=raw)
    if not isinstance(raw, dict):
        raise ConfigError("sources.directory must be a mapping, or false to "
                          "switch the built-in employer boards off")
    return Directory(
        enabled=bool(raw.get("enabled", True)),
        countries=[c.upper() for c in _str_list(raw.get("countries"),
                                                "sources.directory.countries")],
        industries=[i.lower() for i in _str_list(raw.get("industries"),
                                                 "sources.directory.industries")],
        skip=_str_list(raw.get("skip"), "sources.directory.skip"),
    )


def _str_list(value: Any, field_name: str) -> list[str]:
    """Accept a list, or a single string, and reject anything else loudly."""
    if value is None:
        return []
    if isinstance(value, str):
        return [value.strip()] if value.strip() else []
    if isinstance(value, (list, tuple)):
        out = []
        for item in value:
            if item is None:
                continue
            if not isinstance(item, (str, int, float)):
                raise ConfigError(f"{field_name} contains a {type(item).__name__}")
            text = str(item).strip()
            if text:
                out.append(text)
        return out
    raise ConfigError(f"{field_name} must be a list of strings")
