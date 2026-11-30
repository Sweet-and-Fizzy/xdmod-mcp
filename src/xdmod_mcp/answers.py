"""The structured results the tools return, one model per answer.

Each model is the tool's output schema. The readable text the model sees first is
written from the same instance, so the two never disagree.
"""

from __future__ import annotations

import re
from datetime import date, datetime, timezone
from typing import Literal

from pydantic import BaseModel, Field

# XDMoD reports "Memory Used" in kilobytes and "Requested memory" in bytes or as a string such as 256M; both are given here in bytes.
_KB = 1024


class Freshness(BaseModel):
    resource: str = Field(description="The XDMoD resource (cluster or partition) the date is for.")
    through: date | None = Field(description="The last day with loaded data, or null when it is unknown.")


def _number(value) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(str(value).replace(",", ""))
    except ValueError:
        return None


def _non_negative(value) -> float | None:
    n = _number(value)
    return None if n is None or n < 0 else n


def _int(value) -> int | None:
    """A count, size or duration; XDMoD writes -1 where the scheduler did not report one."""
    n = _number(value)
    return None if n is None or n < 0 else int(n)


_MEMORY_UNITS = {"": 1, "K": 1024, "M": 1024 ** 2, "G": 1024 ** 3, "T": 1024 ** 4}


def _bytes(value) -> int | None:
    """A memory request: plain bytes, or the scheduler's own string such as 256M or 1G (binary units)."""
    if isinstance(value, str):
        m = re.fullmatch(r"\s*([\d.]+)\s*([KMGT]?)(?:i?B)?\s*", value.strip(), re.IGNORECASE)
        if m:
            try:
                return int(float(m.group(1)) * _MEMORY_UNITS[m.group(2).upper()])
            except ValueError:
                return None
    return _int(value)


def _cpu_scale(row: dict) -> float | None:
    """What one unit of this row's CPU values is worth as a fraction: 1 when they are fractions, 0.01
    when they are percents, decided by what CPU User, System and Idle (those present) add up to.
    None when they add up to neither, so the row's CPU values are not trusted."""
    parts = [n for key in ("CPU User", "CPU System", "CPU Idle") if (n := _non_negative(row.get(key))) is not None]
    total = sum(parts)
    if parts and 0.9 <= total <= 1.1:
        return 1.0
    if parts and 90 <= total <= 110:
        return 0.01
    return None


def _scaled(value, scale: float | None) -> float | None:
    n = _non_negative(value)
    return None if n is None or scale is None else n * scale


def _gpu(value, cpu_scale: float | None) -> float | None:
    """XDMoD gives GPU use units of percent, so a value above 1 is a percent; a value of 1 or less is a
    percent too on a row whose CPU values are percents, and otherwise a fraction."""
    n = _non_negative(value)
    if n is None:
        return None
    return n / 100 if n > 1 or cpu_scale == 0.01 else n


def _moment(value) -> datetime | None:
    n = _int(value)
    return None if n is None or n <= 0 else datetime.fromtimestamp(n, timezone.utc)


def _text(value) -> str | None:
    return None if value is None or value == "" else str(value)


class JobPerformance(BaseModel):
    """What XDMoD measured over one job's run. A value XDMoD left empty is null, never 0."""

    application: str | None = Field(description="The application XDMoD recognized, or null when it did not.")
    cpu_user: float | None = Field(description="Share of CPU time in user mode, a fraction from 0 to 1.")
    cpu_system: float | None = Field(description="Share of CPU time spent in the system, a fraction from 0 to 1.")
    cpu_idle: float | None = Field(description="Share of CPU time spent idle, a fraction from 0 to 1.")
    cpu_user_cov: float | None = Field(description="Coefficient of variation of CPU use over the run.")
    peak_memory_of_node: float | None = Field(
        description="Peak memory used as a fraction of the node's memory. XDMoD measures it against the node, "
                    "not against what the job requested.")
    memory_used_per_core: int | None = Field(description="Memory used per core in bytes.")
    gpu_utilization: float | None = Field(description="Share of GPU time in use, a fraction from 0 to 1.")

    @classmethod
    def from_row(cls, row: dict) -> JobPerformance:
        """A summary from one row of XDMoD's SUPREMM raw data, where every value is a string or null."""
        app = _text(row.get("Application"))
        scale = _cpu_scale(row)
        return cls(
            application=None if app in (None, "NA") else app,
            cpu_user=_scaled(row.get("CPU User"), scale),
            cpu_system=_scaled(row.get("CPU System"), scale),
            cpu_idle=_scaled(row.get("CPU Idle"), scale),
            cpu_user_cov=_non_negative(row.get("CPU User cov")),
            peak_memory_of_node=_non_negative(row.get("Peak Memory Usage Ratio")),
            memory_used_per_core=_int(row.get("Memory Used")),
            gpu_utilization=_gpu(row.get("Average GPU utilization"), scale),
        )


class Job(BaseModel):
    job_id: str = Field(description="The scheduler's job ID, with any array index, such as 2309600[3].")
    resource: str | None = Field(description="The XDMoD resource the job ran on.")
    queue: str | None
    exit_state: str | None = Field(description="How the job ended as the scheduler reports it, such as COMPLETED or TIMEOUT.")
    exit_code: str | None
    submitted: datetime | None = Field(description="Submit time in UTC.")
    started: datetime | None = Field(description="Start time in UTC.")
    ended: datetime | None = Field(description="End time in UTC.")
    cores: int | None
    requested_cores: int | None
    wall_seconds: int | None = Field(description="Run time in seconds.")
    requested_wall_seconds: int | None = Field(description="Requested time limit in seconds.")
    memory_used: int | None = Field(description="Memory used in bytes, as the scheduler reports it.")
    requested_memory: int | None = Field(description="Memory requested in bytes.")
    wait_seconds: int | None = Field(description="Time in the queue in seconds.")
    performance: JobPerformance | None = Field(
        default=None, description="What XDMoD measured over the run, when it has a summary for this job.")
    performance_state: Literal["summarized", "none", "unread", "not_available"] = Field(
        default="not_available",
        description="summarized when performance is given; none when this site has job performance data but "
                    "no summary for this job; unread when the summaries could not be read in full, so this job's "
                    "summary is unknown; not_available when the site has no job performance data.")

    @classmethod
    def from_row(cls, row: dict) -> Job:
        """A job from one row of XDMoD raw data, where every value is a string."""
        used_kb = _int(row.get("Memory Used"))
        return cls(
            job_id=str(row.get("Local Job Id", "")),
            resource=_text(row.get("Resource")),
            queue=_text(row.get("Queue")),
            exit_state=_text(row.get("Exit State")),
            exit_code=_text(row.get("Exit Code")),
            submitted=_moment(row.get("Submit Time (Timestamp)")),
            started=_moment(row.get("Start Time (Timestamp)")),
            ended=_moment(row.get("End Time (Timestamp)")),
            cores=_int(row.get("Cores")),
            requested_cores=_int(row.get("Requested Cores")),
            wall_seconds=_int(row.get("Wall Time")),
            requested_wall_seconds=_int(row.get("Requested Wall Time")),
            memory_used=None if used_kb is None else used_kb * _KB,
            requested_memory=_bytes(row.get("Requested memory")),
            wait_seconds=_int(row.get("Wait Time")),
        )


class JobAnswer(BaseModel):
    state: Literal["found", "not_loaded_yet", "not_found"] = Field(
        description="found; not_loaded_yet when the job likely ended after XDMoD's last load; not_found otherwise."
    )
    job: Job | None
    freshness: list[Freshness]
    note: str = ""


class RecentJobs(BaseModel):
    jobs: list[Job] = Field(description="Newest first.")
    truncated: bool = Field(description="True when more jobs matched than are listed.")
    freshness: list[Freshness]
    note: str = ""


class UsageRow(BaseModel):
    cluster: str | None = Field(description="The cluster the row is for, in my_usage; null in site_usage.")
    group: str | None = Field(description="The group-by value, such as a queue name; null when grouped by none.")
    period: str | None = Field(
        default=None,
        description="The first day of the period the value is for, in an answer by day, week or month; "
                    "null for the value over the whole range.",
    )
    value: float | None
    label: str = Field(description="How the row is labeled in the text answer.")


class Usage(BaseModel):
    statistic: str = Field(description="The statistic ID the values are for.")
    rows: list[UsageRow]
    truncated: bool = Field(description="True when more rows matched than are listed.")
    freshness: list[Freshness]
    chart_link: str | None = Field(description="A link to the same chart in the XDMoD web interface, when one exists.")
    note: str = ""
    chart: dict | None = Field(
        default=None,
        description="A chart of the same rows, as an xdmod-charts ChartPayload version 1; absent when there is "
                    "nothing worth drawing, such as a single value.",
    )


class Statistic(BaseModel):
    id: str
    label: str
    description: str | None = None


class GroupBy(BaseModel):
    id: str
    label: str


class RealmInfo(BaseModel):
    id: str
    name: str
    description: str | None = None
    statistics: list[Statistic]
    group_bys: list[GroupBy]


class Cluster(BaseModel):
    name: str = Field(description="The cluster name the job and usage tools take.")
    resource: str = Field(description="The XDMoD resource it maps to.")


class Performance(BaseModel):
    available: bool = Field(description="Whether this XDMoD has job performance data, such as CPU and memory use.")
    statistics: dict[str, str | None] = Field(
        description="Each plain role, such as cpu_idle or peak_memory, mapped to this XDMoD's statistic ID, "
                    "or null when this XDMoD has none."
    )
    note: str = ""


class Catalog(BaseModel):
    realms: list[RealmInfo]
    source: Literal["xdmod", "built-in"] = Field(
        description="xdmod when the list came from the site's XDMoD; built-in when it is the package's own list."
    )
    clusters: list[Cluster]
    freshness: list[Freshness]
    per_user: bool = Field(description="Whether find_my_job, my_recent_jobs and my_usage are available.")
    per_user_reason: str | None = Field(description="Why the per-user tools are off, when they are.")
    performance: Performance
    note: str = ""
