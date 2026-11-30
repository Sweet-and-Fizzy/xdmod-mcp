import json
from datetime import date
from importlib import resources

import jsonschema
import pytest

from xdmod_mcp.charts import STATISTICS, build_chart, is_additive

CONTRACT = resources.files("xdmod_mcp").joinpath("xdmod_charts")
SCHEMA = json.loads(CONTRACT.joinpath("schema", "chart-payload.v1.json").read_text())
FIXTURES = {
    f.name: fx
    for f in sorted(CONTRACT.joinpath("fixtures").iterdir(), key=lambda f: f.name)
    if f.name.endswith(".json") and "py" in (fx := json.loads(f.read_text()))["producers"]
}


def comparable(payload: dict) -> dict:
    """fixtures/README.md: warnings are compared by their ordered codes; the text is each producer's own."""
    out = dict(payload)
    if "warnings" in out:
        out["warnings"] = [w["code"] for w in out["warnings"]]
    return out


def build(input: dict) -> dict:
    """build_chart, with every payload held to the vendored schema."""
    payload = build_chart(input)
    jsonschema.Draft202012Validator(SCHEMA).validate(payload)
    return payload


def weekly(
    start: str, end: str, values: dict[str, float], today: str = "2026-11-27", statistic: str = "total_cpu_hours"
) -> dict:
    return {
        "request": {
            "realm": "Jobs",
            "statistic": statistic,
            "group_by": "queue",
            "dataset_type": "timeseries",
            "start_date": start,
            "end_date": end,
            "unit": "Week",
            "filters_notes": [],
            "dimension_filtered": False,
            "offset": 0,
            "limit": 8,
        },
        "label": "CPU Hours: Total",
        "description": "The total core time, in hours, of jobs that ended.",
        "today": today,
        "series": [{"name": "queue-a", "values": values}],
        "others_count": 0,
        "has_more": False,
        "latest_data_day": None,
        "resource_days": None,
        "link": None,
        "time_zone": None,
        "instance": None,
    }


def test_there_are_py_fixtures():
    assert len(FIXTURES) > 40
    assert {"week-total-midweek-start.json", "week-total-midweek-end.json", "week-total-incomplete-last.json"} <= set(FIXTURES)


@pytest.mark.parametrize("name", FIXTURES)
def test_every_shared_fixture_for_py_builds_to_its_expected_payload(name):
    fx = FIXTURES[name]
    assert comparable(build(fx["input"])) == comparable(fx["expected"])


def test_warnings_carry_xdmod_mcps_own_text():
    payload = build(FIXTURES["warnings-all-three.json"]["input"])
    texts = [w["text"] for w in payload["warnings"]]
    assert len(texts) == 3 and all(texts)
    assert not any("ACE" in t or "ACCESS" in t for t in texts)


def test_weeks_start_on_monday_and_a_range_starting_wednesday_counts_from_the_monday_before():
    payload = build(weekly("2026-10-07", "2026-10-20", {"2026-10-07": 1}))
    assert payload["unit"] == "Week"
    assert payload["counted"] == {"start": "2026-10-05", "end": "2026-10-25"}
    starts = [p["start"] for p in payload["series"][0]["points"]]
    assert starts == ["2026-10-05", "2026-10-12", "2026-10-19"]
    assert all(date.fromisoformat(s).weekday() == 0 for s in starts)


def test_a_week_summed_from_days_equals_the_sum_of_its_seven_daily_values():
    days = {f"2026-10-{d:02d}": v for d, v in zip(range(5, 12), [1.5, 2, 0, 4.25, 3, 0.5, 6])}
    payload = build(weekly("2026-10-05", "2026-10-11", days))
    assert payload["series"][0]["points"] == [{"start": "2026-10-05", "value": sum(days.values())}]


def test_a_day_off_the_week_grid_is_an_error():
    with pytest.raises(ValueError):
        build(weekly("2026-10-05", "2026-10-11", {"2026-10-12": 1}))


@pytest.mark.parametrize("statistic", ["avg_wallduration_hours", "active_person_count", "allocated_su", "new_thing_rate"])
def test_a_statistic_that_is_not_additive_is_refused_in_weeks(statistic):
    with pytest.raises(ValueError, match="weeks"):
        build(weekly("2026-10-05", "2026-10-11", {"2026-10-05": 2.0, "2026-10-06": 4.0}, statistic=statistic))


def test_weeks_end_at_the_week_containing_today_when_the_range_runs_past_it():
    payload = build(weekly("2026-11-16", "2026-12-20", {"2026-11-16": 1, "2026-11-26": 2}, today="2026-11-27"))
    assert payload["requested"] == {"start": "2026-11-16", "end": "2026-12-20"}
    assert payload["counted"] == {"start": "2026-11-16", "end": "2026-11-29"}
    assert [p["start"] for p in payload["series"][0]["points"]] == ["2026-11-16", "2026-11-23"]
    assert payload["last_period_incomplete"] is True


def test_an_instance_without_an_https_url_is_left_out():
    input = weekly("2026-10-05", "2026-10-11", {"2026-10-05": 1})
    input["instance"] = {"name": "Test XDMoD", "url": "http://xdmod.example"}
    assert "instance" not in build(input)
    input["instance"] = {"name": "Test XDMoD", "url": "https://xdmod.example"}
    assert build(input)["instance"] == {"name": "Test XDMoD", "url": "https://xdmod.example"}


def test_is_additive_reads_the_shared_statistics():
    assert STATISTICS["total_cpu_hours"]["unit"] == "core-hours"
    assert is_additive("total_cpu_hours") and is_additive("job_count")
    assert not is_additive("avg_wallduration_hours")
    assert not is_additive("active_person_count")
    assert not is_additive("allocated_su")
