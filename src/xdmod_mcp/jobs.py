"""Finding a user's job in XDMoD's raw Jobs data.

Raw data cannot be filtered by job ID, so a lookup is a bounded search over a time
window, always filtered to the signed-in user's own username on exactly one resource.
A job that is not the user's is therefore never returned: it is simply not found.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Literal

from xdmod_mcp.cache import DiskCache
from xdmod_mcp.catalog import freshness
from xdmod_mcp.client import Client
from xdmod_mcp.config import Site
from xdmod_mcp.identity import Identity
from xdmod_mcp.resources import Resources, user_filters

FIELDS = [
    "Local Job Id", "Resource", "Queue", "Exit State", "Exit Code",
    "Submit Time (Timestamp)", "Start Time (Timestamp)", "End Time (Timestamp)",
    "Cores", "Requested Cores", "Wall Time", "Requested Wall Time",
    "Memory Used", "Requested memory", "Wait Time",
]
# XDMoD labels the three time columns "... (Timestamp)" in its output but rejects that label in `fields`.
REQUEST_FIELDS = [f.removesuffix(" (Timestamp)") for f in FIELDS]
SUBMIT_TOLERANCE_SECONDS = 120
MAX_RECENT_DAYS = 60
_END = "End Time (Timestamp)"


class NoIdentityError(Exception):
    """There is no signed-in user, so no per-user answer can be given."""


@dataclass
class JobAnswer:
    state: Literal["found", "not_loaded_yet", "not_found"]
    job: dict | None
    fresh_through: date | None
    note: str = ""


def normalize_job_id(job_id: str) -> tuple[str, str | None] | None:
    m = re.fullmatch(r"(\d+)(?:_(\d+)|\[(\d+)\]|\+\d+)?", job_id.strip())
    if not m:
        return None
    return m.group(1), m.group(2) or m.group(3)


def _utc(moment: datetime) -> datetime:
    return moment.replace(tzinfo=timezone.utc) if moment.tzinfo is None else moment.astimezone(timezone.utc)


def job_window(
    submitted_at: datetime | None, started_at: datetime | None, wallclock_seconds: int | None,
    today: date, default_days: int,
) -> tuple[date, date]:
    for label, moment in (("submit", submitted_at), ("start", started_at)):
        if moment is not None and _utc(moment).date() > today:
            raise ValueError(f"the job's {label} time {_utc(moment).date()} is in the future")
    if started_at is not None and wallclock_seconds is not None:
        end = (_utc(started_at) + timedelta(seconds=wallclock_seconds)).date()
    else:
        end = today
    end = min(end, today)
    start = _utc(submitted_at).date() if submitted_at is not None else end - timedelta(days=default_days)
    if start > end:
        raise ValueError(f"the job's start {start} is after its end {end}")
    return start - timedelta(days=1), min(end + timedelta(days=1), today)


def _selected(row: dict) -> dict:
    return {f: row[f] for f in FIELDS if f in row}


def _seconds(value) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def find_job(
    client: Client, resources: Resources, identity: Identity, cluster: str, job_id: str,
    submitted_at: datetime | None, started_at: datetime | None, wallclock_seconds: int | None,
    today: date, site: Site, cache: DiskCache,
) -> JobAnswer:
    username = identity.username()
    if not username:
        raise NoIdentityError(identity.reason())
    resource_id = resources.resource_id(cluster)
    fresh = freshness(client, cache, resource_id, today)

    wanted = normalize_job_id(job_id)
    if wanted is None:
        return JobAnswer("not_found", None, fresh, "the job ID format is not recognized; use digits, optionally 12345_7 or 12345[7]")

    start, end = job_window(submitted_at, started_at, wallclock_seconds, today, site.job_window_days)
    notes = []
    if submitted_at is None or started_at is None or wallclock_seconds is None:
        notes.append(f"the search window ({start} to {end}) is a default because the job's times were not all given")
    rows, capped = client.raw("Jobs", start, end, user_filters(username, resource_id), REQUEST_FIELDS, site.max_raw_rows)

    if capped:
        notes.append(f"the search stopped at {site.max_raw_rows} rows, so the job may be beyond them")

    submit = _utc(submitted_at).timestamp() if submitted_at is not None else None
    matches = []
    for row in rows:
        if normalize_job_id(str(row.get("Local Job Id", ""))) != wanted:
            continue
        if submit is not None:
            row_submit = _seconds(row.get("Submit Time (Timestamp)"))
            if row_submit is None or abs(row_submit - submit) > SUBMIT_TOLERANCE_SECONDS:
                continue
        matches.append(row)
    if matches:
        chosen = max(matches, key=lambda r: _seconds(r.get(_END)) or 0)
        if len(matches) > 1:
            notes.append(f"{len(matches)} jobs with that ID were found in the window; showing the one with the latest end time")
        return JobAnswer("found", _selected(chosen), fresh, "; ".join(notes))

    if fresh is None:
        notes.append("the last day with loaded data is unknown, so the job may not be loaded yet")
        return JobAnswer("not_loaded_yet", None, fresh, "; ".join(notes))
    if started_at is not None and wallclock_seconds is not None:
        job_end = (_utc(started_at) + timedelta(seconds=wallclock_seconds)).date()
        if job_end > fresh:
            return JobAnswer("not_loaded_yet", None, fresh, "; ".join(notes))
    else:
        notes.append(f"jobs ending after {fresh} may not be loaded yet")
    return JobAnswer("not_found", None, fresh, "; ".join(notes))


def recent_jobs(
    client: Client, resources: Resources, identity: Identity, cluster: str, days: int,
    today: date, site: Site, cache: DiskCache,
) -> tuple[list[dict], date | None, str]:
    username = identity.username()
    if not username:
        raise NoIdentityError(identity.reason())
    resource_id = resources.resource_id(cluster)
    notes = []
    if not 1 <= days <= MAX_RECENT_DAYS:
        days = min(max(days, 1), MAX_RECENT_DAYS)
        notes.append(f"days must be from 1 to {MAX_RECENT_DAYS}; used {days}")
    fresh = freshness(client, cache, resource_id, today)
    rows, capped = client.raw(
        "Jobs", today - timedelta(days=days), today, user_filters(username, resource_id), REQUEST_FIELDS, site.max_raw_rows,
    )
    if capped:
        notes.append(f"the search stopped at {site.max_raw_rows} rows, so older jobs may be missing")
    jobs = sorted((_selected(r) for r in rows), key=lambda r: _seconds(r.get(_END)) or 0, reverse=True)
    return jobs, fresh, "; ".join(notes)
