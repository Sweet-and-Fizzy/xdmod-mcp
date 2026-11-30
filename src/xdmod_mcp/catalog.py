"""What can be asked of XDMoD: realms, statistics and group-bys.

With a token the list comes from XDMoD's descriptor (not served publicly on
11.0.4), with local plain-language descriptions added. Without one it is the
built-in list from descriptions.toml.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from datetime import date, timedelta
from importlib import resources
from typing import Literal

from xdmod_mcp.cache import DiskCache
from xdmod_mcp.client import Client, TokenRejected, UnexpectedResponse

CATALOG_MAX_AGE = timedelta(hours=24)
FRESHNESS_MAX_AGE = timedelta(hours=6)
FRESHNESS_WINDOW = timedelta(days=60)


@dataclass
class Realm:
    id: str
    name: str
    statistics: dict[str, str]  # id -> label
    dimensions: dict[str, str]  # id -> label
    description: str | None = None
    statistic_descriptions: dict[str, str | None] = field(default_factory=dict)
    statistic_info: dict[str, str] = field(default_factory=dict)  # XDMoD's own descriptions, as HTML


@dataclass
class Catalog:
    realms: dict[str, Realm]
    source: Literal["xdmod", "built-in"]
    note: str = ""


def _local() -> dict:
    return tomllib.loads(resources.files("xdmod_mcp").joinpath("descriptions.toml").read_text())["realms"]


def _built_in() -> Catalog:
    realms = {}
    for rid, r in _local().items():
        if not r.get("built_in", True):
            continue  # only described locally, never offered without the site's own descriptor
        stats = r.get("statistics", {})
        realms[rid] = Realm(
            id=rid,
            name=r.get("name", rid),
            statistics={s: v["label"] for s, v in stats.items()},
            dimensions=dict(r.get("dimensions", {})),
            description=r.get("description"),
            statistic_descriptions={s: v.get("description") for s, v in stats.items()},
        )
    return Catalog(realms, "built-in")


def _from_descriptor(descriptor: dict, local: dict) -> Catalog:
    realms = {}
    for rid, r in descriptor["data"][0]["realms"].items():
        mine = local.get(rid, {})
        stats = {s: m.get("text", s) for s, m in r.get("metrics", {}).items()}
        realms[rid] = Realm(
            id=rid,
            name=r.get("text", rid),
            statistics=stats,
            dimensions={d: v.get("text", d) for d, v in r.get("dimensions", {}).items()},
            description=mine.get("description"),
            statistic_descriptions={
                s: mine.get("statistics", {}).get(s, {}).get("description") for s in stats
            },
            statistic_info={s: m["info"] for s, m in r.get("metrics", {}).items() if isinstance(m.get("info"), str)},
        )
    return Catalog(realms, "xdmod")


def _parsed(descriptor) -> Catalog | None:
    try:
        return _from_descriptor(descriptor, _local())
    except (KeyError, IndexError, TypeError, AttributeError):
        return None


def load_catalog(client: Client, cache: DiskCache) -> Catalog:
    if not client.has_token:
        return _built_in()
    cached = cache.get("descriptor", CATALOG_MAX_AGE)
    catalog = _parsed(cached) if cached is not None else None
    if catalog is not None:
        return catalog
    try:
        descriptor = client.descriptor()
    except TokenRejected:
        built_in = _built_in()
        built_in.note = "your XDMoD connection has expired or was revoked, so the built-in list is shown; reconnect for the site's own"
        return built_in
    catalog = _parsed(descriptor)
    if catalog is None:
        raise UnexpectedResponse("XDMoD returned a descriptor in an unexpected shape")
    cache.put("descriptor", descriptor)  # only a descriptor that parsed is kept
    return catalog


def freshness(client: Client, cache: DiskCache, resource_id: str, today: date) -> date | None:
    """The last day in the past 60 with jobs on the resource, or None. Always public."""
    key = f"freshness:{resource_id}:{today.isoformat()}"
    cached = cache.get(key, FRESHNESS_MAX_AGE)
    if cached is not None:
        return date.fromisoformat(cached["day"]) if cached["day"] else None
    rows = client.public.aggregate(
        "Jobs", "job_count", "resource", today - FRESHNESS_WINDOW, today,
        {"resource": [resource_id]}, timeseries=True, aggregation_unit="Day",
    )
    days = [r["day"] for r in rows if _has_jobs(r)]
    last = max(days) if days else None
    cache.put(key, {"day": last})
    return date.fromisoformat(last) if last else None


def _has_jobs(row: dict) -> bool:
    try:
        return float(row["dimension_column_0"]) > 0 and bool(row["day"])
    except (KeyError, TypeError, ValueError):
        return False
