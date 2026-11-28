import json

import pytest

from helpers import fixture
import logging

from xdmod_mcp import chart_input
from xdmod_mcp.chart_input import (
    MAX_SERIES, aggregate_values, denominator, gap_empty_periods, period_values, timeseries_values, to_builder_input,
)
from xdmod_mcp.charts import build_chart

TOTAL = json.loads(fixture("get_data_timeseries_day_resource_total.json"))
AVERAGE = json.loads(fixture("get_data_timeseries_day_resource_average.json"))


def builder_input(statistic: str, series: dict, **overrides) -> dict:
    args = {
        "realm": "Jobs", "statistic": statistic, "dimension": "resource", "unit": "Day",
        "start": "2026-11-02", "end": "2026-11-22", "label": "Wait Hours: Per Job", "description": "",
        "today": "2026-11-28", "filters_notes": [], "dimension_filtered": False, "others_count": 0,
        "link": None, "instance": None, "time_zone": None, "series": series,
    }
    args.update(overrides)
    return to_builder_input(**args)


def test_the_series_limit_is_the_palette_size():
    assert MAX_SERIES == 8


def test_a_jsonstore_timeseries_maps_dimension_columns_to_series_names_from_columns_header():
    # In the recorded answer frearson is dimension_column_1 and hpc dimension_column_0, so the
    # header's dataIndex names each column, not its position.
    series = timeseries_values(TOTAL)
    assert list(series) == ["frearson", "hpc"]
    assert series["hpc"]["2026-11-02"] == 3 and "2026-11-02" not in series["frearson"]
    assert series["frearson"]["2026-11-08"] == 5 and "2026-11-08" not in series["hpc"]
    assert sum(series["hpc"].values()) == 48 and sum(series["frearson"].values()) == 38


def test_a_series_name_that_itself_contains_brackets_keeps_them():
    data = {
        "columns": [
            {"header": "Day", "dataIndex": "day"},
            {"header": "[gpu [a100]] Number of Jobs Ended", "dataIndex": "dimension_column_0"},
            {"header": "[[test] queue] Number of Jobs Ended", "dataIndex": "dimension_column_1"},
        ],
        "records": [{"day": "2026-11-02", "dimension_column_0": "4", "dimension_column_1": "1"}],
    }
    assert timeseries_values(data) == {"gpu [a100]": {"2026-11-02": 4}, "[test] queue": {"2026-11-02": 1}}


def test_a_month_answer_is_keyed_by_the_first_of_the_month():
    data = {
        "columns": [{"header": "Month", "dataIndex": "month"}, {"header": "[hpc] Number of Jobs Ended", "dataIndex": "dimension_column_0"}],
        "records": [{"month": "2026-10", "dimension_column_0": "3"}, {"month": "2026-11", "dimension_column_0": "69"}],
    }
    assert timeseries_values(data) == {"hpc": {"2026-10-01": 3, "2026-11-01": 69}}


def test_a_period_given_twice_for_one_series_is_an_error():
    data = {
        "columns": [{"header": "Day", "dataIndex": "day"}, {"header": "[hpc] Number of Jobs Ended", "dataIndex": "dimension_column_0"}],
        "records": [{"day": "2026-11-02", "dimension_column_0": "3"}, {"day": "2026-11-02", "dimension_column_0": "4"}],
    }
    with pytest.raises(ValueError, match="2026-11-02"):
        timeseries_values(data)


def test_an_empty_dataset_has_no_series_or_categories():
    assert timeseries_values(json.loads(fixture("get_data_timeseries_empty.json"))) == {}
    records = json.loads(fixture("get_data_aggregate_empty.json"))["records"]
    assert aggregate_values(records, "resource", "job_count") == []


def test_aggregate_records_are_keyed_by_dimension_name_with_values_parsed():
    records = json.loads(fixture("get_data_aggregate_queue_user.json"))["records"]
    assert aggregate_values(records, "queue", "job_count") == [("cpu", 21), ("gpu", 10), ("debug", 3)]


def test_an_averages_empty_day_is_a_gap_whatever_jsonstore_sends_for_it():
    # On 2016-12-27 mortorq ran jobs but started none: XDMoD sends its average wait as "0.00000000",
    # and its started_job_count is 0. frearson started one job, with a real (tiny) wait.
    average = timeseries_values(json.loads(fixture("get_data_timeseries_ci_resource_average.json")))
    started = timeseries_values(json.loads(fixture("get_data_timeseries_ci_resource_started.json")))
    assert average["mortorq"]["2016-12-27"] == 0 and started["mortorq"]["2016-12-27"] == 0
    gapped = gap_empty_periods(average, started)
    assert "2016-12-27" not in gapped["mortorq"] and gapped["frearson"]["2016-12-27"] > 0
    assert period_values(gapped["mortorq"], ["2016-12-27", "2016-12-28"], "avg_waitduration_hours") == [None, 1.54002315]


def test_an_averages_real_zero_is_kept_when_jobs_were_counted():
    # 2026-11-07: hpc started one job that waited 0 hours; 2026-11-05: frearson started none.
    average = timeseries_values(AVERAGE)
    started = timeseries_values(json.loads(fixture("get_data_timeseries_day_resource_started.json")))
    assert average["hpc"]["2026-11-07"] == 0 and average["frearson"]["2026-11-05"] == 0
    gapped = gap_empty_periods(average, started)
    assert gapped["hpc"]["2026-11-07"] == 0 and "2026-11-05" not in gapped["frearson"]


def test_each_average_is_counted_by_its_own_denominator():
    assert denominator("Jobs", "avg_waitduration_hours") == "started_job_count"
    assert denominator("Jobs", "avg_wallduration_hours") == "running_job_count"
    assert denominator("Jobs", "avg_cpu_hours") == "running_job_count"
    assert denominator("Jobs", "job_count") is None


def test_an_average_with_no_known_denominator_is_logged_once(caplog, monkeypatch):
    monkeypatch.setattr(chart_input, "_UNCOUNTED", set())
    with caplog.at_level(logging.WARNING, logger="xdmod_mcp.chart_input"):
        assert denominator("Jobs", "utilization") is None
        assert denominator("Jobs", "utilization") is None
    assert [r.message for r in caplog.records if "utilization" in r.message] and len(caplog.records) == 1


def test_an_absent_average_is_a_gap():
    # frearson ran no jobs on 2026-11-02: the recorded answers leave its column out of that day's row.
    assert "dimension_column_1" not in AVERAGE["records"][0] and AVERAGE["records"][0]["day"] == "2026-11-02"
    days = ["2026-11-02", "2026-11-03"]

    average = timeseries_values(AVERAGE)["frearson"]
    assert period_values(average, days, "avg_waitduration_hours") == [None, 0.08333333]
    total = timeseries_values(TOTAL)["frearson"]
    assert period_values(total, days, "job_count") == [0, 1]

    chart = build_chart(builder_input("avg_waitduration_hours", timeseries_values(AVERAGE)))
    frearson = next(s for s in chart["series"] if s["name"] == "frearson")
    assert frearson["points"][0] == {"start": "2026-11-02", "value": None}
    assert chart["measure"]["missing"] == "gap"


@pytest.mark.parametrize("sent", ["", None])
def test_an_empty_string_or_null_is_no_value(sent):
    data = {
        "columns": [{"header": "Day", "dataIndex": "day"}, {"header": "[hpc] Wait Hours: Per Job", "dataIndex": "dimension_column_0"}],
        "records": [{"day": "2026-11-02", "dimension_column_0": sent}, {"day": "2026-11-03", "dimension_column_0": "1.5"}],
    }
    assert timeseries_values(data) == {"hpc": {"2026-11-03": 1.5}}


def test_builder_input_drops_series_with_no_values_and_carries_the_context():
    got = builder_input("job_count", {"hpc": {"2026-11-02": 3}, "idle": {}}, others_count=2,
                        instance={"name": "Test", "url": "https://x"}, time_zone="America/New_York",
                        filters_notes=["Queue: gpu"])
    assert [s["name"] for s in got["series"]] == ["hpc"]
    assert got["others_count"] == 2 and got["has_more"] is True
    assert got["request"]["unit"] == "Day" and got["request"]["filters_notes"] == ["Queue: gpu"]
    assert got["instance"] == {"name": "Test", "url": "https://x"} and got["time_zone"] == "America/New_York"


def test_builder_input_for_an_aggregate_has_categories_and_no_unit():
    got = builder_input("job_count", None, unit=None, categories=[("cpu", 21), ("gpu", 10)])
    assert got["request"]["dataset_type"] == "aggregate" and "unit" not in got["request"]
    assert got["categories"] == [{"name": "cpu", "value": 21}, {"name": "gpu", "value": 10}]
    assert got["has_more"] is False and got["others_count"] == 0
