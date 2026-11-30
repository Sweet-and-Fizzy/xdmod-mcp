"""Finding a user's job in XDMoD's raw Jobs data.

Raw data cannot be filtered by job ID, so a lookup is a bounded search over a time
window, always filtered to the signed-in user's own username on exactly one resource.
A job that is not the user's is therefore never returned: it is simply not found.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Literal

from xdmod_mcp.cache import DiskCache
from xdmod_mcp.answers import Job, JobPerformance
from xdmod_mcp.catalog import Catalog, freshness
from xdmod_mcp.client import Client, XdmodError
from xdmod_mcp.config import MAX_JOB_WINDOW_DAYS as MAX_WINDOW_DAYS, Site
from xdmod_mcp.identity import Identity
from xdmod_mcp.performance import has_performance, summaries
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


# Told the rows read so far and the days being searched, from the thread doing the search.
OnRows = Callable[[int, date, date], None]


def _raw_callbacks(on_rows: OnRows | None, should_stop: Callable[[], bool] | None, start: date, end: date) -> dict:
    return {"on_row": (lambda n: on_rows(n, start, end)) if on_rows else None, "should_stop": should_stop}


class NoIdentityError(Exception):
    """There is no signed-in user, so no per-user answer can be given."""


@dataclass
class JobAnswer:
    state: Literal["found", "not_loaded_yet", "not_found"]
    job: Job | None
    fresh_through: date | None
    note: str = ""
    # The days searched, when they were a default because the job's times were not all given.
    default_window: tuple[date, date] | None = None


def normalize_job_id(job_id: str) -> tuple[str, str | None] | None:
    m = re.fullmatch(r"(\d+)(?:_(\d+)|\[(\d+)\]|\+\d+)?", job_id.strip())
    if not m:
        return None
    return m.group(1), m.group(2) or m.group(3)


def _local(moment: datetime | date) -> datetime:
    """Local time: a naive time is read in the process's time zone (the host that launches
    the server sets TZ to the user's zone) and an aware one is converted to it. A plain date
    is local midnight."""
    if not isinstance(moment, datetime):
        moment = datetime.combine(moment, time())
    return moment.astimezone()


def _has_time(moment: datetime | date | None) -> bool:
    return isinstance(moment, datetime)


def job_window(
    submitted_at: datetime | date | None, started_at: datetime | date | None, wallclock_seconds: int | None,
    today: date, default_days: int,
) -> tuple[date, date, str]:
    """The days to search and a note, empty unless the window was cut to MAX_WINDOW_DAYS from
    the submit (or start) day."""
    for label, moment in (("submit", submitted_at), ("start", started_at)):
        # One day of slack covers a model whose idea of today is a day ahead of the user's.
        if moment is not None and _local(moment).date() > today + timedelta(days=1):
            raise ValueError(f"the job's {label} time {_local(moment).date()} is in the future")
    if started_at is not None and wallclock_seconds is not None:
        end = (_local(started_at) + timedelta(seconds=wallclock_seconds)).date()
    else:
        end = today
    end = min(end, today)
    anchor_moment = submitted_at if submitted_at is not None else started_at
    if anchor_moment is None:
        start = end - timedelta(days=default_days)
        return start - timedelta(days=1), min(end + timedelta(days=1), today), ""
    start = min(_local(anchor_moment).date(), today)
    if start > end:
        raise ValueError(f"the job's start {start} is after its end {end}")
    padded = min(end + timedelta(days=1), today)
    limit = start + timedelta(days=MAX_WINDOW_DAYS)
    if padded <= limit:
        return start - timedelta(days=1), padded, ""
    note = f"the search was cut to {MAX_WINDOW_DAYS} days from {start}, so a job that ended later is not covered"
    return start - timedelta(days=1), limit, note


def _selected(row: dict) -> dict:
    return {f: row[f] for f in FIELDS if f in row}


def _seconds(value) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def attach(jobs: list[Job], rows: list[dict], capped: bool = False) -> None:
    """Set each job's performance from the summary row with its ID that ended at the same time.
    Job IDs are reused, so a summary of the same ID from another run is not attached. When the read
    was cut short, a job without a row is "unread": its summary may be in the rows that were left out."""
    by_id: dict[tuple[str, str | None], list[tuple[int, dict]]] = {}
    for row in rows:
        key, end = normalize_job_id(str(row.get("Local Job Id", ""))), _seconds(row.get(_END))
        if key is not None and end is not None:
            by_id.setdefault(key, []).append((end, row))
    for job in jobs:
        key = normalize_job_id(job.job_id)
        ended = job.ended.timestamp() if job.ended else None
        close = [(abs(end - ended), row) for end, row in by_id.get(key, []) if ended is not None
                 and abs(end - ended) <= SUBMIT_TOLERANCE_SECONDS] if key else []
        if close:
            job.performance = JobPerformance.from_row(min(close, key=lambda c: c[0])[1])
            job.performance_state = "summarized"
        else:
            job.performance, job.performance_state = None, "unread" if capped else "none"


def attach_performance(
    jobs: list[Job], client: Client, username: str, resource_id: str, start: date, end: date, site: Site,
    **callbacks,
) -> str:
    """Attach each job's summary; a read that fails or is cut short leaves the jobs unread, and the
    returned note says so. The job answer itself does not depend on the summaries."""
    try:
        rows, capped = summaries(client, username, resource_id, start, end, site.max_raw_rows, **callbacks)
    except XdmodError:
        for job in jobs:
            job.performance, job.performance_state = None, "unread"
        return "XDMoD's performance summaries could not be read"
    attach(jobs, rows, capped)
    return f"the performance read stopped at {site.max_raw_rows} rows, so some jobs' summaries may be missing" if capped else ""


def find_job(
    client: Client, resources: Resources, identity: Identity, cluster: str, job_id: str,
    submitted_at: datetime | date | None, started_at: datetime | date | None, wallclock_seconds: int | None,
    today: date, site: Site, cache: DiskCache, catalog: Catalog,
    on_rows: OnRows | None = None, should_stop: Callable[[], bool] | None = None,
) -> JobAnswer:
    username = identity.username()
    if not username:
        raise NoIdentityError(identity.reason())
    resource_id = resources.resource_id(cluster)
    fresh = freshness(client, cache, resource_id, today)

    wanted = normalize_job_id(job_id)
    if wanted is None:
        return JobAnswer("not_found", None, fresh, "the job ID format is not recognized; use digits, optionally 12345_7 or 12345[7]")

    start, end, capped_note = job_window(submitted_at, started_at, wallclock_seconds, today, site.job_window_days)
    notes = [capped_note] if capped_note else []
    default_window = None
    if submitted_at is None or started_at is None or wallclock_seconds is None:
        default_window = (start, end)
        notes.append(f"the search window ({start} to {end}) is a default because the job's times were not all given")
    rows, capped = client.raw(
        "Jobs", start, end, user_filters(username, resource_id), REQUEST_FIELDS, site.max_raw_rows,
        **_raw_callbacks(on_rows, should_stop, start, end),
    )

    if capped:
        notes.append(f"the search stopped at {site.max_raw_rows} rows, so the job may be beyond them")

    # The submit time only chooses among several jobs with this ID; it never rules out the
    # only one. A date without a time of day is used just to place the window.
    candidates = [r for r in rows if normalize_job_id(str(r.get("Local Job Id", ""))) == wanted]
    matches = candidates
    if _has_time(submitted_at) and len(candidates) > 1:
        submit = _local(submitted_at).timestamp()
        close = [
            r for r in candidates
            if (s := _seconds(r.get("Submit Time (Timestamp)"))) is not None and abs(s - submit) <= SUBMIT_TOLERANCE_SECONDS
        ]
        if close:
            matches = close
        else:
            notes.append("none of the jobs with that ID was submitted at the submit time given")
    elif _has_time(submitted_at) and candidates:
        s = _seconds(candidates[0].get("Submit Time (Timestamp)"))
        if s is None or abs(s - _local(submitted_at).timestamp()) > SUBMIT_TOLERANCE_SECONDS:
            notes.append("the job's submit time differs from the submit time given")
    if matches:
        chosen = max(matches, key=lambda r: _seconds(r.get(_END)) or 0)
        if len(matches) > 1:
            notes.append(f"{len(matches)} jobs with that ID were found in the window; showing the one with the latest end time")
        job = Job.from_row(_selected(chosen))
        if has_performance(catalog):
            if note := attach_performance([job], client, username, resource_id, start, end, site,
                                          **_raw_callbacks(on_rows, should_stop, start, end)):
                notes.append(note)
        return JobAnswer("found", job, fresh, "; ".join(notes))

    if fresh is None:
        notes.append("the last day with loaded data is unknown, so the job may not be loaded yet")
        return JobAnswer("not_loaded_yet", None, fresh, "; ".join(notes), default_window)
    if started_at is not None and wallclock_seconds is not None:
        job_end = (_local(started_at) + timedelta(seconds=wallclock_seconds)).date()
        if job_end > fresh:
            return JobAnswer("not_loaded_yet", None, fresh, "; ".join(notes), default_window)
    else:
        notes.append(f"jobs ending after {fresh} may not be loaded yet")
    return JobAnswer("not_found", None, fresh, "; ".join(notes), default_window)


def recent_jobs(
    client: Client, resources: Resources, identity: Identity, cluster: str, days: int,
    today: date, site: Site, cache: DiskCache, catalog: Catalog,
    on_rows: OnRows | None = None, should_stop: Callable[[], bool] | None = None,
) -> tuple[list[Job], date | None, str]:
    username = identity.username()
    if not username:
        raise NoIdentityError(identity.reason())
    resource_id = resources.resource_id(cluster)
    notes = []
    if not 1 <= days <= MAX_RECENT_DAYS:
        days = min(max(days, 1), MAX_RECENT_DAYS)
        notes.append(f"days must be from 1 to {MAX_RECENT_DAYS}; used {days}")
    fresh = freshness(client, cache, resource_id, today)
    start = today - timedelta(days=days)
    rows, capped = client.raw(
        "Jobs", start, today, user_filters(username, resource_id), REQUEST_FIELDS, site.max_raw_rows,
        **_raw_callbacks(on_rows, should_stop, start, today),
    )
    if capped:
        notes.append(f"the search stopped at {site.max_raw_rows} rows, so older jobs may be missing")
    # XDMoD selects jobs by the day they ended; a day's slack keeps a time-zone difference from dropping any.
    since = datetime.combine(today - timedelta(days=days + 1), time()).timestamp()
    rows = [r for r in rows if (_seconds(r.get(_END)) or since) >= since]
    rows = sorted((_selected(r) for r in rows), key=lambda r: _seconds(r.get(_END)) or 0, reverse=True)
    jobs = [Job.from_row(r) for r in rows]
    if jobs and has_performance(catalog):
        if note := attach_performance(jobs, client, username, resource_id, start, today, site,
                                      **_raw_callbacks(on_rows, should_stop, start, today)):
            notes.append(note)
    return jobs, fresh, "; ".join(notes)
