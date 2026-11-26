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

    @server.tool()
    @_tool_errors
    def describe_xdmod() -> str:
        """What can be asked of this site's XDMoD: realms, statistics, group-bys, and how recent each cluster's data is. Call this first."""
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

    @server.tool(name="site_usage")
    @_tool_errors
    def site_usage_answer(
        realm: str, statistic: str, group_by: str, start: str, end: str,
        filters: dict[str, str] | None = None,
    ) -> str:
        """Site-wide usage from XDMoD's public view. Dates are YYYY-MM-DD. `filters` maps a group-by to a name, e.g. {"queue": "gpu"}; names are matched to XDMoD's own."""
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

    @server.tool()
    @_tool_errors
    def find_my_job(
        cluster: str, job_id: str, submitted_at: str | None = None, started_at: str | None = None,
        wallclock_seconds: int | None = None,
    ) -> str:
        """Find the signed-in user's own job by ID on one cluster. Give submitted_at and started_at as an ISO time with an offset, such as 2026-11-25T14:30:00-05:00 (a time without an offset is read as the server's local time), and wallclock_seconds, when known: they narrow the search and make the answer more reliable."""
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

    @server.tool()
    @_tool_errors
    def my_recent_jobs(cluster: str, days: int = 14) -> str:
        """The signed-in user's own recent jobs on one cluster, newest first. `days` is how far back, up to 60."""
        rows, fresh, note = recent_jobs(client, resources, identity, cluster, days, today(), site, cache)
        lines = _rows(rows) or [f"No jobs of yours were found on {cluster} in that period."]
        lines.append(_through(fresh, cluster))
        if note:
            lines.append(f"Note: {note}")
        return "\n".join(lines)

    @server.tool(name="my_usage")
    @_tool_errors
    def my_usage_answer(
        realm: str, statistic: str, group_by: str, start: str, end: str, clusters: list[str] | None = None,
    ) -> str:
        """The signed-in user's own usage, per cluster and never summed. Dates are YYYY-MM-DD. `clusters` defaults to every cluster at this site."""
        catalog = load_catalog(client, cache)
        answer = my_usage(
            client, catalog, resources, identity, list(site.clusters) if clusters is None else clusters,
            realm, statistic, group_by, _day(start, "start"), _day(end, "end"), today(), cache,
        )
        if catalog.note:
            answer.note = "; ".join(filter(None, [answer.note, catalog.note]))
        return _usage_text(answer, resource_names())

    return server
