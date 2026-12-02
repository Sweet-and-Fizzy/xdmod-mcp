"""The MCP server: the boundary the model sees.

Per-user tools exist only when there is an identity, and no tool takes a username:
who the user is comes from the Identity, never from the model. Every data answer
says how recent its data is. Expected errors come back as tool errors with their
message; anything unexpected is left to surface as one.

Each answer is readable text first, with the same result as structured content that
matches the tool's output schema (the models in answers.py). Arguments are checked
against a strict schema, and a rejected one is explained with a value that would work.

Tools are async, and every tool's blocking work runs in a worker thread so it never holds
up the event loop. A raw-data search reports progress while it reads, when the client asked
for progress, and stops reading when the client cancels the call.

Calls therefore run in parallel threads, and a cancelled call's thread is abandoned rather
than stopped: for describe_xdmod, site_usage and my_usage its HTTP requests and cache writes
keep running in the background. Everything tools share (the Client and its httpx.Client, the
public client, the DiskCache, the Resources lookup) must stay thread-safe.
"""

import functools
import json
import logging
import threading
from datetime import date, datetime
from typing import Annotated, Any, Callable, Literal, TypeVar

import anyio
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError, UnexpectedToolError
from mcp.server.mcpserver.tools import Tool
from mcp_types import CallToolResult, TextContent, ToolAnnotations
from pydantic import BeforeValidator, ConfigDict, Field, ValidationError

from xdmod_mcp import __version__, answers, charts
from xdmod_mcp.answers import Freshness, Job, RecentJobs, Usage, UsageRow
from xdmod_mcp.cache import DiskCache
from xdmod_mcp.catalog import Catalog, freshness, load_catalog
from xdmod_mcp.client import Client, XdmodError
from xdmod_mcp.config import ConfigError, Site
from xdmod_mcp.identity import Identity
from xdmod_mcp.jobs import MAX_RECENT_DAYS, NoIdentityError, find_job, recent_jobs
from xdmod_mcp.performance import has_performance, resolve_statistic, role_statistics
from xdmod_mcp.names import Ambiguous, NoMatch
from xdmod_mcp.resources import Resources, UnknownCluster
from xdmod_mcp.chart_input import MAX_SERIES
from xdmod_mcp.usage import MAX_PERIODS, MAX_USAGE_ROWS, PERSON_DIMENSIONS, UsageAnswer, my_usage, site_usage

log = logging.getLogger("xdmod_mcp.server")

MAX_JOBS = 50
# 25,000 tokens at about four characters a token.
MAX_TEXT_CHARS = 100_000
DATE_PATTERN = r"^\d{4}-\d{2}-\d{2}$"
PROGRESS_INTERVAL = 1.0

_EXPECTED = (XdmodError, NoIdentityError, UnknownCluster, Ambiguous, NoMatch, ValueError, ConfigError)

Format = Annotated[
    Literal["concise", "detailed"],
    Field(description="concise (the default) gives the answer in a few lines; detailed lists every field and "
                      "adds the full result as JSON."),
]


def _tool_errors(fn):
    """Turn the expected errors into tool errors carrying their message."""

    @functools.wraps(fn)
    async def wrapper(*args, **kwargs):
        try:
            return await fn(*args, **kwargs)
        except _EXPECTED as e:
            raise ToolError(str(e)) from None

    return wrapper


# -- work in a worker thread -------------------------------------------------------

T = TypeVar("T")


class Search:
    """What a tool's worker thread shares with its request: how far a raw-data read has got,
    and whether the request was cancelled. The thread writes `read`; the event loop reads it."""

    def __init__(self) -> None:
        self.read: tuple[int, date, date] | None = None
        self._stop = threading.Event()

    def on_rows(self, rows: int, start: date, end: date) -> None:
        self.read = (rows, start, end)

    def should_stop(self) -> bool:
        return self._stop.is_set()

    def stop(self) -> None:
        self._stop.set()


async def _report_progress(ctx: Context, search: Search) -> None:
    """Report rows read at most once a second, and only when the count has grown. Without a
    progress token from the client, the SDK sends nothing."""
    reported = 0
    while True:
        await anyio.sleep(PROGRESS_INTERVAL)
        if search.read is None or search.read[0] <= reported:
            continue
        reported, start, end = search.read
        try:
            await ctx.report_progress(reported, None, f"read {reported:,} of your jobs from XDMoD, "
                                                      f"searching {start} to {end}")
        except Exception:
            log.debug("progress could not be sent; not reporting more for this call")
            return


async def _in_thread(ctx: Context, work: Callable[[Search], T]) -> T:
    """Run blocking work in a worker thread, reporting its progress.

    The SDK cancels a cancelled call's handler through its anyio cancel scope. A worker thread
    cannot be interrupted, so the call is abandoned at once (nothing is sent for it) and the
    Search is stopped, which a raw-data read notices before it sends its query or before its
    next line, closing its stream. The abandoned call frees its thread-limiter slot at once,
    but its thread stays busy until it notices the stop or its current HTTP request ends: a read
    blocked waiting for XDMoD's next line holds a thread and a connection until that line
    arrives or the 120-second read timeout fires.
    """
    search = Search()
    failure: Exception | None = None
    try:
        async with anyio.create_task_group() as tg:
            tg.start_soon(_report_progress, ctx, search)
            try:
                return await anyio.to_thread.run_sync(work, search, abandon_on_cancel=True)
            except Exception as e:
                # Raised after the task group, which would otherwise wrap it in an ExceptionGroup.
                failure = e
            finally:
                tg.cancel_scope.cancel()
    finally:
        search.stop()
    raise failure


# -- strict inputs ---------------------------------------------------------------

def _enum(schema: Any) -> list | None:
    """The allowed values anywhere in a property's schema (inside anyOf or items too)."""
    if isinstance(schema, dict):
        if "enum" in schema:
            return schema["enum"]
        for value in schema.values():
            if (found := _enum(value)) is not None:
                return found
    elif isinstance(schema, list):
        for value in schema:
            if (found := _enum(value)) is not None:
                return found
    return None


def _shown(value: Any) -> str:
    text = json.dumps(value) if not isinstance(value, str) else repr(value)
    return text if len(text) <= 60 else text[:57] + "..."


def _name_list(value: Any) -> Any:
    """A string stands for a list: a JSON list ('["hpc"]') is that list, a comma-separated string is its names,
    any other string is one name.
    Anything else goes on to validation unchanged."""
    if not isinstance(value, str):
        return value
    try:
        parsed = json.loads(value)
    except ValueError:
        return [name.strip() for name in value.split(",") if name.strip()] or [value]
    if isinstance(parsed, str):
        return [parsed]
    return parsed if isinstance(parsed, list) else [value]


def _allow_name_string(names: list[str]) -> Callable[[dict], None]:
    """Publish a plain string beside the array of names. The validator turns the string into a list and
    each name is then checked against the enum, so the schema stays loose only where the client cannot parse."""
    listed = ", ".join(names)

    def add(schema: dict) -> None:
        schema["anyOf"].insert(1, {"type": "string", "description":
                                   f"one of: {listed}; or several separated by commas, or a JSON list of them"})
    return add


class StrictTool(Tool):
    """A tool that rejects unknown arguments and explains a rejected one in words the model can act on."""

    @classmethod
    def strict(cls, fn: Callable, **kwargs) -> "StrictTool":
        tool = cls.from_function(fn, structured_output=True, **kwargs)
        loose = tool.fn_metadata.arg_model
        tool.fn_metadata.arg_model = type(loose.__name__, (loose,), {"model_config": ConfigDict(extra="forbid")})
        tool.parameters = tool.fn_metadata.arg_model.model_json_schema(by_alias=True)
        return tool

    async def run(self, arguments, context, convert_result: bool = False):
        try:
            return await super().run(arguments, context, convert_result)
        except ToolError as e:
            if isinstance(e, UnexpectedToolError) or not isinstance(e.__cause__, ValidationError):
                raise
            # The cause stays a ValidationError, so the server logs field names only.
            raise ToolError(self._explain(e.__cause__)) from e.__cause__

    def _explain(self, error: ValidationError) -> str:
        props = self.parameters.get("properties", {})
        problems = []
        for err in error.errors():
            field = str(err["loc"][0]) if err["loc"] else "arguments"
            path = ".".join(str(p) for p in err["loc"]) or field
            prop = props.get(field, {})
            if err["type"] == "extra_forbidden":
                problems.append(f"`{field}` is not an argument of {self.name}, which takes only: {', '.join(props)}.")
                continue
            if err["type"] == "missing":
                what = f"`{field}` is required"
            elif err["type"] == "string_pattern_mismatch" and err.get("ctx", {}).get("pattern") == DATE_PATTERN:
                what = f"`{path}` was {_shown(err['input'])}, but it must be a date as YYYY-MM-DD"
            elif err["type"] == "literal_error":
                what = f"`{path}` was {_shown(err['input'])}, which is not one of the allowed values"
            else:
                msg = err["msg"]
                what = f"`{path}` was {_shown(err['input'])}: {msg[0].lower() + msg[1:]}"
            if (allowed := _enum(prop)) is not None:
                hint = "use one of: " + ", ".join(str(v) for v in allowed)
            elif prop.get("examples"):
                hint = f"for example {field}={json.dumps(prop['examples'][0])}"
            else:
                hint = prop.get("description", "")
            problems.append(f"{what}; {hint}." if hint else f"{what}.")
        return f"{self.name} was not run because an argument is not valid. " + " ".join(problems)


# -- answers ---------------------------------------------------------------------

def _clip(text: str) -> str:
    if len(text) <= MAX_TEXT_CHARS:
        return text
    return text[: MAX_TEXT_CHARS - 200] + "\n... the answer was cut here to fit; ask a narrower question."


def _result(model, concise: str, detailed: str, response_format: str) -> CallToolResult:
    """Readable text first; in detailed form the full structured result follows as JSON.

    A usage chart is only in the structured content, for the client to draw: the JSON text
    leaves it out, so its data never reaches the model's context. An answer with no chart
    has no chart field."""
    content = [TextContent(type="text", text=_clip(detailed if response_format == "detailed" else concise))]
    if response_format == "detailed":
        content.append(TextContent(type="text", text=model.model_dump_json(exclude={"chart"})))
    structured = model.model_dump(mode="json")
    if structured.get("chart", "") is None:
        del structured["chart"]
    return CallToolResult(content=content, structured_content=structured)


def _day(value: str, label: str) -> date:
    try:
        return date.fromisoformat(value.strip())
    except ValueError:
        raise ValueError(f"{label} must be a date as YYYY-MM-DD, such as 2026-11-01, not '{value}'") from None


def _moment(value: str | None, label: str) -> datetime | date | None:
    """A date alone comes back as a date: it anchors a search but is not a time of day."""
    if value is None:
        return None
    text = value.strip()
    try:
        try:
            return date.fromisoformat(text)
        except ValueError:
            return datetime.fromisoformat(text)
    except ValueError:
        raise ValueError(f"{label} must be an ISO date and time such as 2024-05-01T13:30:00-04:00, not '{value}'") from None


def _fresh_line(f: Freshness, label: str | None = None) -> str:
    where = label or f.resource
    return f"Data through {f.through} ({where})" if f.through else f"Data freshness unknown ({where})"


def _when(moment: datetime | None) -> str:
    """A time in the user's zone (the host sets TZ to it), with the zone and its UTC offset."""
    if moment is None:
        return "unknown"
    local = moment.astimezone()
    offset = local.strftime("%z")
    return f"{local:%Y-%m-%d %H:%M} {local.tzname()} (UTC{offset[:3]}:{offset[3:]})"


def _duration(seconds: int | None) -> str:
    if seconds is None:
        return "unknown"
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}h {minutes}m"
    return f"{minutes}m" if minutes else f"{secs}s"


def _size(nbytes: int | None) -> str:
    if nbytes is None:
        return "unknown"
    for unit in ("B", "KiB", "MiB", "GiB"):
        if nbytes < 1024 or unit == "GiB":
            break
        nbytes /= 1024
    return f"{nbytes:.0f} {unit}" if unit == "B" else f"{nbytes:.1f} {unit}"


def _percent(fraction: float | None) -> str:
    return "not recorded" if fraction is None else f"{fraction * 100:.0f}%"


def _requested(nbytes: int | None) -> str:
    return _size(nbytes).replace(".0 ", " ")


def _peak_memory(job: Job, p: answers.JobPerformance) -> str:
    """The peak-memory phrase every view uses: a share of the node's memory, with what the job asked
    for beside it so a job that ran out of memory does not read as barely using it."""
    if job.requested_memory is not None:
        basis = f"XDMoD measures against the node; this job asked for {_requested(job.requested_memory)}"
    else:
        basis = "XDMoD measures against the node, not the job's request"
    peak = "not recorded" if p.peak_memory_of_node is None else f"{_percent(p.peak_memory_of_node)} of the node's memory"
    return f"peak memory {peak} ({basis})"


UNREAD = "performance summary could not be read"


def _performance(job: Job) -> str | None:
    """The job's measures as XDMoD gives them, or None at a site with no job performance data.
    Peak memory is a share of the node's memory, and XDMoD gives no verdict on any measure."""
    if job.performance_state == "not_available":
        return None
    if job.performance_state == "unread":
        return UNREAD
    p = job.performance
    if p is None:
        return "no performance summary (summaries can arrive later than accounting, and not every job gets one)"
    parts = [f"CPU busy {_percent(p.cpu_user)}, idle {_percent(p.cpu_idle)}", _peak_memory(job, p)]
    if p.gpu_utilization is not None:
        parts.append(f"GPU use {_percent(p.gpu_utilization)}")
    if p.application:
        parts.append(f"application {p.application}")
    return "; ".join(parts)


def _job_summary_performance(job: Job) -> str | None:
    if job.performance_state == "not_available":
        return None
    if job.performance_state == "unread":
        return UNREAD
    p = job.performance
    if p is None:
        return "no performance summary"
    cpu = "CPU use not recorded" if p.cpu_user is None else f"CPU {_percent(p.cpu_user)} busy"
    return f"{cpu}, {_peak_memory(job, p)}" + ("" if p.gpu_utilization is None else f", GPU {_percent(p.gpu_utilization)}")


def _cores(n: int) -> str:
    return f"{n} core" if n == 1 else f"{n} cores"


def _job_summary(job: Job) -> str:
    parts = [job.exit_state or "state unknown", f"ended {_when(job.ended)}"]
    if job.wall_seconds is not None:
        ran = f"ran {_duration(job.wall_seconds)}"
        if job.requested_wall_seconds is not None:
            ran += f" of {_duration(job.requested_wall_seconds)} requested"
        parts.append(ran)
    if job.cores is not None:
        parts.append(_cores(job.cores) + (f" of {job.requested_cores} requested" if job.requested_cores is not None else ""))
    if job.queue:
        parts.append(f"queue {job.queue}")
    if (perf := _job_summary_performance(job)) is not None:
        parts.append(perf)
    return f"{job.job_id}: " + ", ".join(parts)


def _job_detail(job: Job) -> list[str]:
    lines = [
        f"Job {job.job_id}",
        f"  resource: {job.resource}; queue: {job.queue}",
        f"  exit state: {job.exit_state}; exit code: {job.exit_code}",
        f"  submitted {_when(job.submitted)}; started {_when(job.started)}; ended {_when(job.ended)}",
        f"  waited {_duration(job.wait_seconds)}; ran {_duration(job.wall_seconds)} "
        f"of {_duration(job.requested_wall_seconds)} requested",
        f"  cores: {job.cores} used of {job.requested_cores} requested",
        f"  memory: {_size(job.memory_used)} used of {_size(job.requested_memory)} requested",
    ]
    if (perf := _performance(job)) is not None:
        lines.append(f"  performance: {perf}")
    return lines


def _number(value: float | None) -> str:
    if value is None:
        return "no value"
    return f"{int(value):,}" if value.is_integer() else f"{value:,.2f}"


def _row_label(cluster: str | None, group: str | None, group_by: str) -> str:
    """"owens (frearson)": the cluster, then the resource it runs on, which is left out when it is the cluster's name.
    Any other group follows the cluster after a slash."""
    if group_by == "resource" and cluster and group:
        return cluster if group == cluster else f"{cluster} ({group})"
    return " / ".join(filter(None, [cluster, group])) or "all"


def _usage(answer: UsageAnswer, statistic: str, group_by: str, names: Callable[[str], str],
           narrow: str, key: str | None = None) -> Usage:
    """`key` is the statistic ID the rows are keyed by, when `statistic` is a role name that stands for it."""
    rows = []
    for row in answer.rows:
        cluster = row.get("cluster")
        group = None if group_by == "none" else (None if row.get(group_by) is None else str(row.get(group_by)))
        raw = row.get(key or statistic)
        try:
            value = None if raw in (None, "") else float(str(raw).replace(",", ""))
        except ValueError:
            value = None
        rows.append(UsageRow(cluster=cluster, group=group, period=row.get("period"), value=value,
                             label=_row_label(cluster, group, group_by)))
    notes = [answer.note] if answer.note else []
    fresh = [Freshness(resource=names(rid), through=day) for rid, day in answer.fresh_through.items()]
    if answer.unit:
        # A period answer is already cut to the groups its chart shows; the note says how many were left out.
        return Usage(statistic=statistic, rows=rows, truncated=answer.others_count > 0, freshness=fresh,
                     chart_link=answer.chart_link, note="; ".join(notes), chart=answer.chart)
    truncated = len(rows) > MAX_USAGE_ROWS
    if truncated:
        notes.append(f"only the first {MAX_USAGE_ROWS} of {len(rows)} rows are listed; narrow the request with {narrow}")
    return Usage(statistic=statistic, rows=rows[:MAX_USAGE_ROWS], truncated=truncated, freshness=fresh,
                 chart_link=answer.chart_link, note="; ".join(notes), chart=answer.chart)


# A plain statement: ood-agent's injection check flags tool output that tells the assistant what
# to do, so the advice on summarizing is in the usage tools' descriptions.
CHART_SHOWN = "The user sees this data as a chart with a table and CSV download below the answer."
CHART_ADVICE = ("When the answer comes with a chart, the user sees it with a table and CSV download below "
                "the answer, so summarize what stands out, such as the busiest periods, how the groups compare "
                "and any gaps in the data, rather than repeating the values. ")


def _period_label(period: str, start: str) -> str:
    """A row's period as the model reads it: a bare date under "by week" was read as the week's end."""
    if period == "week":
        return f"week of {start}"
    if period == "month":
        return f"month of {start[:7]}"
    return start


def _usage_texts(usage: Usage, heading: str, period: str) -> tuple[str, str]:
    def render(detailed: bool) -> str:
        # Said beside the data, where a model follows it more reliably than in the system prompt.
        # The values stay below, for follow-up questions.
        lines = [CHART_SHOWN, heading] if usage.chart else [heading]
        about = [_fresh_line(f) for f in usage.freshness] or ["Data freshness unknown"]
        if usage.chart_link:
            about.append(f"Chart: {usage.chart_link}")
        if usage.note:
            about.append(f"Note: {usage.note}")
        # A period answer can run long, and a client may cut a tool's text (ood-agent at 32 KiB),
        # so its freshness and notes come first: a cut then takes rows, never these lines.
        by_period = any(row.period for row in usage.rows)
        if by_period:
            lines += about
        for row in usage.rows:
            if row.period:
                lines.append(f"    {_period_label(period, row.period)}: {_number(row.value)}")
            elif detailed:
                lines.append(f"  {row.label}: {usage.statistic}: {_number(row.value)} "
                             f"(cluster: {row.cluster}; group: {row.group})")
            else:
                lines.append(f"  {row.label}: {usage.statistic}: {_number(row.value)}")
        if not usage.rows:
            lines.append("  No rows were returned.")
        if not by_period:
            lines += about
        return "\n".join(lines)

    return render(False), render(True)


def _usage_heading(answer: UsageAnswer, what: str, period: str, first: date, last: date) -> str:
    by = {"total": "", "week": ", by week (each week starts on the Monday given)"}.get(period, f", by {period}")
    end = answer.end or last
    return f"{what}{by}, {answer.start or first} to {end}{_partial_last(period, end)}"


def _partial_last(period: str, end: date) -> str:
    """Said when the last week or month is cut short at today, so its row is not read as a whole one."""
    unit = {"week": "Week", "month": "Month"}.get(period)
    if unit is None:
        return ""
    start = charts.period_start(unit, end.isoformat())
    if charts.period_end(unit, start) <= end.isoformat():
        return ""
    return f"; the {_period_label(period, start)} runs only through {end.isoformat()}"


def _stated(catalog: Catalog, realm: str, statistic: str, sid: str) -> str:
    """The statistic as the answer names it. Given as a role, it is followed by the ID it resolved to and
    XDMoD's label for it, so the unit of a bare number is visible."""
    if sid == statistic:
        return statistic
    label = catalog.realms[realm].statistics.get(sid)
    return f"{statistic} ({sid}: {label})" if label else f"{statistic} ({sid})"


def _performance_lines(performance: answers.Performance) -> list[str]:
    if not performance.available:
        return ["Job performance data: not available at this site."]
    present = [f"{role} → {sid}" for role, sid in performance.statistics.items() if sid]
    absent = [role for role, sid in performance.statistics.items() if not sid]
    lines = ["Job performance data: available. " + "; ".join(present) + "."]
    if absent:
        lines.append("  Not at this site: " + ", ".join(absent) + ".")
    return lines


def _catalog_texts(catalog: Catalog, answer: answers.Catalog, site_name: str) -> tuple[str, str]:
    def render(detailed: bool) -> str:
        lines = [f"XDMoD at {site_name}."]
        if not answer.per_user:
            lines.append(f"Per-user answers are off: {answer.per_user_reason}. Questions about your own jobs or "
                         "usage cannot be answered here.")
        if answer.note:
            lines.append(f"Note: {answer.note}.")
        if catalog.source == "built-in":
            lines.append("This list is the package's built-in one, and the site's XDMoD may offer more.")
        for realm in answer.realms:
            lines.append(f"\nRealm {realm.id}" + (f": {realm.description}" if realm.description else ""))
            if detailed:
                lines.append("  Statistics:")
                for s in realm.statistics:
                    lines.append(f"    {s.id} ({s.label})" + (f": {s.description}" if s.description else ""))
            else:
                lines.append("  Statistics: " + ", ".join(f"{s.id} ({s.label})" for s in realm.statistics))
            lines.append("  Group-bys: " + ", ".join(
                f"{g.id} ({g.label}" + (", my_usage only" if g.id in PERSON_DIMENSIONS else "") + ")"
                for g in realm.group_bys))
        lines.append("")
        lines += _performance_lines(answer.performance)
        lines.append("Clusters: " + (", ".join(f"{c.name} (XDMoD resource {c.resource})" for c in answer.clusters)
                                     or "none are configured"))
        by_resource = {c.resource: c.name for c in answer.clusters}
        for f in answer.freshness:
            lines.append(_fresh_line(f, f"{by_resource.get(f.resource, f.resource)}, XDMoD resource {f.resource}"))
        return "\n".join(lines)

    return render(False), render(True)


# All five tools only read from the site's own XDMoD, at the address in the
# site's settings, so every one carries the same hints: read-only, and a
# closed world, since no tool reaches an address a caller gives it.
READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)

DESCRIBE_XDMOD = (
    "Lists what this site's XDMoD can answer: the realms (kinds of data, such as Jobs), the statistics "
    "and group-bys available in each, the clusters you can ask about, and how recent each cluster's data is. "
    "Use it first, because the realm, statistic and group_by values and the cluster names that the other tools "
    "take are the IDs and names listed here. "
    "XDMoD calls a cluster or partition a resource, and this tool shows which resource each cluster maps to. "
    "XDMoD loads data from the scheduler periodically, often nightly, so a job that finished in the last day "
    "may not be loaded yet. "
    "It does not return usage numbers or individual jobs: use site_usage, my_usage or my_recent_jobs for those. "
    "It also says whether the per-user tools are available, which they are only when the site connected a token. "
    "Where the site has job performance data, find_my_job and my_recent_jobs give each job's performance summary; "
    "performance over time, such as memory use through a run, is a limit of these tools, not of XDMoD. "
    "response_format detailed adds each statistic's description and the full result as JSON in a second text part."
)

SITE_USAGE = (
    "Answers a site-wide usage question from XDMoD's public view, such as total CPU hours by queue in a month. "
    "Use it for how the whole site is used; use my_usage instead for your own totals. "
    "It never returns another user's individual jobs. "
    "For job performance statistics (CPU idle, peak memory, GPU use) in the SUPREMM realm, give a role from describe_xdmod's "
    "performance list as `statistic`; XDMoD shows them only for the jobs your XDMoD account may see, which for most "
    "people is their own jobs. Performance statistics aren't broken down by person; use my_usage for your own jobs. "
    "These tools don't give per-job detail over time. "
    + CHART_ADVICE +
    "`realm` is the kind of data (for example Jobs), `statistic` is the measure to report (for example job_count "
    "or total_cpu_hours), and `group_by` is how to split the result (for example resource or queue; "
    "none means no split, when describe_xdmod lists it). XDMoD calls a cluster or partition a resource. "
    "Get all three IDs from describe_xdmod rather than guessing them. "
    "`start` and `end` are dates in YYYY-MM-DD form, and data for the last day or so may not be loaded yet. "
    "`filters` optionally narrows the result and maps a group-by to a name, such as {\"queue\": \"gpu\"}; "
    "names are matched to XDMoD's own. A name that matches several comes back as an error listing the "
    "candidates, and one that matches nothing comes back as an error saying so. "
    "`period` is total (the default) for one value per row over the whole range, or day, week or month to "
    f"add each row's value in every period; by period, only the top {MAX_SERIES} rows by their value over the range are "
    "given, and the answer says how many more were left out. Weeks start Monday and count whole weeks, and "
    "are offered only for totals such as core-hours or jobs, not averages. "
    "At most 100 rows are listed for a total, and the answer says when there were more. "
    "response_format detailed adds every field and the full result as JSON."
)

FIND_MY_JOB = (
    "Finds one of the signed-in user's own jobs by scheduler job ID on a single cluster and returns its details, "
    "such as when it ran and what it requested. "
    "Use it when you already know the job ID; use my_recent_jobs instead to browse or compare several jobs, "
    "and my_usage for totals. "
    "`cluster` must be one that describe_xdmod lists (XDMoD calls these resources). "
    "`submitted_at` and `started_at` are optional ISO times with an offset, such as 2026-11-25T14:30:00-05:00 "
    "(a time without an offset is read as the server's local time), and `wallclock_seconds` is the optional run "
    "time in seconds: job IDs can be reused, so these narrow the search and make the answer more reliable. "
    "It only answers about the signed-in user, and a job that belongs to someone else looks exactly like one "
    "that does not exist. "
    "A job that finished in the last day may not be loaded into XDMoD yet, and the answer says so when that "
    "is the likely reason. "
    "Where the site's XDMoD has job performance data, the job comes with its performance summary: how busy and idle "
    "its CPUs were, its peak memory as a share of the node's memory (XDMoD measures it against the node, not the "
    "job's request) and GPU use, or it says the job has no summary. "
    "A value XDMoD did not record is reported as not recorded, never as 0. "
    "These tools don't return performance over time, such as memory use through the run; that is a limit of this "
    "tool, not of XDMoD. "
    "response_format detailed adds every field of the job and the full result as JSON."
)

MY_RECENT_JOBS = (
    "Lists the signed-in user's own recent jobs on one cluster, newest first, with what each requested and used. "
    "Use it to see what ran recently or to compare requested with used resources such as time and cores; "
    "use find_my_job instead when you know a specific job ID, and my_usage for totals. "
    "`cluster` must be one that describe_xdmod lists (XDMoD calls these resources). "
    "`days` is how far back to look, up to 60, and defaults to 14. "
    "It never returns other users' jobs. "
    "Where the site's XDMoD has job performance data, each job comes with its performance summary, or says it has "
    "none: CPU busy share, peak memory as a share of the node's memory (XDMoD measures it against the node, not "
    "the job's request) and GPU use. "
    "These tools don't return performance over time, such as memory use through the run; that is a limit of this "
    "tool, not of XDMoD. "
    "XDMoD loads data periodically, often nightly, so a job from the last day may be missing. "
    "At most 50 jobs are listed, and the answer says when there were more. "
    "response_format detailed adds every field of each job and the full result as JSON."
)

MY_USAGE = (
    "Reports the signed-in user's own usage totals, such as CPU hours or job counts, shown per cluster and "
    "never summed across clusters. "
    "Use it for how much you used over a period; use my_recent_jobs instead to see individual jobs, and "
    "find_my_job for one known job ID. "
    + CHART_ADVICE +
    "`realm` is the kind of data (for example Jobs), `statistic` is the measure to report, and `group_by` is "
    "how to split the result; get all three IDs from describe_xdmod. "
    "`start` and `end` are dates in YYYY-MM-DD form. "
    "`clusters` is an optional list of clusters (XDMoD calls these resources) and defaults to every cluster "
    "at this site. "
    "It only answers about the signed-in user, never other users, and data from the last day or so may not "
    "be loaded yet. "
    "For job performance statistics (CPU idle, peak memory, GPU use) in the SUPREMM realm, give a role from describe_xdmod's "
    "performance list as `statistic`; the answer covers your own jobs on each cluster. "
    "These tools don't give per-job detail over time. "
    "`period` is total (the default), or day, week or month to add each row's value in every period; by "
    f"period, only the top {MAX_SERIES} rows of each cluster by their value over the range are given, and the answer says "
    "how many more were left out. Weeks start Monday and are offered only for totals, not averages. "
    "At most 100 rows are listed for a total, and the answer says when there were more. "
    "response_format detailed adds every field and the full result as JSON."
)


SERVER_INSTRUCTIONS = (
    "Call describe_xdmod first: it lists what can be asked and how recent each cluster's data is. "
    "The per-user tools (find_my_job, my_recent_jobs, my_usage) answer only about the signed-in user. "
    "The job tools need a cluster that describe_xdmod lists. "
    "XDMoD loads data periodically, so a job that finished in the last day may not be loaded yet. "
    "Every answer from these tools says how recent its data is, in a \"Data through\" line or by saying it is "
    "unknown: when you answer with XDMoD data, tell the user that date, so they know how recent the numbers are."
)

# Without a signed-in user the per-user tools are not offered, so these instructions name none of them.
PUBLIC_INSTRUCTIONS = (
    "Call describe_xdmod first: it lists what can be asked and how recent each cluster's data is. "
    "This server answers only site-wide questions, because {reason}. Questions about the user's own jobs "
    "or usage cannot be answered here, and site-wide numbers are not the user's own, so say so instead. "
    "XDMoD loads data periodically, so the last day or so may not be loaded yet. "
    "Every answer from these tools says how recent its data is, in a \"Data through\" line or by saying it is "
    "unknown: when you answer with XDMoD data, tell the user that date, so they know how recent the numbers are."
)


def build_server(
    site: Site, client: Client, identity: Identity, cache: DiskCache,
    today: Callable[[], date] = date.today,
) -> MCPServer:
    resources = Resources(site, client)
    names = list(site.clusters)
    # The cluster names become an enum, so the model sees the choices and a wrong one is rejected
    # before the tool runs. A site with no clusters has nothing to list.
    ClusterName = Literal[tuple(names)] if names else str  # type: ignore[valid-type]
    cluster_enum = {"enum": names} if names else None
    cluster_example = names[0] if names else "owens"

    Cluster = Annotated[ClusterName, Field(
        description="A cluster name from describe_xdmod.", examples=[cluster_example], json_schema_extra=cluster_enum,
    )]
    Realm = Annotated[str, Field(description="A realm ID from describe_xdmod.", examples=["Jobs"])]
    Statistic = Annotated[str, Field(description="A statistic ID from describe_xdmod for the realm. For the SUPREMM realm, a role from "
                                     "describe_xdmod's performance list (cpu_idle, peak_memory, gpu_use, ...) "
                                     "may be given instead of an ID.",
                                     examples=["total_cpu_hours"])]
    GroupBy = Annotated[str, Field(description="A group-by ID from describe_xdmod for the realm, or none.",
                                   examples=["resource"])]
    Start = Annotated[str, Field(description="First day, as YYYY-MM-DD.", pattern=DATE_PATTERN,
                                 examples=["2026-11-01"])]
    End = Annotated[str, Field(description="Last day, as YYYY-MM-DD.", pattern=DATE_PATTERN,
                               examples=["2026-11-24"])]
    Period = Annotated[Literal["total", "day", "week", "month"], Field(
        description="total (the default) gives one value per row for the whole range; day, week or month also "
                    f"gives each row's value in every period, at most {MAX_PERIODS['day']} days, {MAX_PERIODS['week']} weeks "
                    f"or {MAX_PERIODS['month']} months. "
                    "Weeks start Monday and are only for totals.",
    )]

    def resource_names() -> Callable[[str], str]:
        by_id = {str(v["id"]): str(v["name"]) for v in client.public.dimension_values("Jobs", "resource")}
        return lambda rid: by_id.get(rid, "a resource XDMoD does not list")

    def job_freshness(cluster: str, day: date | None) -> list[Freshness]:
        return [Freshness(resource=site.clusters.get(cluster, cluster), through=day)]

    def job_label(cluster: str) -> str:
        return f"{cluster}, XDMoD resource {site.clusters.get(cluster, cluster)}"

    @_tool_errors
    async def describe_xdmod(ctx: Context, response_format: Format = "concise") -> Annotated[CallToolResult, answers.Catalog]:
        def work(search: Search) -> CallToolResult:
            catalog = load_catalog(client, cache)
            clusters, fresh, notes = [], [], [catalog.note] if catalog.note else []
            for cluster, resource in site.clusters.items():
                clusters.append(answers.Cluster(name=cluster, resource=resource))
                try:
                    fresh.append(Freshness(resource=resource, through=freshness(client, cache, resources.resource_id(cluster), today())))
                except UnknownCluster as e:
                    fresh.append(Freshness(resource=resource, through=None))
                    notes.append(f"freshness of {cluster} is unknown: {e}")
            if not site.clusters:
                notes.append("data freshness is unknown because no clusters are configured")
            available = has_performance(catalog)
            model = answers.Catalog(
                realms=[
                    answers.RealmInfo(
                        id=r.id, name=r.name, description=r.description,
                        statistics=[answers.Statistic(id=sid, label=label, description=r.statistic_descriptions.get(sid))
                                    for sid, label in r.statistics.items()],
                        group_bys=[answers.GroupBy(id=d, label=label) for d, label in r.dimensions.items()],
                    )
                    for r in catalog.realms.values()
                ],
                source=catalog.source, clusters=clusters, freshness=fresh,
                per_user=identity.username() is not None,
                per_user_reason=None if identity.username() is not None else identity.reason(),
                performance=answers.Performance(available=available, statistics=role_statistics(catalog)),
                note="; ".join(notes),
            )
            return _result(model, *_catalog_texts(catalog, model, site.name), response_format)

        return await _in_thread(ctx, work)

    @_tool_errors
    async def site_usage_answer(
        ctx: Context,
        realm: Realm, statistic: Statistic, group_by: GroupBy, start: Start, end: End,
        filters: Annotated[dict[str, str] | None, Field(
            description="Optional: narrows the result. Maps a group-by ID to a name, such as {\"queue\": \"gpu\"}.",
            examples=[{"queue": "gpu"}],
        )] = None,
        period: Period = "total",
        response_format: Format = "concise",
    ) -> Annotated[CallToolResult, Usage]:
        def work(search: Search) -> CallToolResult:
            catalog = load_catalog(client, cache)
            first, last = _day(start, "start"), _day(end, "end")
            answer = site_usage(client, catalog, realm, statistic, group_by, first, last, filters or {}, site, today(), cache,
                                period=period, identity=identity)
            if catalog.note:
                answer.note = "; ".join(filter(None, [answer.note, catalog.note]))
            sid = resolve_statistic(catalog, realm, statistic)
            usage = _usage(answer, statistic, group_by, resource_names(), "a filter, a shorter period or a different group-by", sid)
            heading = _usage_heading(answer, f"{_stated(catalog, realm, statistic, sid)} by {group_by}", period, first, last) + ", across the site:"
            return _result(usage, *_usage_texts(usage, heading, period), response_format)

        return await _in_thread(ctx, work)

    tools = [
        StrictTool.strict(describe_xdmod, title="What XDMoD can answer", description=DESCRIBE_XDMOD, annotations=READ_ONLY),
        StrictTool.strict(site_usage_answer, name="site_usage", title="Site usage", description=SITE_USAGE,
                          annotations=READ_ONLY),
    ]

    if identity.username() is not None:

        @_tool_errors
        async def find_my_job(
            ctx: Context,
            cluster: Cluster,
            job_id: Annotated[str, Field(description="The scheduler's job ID, optionally with an array index.",
                                         examples=["2309582"])],
            submitted_at: Annotated[str | None, Field(
                description="Optional: when the job was submitted, as an ISO 8601 time with an offset.",
                examples=["2026-11-25T14:30:00-05:00"],
            )] = None,
            started_at: Annotated[str | None, Field(
                description="Optional: when the job started, as an ISO 8601 time with an offset.",
                examples=["2026-11-25T14:35:00-05:00"],
            )] = None,
            wallclock_seconds: Annotated[int | None, Field(
                description="Optional: how long the job ran, in seconds.", ge=0, examples=[3600],
            )] = None,
            response_format: Format = "concise",
        ) -> Annotated[CallToolResult, answers.JobAnswer]:
            def work(search: Search) -> CallToolResult:
                catalog = load_catalog(client, cache)
                found = find_job(
                    client, resources, identity, cluster, job_id, _moment(submitted_at, "submitted_at"),
                    _moment(started_at, "started_at"), wallclock_seconds, today(), site, cache,
                    catalog, on_rows=search.on_rows, should_stop=search.should_stop,
                )
                job = found.job
                model = answers.JobAnswer(state=found.state, job=job, freshness=job_freshness(cluster, found.fresh_through),
                                          note=found.note)
                headline = {
                    "found": f"Found job {job_id} on {cluster}.",
                    "not_loaded_yet": f"Job {job_id} on {cluster} is not in XDMoD yet; it may not be loaded.",
                    "not_found": f"Job {job_id} on {cluster} was not found among your jobs.",
                }[found.state]
                if found.state == "not_found" and found.default_window:
                    first, last = found.default_window
                    headline = (f"Job {job_id} on {cluster} was not found in your jobs from {first} to {last}. "
                                "To search other dates, give when it was submitted.")
                tail = [_fresh_line(f, job_label(cluster)) for f in model.freshness]
                if model.note:
                    tail.append(f"Note: {model.note}")
                concise = [headline] + ([_job_summary(job)] if job else []) + tail
                detailed = [headline] + (_job_detail(job) if job else []) + tail
                return _result(model, "\n".join(concise), "\n".join(detailed), response_format)

            return await _in_thread(ctx, work)

        @_tool_errors
        async def my_recent_jobs(
            ctx: Context,
            cluster: Cluster,
            days: Annotated[int, Field(description=f"How many days back to look, from 1 to {MAX_RECENT_DAYS}.",
                                       ge=1, le=MAX_RECENT_DAYS, examples=[14])] = 14,
            response_format: Format = "concise",
        ) -> Annotated[CallToolResult, RecentJobs]:
            def work(search: Search) -> CallToolResult:
                catalog = load_catalog(client, cache)
                jobs, fresh, note = recent_jobs(client, resources, identity, cluster, days, today(), site, cache,
                                                catalog, on_rows=search.on_rows, should_stop=search.should_stop)
                notes = [note] if note else []
                truncated = len(jobs) > MAX_JOBS
                if truncated:
                    notes.append(f"only the newest {MAX_JOBS} of {len(jobs)} jobs are listed; ask for fewer days to see a "
                                 "shorter period, or use find_my_job for one job")
                model = RecentJobs(jobs=jobs[:MAX_JOBS], truncated=truncated, freshness=job_freshness(cluster, fresh),
                                   note="; ".join(notes))
                if model.jobs:
                    shown = (f"The newest {len(model.jobs)} of your {len(jobs)} jobs" if truncated
                             else f"{len(model.jobs)} of your jobs")
                    heading = [f"{shown} on {cluster} in the last {days} days, newest first:"]
                else:
                    heading = [f"No jobs of yours were found on {cluster} in the last {days} days."]
                tail = [_fresh_line(f, job_label(cluster)) for f in model.freshness]
                if model.note:
                    tail.append(f"Note: {model.note}")
                concise = heading + [_job_summary(j) for j in model.jobs] + tail
                detailed = heading + [line for j in model.jobs for line in _job_detail(j)] + tail
                return _result(model, "\n".join(concise), "\n".join(detailed), response_format)

            return await _in_thread(ctx, work)

        @_tool_errors
        async def my_usage_answer(
            ctx: Context,
            realm: Realm, statistic: Statistic, group_by: GroupBy, start: Start, end: End,
            clusters: Annotated[list[ClusterName] | None, BeforeValidator(_name_list), Field(
                description="Optional: the clusters to report, each a name from describe_xdmod. Omit it, or pass null, to get every cluster. "
                            "A list of names, or a string holding one cluster name or a JSON list of names.",
                examples=[[cluster_example]], json_schema_extra=_allow_name_string(names),
            )] = None,
            period: Period = "total",
            response_format: Format = "concise",
        ) -> Annotated[CallToolResult, Usage]:
            def work(search: Search) -> CallToolResult:
                catalog = load_catalog(client, cache)
                first, last = _day(start, "start"), _day(end, "end")
                answer = my_usage(
                    client, catalog, resources, identity, list(site.clusters) if clusters is None else list(clusters),
                    realm, statistic, group_by, first, last, today(), cache, period=period, site=site,
                )
                if catalog.note:
                    answer.note = "; ".join(filter(None, [answer.note, catalog.note]))
                sid = resolve_statistic(catalog, realm, statistic)
                usage = _usage(answer, statistic, group_by, resource_names(), "fewer clusters, a shorter period or a different group-by", sid)
                heading = _usage_heading(answer, f"Your {_stated(catalog, realm, statistic, sid)} by {group_by}", period, first, last) + ":"
                return _result(usage, *_usage_texts(usage, heading, period), response_format)

            return await _in_thread(ctx, work)

        tools += [
            StrictTool.strict(find_my_job, title="Find one of my jobs", description=FIND_MY_JOB, annotations=READ_ONLY),
            StrictTool.strict(my_recent_jobs, title="My recent jobs", description=MY_RECENT_JOBS, annotations=READ_ONLY),
            StrictTool.strict(my_usage_answer, name="my_usage", title="My usage", description=MY_USAGE,
                              annotations=READ_ONLY),
        ]

    instructions = SERVER_INSTRUCTIONS if identity.username() is not None else PUBLIC_INSTRUCTIONS.format(reason=identity.reason())
    return MCPServer(name=f"xdmod-{site.name}", version=__version__, instructions=instructions, tools=tools)
