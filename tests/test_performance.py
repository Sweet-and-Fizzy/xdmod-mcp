import pytest

from xdmod_mcp.performance import ROLES, has_performance, resolve_statistic, role_statistics


def test_roles_resolve_to_the_instances_own_ids(supremm_catalog):
    assert role_statistics(supremm_catalog)["gpu_use"] == "avg_percent_gpu_active"  # stock 11.0.4 name
    assert role_statistics(supremm_catalog)["peak_memory"] == "avg_max_memory_per_core"


def test_access_gpu_name_wins_when_present(supremm_catalog):
    supremm_catalog.realms["SUPREMM"].statistics["avg_percent_gpu_usage"] = "GPU usage"
    assert role_statistics(supremm_catalog)["gpu_use"] == "avg_percent_gpu_usage"


def test_a_missing_role_is_none_and_resolving_it_says_so(supremm_catalog):
    for sid in ROLES["gpu_use"]:
        supremm_catalog.realms["SUPREMM"].statistics.pop(sid, None)
    assert role_statistics(supremm_catalog)["gpu_use"] is None
    with pytest.raises(ValueError, match="this XDMoD has no gpu_use statistic"):
        resolve_statistic(supremm_catalog, "SUPREMM", "gpu_use")


def test_ids_and_other_realms_pass_through(supremm_catalog):
    assert resolve_statistic(supremm_catalog, "SUPREMM", "avg_percent_cpu_idle") == "avg_percent_cpu_idle"
    assert resolve_statistic(supremm_catalog, "Jobs", "cpu_idle") == "cpu_idle"
    assert resolve_statistic(supremm_catalog, "SUPREMM", "cpu_idle") == "avg_percent_cpu_idle"


def test_no_supremm_realm_means_no_performance(jobs_only_catalog):
    assert not has_performance(jobs_only_catalog)
    assert set(role_statistics(jobs_only_catalog).values()) == {None}


def test_the_supremm_realm_means_performance(supremm_catalog):
    assert has_performance(supremm_catalog)
