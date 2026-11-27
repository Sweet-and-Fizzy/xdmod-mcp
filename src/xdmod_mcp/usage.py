"""Usage questions: site-wide through XDMoD's public view, and the signed-in user's own.

Statistics are not all additive (averages, for one), so rows from different clusters
are returned side by side and never summed.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from urllib.parse import urlencode

from xdmod_mcp.cache import DiskCache
from xdmod_mcp.catalog import Catalog, Realm, freshness
from xdmod_mcp.client import Client
from xdmod_mcp.config import Site
from xdmod_mcp.identity import Identity
from xdmod_mcp.jobs import NoIdentityError
from xdmod_mcp.names import match
from xdmod_mcp.resources import Resources, UnknownCluster, user_filters

MAX_LISTED = 20


@dataclass
class UsageAnswer:
    rows: list[dict]
    fresh_through: dict[str, date | None]  # resource ID -> last loaded day
    chart_link: str | None
    note: str = ""
    end: date | None = None  # the last day actually asked for, when it was cut back to today


def _unknown(kind: str, name: str, known, catalog: Catalog) -> ValueError:
    listed = sorted(known)
    text = f"unknown {kind} '{name}'; known: {', '.join(listed[:MAX_LISTED])}"
    if len(listed) > MAX_LISTED:
        text += ", ..."
    if catalog.source == "built-in":
        text += ". This is the package's built-in list, so the site's XDMoD may know more"
    return ValueError(text)


def _validate(catalog: Catalog, realm: str, statistic: str, group_by: str, start: date, end: date, today: date) -> tuple[Realm, date, str]:
    """The realm, the end to use, and a note when the end was cut back to today."""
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


def site_usage(
    client: Client, catalog: Catalog, realm: str, statistic: str, group_by: str,
    start: date, end: date, filters: dict[str, str], site: Site, today: date, cache: DiskCache,
) -> UsageAnswer:
    """Site-wide usage. Always public: `client.public` carries no token."""
    r, end, shortened = _validate(catalog, realm, statistic, group_by, start, end, today)
    public = client.public
    ids: dict[str, list[str]] = {}
    for key, text in filters.items():
        if key not in r.dimensions:
            raise _unknown("filter", key, r.dimensions, catalog)
        ids[key] = [match(public.dimension_values(realm, key), text)]

    rows = public.aggregate(realm, statistic, group_by, start, end, ids)

    notes = [shortened] if shortened else []
    resource_ids: list[str] = []
    if "resource" in ids:
        resource_ids = ids["resource"]
    elif group_by == "resource":
        by_name = {str(v["name"]): str(v["id"]) for v in public.dimension_values(realm, "resource")}
        for row in rows:
            if row.get("resource") in by_name:
                resource_ids.append(by_name[row["resource"]])
            else:
                notes.append(f"resource '{row.get('resource')}' is not in XDMoD's resource list, so its freshness is not shown")
    if not resource_ids:
        resources = Resources(site, public)
        for cluster in site.clusters:
            try:
                resource_ids.append(resources.resource_id(cluster))
            except UnknownCluster:
                notes.append(f"cluster '{cluster}' was not found in XDMoD, so its freshness is not shown")
    fresh = {rid: freshness(public, cache, rid, today) for rid in resource_ids}
    if not any(day for day in fresh.values()):
        notes.append("how recent the data is could not be determined")

    link = None
    if ids:
        notes.append("the XDMoD Usage tab cannot show these filters, so there is no chart link")
    else:
        link = _chart_link(site, realm, statistic, group_by)
    return UsageAnswer(rows, fresh, link, "; ".join(notes), end)


def my_usage(
    client: Client, catalog: Catalog, resources: Resources, identity: Identity, clusters: list[str],
    realm: str, statistic: str, group_by: str, start: date, end: date, today: date, cache: DiskCache,
) -> UsageAnswer:
    """The signed-in user's usage: one request per cluster, each with exactly that
    user's username and that cluster's resource ID, rows kept per cluster."""
    username = identity.username()
    if not username:
        raise NoIdentityError(identity.reason())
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
    resource_ids = {cluster: resources.resource_id(cluster) for cluster in dict.fromkeys(clusters)}

    rows: list[dict] = []
    fresh: dict[str, date | None] = {}
    for cluster, resource_id in resource_ids.items():
        found = client.aggregate(realm, statistic, group_by, start, end, user_filters(username, resource_id))
        rows.extend({"cluster": cluster, **row} for row in found)
        fresh[resource_id] = freshness(client, cache, resource_id, today)
    notes = [shortened] if shortened else []
    if len(resource_ids) > 1:
        notes.append("rows are per cluster and not summed, because some statistics (averages) cannot be added")
    return UsageAnswer(rows, fresh, None, "; ".join(notes), end)
