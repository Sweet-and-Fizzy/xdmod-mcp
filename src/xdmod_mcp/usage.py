"""Usage questions: site-wide through XDMoD's public view, and the signed-in user's own.

Statistics are not all additive (averages, for one), so rows from different clusters
are returned side by side and never summed.

By period, the groups are ranked once over the range and the top `MAX_SERIES` are fetched by
day or month; the text rows and the chart are built from that one cut, in the same order.
XDMoD has no weeks, so a week answer fetches whole Monday-to-Sunday weeks of days and sums them.
"""

from __future__ import annotations

import logging

from dataclasses import dataclass, field
from datetime import date, timedelta
from urllib.parse import urlencode

from xdmod_mcp.cache import DiskCache
from xdmod_mcp.catalog import FRESHNESS_WINDOW, Catalog, Realm, freshness
from xdmod_mcp.chart_input import (
    MAX_SERIES, aggregate_values, denominator, drawn_values, gap_empty_periods, period_values, timeseries_values,
    to_builder_input,
)
from xdmod_mcp.charts import ORDERED_DIMENSIONS, build_chart, is_additive, period_starts, weeks_from_days
from xdmod_mcp.client import Client
from xdmod_mcp.config import Site
from xdmod_mcp.identity import Identity
from xdmod_mcp.jobs import NoIdentityError
from xdmod_mcp.names import match
from xdmod_mcp.performance import REALM as PERFORMANCE_REALM, resolve_statistic
from xdmod_mcp.resources import Resources, UnknownCluster, user_filters

log = logging.getLogger("xdmod_mcp.usage")

MAX_LISTED = 20
MAX_USAGE_ROWS = 100
UNITS = {"day": "Day", "week": "Week", "month": "Month"}
PERSON_DIMENSIONS = frozenset({"person", "username", "pi"})
PERSON_LABELS = frozenset({"user", "pi", "system username", "username", "person", "principal investigator"})
PERFORMANCE_SCOPE_NOTE = (
    "XDMoD shows performance statistics only for the jobs your XDMoD account may see, "
    "which for most people is their own jobs"
)
# The most periods one answer lists. About thirteen months of days, five years of weeks or twenty years
# of months: a line of 400 points still reads, and the text stays a bounded list of rows per group.
MAX_PERIODS = {"day": 400, "week": 260, "month": 240}


@dataclass
class UsageAnswer:
    rows: list[dict]
    fresh_through: dict[str, date | None]  # resource ID -> last loaded day
    chart_link: str | None
    note: str = ""
    end: date | None = None  # the last day actually asked for, when it was cut back to today
    # By period: each group's range row, then one row per period with a "period" key.
    unit: str | None = None
    start: date | None = None  # the first day counted, when it is not the start asked for (weeks)
    others_count: int = 0  # groups left out of a period answer
    chart: dict | None = field(default=None)


def _unknown(kind: str, name: str, known, catalog: Catalog) -> ValueError:
    listed = sorted(known)
    text = f"unknown {kind} '{name}'; known: {', '.join(listed[:MAX_LISTED])}"
    if len(listed) > MAX_LISTED:
        text += ", ..."
    if catalog.source == "built-in":
        text += ". This is the package's built-in list, so the site's XDMoD may know more"
    return ValueError(text)


def _validate(catalog: Catalog, realm: str, statistic: str, group_by: str, start: date, end: date, today: date) -> tuple[Realm, date, str]:
    """The realm, the end to use, and a note when the end was cut back to today. A performance role
    name is taken as the statistic ID it stands for; callers resolve it first with `resolve_statistic`."""
    if realm not in catalog.realms:
        raise _unknown("realm", realm, catalog.realms, catalog)
    r = catalog.realms[realm]
    if statistic not in r.statistics:
        raise _unknown("statistic", statistic, r.statistics, catalog)
    if group_by not in r.dimensions:
        raise _unknown("group-by", group_by, r.dimensions, catalog)
    if start > end:
        raise ValueError(f"the start {start} is after the end {end}")
    if start > today:
        raise ValueError(f"the start {start} is in the future")
    note = ""
    if end > today:
        # The model's idea of today can be a day ahead of the user's, across time zones.
        note = f"the end {end} is after today, so it was shortened to {today}"
        end = today
    return r, end, note


def _chart_link(site: Site, realm: str, statistic: str, group_by: str) -> str:
    query = urlencode({"node": "statistic", "realm": realm, "group_by": group_by, "statistic": statistic})
    return f"{site.url.rstrip('/')}/index.php#tg_usage?{query}"


def _refuse_weeks(statistic: str) -> None:
    if not is_additive(statistic):
        raise ValueError(
            f"weeks are offered only for totals such as core-hours or jobs; {statistic} is an average "
            "or a distinct count, so ask by day or month"
        )


def _refuse_too_many_periods(period: str, statistic: str, first: date, last: date) -> None:
    unit = UNITS.get(period)
    if unit is None:
        return
    count = len(period_starts(unit, first.isoformat(), last.isoformat()))
    if count <= MAX_PERIODS[period]:
        return
    coarser = {"day": "week or month" if is_additive(statistic) else "month", "week": "month"}.get(period)
    ask = f"ask by {coarser} or shorten the range" if coarser else "shorten the range"
    raise ValueError(
        f"by {period}, an answer covers at most {MAX_PERIODS[period]} {period}s, and {first} to {last} "
        f"is {count}; {ask}"
    )


def _bucket_order(client: Client, realm: str, dimension: str) -> dict:
    """For an ordered dimension (rule 6), its buckets in XDMoD's order from get_dimension, as the
    builder takes them. Without that order the bars keep the aggregate's order, unfilled."""
    if dimension not in ORDERED_DIMENSIONS:
        return {}
    try:
        names, complete = client.dimension_order(realm, dimension)
    except Exception as e:
        log.warning("no bucket order for %s %s: %s", realm, dimension, e)
        return {}
    return {"dimension_order": names, "dimension_complete": complete} if names else {}


def _days(period: str, start: date, end: date, today: date) -> tuple[date, date]:
    """The days an answer counts, cut at today. A week answer counts whole weeks, from the Monday
    on or before `start` to the Sunday on or after `end`. A month answer counts whole months, since
    XDMoD does too: a Month aggregate or timeseries over 11-10 to 11-12 gives all of November."""
    if period == "week":
        return start - timedelta(days=start.weekday()), min(end + timedelta(days=6 - end.weekday()), today)
    if period == "month":
        next_month = (end.replace(day=1) + timedelta(days=32)).replace(day=1)
        return start.replace(day=1), min(next_month - timedelta(days=1), today)
    return start, end


def _series(
    client: Client, realm: str, statistic: str, group_by: str, first: date, last: date,
    filters: dict[str, list[str]], unit: str,
) -> dict[str, dict[str, float]]:
    """Each series' values by period. For an average, a second request with the same filters fetches
    what it divides by, and a period where that is 0 becomes a gap: XDMoD writes 0 there."""
    found = timeseries_values(client.data(realm, statistic, group_by, first, last, filters,
                                          timeseries=True, aggregation_unit=unit))
    counted_by = denominator(realm, statistic)
    if counted_by and found:
        counts = timeseries_values(client.data(realm, counted_by, group_by, first, last, filters,
                                               timeseries=True, aggregation_unit=unit))
        found = gap_empty_periods(found, counts)
    return found


def _ranges(
    client: Client, realm: str, statistic: str, group_by: str, first: date, last: date,
    filters: dict[str, list[str]], unit: str,
) -> list[dict]:
    """Each group's row over the range. An empty answer is one {"Message": "Dataset is empty"}
    record, not a group. For an average, a second request with the same filters fetches what it
    divides by over the range (get_data takes one statistic), and a group that counted nothing
    gets no value instead of XDMoD's 0."""
    rows = [row for row in client.aggregate(realm, statistic, group_by, first, last, filters, aggregation_unit=unit)
            if group_by in row]
    counted_by = denominator(realm, statistic)
    if counted_by and rows:
        counts = dict(aggregate_values(client.aggregate(realm, counted_by, group_by, first, last, filters,
                                                        aggregation_unit=unit), group_by, counted_by))
        rows = [row if (counts.get(str(row[group_by])) or 0) > 0 else {**row, statistic: None} for row in rows]
    return rows


def _with_values(
    kept: list[tuple[str, float | None]], series: dict[str, dict[str, float]],
) -> tuple[list[tuple[str, float | None]], int]:
    """The kept groups that have values by period, and how many had none. Rule 11 drops a series
    with no values; the answer counts it with the groups left out, so text and chart agree."""
    have = [(name, value) for name, value in kept if series.get(name)]
    return have, len(kept) - len(have)


def _probed(realm: str, days: dict[str, date | None], today: date) -> dict:
    """The freshness probe's last days as the builder takes them: the realm's latest data day and,
    by name, each resource's (rules 3 and 4). The probe counts Jobs, so other realms get neither."""
    known = {name: day.isoformat() for name, day in days.items() if day}
    if realm != "Jobs" or not known:
        return {}
    return {"latest_data_day": max(known.values()),
            "resource_days": {"since": (today - FRESHNESS_WINDOW).isoformat(), "days": known}}


def _rank(groups: list[tuple[str, float | None]]) -> tuple[list[tuple[str, float | None]], int]:
    """The top MAX_SERIES groups by their value over the range, and how many were left out.
    Ties keep XDMoD's order; a group with no value goes last."""
    ranked = sorted(groups, key=lambda g: (g[1] is None, -(g[1] or 0)))
    return ranked[:MAX_SERIES], max(0, len(ranked) - MAX_SERIES)


def _group_filter(values: list[dict], kept: list[tuple[str, float | None]]) -> list[str] | None:
    """The IDs of the kept groups, or None when XDMoD does not list one of them by that name."""
    by_name = {str(v["name"]): str(v["id"]) for v in values}
    ids = [by_name.get(name) for name, _ in kept]
    return None if None in ids else ids


def _drawn(series: dict[str, dict[str, float]], payload: dict | None) -> dict[str, dict[str, float | None]]:
    """Each series' values as its chart draws them, by name; empty without a chart. The payload's
    series are `series`' in order (the adapter keeps every series here, since each has values)."""
    if payload is None:
        return {}
    return dict(zip(series, drawn_values(payload)))


def _period_rows(
    kept: list[tuple[str, float | None]], series: dict[str, dict[str, float]], key: str, statistic: str,
    unit: str, first: date, last: date, cluster: str | None = None,
    drawn: dict[str, dict[str, float | None]] | None = None,
) -> list[dict]:
    """Each kept group's row for the range, then its value in every period: the chart's value where
    there is a chart, so a period the chart leaves empty (after XDMoD's data or a series ends) is
    never a 0 in the text."""
    periods = period_starts(unit, first.isoformat(), last.isoformat())
    base = {"cluster": cluster} if cluster else {}
    rows = []
    for name, value in kept:
        values = series.get(name, {})
        if unit == "Week":
            values = weeks_from_days(values)
        if drawn and name in drawn:
            by_period = [drawn[name].get(p) for p in periods]
        else:
            by_period = period_values(values, periods, statistic)
        rows.append({**base, key: name, statistic: value})
        rows += [{**base, key: name, "period": p, statistic: v} for p, v in zip(periods, by_period)]
    return rows


def _bucket_rows(rows: list[dict], chart: dict | None, key: str, statistic: str, base: dict | None = None) -> list[dict]:
    """An ordered dimension's rows as its chart draws the buckets (rule 6): in bucket order, with an
    empty bucket the chart fills listed as 0, so text and chart match. Other rows stay as XDMoD sent them."""
    if not chart or not chart["dimension"]["ordered"]:
        return rows
    return [{**(base or {}), key: c["name"], statistic: c["value"]} for c in chart["categories"]]


def _left_out(others: int) -> str:
    return f"{others} more group{'' if others == 1 else 's'} left out"


def _chart(
    r: Realm, statistic: str, dimension: str, unit: str | None, start: date, end: date, today: date,
    site: Site | None, notes: list[str], dimension_filtered: bool, others: int, link: str | None,
    series: dict[str, dict[str, float]] | None = None, categories: list[tuple[str, float | None]] | None = None,
    probed: dict | None = None, **order,
) -> dict | None:
    """The chart payload, or None when there is no data or the builder fails on XDMoD's answer for
    any reason, logged; the text answer stands either way. `_shown` says whether it is worth drawing."""
    if categories is not None and sum(v is not None for _, v in categories) < 2:
        return None
    if series is not None and not any(series.values()):
        return None
    try:
        payload = build_chart(to_builder_input(
            realm=r.id, statistic=statistic, dimension=dimension, unit=unit,
            start=start.isoformat(), end=end.isoformat(), label=r.statistics.get(statistic, statistic),
            description=r.statistic_info.get(statistic) or r.statistic_descriptions.get(statistic) or "",
            today=today.isoformat(), filters_notes=notes, dimension_filtered=dimension_filtered,
            others_count=others, link=link,
            instance={"name": site.name, "url": site.url} if site else None,
            time_zone=site.xdmod_time_zone if site else None,
            series=series, categories=categories, **(probed or {}), **order,
        ))
    except Exception as e:  # an unexpected jsonstore shape costs the chart, never the answer
        log.warning("no chart for %s %s: %s: %s", r.id, statistic, type(e).__name__, e)
        return None
    return payload


def _shown(payload: dict | None) -> dict | None:
    """The payload, unless it is a timeseries with fewer than two values: a single value opens no chart."""
    if payload is None or payload["dataset_type"] != "timeseries":
        return payload
    return payload if sum(p["value"] is not None for s in payload["series"] for p in s["points"]) >= 2 else None


def site_usage(
    client: Client, catalog: Catalog, realm: str, statistic: str, group_by: str,
    start: date, end: date, filters: dict[str, str], site: Site, today: date, cache: DiskCache,
    period: str = "total", identity: Identity | None = None,
) -> UsageAnswer:
    """Site-wide usage. Public (`client.public` carries no token), except for the performance
    realm, which XDMoD only serves to an account and scopes to the jobs that account may see; it
    is answered only when a user is signed in."""
    if realm == PERFORMANCE_REALM and not (identity and identity.username()):
        raise ValueError("performance statistics need a signed-in user")
    if PERSON_DIMENSIONS & ({group_by} | set(filters)):
        raise ValueError("site-wide usage can't be broken down by person; use my_usage for your own jobs")
    statistic = resolve_statistic(catalog, realm, statistic)
    r, end, shortened = _validate(catalog, realm, statistic, group_by, start, end, today)
    # A site may name a person dimension differently; its label still says what it is.
    if any(r.dimensions.get(d, "").strip().lower() in PERSON_LABELS for d in {group_by} | set(filters)):
        raise ValueError("site-wide usage can't be broken down by person; use my_usage for your own jobs")
    if period == "week":
        _refuse_weeks(statistic)
    _refuse_too_many_periods(period, statistic, *_days(period, start, end, today))
    source = client if realm == PERFORMANCE_REALM else client.public
    ids: dict[str, list[str]] = {}
    filter_notes: list[str] = []
    for key, text in filters.items():
        if key not in r.dimensions:
            raise _unknown("filter", key, r.dimensions, catalog)
        values = source.dimension_values(realm, key)
        ids[key] = [match(values, text)]
        name = next((str(v["name"]) for v in values if str(v["id"]) == ids[key][0]), text)
        filter_notes.append(f"{r.dimensions[key]}: {name}")

    unit = UNITS.get(period)
    first, last = _days(period, start, end, today)
    fetch_unit = "Month" if unit == "Month" else "Day" if unit else "Auto"
    rows = _ranges(source, realm, statistic, group_by, first, last, ids, fetch_unit)

    notes = [shortened] if shortened else []
    if realm == PERFORMANCE_REALM:
        notes.append(PERFORMANCE_SCOPE_NOTE)
    resource_ids: list[str] = []
    by_name: dict[str, str] = {}
    if "resource" in ids:
        resource_ids = ids["resource"]
    elif group_by == "resource":
        by_name = {str(v["name"]): str(v["id"]) for v in source.dimension_values(realm, "resource")}
        for row in rows:
            if row.get("resource") in by_name:
                resource_ids.append(by_name[row["resource"]])
            else:
                notes.append(f"resource '{row.get('resource')}' is not in XDMoD's resource list, so its freshness is not shown")
    if not resource_ids:
        resources = Resources(site, source)
        for cluster in site.clusters:
            try:
                resource_ids.append(resources.resource_id(cluster))
            except UnknownCluster:
                notes.append(f"cluster '{cluster}' was not found in XDMoD, so its freshness is not shown")
    fresh = {rid: freshness(source, cache, rid, today) for rid in resource_ids}
    if not any(day for day in fresh.values()):
        notes.append("how recent the data is could not be determined")

    link = None
    if ids:
        notes.append("the XDMoD Usage tab cannot show these filters, so there is no chart link")
    else:
        link = _chart_link(site, realm, statistic, group_by)

    if group_by == "resource" and not by_name and realm == "Jobs":
        by_name = {str(v["name"]): str(v["id"]) for v in source.dimension_values(realm, "resource")}
    names = {rid: name for name, rid in by_name.items()}
    probed = _probed(realm, {names.get(rid, rid): day for rid, day in fresh.items()}, today)

    def chart(others: int, **data) -> dict | None:
        return _chart(r, statistic, group_by, unit, start, end, today, site, filter_notes, group_by in ids, others, link,
                      probed=probed, **data)

    if unit is None:
        groups = aggregate_values(rows, group_by, statistic)
        kept = groups[:MAX_USAGE_ROWS]
        bars = chart(len(groups) - len(kept), categories=kept, **_bucket_order(source, realm, group_by))
        return UsageAnswer(_bucket_rows(rows, bars, group_by, statistic), fresh, link, "; ".join(notes), end, chart=bars)

    kept, others = _rank(aggregate_values(rows, group_by, statistic))
    series_filters = dict(ids)
    if kept and group_by != "none" and group_by not in ids:
        wanted = _group_filter(source.dimension_values(realm, group_by), kept)
        if wanted is not None:
            series_filters[group_by] = wanted
    found = _series(source, realm, statistic, group_by, first, last, series_filters, fetch_unit) if kept else {}
    kept, empty = _with_values(kept, found)
    others += empty
    series = {name: found[name] for name, _ in kept}
    if others:
        notes.append(_left_out(others))
    payload = chart(others, series=series)
    return UsageAnswer(_period_rows(kept, series, group_by, statistic, unit, first, last, drawn=_drawn(series, payload)),
                       fresh, link, "; ".join(notes), last, unit=unit, start=first, others_count=others,
                       chart=_shown(payload))


def my_usage(
    client: Client, catalog: Catalog, resources: Resources, identity: Identity, clusters: list[str],
    realm: str, statistic: str, group_by: str, start: date, end: date, today: date, cache: DiskCache,
    period: str = "total", site: Site | None = None,
) -> UsageAnswer:
    """The signed-in user's usage: one request per cluster, each with exactly that
    user's username and that cluster's resource ID, rows kept per cluster.

    The chart has one bar or line per cluster when there is no group-by, with the dimension
    called resource; grouped by resource across several clusters it is the same chart, since each
    cluster's only group is its own resource. With another group-by it charts one cluster's groups,
    and across several clusters there is no chart, since their groups can't share one ranking."""
    username = identity.username()
    if not username:
        raise NoIdentityError(identity.reason())
    statistic = resolve_statistic(catalog, realm, statistic)
    r, end, shortened = _validate(catalog, realm, statistic, group_by, start, end, today)
    # XDMoD skips a filter for a dimension the realm lacks, which would return everyone's
    # numbers as the user's. The built-in list has no username dimension, but it only
    # stands in when the token was rejected and the request itself then says so.
    missing = [d for d in ("username", "resource") if d not in r.dimensions]
    if missing and catalog.source == "xdmod":
        raise ValueError(
            f"realm {realm} has no {' or '.join(missing)} dimension, so XDMoD cannot narrow it to your own jobs; "
            "my_usage does not support this realm"
        )
    if not clusters:
        raise ValueError("name at least one cluster")
    if period == "week":
        _refuse_weeks(statistic)
    _refuse_too_many_periods(period, statistic, *_days(period, start, end, today))
    resource_ids = {cluster: resources.resource_id(cluster) for cluster in dict.fromkeys(clusters)}

    unit = UNITS.get(period)
    first, last = _days(period, start, end, today)
    fetch_unit = "Month" if unit == "Month" else "Day" if unit else "Auto"
    rows: list[dict] = []
    found: dict[str, list[dict]] = {}
    fresh: dict[str, date | None] = {}
    for cluster, resource_id in resource_ids.items():
        found[cluster] = _ranges(client, realm, statistic, group_by, first, last, user_filters(username, resource_id),
                                 fetch_unit)
        rows.extend({"cluster": cluster, **row} for row in found[cluster])
        fresh[resource_id] = freshness(client, cache, resource_id, today)
    notes = [shortened] if shortened else []
    several = len(resource_ids) > 1
    if several:
        notes.append("rows are per cluster and not summed, because some statistics (averages) cannot be added")
    own = ["your own jobs"]
    # The probe's last days, by the names the chart uses: a cluster, or on a single cluster's resource
    # group-by the resource. Several clusters by resource draw the per-cluster chart, named by cluster.
    days = {c: fresh[rid] for c, rid in resource_ids.items()}
    if group_by == "resource" and not several:
        days = {str(row["resource"]): fresh[resource_ids[c]] for c, rs in found.items() for row in rs}
    probed = _probed(realm, days, today)

    def chart(dimension: str, notes: list[str], others: int, **data) -> dict | None:
        return _chart(r, statistic, dimension, unit, start, end, today, site, notes,
                      dimension in ("username", "resource") and group_by != "none", others, None,
                      probed=probed, **data)

    if group_by == "none" or (group_by == "resource" and several):
        # One bar or line per cluster, named by cluster, ranked by value. Grouped by resource, each
        # cluster's one group is its own resource, so it is this same chart.
        kept, others = _rank([(c, v) for c, rs in found.items() for _, v in aggregate_values(rs, group_by, statistic)])
        if unit is None:
            # The text lists the clusters in the chart's order.
            order = {c: n for n, (c, _) in enumerate(kept)}
            rows.sort(key=lambda row: order.get(row["cluster"], len(order)))
            return UsageAnswer(rows, fresh, None, "; ".join(notes), end, chart=chart("resource", own, others, categories=kept))
        series = {}
        for cluster, _ in kept:
            got = _series(client, realm, statistic, "none", first, last, user_filters(username, resource_ids[cluster]),
                          fetch_unit)
            series[cluster] = next(iter(got.values()), {})
        kept, empty = _with_values(kept, series)
        others += empty
        series = {name: series[name] for name, _ in kept}
        payload = chart("resource", own, others, series=series)
        drawn = _drawn(series, payload)
        period_rows = [row for name, value in kept
                       for row in _period_rows([(name, value)], series, group_by, statistic, unit, first, last, cluster=name,
                                               drawn=drawn)]
        if group_by == "resource":
            # The chart names a cluster; the rows also say which resource it is, for the text's label.
            named = {c: str(row["resource"]) for c, rs in found.items() for row in rs[:1] if "resource" in row}
            period_rows = [{**row, "resource": named.get(row["cluster"], row["cluster"])} for row in period_rows]
        if others:
            notes.append(_left_out(others))
        return UsageAnswer(period_rows, fresh, None, "; ".join(notes), last, unit=unit, start=first,
                           others_count=others, chart=_shown(payload))

    if unit is None:
        bars = None
        if not several:
            (cluster, rs), = found.items()
            groups = aggregate_values(rs, group_by, statistic)
            kept = groups[:MAX_USAGE_ROWS]
            bars = chart(group_by, own + [f"on {cluster}"], len(groups) - len(kept), categories=kept,
                         **_bucket_order(client, realm, group_by))
            rows = _bucket_rows(rows, bars, group_by, statistic, {"cluster": cluster})
        return UsageAnswer(rows, fresh, None, "; ".join(notes), end, chart=bars)

    period_rows, others_total, values = [], 0, None
    for cluster, rs in found.items():
        kept, others = _rank(aggregate_values(rs, group_by, statistic))
        others_total += others
        filters = user_filters(username, resource_ids[cluster])
        # The username and resource filters are never widened; any other group-by is narrowed to the kept groups.
        if kept and group_by not in filters:
            if values is None:
                values = client.dimension_values(realm, group_by)
            wanted = _group_filter(values, kept)
            if wanted is not None:
                filters[group_by] = wanted
        got = _series(client, realm, statistic, group_by, first, last, filters, fetch_unit) if kept else {}
        kept, empty = _with_values(kept, got)
        others_total += empty
        series = {name: got[name] for name, _ in kept}
        # Each cluster's text follows the chart that cluster's groups would draw.
        payload = chart(group_by, own + [f"on {cluster}"], others_total, series=series)
        period_rows += _period_rows(kept, series, group_by, statistic, unit, first, last, cluster=cluster,
                                    drawn=_drawn(series, payload))
    if others_total:
        notes.append(_left_out(others_total))
    # Across several clusters there is no chart: their groups can't share one ranking.
    lines = None if several else _shown(payload)
    return UsageAnswer(period_rows, fresh, None, "; ".join(notes), last, unit=unit, start=first,
                       others_count=others_total, chart=lines)
