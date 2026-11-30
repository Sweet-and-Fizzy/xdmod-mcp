from datetime import date, timedelta

import httpx

from xdmod_mcp.cache import DiskCache
from xdmod_mcp.catalog import freshness, load_catalog
from xdmod_mcp.client import Client
from helpers import fixture, recorder


def fixture_client(name: str, token: str | None = "7.s", seen: list | None = None) -> Client:
    seen = [] if seen is None else seen
    return Client("https://x", token, transport=recorder(seen, fixture(name)))


def recording_client(seen: list, name: str, token: str | None = None) -> Client:
    return fixture_client(name, token, seen)


def descriptions_of(realm) -> list:
    return [realm.statistic_descriptions.get(s) for s in realm.statistics]


def test_catalog_keeps_unknown_statistics_without_a_description(tmp_path):
    cat = load_catalog(fixture_client("get_dw_descripter.json"), DiskCache(tmp_path, "n"))
    jobs = cat.realms["Jobs"]
    assert cat.source == "xdmod"
    assert "job_count" in jobs.statistics and jobs.description
    assert jobs.statistics["job_count"] == "Number of Jobs Ended"
    assert jobs.dimensions["resource"] == "Resource"
    assert any(d is None for d in descriptions_of(jobs))  # utilization has no local description
    assert jobs.statistic_descriptions["job_count"]


def test_catalog_drops_descriptions_for_ids_xdmod_does_not_report(tmp_path):
    cat = load_catalog(fixture_client("get_dw_descripter.json"), DiskCache(tmp_path, "n"))
    jobs = cat.realms["Jobs"]
    assert "total_gpu_hours" not in jobs.statistics  # trimmed from the fixture
    assert "total_gpu_hours" not in jobs.statistic_descriptions
    assert set(jobs.statistic_descriptions) <= set(jobs.statistics)


def test_catalog_is_cached_for_a_day(tmp_path):
    seen = []
    cache = DiskCache(tmp_path, "n")
    first = load_catalog(fixture_client("get_dw_descripter.json", seen=seen), cache)
    second = load_catalog(fixture_client("get_dw_descripter.json", seen=seen), cache)
    assert len(seen) == 1
    assert second == first


def test_public_client_makes_no_request_and_gets_the_built_in_catalog(tmp_path):
    seen = []
    cat = load_catalog(fixture_client("get_dw_descripter.json", token=None, seen=seen), DiskCache(tmp_path, "n"))
    assert seen == []
    assert cat.source == "built-in"
    jobs = cat.realms["Jobs"]
    for s in ("job_count", "total_cpu_hours", "avg_waitduration_hours", "avg_wallduration_hours", "avg_processors"):
        assert jobs.statistic_descriptions[s] and s in jobs.statistics
    for d in ("none", "resource", "queue", "person", "pi", "jobsize", "jobwalltime"):
        assert d in jobs.dimensions


def test_freshness_is_the_last_day_with_jobs_and_uses_the_public_client(tmp_path):
    seen = []
    day = freshness(recording_client(seen, "get_data_timeseries_resource.json", token="7.s"), DiskCache(tmp_path, "n"), "1", date(2017, 1, 5))
    assert day == date(2017, 1, 1)
    assert seen and all("authorization" not in r.headers for r in seen)
    assert all(r.url.params["resource_filter"] == "1" for r in seen)
    assert seen[0].url.params["start_date"] == (date(2017, 1, 5) - timedelta(days=60)).isoformat()


def test_freshness_is_cached(tmp_path):
    seen = []
    cache = DiskCache(tmp_path, "n")
    c = recording_client(seen, "get_data_timeseries_resource.json")
    assert freshness(c, cache, "1", date(2017, 1, 5)) == date(2017, 1, 1)
    assert freshness(c, cache, "1", date(2017, 1, 5)) == date(2017, 1, 1)
    assert len(seen) == 1


def test_freshness_is_none_without_jobs(tmp_path):
    empty = Client("https://x", None, transport=httpx.MockTransport(
        lambda r: httpx.Response(200, json={"success": True, "records": []})))
    assert freshness(empty, DiskCache(tmp_path, "n"), "1", date(2017, 1, 5)) is None
    zeros = Client("https://x", None, transport=httpx.MockTransport(
        lambda r: httpx.Response(200, json={"success": True, "records": [{"day": "2017-01-01", "dimension_column_0": "0"}]})))
    assert freshness(zeros, DiskCache(tmp_path, "m"), "1", date(2017, 1, 5)) is None


def test_freshness_asks_for_daily_rows(tmp_path):
    seen = []
    freshness(recording_client(seen, "get_data_timeseries_resource.json"), DiskCache(tmp_path, "n"), "1", date(2017, 1, 5))
    assert seen[0].url.params["aggregation_unit"] == "Day"


def test_descriptions_for_ids_xdmod_does_not_report_are_dropped(tmp_path, monkeypatch):
    from xdmod_mcp import catalog

    real = catalog._local()
    real["Jobs"]["statistics"]["only_in_toml"] = {"label": "Only here", "description": "Not in XDMoD."}
    monkeypatch.setattr(catalog, "_local", lambda: real)
    from_xdmod = load_catalog(fixture_client("get_dw_descripter.json"), DiskCache(tmp_path, "n")).realms["Jobs"]
    assert "only_in_toml" not in from_xdmod.statistics
    assert "only_in_toml" not in from_xdmod.statistic_descriptions
    built_in = load_catalog(fixture_client("get_dw_descripter.json", token=None), DiskCache(tmp_path, "m")).realms["Jobs"]
    assert built_in.statistic_descriptions["only_in_toml"] == "Not in XDMoD."


def test_an_unparseable_descriptor_is_an_error_and_is_not_cached(tmp_path):
    import pytest
    from xdmod_mcp.client import UnexpectedResponse
    cache = DiskCache(tmp_path, "n")
    bad = Client("https://x", "7.s", transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"success": True, "data": [{}]})))
    with pytest.raises(UnexpectedResponse, match="descriptor"):
        load_catalog(bad, cache)
    assert cache.get("descriptor", timedelta(hours=1)) is None
    assert load_catalog(fixture_client("get_dw_descripter.json"), cache).source == "xdmod"


def test_a_rejected_token_falls_back_to_the_built_in_catalog_with_a_note(tmp_path):
    rejected = Client("https://x", "7.s", transport=httpx.MockTransport(lambda r: httpx.Response(401, json={"message": "no"})))
    cat = load_catalog(rejected, DiskCache(tmp_path, "n"))
    assert cat.source == "built-in" and "expired" in cat.note
