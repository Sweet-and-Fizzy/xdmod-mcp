"""Job performance (SUPReMM) data: which of the site's statistics answer each plain question.

Sites name the same measure differently, so each role lists candidate statistic IDs in
order and the first one in the site's catalog wins. This table is the only place SUPREMM
statistic IDs are written; everything else asks for a role.
"""

from __future__ import annotations

from datetime import date

from xdmod_mcp.catalog import Catalog
from xdmod_mcp.client import Client
from xdmod_mcp.resources import user_filters

REALM = "SUPREMM"

ROLES: dict[str, tuple[str, ...]] = {
    "cpu_user": ("avg_percent_cpu_user",),
    "cpu_idle": ("avg_percent_cpu_idle",),
    "cpu_imbalance": ("avg_cpuuserimb_per_core",),
    "peak_memory": ("avg_max_memory_per_core",),
    "memory_per_core": ("avg_memory_per_core",),
    "gpu_use": ("avg_percent_gpu_usage", "avg_percent_gpu_active", "avg_percent_gpu0_nv_utilization"),
    "wall_time_accuracy": ("wall_time_accuracy",),
}


# The raw-data export names SUPREMM columns by alias, which is not the column label it returns
# (local_job_id comes back as "Local Job Id", end_time_ts as "End Time (Timestamp)").
PERF_FIELDS = [
    "local_job_id", "Resource", "end_time_ts", "Application", "cpu_user", "cpu_system", "cpu_idle", "cpu_user_cv",
    "max_memory", "memory_used", "gpu_usage",
]


def summaries(
    client: Client, username: str, resource_id: str, start: date, end: date, max_rows: int,
    **callbacks,
) -> tuple[list[dict], bool]:
    """The signed-in user's job summaries on one resource, and whether `max_rows` cut them short: one
    request, always carrying the signed-in user's username and one resource."""
    return client.raw(REALM, start, end, user_filters(username, resource_id), PERF_FIELDS, max_rows, **callbacks)


def has_performance(catalog: Catalog) -> bool:
    return catalog.source == "xdmod" and REALM in catalog.realms


def role_statistics(catalog: Catalog) -> dict[str, str | None]:
    realm = catalog.realms.get(REALM) if has_performance(catalog) else None
    available = realm.statistics if realm else {}
    return {role: next((sid for sid in ids if sid in available), None) for role, ids in ROLES.items()}


def resolve_statistic(catalog: Catalog, realm: str, statistic: str) -> str:
    if realm != REALM or statistic not in ROLES:
        return statistic
    found = role_statistics(catalog)[statistic]
    if found is None:
        raise ValueError(f"this XDMoD has no {statistic} statistic")
    return found
