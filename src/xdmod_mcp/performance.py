"""Job performance (SUPReMM) data: which of the site's statistics answer each plain question.

Sites name the same measure differently, so each role lists candidate statistic IDs in
order and the first one in the site's catalog wins. This table is the only place SUPREMM
statistic IDs are written; everything else asks for a role.
"""

from __future__ import annotations

from xdmod_mcp.catalog import Catalog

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
