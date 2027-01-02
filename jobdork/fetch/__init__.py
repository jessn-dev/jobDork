"""
jobdork.fetch
=============
Adapters that turn one board's API into a list of `store.Role`.

Every adapter is a callable with the same shape:

    fetch(fetcher, cfg, **kwargs) -> SourceResult

and returns roles plus an honest account of what happened. That second part is
not decoration. Several of these APIs answer HTTP 200 with an empty array both
for a board that does not exist and for one that is rate-limiting you, so an
adapter that returned a bare list would be reporting "no jobs here" for
"they stopped talking to me". `SourceResult.suspect` is how a source says it
does not know.

Registered but keyless-dormant sources (USAJOBS, Adzuna) are listed here all
the same. They report that they have no credential rather than disappearing,
because a source that silently does not run looks exactly like a source that
found nothing.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, timezone

from ..db.store import Role

log = logging.getLogger("jobdork.fetch")

# What a keyed source answers to a key or email it does not accept. Both
# USAJOBS and Adzuna say 401; 403 is the same refusal from a proxy in front.
REFUSED = (401, 403)


def key_verdict(name: str, resp) -> tuple[str, str]:
    """("ok" | "refused" | "unknown", what to tell the person) for one
    request made with a key that is being tried."""
    if resp.ok:
        return "ok", ""
    if resp.status in REFUSED:
        return "refused", f"{name} refused this key (HTTP {resp.status})"
    return "unknown", (f"{name} could not be asked whether the key works "
                       f"({resp.error or resp.status})")


@dataclass
class SourceResult:
    """What one source did. Never just a list of roles."""

    source: str
    roles: list[Role] = field(default_factory=list)
    requests_made: int = 0
    skipped: str = ""            # why it did not run at all
    errors: list[str] = field(default_factory=list)
    suspect: bool = False        # answered, but the answer is not trustworthy
    # Read to the end, not stopped at a page limit: only then does a job's
    # absence from an employer's board say anything (search/ownboard.py).
    complete: bool = True

    @property
    def ran(self) -> bool:
        return not self.skipped

    def summary(self) -> str:
        if self.skipped:
            return f"{self.source}: skipped ({self.skipped})"
        parts = [f"{self.source}: {len(self.roles)} roles"]
        if self.requests_made:
            parts.append(f"{self.requests_made} requests")
        if self.suspect:
            parts.append("SUSPECT: answered empty where it usually does not")
        if self.errors:
            parts.append(f"{len(self.errors)} errors")
        return ", ".join(parts)


# Populated by the adapter modules at import time.
REGISTRY: dict[str, Callable] = {}


def register(name: str):
    def wrap(fn: Callable) -> Callable:
        REGISTRY[name] = fn
        return fn
    return wrap


def get(name: str) -> Callable | None:
    return REGISTRY.get(name)


# ── small readers the boards share ────────────────────────────────────────────

def number(value) -> float | None:
    """A board's number (a salary, say), or None. "nan" and "inf" parse as
    floats but are not amounts: a NaN salary failed every comparison with
    your pay floor and printed as "nan" (code scan #16, 2026-11-06)."""
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None


def day_from_epoch(seconds) -> date | None:
    """The UTC day of a Unix timestamp, or None when it is not one."""
    try:
        return datetime.fromtimestamp(int(seconds), timezone.utc).date()
    except (TypeError, ValueError, OverflowError, OSError):
        return None


# Import for side effects: each module registers itself.
from . import (  # noqa: E402,F401
    adzuna,
    arbeitnow,
    arbeitsagentur,
    ashby,
    breezy,
    devitjobs,
    dynamitejobs,
    eightfold,
    fourdayweek,
    greenhouse,
    himalayas,
    jobicy,
    kalibrr,
    lever,
    oracle,
    remotefirstjobs,
    remotejobs,
    remoteok,
    remotive,
    site,
    smartrecruiters,
    taleo,
    usajobs,
    weworkremotely,
    workable,
    workday,
    workingnomads,
)

__all__ = ["REGISTRY", "Role", "SourceResult", "get", "register"]
