"""The MCP server: the boundary the model sees.

Per-user tools exist only when there is an identity, and no tool takes a username:
who the user is comes from the Identity, never from the model. Every data answer
says how recent its data is. Expected errors come back as tool errors with their
message; anything unexpected is left to surface as one.
"""

from __future__ import annotations

import functools
from datetime import date, datetime
from typing import Callable

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import ToolAnnotations

from xdmod_mcp import __version__
from xdmod_mcp.cache import DiskCache
from xdmod_mcp.catalog import Catalog, freshness, load_catalog
from xdmod_mcp.client import Client, XdmodError
from xdmod_mcp.config import ConfigError, Site
from xdmod_mcp.identity import Identity
from xdmod_mcp.jobs import NoIdentityError, find_job, recent_jobs
from xdmod_mcp.names import Ambiguous, NoMatch
from xdmod_mcp.resources import Resources, UnknownCluster
from xdmod_mcp.usage import UsageAnswer, my_usage, site_usage

MAX_ROWS_SHOWN = 50

_EXPECTED = (XdmodError, NoIdentityError, UnknownCluster, Ambiguous, NoMatch, ValueError, ConfigError)


def _tool_errors(fn):
    """Turn the expected errors into tool errors carrying their message."""

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except _EXPECTED as e:
            raise ToolError(str(e)) from None

    return wrapper


def _day(value: str, label: str) -> date:
    try:
        return date.fromisoformat(value.strip())
    except ValueError:
        raise ValueError(f"{label} must be a date as YYYY-MM-DD, not '{value}'") from None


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


def _through(day: date | None, name: str) -> str:
    return f"Data through {day} ({name})" if day else f"Data freshness unknown ({name})"


def _line(row: dict) -> str:
    return "; ".join(f"{k}: {v}" for k, v in row.items())


def _rows(rows: list[dict]) -> list[str]:
    lines = [_line(r) for r in rows[:MAX_ROWS_SHOWN]]
    if len(rows) > MAX_ROWS_SHOWN:
        lines.append(f"... and {len(rows) - MAX_ROWS_SHOWN} more rows not shown")
    return lines


def _describe_catalog(catalog: Catalog) -> list[str]:
    lines = []
    if catalog.source == "built-in":
        lines.append("This list is the package's built-in one, and the site's XDMoD may offer more.")
    for realm in catalog.realms.values():
        lines.append(f"\nRealm {realm.id}" + (f": {realm.description}" if realm.description else ""))
        lines.append("  Statistics:")
        for sid, label in realm.statistics.items():
            detail = realm.statistic_descriptions.get(sid)
            lines.append(f"    {sid} ({label})" + (f": {detail}" if detail else ""))
        lines.append("  Group-bys: " + ", ".join(f"{d} ({label})" for d, label in realm.dimensions.items()))
    return lines


def _usage_text(answer: UsageAnswer, names: Callable[[str], str]) -> str:
    lines = _rows(answer.rows) or ["No rows were returned."]
    lines.append("")
    lines += [_through(day, names(rid)) for rid, day in answer.fresh_through.items()] or ["Data freshness unknown"]
    if answer.chart_link:
        lines.append(f"Chart: {answer.chart_link}")
    if answer.note:
        lines.append(f"Note: {answer.note}")
    return "\n".join(lines)

# All five tools only read from XDMoD, so every one carries the same hints.
READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=True)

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
    "This version of XDMoD has no job performance data such as CPU efficiency or memory over time."
)

SITE_USAGE = (
    "Answers a site-wide usage question from XDMoD's public view, such as total CPU hours by queue in a month. "
    "Use it for how the whole site is used; use my_usage instead for your own totals. "
    "It never returns another user's individual jobs, and this version has no job performance data such as "
    "CPU efficiency or memory over time. "
    "`realm` is the kind of data (for example Jobs), `statistic` is the measure to report (for example job_count "
    "or total_cpu_hours), and `group_by` is how to split the result (for example resource or queue; "
    "none means no split, when describe_xdmod lists it). XDMoD calls a cluster or partition a resource. "
    "Get all three IDs from describe_xdmod rather than guessing them. "
    "`start` and `end` are dates in YYYY-MM-DD form, and data for the last day or so may not be loaded yet. "
    "`filters` optionally narrows the result and maps a group-by to a name, such as {\"queue\": \"gpu\"}; "
    "names are matched to XDMoD's own. A name that matches several comes back as an error listing the "
    "candidates, and one that matches nothing comes back as an error saying so."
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
    "This version has no job performance data such as CPU efficiency or memory over time."
)

MY_RECENT_JOBS = (
    "Lists the signed-in user's own recent jobs on one cluster, newest first, with what each requested and used. "
    "Use it to see what ran recently or to compare requested with used resources such as time and cores; "
    "use find_my_job instead when you know a specific job ID, and my_usage for totals. "
    "`cluster` must be one that describe_xdmod lists (XDMoD calls these resources). "
    "`days` is how far back to look, up to 60, and defaults to 14. "
    "It never returns other users' jobs, and this version has no job performance data such as CPU efficiency "
    "or memory over time. "
    "XDMoD loads data periodically, often nightly, so a job from the last day may be missing."
)

MY_USAGE = (
    "Reports the signed-in user's own usage totals, such as CPU hours or job counts, shown per cluster and "
    "never summed across clusters. "
    "Use it for how much you used over a period; use my_recent_jobs instead to see individual jobs, and "
    "find_my_job for one known job ID. "
    "`realm` is the kind of data (for example Jobs), `statistic` is the measure to report, and `group_by` is "
    "how to split the result; get all three IDs from describe_xdmod. "
    "`start` and `end` are dates in YYYY-MM-DD form. "
    "`clusters` is an optional list of clusters (XDMoD calls these resources) and defaults to every cluster "
    "at this site. "
    "It only answers about the signed-in user, never other users, and data from the last day or so may not "
    "be loaded yet. "
    "This version has no job performance data such as CPU efficiency or memory over time."
)


SERVER_INSTRUCTIONS = (
    "Call describe_xdmod first: it lists what can be asked and how recent each cluster's data is. "
    "The per-user tools (find_my_job, my_recent_jobs, my_usage) answer only about the signed-in user "
    "and exist only when the site connected a token. "
    "The job tools need a cluster that describe_xdmod lists. "
    "Every answer should state how recent XDMoD's data is, and a job that finished in the last day "
    "may not be loaded yet."
)


def build_server(
    site: Site, client: Client, identity: Identity, cache: DiskCache,
    today: Callable[[], date] = date.today,
) -> MCPServer:
    server = MCPServer(name=f"xdmod-{site.name}", version=__version__, instructions=SERVER_INSTRUCTIONS)
    resources = Resources(site, client)

    def resource_names() -> Callable[[str], str]:
        by_id = {str(v["id"]): str(v["name"]) for v in client.public.dimension_values("Jobs", "resource")}
        return lambda rid: by_id.get(rid, "a resource XDMoD does not list")

    @server.tool(title="What XDMoD can answer", description=DESCRIBE_XDMOD, annotations=READ_ONLY)
    @_tool_errors
    def describe_xdmod() -> str:
        lines = [f"XDMoD at {site.name}."]
        if identity.username() is None:
            lines.append(f"Per-user answers are off: {identity.reason()}.")
        catalog = load_catalog(client, cache)
        if catalog.note:
            lines.append(f"Note: {catalog.note}.")
        lines += _describe_catalog(catalog)
        lines.append("")
        for cluster in site.clusters:
            try:
                day = freshness(client, cache, resources.resource_id(cluster), today())
                lines.append(_through(day, f"{cluster}, XDMoD resource {site.clusters[cluster]}"))
            except UnknownCluster as e:
                lines.append(f"Data freshness unknown ({cluster}): {e}")
        if not site.clusters:
            lines.append("Data freshness unknown: no clusters are configured.")
        return "\n".join(lines)

    @server.tool(name="site_usage", title="Site usage", description=SITE_USAGE, annotations=READ_ONLY)
    @_tool_errors
    def site_usage_answer(
        realm: str, statistic: str, group_by: str, start: str, end: str,
        filters: dict[str, str] | None = None,
    ) -> str:
        catalog = load_catalog(client, cache)
        answer = site_usage(
            client, catalog, realm, statistic, group_by, _day(start, "start"), _day(end, "end"),
            filters or {}, site, today(), cache,
        )
        if catalog.note:
            answer.note = "; ".join(filter(None, [answer.note, catalog.note]))
        return _usage_text(answer, resource_names())

    if identity.username() is None:
        return server

    @server.tool(title="Find one of my jobs", description=FIND_MY_JOB, annotations=READ_ONLY)
    @_tool_errors
    def find_my_job(
        cluster: str, job_id: str, submitted_at: str | None = None, started_at: str | None = None,
        wallclock_seconds: int | None = None,
    ) -> str:
        answer = find_job(
            client, resources, identity, cluster, job_id, _moment(submitted_at, "submitted_at"),
            _moment(started_at, "started_at"), wallclock_seconds, today(), site, cache,
        )
        lines = {
            "found": [f"Found job {job_id} on {cluster}.", _line(answer.job or {})],
            "not_loaded_yet": [f"Job {job_id} on {cluster} is not in XDMoD yet; it may not be loaded."],
            "not_found": [f"Job {job_id} on {cluster} was not found among your jobs."],
        }[answer.state]
        lines.append(_through(answer.fresh_through, cluster))
        if answer.note:
            lines.append(f"Note: {answer.note}")
        return "\n".join(lines)

    @server.tool(title="My recent jobs", description=MY_RECENT_JOBS, annotations=READ_ONLY)
    @_tool_errors
    def my_recent_jobs(cluster: str, days: int = 14) -> str:
        rows, fresh, note = recent_jobs(client, resources, identity, cluster, days, today(), site, cache)
        lines = _rows(rows) or [f"No jobs of yours were found on {cluster} in that period."]
        lines.append(_through(fresh, cluster))
        if note:
            lines.append(f"Note: {note}")
        return "\n".join(lines)

    @server.tool(name="my_usage", title="My usage", description=MY_USAGE, annotations=READ_ONLY)
    @_tool_errors
    def my_usage_answer(
        realm: str, statistic: str, group_by: str, start: str, end: str, clusters: list[str] | None = None,
    ) -> str:
        catalog = load_catalog(client, cache)
        answer = my_usage(
            client, catalog, resources, identity, list(site.clusters) if clusters is None else clusters,
            realm, statistic, group_by, _day(start, "start"), _day(end, "end"), today(), cache,
        )
        if catalog.note:
            answer.note = "; ".join(filter(None, [answer.note, catalog.note]))
        return _usage_text(answer, resource_names())

    return server
