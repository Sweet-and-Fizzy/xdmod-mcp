from datetime import date, timedelta

import pytest

from xdmod_mcp.identity import FixedIdentity, NoIdentity
from xdmod_mcp.jobs import NoIdentityError
from xdmod_mcp.names import Ambiguous
from xdmod_mcp.usage import my_usage, site_usage


def test_my_usage_is_one_request_per_cluster_and_never_summed(usage_env):
    answer = my_usage(*usage_env.args(clusters=["owens", "pitzer"]))
    sent = usage_env.data_requests
    assert [r.url.params["resource_filter"] for r in sent] == ["1", "2"]
    assert all(r.url.params["username_filter"] == "jsmith" for r in sent)
    assert {row["cluster"] for row in answer.rows} == {"owens", "pitzer"}
    assert len(answer.rows) == 6
    assert set(answer.fresh_through) == {"1", "2"}
    assert answer.fresh_through["1"] == date(2016, 12, 30)


def test_my_usage_without_identity_raises(usage_env):
    with pytest.raises(NoIdentityError):
        my_usage(*usage_env.args(identity=NoIdentity("not enabled")))
    assert usage_env.data_requests == []


def test_site_usage_is_public_and_links_a_chart(usage_env):
    answer = site_usage(*usage_env.site_args())
    assert all("authorization" not in r.headers for r in usage_env.seen)
    assert answer.chart_link == (
        "https://x/index.php#tg_usage?node=statistic&realm=Jobs&group_by=resource&statistic=job_count"
    )
    assert answer.rows and set(answer.fresh_through) == {"1", "2"}


def test_site_usage_filter_is_matched_and_drops_the_chart_link(usage_env):
    answer = site_usage(*usage_env.site_args(filters={"resource": "frears"}, group_by="queue"))
    assert usage_env.data_requests[0].url.params["resource_filter"] == "1"
    assert answer.chart_link is None and "filters" in answer.note
    assert set(answer.fresh_through) == {"1"}


def test_site_usage_ambiguous_filter_name_lists_candidates(usage_env):
    with pytest.raises(Ambiguous) as e:
        site_usage(*usage_env.site_args(filters={"resource": "r"}))
    assert "frearson" in e.value.candidates and usage_env.data_requests == []


def test_site_usage_unknown_filter_key(usage_env):
    with pytest.raises(ValueError, match="nope"):
        site_usage(*usage_env.site_args(filters={"nope": "x"}))


def test_unknown_statistic_lists_valid_ones(usage_env):
    with pytest.raises(ValueError, match="job_count") as e:
        site_usage(*usage_env.site_args(statistic="jobz"))
    assert "built-in" in str(e.value)


def test_unknown_realm_and_group_by(usage_env):
    with pytest.raises(ValueError, match="Nope"):
        site_usage(*usage_env.site_args(realm="Nope"))
    with pytest.raises(ValueError, match="zzz"):
        my_usage(*usage_env.args(group_by="zzz"))


def test_future_end_is_cut_back_to_today_with_a_note(usage_env):
    for answer in (site_usage(*usage_env.site_args(end=date(2999, 1, 1))), my_usage(*usage_env.args(end=date(2999, 1, 1)))):
        assert answer.end == date(2017, 1, 9)
        assert "2999-01-01" in answer.note and str(date(2017, 1, 9)) in answer.note
    assert all(r.url.params["end_date"] == str(date(2017, 1, 9)) for r in usage_env.data_requests)


def test_an_end_of_today_has_no_shortening_note(usage_env):
    answer = site_usage(*usage_env.site_args(end=date(2017, 1, 9)))
    assert answer.end == date(2017, 1, 9) and "shortened" not in answer.note


def test_a_start_in_the_future_is_rejected(usage_env):
    with pytest.raises(ValueError, match="future"):
        site_usage(*usage_env.site_args(start=date(2999, 1, 1), end=date(2999, 2, 1)))
    with pytest.raises(ValueError, match="future"):
        my_usage(*usage_env.args(start=date(2999, 1, 1), end=date(2999, 2, 1)))


def test_start_after_end_is_rejected(usage_env):
    with pytest.raises(ValueError, match="after"):
        site_usage(*usage_env.site_args(start=date(2016, 12, 31), end=date(2016, 12, 1)))


def test_empty_grouped_result_still_states_recency_from_site_clusters(usage_env):
    usage_env.records = []
    answer = site_usage(*usage_env.site_args())
    assert answer.rows == [] and set(answer.fresh_through) == {"1", "2"}


def test_unknown_resource_row_is_noted_and_recency_stated(usage_env):
    usage_env.records = [{"resource": "ghost", "job_count": "5"}]
    answer = site_usage(*usage_env.site_args())
    assert "ghost" in answer.note
    assert set(answer.fresh_through) == {"1", "2"}


def test_undeterminable_recency_is_said(usage_env):
    usage_env.records = [{"resource": "frearson", "job_count": "5"}]
    usage_env.site.clusters.clear()
    answer = site_usage(*usage_env.site_args(group_by="queue"))
    assert answer.fresh_through == {} and "how recent" in answer.note


def test_blank_filter_value_is_rejected(usage_env):
    with pytest.raises(ValueError, match="empty"):
        site_usage(*usage_env.site_args(filters={"resource": " "}))
    assert usage_env.data_requests == []


def test_my_usage_refuses_a_realm_xdmod_would_not_narrow_to_the_user(usage_env):
    from xdmod_mcp.catalog import load_catalog
    from xdmod_mcp.client import Client
    from helpers import body, fixture
    catalog = load_catalog(Client("https://x", "7.s", transport=body(fixture("get_dw_descripter.json"))), usage_env.cache)
    args = list(usage_env.args(realm="ResourceSpecifications", statistic="allocated_avg_number_of_cpu_cores", group_by="none"))
    args[1] = catalog
    with pytest.raises(ValueError, match="username"):
        my_usage(*args)
    assert usage_env.seen == []


# -- by period ---------------------------------------------------------------------

def by_group(answer, key: str = "resource", statistic: str = "job_count") -> dict:
    """Each group's range value and its per-period values, in the answer's order."""
    out: dict = {}
    for row in answer.rows:
        key_value = row.get(key)
        if row.get("period") is None:
            out[key_value] = {"range": row[statistic], "periods": {}}
        else:
            out[key_value]["periods"][row["period"]] = row[statistic]
    return out


def test_weekly_totals_sum_monday_start_weeks_from_daily_values(demo):
    answer = site_usage(*demo.site_args(start=date(2026, 11, 4), end=date(2026, 11, 18)), period="week")
    sent = demo.timeseries_requests[0].url.params
    assert (sent["start_date"], sent["end_date"], sent["aggregation_unit"]) == ("2026-11-02", "2026-11-22", "Day")
    groups = by_group(answer)
    assert list(groups) == ["hpc", "frearson"]
    assert groups["hpc"] == {"range": 48, "periods": {"2026-11-02": 10, "2026-11-09": 26, "2026-11-16": 12}}
    assert groups["frearson"]["periods"] == {"2026-11-02": 13, "2026-11-09": 14, "2026-11-16": 11}
    chart = answer.chart
    assert chart["unit"] == "Week" and chart["counted"] == {"start": "2026-11-02", "end": "2026-11-22"}
    assert [p["value"] for p in chart["series"][0]["points"]] == [10, 26, 12]


def test_a_week_ending_after_today_is_cut_at_today(demo):
    demo.today = date(2026, 11, 19)
    site_usage(*demo.site_args(start=date(2026, 11, 4), end=date(2026, 11, 19)), period="week")
    assert demo.timeseries_requests[0].url.params["end_date"] == "2026-11-19"


def test_a_weekly_average_is_refused_with_the_totals_only_message(demo):
    with pytest.raises(ValueError) as e:
        site_usage(*demo.site_args(statistic="avg_waitduration_hours"), period="week")
    assert str(e.value) == (
        "weeks are offered only for totals such as core-hours or jobs; avg_waitduration_hours is an average "
        "or a distinct count, so ask by day or month"
    )
    with pytest.raises(ValueError, match="weeks are offered only for totals"):
        my_usage(*demo.args(statistic="avg_waitduration_hours"), period="week")
    assert demo.data_requests == []


def test_timeseries_groups_are_the_top_n_by_range_value_with_others_count(demo):
    demo.use_queues(11)
    answer = site_usage(*demo.site_args(group_by="queue"), period="day")
    top = [f"queue-{n:02d}" for n in range(11, 3, -1)]
    assert list(by_group(answer, "queue")) == top
    assert demo.timeseries_requests[0].url.params["queue_filter"] == ",".join(f"q{n}" for n in range(11, 3, -1))
    assert answer.others_count == 3 and "3 more groups left out" in answer.note
    assert [s["name"] for s in answer.chart["series"]] == top
    assert answer.chart["others_count"] == 3 and answer.chart["has_more"] is True


def test_an_averages_day_without_jobs_has_no_value_in_the_text(demo):
    answer = site_usage(*demo.site_args(statistic="avg_waitduration_hours"), period="day")
    groups = by_group(answer, statistic="avg_waitduration_hours")
    assert list(groups) == ["frearson", "hpc"]
    assert groups["frearson"]["periods"]["2026-11-02"] is None and groups["hpc"]["periods"]["2026-11-08"] is None
    assert answer.chart["measure"]["missing"] == "gap"


def test_a_totals_day_without_jobs_is_zero_in_the_text(demo):
    groups = by_group(site_usage(*demo.site_args(), period="day"))
    assert groups["frearson"]["periods"]["2026-11-02"] == 0 and len(groups["hpc"]["periods"]) == 21


def test_site_usage_total_charts_ranked_bars_with_its_link(demo):
    answer = site_usage(*demo.site_args())
    assert answer.chart["dataset_type"] == "aggregate"
    assert answer.chart["categories"] == [{"name": "hpc", "value": 48}, {"name": "frearson", "value": 38}]
    assert answer.chart["link"] == answer.chart_link and answer.chart_link
    assert answer.chart["instance"] == {"name": "Demo", "url": "https://xdmod.example"}
    assert answer.chart["time_basis"] == {"zone": "America/New_York"}


def test_a_filtered_site_chart_has_no_link_and_names_the_filter(demo):
    answer = site_usage(*demo.site_args(filters={"resource": "hpc"}), period="day")
    assert answer.chart["link"] is None and answer.chart["filters"]["notes"] == ["Resource: hpc"]
    assert answer.chart["dimension"] == {"name": "resource", "ordered": False}


def test_my_usage_across_two_clusters_with_a_group_by_has_no_chart(demo):
    answer = my_usage(*demo.args(group_by="queue"), period="day")
    assert answer.chart is None
    assert {row["cluster"] for row in answer.rows} == {"hpc", "owens"}


def test_my_usage_across_two_clusters_by_resource_charts_one_series_per_cluster(demo):
    answer = my_usage(*demo.args(group_by="resource"), period="week")
    chart = answer.chart
    assert chart is not None and chart["dimension"]["name"] == "resource"
    assert [s["name"] for s in chart["series"]] == ["owens", "hpc"]  # 38 jobs on frearson, 34 on hpc
    bars = my_usage(*demo.args(group_by="resource")).chart
    assert bars["categories"] == [{"name": "owens", "value": 38}, {"name": "hpc", "value": 34}]


@pytest.mark.parametrize("period", ["total", "day", "week"])
def test_my_usage_by_resource_marks_the_cluster_whose_resource_name_differs_when_it_is_behind(demo, period):
    demo.fresh = {"13": "2026-11-20", "1": "2026-11-05"}
    demo.stop = {"frearson": "2026-11-05"}  # owens' series ends where its ingest stopped
    chart = my_usage(*demo.args(clusters=["owens", "hpc"], group_by="resource"), period=period).chart
    groups = chart["categories"] if period == "total" else chart["series"]
    owens = next(g for g in groups if g["name"] == "owens")
    assert owens["data_through"] == "2026-11-05" and owens["data_through_source"] == "resource"


def test_my_usage_by_resource_rows_carry_the_cluster_and_its_resource(demo):
    for period in ("total", "week"):
        answer = my_usage(*demo.args(clusters=["owens", "hpc"], group_by="resource"), period=period)
        assert [(r["cluster"], r["resource"]) for r in answer.rows if r.get("period") is None] == \
            [("owens", "frearson"), ("hpc", "hpc")], period
        assert all("none" not in r for r in answer.rows), period
        assert {r["cluster"] for r in answer.rows} == {"owens", "hpc"}


def test_my_usage_by_resource_on_an_average_is_not_summed(demo):
    demo.use_supremm()
    answer = my_usage(*demo.args(realm="SUPREMM", statistic="cpu_idle", group_by="resource"))
    values = {r["resource"]: float(r["avg_percent_cpu_idle"]) for r in answer.rows if r.get("period") is None}
    assert values == {"hpc": 31.5, "frearson": 62.25}
    assert sorted(c["value"] for c in answer.chart["categories"]) == [31.5, 62.25]
    assert "not summed" in answer.note


def test_my_usage_across_two_clusters_by_queue_over_weeks_has_no_chart(demo):
    assert my_usage(*demo.args(group_by="queue"), period="week").chart is None


def test_my_usage_with_a_group_by_on_one_cluster_charts_the_group_by(demo):
    answer = my_usage(*demo.args(clusters=["hpc"], group_by="queue"), period="day")
    assert [s["name"] for s in answer.chart["series"]] == ["cpu", "gpu", "debug"]
    assert answer.chart["dimension"]["name"] == "queue" and answer.chart["filters"]["notes"] == ["your own jobs", "on hpc"]
    sent = demo.timeseries_requests[0].url.params
    assert sent["queue_filter"] == "q1,q2,q3" and sent["username_filter"] == "jesse" and sent["resource_filter"] == "13"


def test_my_usage_with_no_group_by_charts_one_series_per_cluster(demo):
    answer = my_usage(*demo.args(), period="day")
    chart = answer.chart
    assert chart["dimension"]["name"] == "resource" and chart["group_by"] == "resource"
    assert [s["name"] for s in chart["series"]] == ["owens", "hpc"]  # 38 jobs on frearson, 34 on hpc
    assert list(by_group(answer, "cluster")) == ["owens", "hpc"]
    assert chart["link"] is None
    bars = my_usage(*demo.args()).chart
    assert bars["categories"] == [{"name": "owens", "value": 38}, {"name": "hpc", "value": 34}]


def test_my_usage_never_widens_the_user_or_resource_filter(demo):
    my_usage(*demo.args(group_by="resource"), period="day")
    for r in demo.timeseries_requests:
        assert r.url.params["username_filter"] == "jesse" and "," not in r.url.params["resource_filter"]


def test_a_range_with_no_data_has_no_chart(demo):
    demo.empty = True
    for period in ("total", "day"):
        answer = site_usage(*demo.site_args(), period=period)
        assert answer.chart is None and answer.rows == []
        assert my_usage(*demo.args(), period=period).chart is None


def test_a_single_value_has_no_chart(demo):
    assert site_usage(*demo.site_args(group_by="none")).chart is None


# -- fix round 1 --------------------------------------------------------------------

def test_an_averages_period_with_nothing_counted_is_a_gap_in_text_and_chart(demo):
    answer = site_usage(*demo.site_args(statistic="avg_waitduration_hours"), period="day")
    counted = [r for r in demo.timeseries_requests if r.url.params["statistic"] == "started_job_count"]
    average = [r for r in demo.timeseries_requests if r.url.params["statistic"] == "avg_waitduration_hours"]
    assert len(counted) == 1 and counted[0].url.params["resource_filter"] == average[0].url.params["resource_filter"]
    groups = by_group(answer, statistic="avg_waitduration_hours")
    assert groups["frearson"]["periods"]["2026-11-05"] is None  # "0.00000000" with no job started
    assert groups["hpc"]["periods"]["2026-11-07"] == 0  # one job started and waited no time
    points = {s["name"]: {p["start"]: p["value"] for p in s["points"]} for s in answer.chart["series"]}
    assert points["frearson"]["2026-11-05"] is None and points["hpc"]["2026-11-07"] == 0


def test_an_average_without_a_known_denominator_keeps_its_values(demo):
    answer = site_usage(*demo.site_args(statistic="utilization"), period="day")
    assert all(r.url.params["statistic"] == "utilization" for r in demo.timeseries_requests)
    assert answer.chart is not None


def test_a_resource_whose_data_ends_early_is_zero_filled_to_its_last_day(demo):
    demo.stop = {"frearson": "2026-11-15"}
    demo.fresh = {"13": "2026-11-22", "1": "2026-11-18"}
    chart = site_usage(*demo.site_args(), period="day").chart
    frearson = next(s for s in chart["series"] if s["name"] == "frearson")
    values = {p["start"]: p["value"] for p in frearson["points"]}
    assert [values[d] for d in ("2026-11-15", "2026-11-16", "2026-11-18", "2026-11-19")] == [2, 0, 0, None]
    assert (frearson["data_through"], frearson["data_through_source"]) == ("2026-11-18", "resource")


def test_an_aggregate_marks_a_resource_that_stopped(demo):
    demo.fresh = {"13": "2026-11-22", "1": "2026-11-18"}
    chart = site_usage(*demo.site_args()).chart
    frearson = next(c for c in chart["categories"] if c["name"] == "frearson")
    assert (frearson["data_through"], frearson["data_through_source"]) == ("2026-11-18", "resource")
    assert "data_through" not in next(c for c in chart["categories"] if c["name"] == "hpc")


def test_a_builder_error_drops_only_the_chart(demo, monkeypatch, caplog):
    import xdmod_mcp.usage as usage_module

    def broken(_):
        raise ValueError("XDMoD periods don't match the Day grid")

    monkeypatch.setattr(usage_module, "build_chart", broken)
    answer = site_usage(*demo.site_args(), period="day")
    assert answer.chart is None and answer.rows
    assert "grid" in caplog.text


def test_my_usage_total_with_no_group_by_lists_rows_in_the_charts_order(demo):
    answer = my_usage(*demo.args())
    assert [row["cluster"] for row in answer.rows] == [c["name"] for c in answer.chart["categories"]] == ["owens", "hpc"]


def test_a_month_answer_counts_whole_months_in_its_heading_and_range(demo):
    answer = site_usage(*demo.site_args(start=date(2026, 10, 15), end=date(2026, 11, 10)), period="month")
    sent = [r.url.params for r in demo.data_requests]
    assert {(p["start_date"], p["end_date"]) for p in sent if p["dataset_type"] == "aggregate"} == {("2026-10-01", "2026-11-28")}
    assert (answer.start, answer.end) == (date(2026, 10, 1), date(2026, 11, 28))
    assert answer.chart["counted"] == {"start": "2026-10-01", "end": "2026-11-30"}


def test_a_kept_group_with_no_values_by_period_is_left_out_of_text_and_chart(demo):
    demo.stop = {"frearson": "2026-11-01"}
    answer = site_usage(*demo.site_args(), period="day")
    assert list(by_group(answer)) == ["hpc"] and [s["name"] for s in answer.chart["series"]] == ["hpc"]
    assert answer.chart["others_count"] == 1 and answer.others_count == 1
    assert "1 more group left out" in answer.note


def test_a_cluster_with_no_values_by_period_is_counted_as_left_out(demo):
    demo.stop = {"Screwdriver": "2026-11-01"}
    answer = my_usage(*demo.args(clusters=["hpc"], group_by="none"), period="day")
    assert answer.rows == [] and answer.others_count == 1 and "1 more group left out" in answer.note


def test_my_usage_with_no_group_by_on_cpu_hours_warns_resources_are_not_comparable(demo):
    chart = my_usage(*demo.args(statistic="total_cpu_hours")).chart
    assert chart["categories"] == [{"name": "hpc", "value": 120.5}, {"name": "owens", "value": 80.25}]
    assert "not-comparable-across-resources" in [w["code"] for w in chart["warnings"]]


def test_an_averages_range_value_is_no_value_when_nothing_was_counted(demo):
    demo.range_counts = {"frearson": "0", "hpc": "4"}
    for period in ("total", "day"):
        answer = site_usage(*demo.site_args(statistic="avg_waitduration_hours"), period=period)
        counted = [r.url.params for r in demo.data_requests
                   if r.url.params["dataset_type"] == "aggregate" and r.url.params["statistic"] == "started_job_count"]
        assert counted and counted[-1]["start_date"] == "2026-11-02"
        ranges = {row["resource"]: row["avg_waitduration_hours"] for row in answer.rows if row.get("period") is None}
        assert ranges["frearson"] is None and float(ranges["hpc"]) == 0.6
    my = my_usage(*demo.args(clusters=["hpc"], statistic="avg_waitduration_hours", group_by="resource"))
    assert all(r.url.params["username_filter"] == "jesse" for r in demo.data_requests
               if r.url.params["statistic"] == "started_job_count" and "username_filter" in r.url.params)
    assert my.rows


# -- final review fixes -------------------------------------------------------------

def drawn(chart: dict) -> dict:
    """Each series' values as a client's toView draws them (xdmod-charts src/view.ts): a total's
    missing period is 0 only up to the series' own last value and never past data_through;
    otherwise it stays missing."""
    through = chart["data_through"]
    out = {}
    for s in chart["series"]:
        points = s["points"]
        last = max((i for i, p in enumerate(points) if p["value"] is not None), default=-1)
        values = {}
        for i, p in enumerate(points):
            v = p["value"]
            if v is None and chart["measure"]["missing"] == "zero" and i <= last and not (through and p["start"] > through):
                v = 0
            values[p["start"]] = v
        out[s["name"]] = values
    return out


def test_a_totals_periods_after_xdmods_latest_day_have_no_value_in_text_as_in_the_chart(demo):
    demo.fresh = {"13": "2026-11-22", "1": "2026-11-22"}
    answer = site_usage(*demo.site_args(end=date(2026, 11, 28)), period="day")
    assert answer.chart["data_through"] == "2026-11-22"
    groups = by_group(answer)
    for day in ("2026-11-23", "2026-11-26", "2026-11-28"):
        assert groups["hpc"]["periods"][day] is None and groups["frearson"]["periods"][day] is None
    chart = drawn(answer.chart)
    for name, group in groups.items():
        assert {p: v for p, v in group["periods"].items() if p in chart[name]} == chart[name]


def test_a_series_that_ends_early_has_no_value_in_text_after_the_chart_stops_it(demo):
    demo.stop = {"frearson": "2026-11-15"}
    demo.fresh = {"13": "2026-11-22", "1": "2026-11-18"}
    answer = site_usage(*demo.site_args(), period="day")
    frearson = by_group(answer)["frearson"]["periods"]
    assert [frearson[d] for d in ("2026-11-15", "2026-11-16", "2026-11-18", "2026-11-19", "2026-11-22")] == [2, 0, 0, None, None]
    chart = drawn(answer.chart)
    assert frearson == chart["frearson"]


def test_a_group_that_ends_early_has_no_value_after_its_last_value_as_in_the_chart(demo):
    # Queues are not resources, so no probe says how far a queue's data goes (rule 4).
    demo.stop = {"cpu": "2026-11-05"}
    answer = my_usage(*demo.args(clusters=["hpc"], group_by="queue"), period="day")
    cpu = by_group(answer, "queue")["cpu"]["periods"]
    assert answer.chart is not None
    assert cpu == drawn(answer.chart)["cpu"]
    assert all(v is None for p, v in cpu.items() if p > "2026-11-05")


def test_text_without_a_chart_still_has_no_value_after_a_series_ends(demo):
    demo.stop = {"cpu": "2026-11-05"}
    answer = my_usage(*demo.args(group_by="queue"), period="day")
    assert answer.chart is None
    cpu = [row for row in answer.rows if row.get("queue") == "cpu" and row.get("period")]
    after = [row["job_count"] for row in cpu if row["period"] > "2026-11-05"]
    assert after and all(v is None for v in after)


def test_any_builder_error_drops_only_the_chart_and_logs_once(demo, monkeypatch, caplog):
    import xdmod_mcp.usage as usage_module

    def broken(_):
        raise KeyError("points")

    monkeypatch.setattr(usage_module, "build_chart", broken)
    for period in ("total", "day"):
        caplog.clear()
        answer = site_usage(*demo.site_args(), period=period)
        assert answer.chart is None and answer.rows
        assert len([r for r in caplog.records if "no chart" in r.getMessage()]) == 1


def test_a_duplicate_period_from_xdmod_still_fails_the_call(demo, monkeypatch):
    import xdmod_mcp.usage as usage_module

    def twice(_):
        raise ValueError("XDMoD sent two values for 2026-11-02 in hpc")

    monkeypatch.setattr(usage_module, "timeseries_values", twice)
    with pytest.raises(ValueError, match="two values"):
        site_usage(*demo.site_args(), period="day")


@pytest.mark.parametrize("period,start,coarser", [
    ("day", date(2025, 10, 23), "week or month"),
    ("week", date(2021, 11, 1), "month"),
])
def test_too_many_periods_are_refused_with_a_coarser_period_named(demo, period, start, coarser):
    for call in (lambda: site_usage(*demo.site_args(start=start, end=date(2026, 11, 28)), period=period),
                 lambda: my_usage(*demo.args(start=start, end=date(2026, 11, 28)), period=period)):
        with pytest.raises(ValueError, match=f"ask by {coarser}"):
            call()
    assert demo.data_requests == []


def test_the_most_periods_allowed_are_answered(demo):
    from xdmod_mcp.usage import MAX_PERIODS

    days = MAX_PERIODS["day"]
    answer = site_usage(*demo.site_args(start=date(2026, 11, 28) - timedelta(days=days - 1), end=date(2026, 11, 28)),
                        period="day")
    assert answer.rows


def test_an_ordered_dimension_draws_its_buckets_in_xdmods_order(demo):
    answer = site_usage(*demo.site_args(group_by="jobsize"))
    chart = answer.chart
    assert chart["dimension"] == {"name": "jobsize", "ordered": True}
    # get_dimension's order, with the bucket XDMoD left out of a total filled as 0 (rule 6).
    assert [(c["name"], c["value"]) for c in chart["categories"]] == [
        ("1", 70), ("2", 0), ("3 - 4", 7), ("5 - 8", 420), ("9 - 16", 20),
        ("17 - 32", 0), ("33 - 64", 0), ("65 - 128", 0), ("129 - 256", 0), ("257 - 512", 0),
    ]
    mine = my_usage(*demo.args(clusters=["hpc"], group_by="jobsize")).chart
    assert [c["name"] for c in mine["categories"]][:3] == ["1", "2", "3 - 4"]


def test_an_ordered_dimension_whose_order_lookup_fails_keeps_xdmods_order(demo, monkeypatch):
    def fail(*_):
        raise RuntimeError("XDMoD returned HTTP 500")

    monkeypatch.setattr(type(demo.client), "dimension_order", fail)
    chart = site_usage(*demo.site_args(group_by="jobsize")).chart
    assert [c["name"] for c in chart["categories"]] == ["5 - 8", "1", "9 - 16", "3 - 4"]


def test_an_averages_buckets_are_ordered_but_not_filled(demo):
    demo.buckets = [("5 - 8", "2.5"), ("1", "0.5")]
    chart = site_usage(*demo.site_args(group_by="jobsize", statistic="avg_wallduration_hours")).chart
    assert [c["name"] for c in chart["categories"]] == ["1", "5 - 8"]


def test_an_ordered_bucket_answers_rows_follow_the_chart_with_empty_buckets_as_zero(demo):
    answer = site_usage(*demo.site_args(group_by="jobsize"))
    rows = [(row["jobsize"], float(row["job_count"])) for row in answer.rows]
    assert rows == [(c["name"], float(c["value"])) for c in answer.chart["categories"]]
    assert rows[:3] == [("1", 70), ("2", 0), ("3 - 4", 7)]
    mine = my_usage(*demo.args(clusters=["hpc"], group_by="jobsize"))
    assert [(row["cluster"], row["jobsize"]) for row in mine.rows][:2] == [("hpc", "1"), ("hpc", "2")]


def _performance_demo(demo, gpu=True):
    demo.use_supremm(gpu=gpu)
    return demo


def _sent(demo, statistic):
    return [r for r in demo.data_requests if r.url.params["statistic"] == statistic]


def test_my_usage_takes_a_role_name_for_a_performance_statistic(demo, caplog):
    _performance_demo(demo)
    my_usage(*demo.args(clusters=["hpc"], realm="SUPREMM", statistic="cpu_idle", group_by="none"))
    params = _sent(demo, "avg_percent_cpu_idle")[0].url.params
    assert params["statistic"] == "avg_percent_cpu_idle"
    assert params["username_filter"] == "jesse" and params["resource_filter"] == "13"
    assert "no denominator is known" not in caplog.text


def test_site_usage_for_performance_uses_the_token_and_says_whose_jobs_it_covers(demo, caplog):
    from xdmod_mcp.usage import PERFORMANCE_SCOPE_NOTE

    _performance_demo(demo)
    answer = site_usage(*demo.site_args(realm="SUPREMM", statistic="cpu_idle", group_by="queue"),
                        identity=FixedIdentity("jesse"))
    requests = _sent(demo, "avg_percent_cpu_idle")
    assert requests
    assert all(r.headers.get("Authorization", "").startswith("Bearer") for r in demo.data_requests
               if r.url.params["realm"] == "SUPREMM")
    assert PERFORMANCE_SCOPE_NOTE in answer.note
    assert PERFORMANCE_SCOPE_NOTE == ("XDMoD shows performance statistics only for the jobs your XDMoD account "
                                      "may see, which for most people is their own jobs")
    assert "no denominator is known" not in caplog.text


def test_an_absent_role_is_refused_with_the_reason(demo):
    _performance_demo(demo, gpu=False)
    with pytest.raises(ValueError, match="this XDMoD has no gpu_use statistic"):
        my_usage(*demo.args(clusters=["hpc"], realm="SUPREMM", statistic="gpu_use", group_by="none"))
    assert demo.data_requests == []


def test_jobs_realm_site_usage_still_goes_out_without_a_token(demo):
    site_usage(*demo.site_args(realm="Jobs", statistic="total_cpu_hours", group_by="resource"))
    assert demo.data_requests
    assert all("Authorization" not in r.headers for r in demo.data_requests)


def test_site_usage_of_performance_is_refused_without_a_signed_in_user(demo):
    _performance_demo(demo)
    for identity in (None, NoIdentity("off")):
        with pytest.raises(ValueError, match="performance statistics need a signed-in user"):
            site_usage(*demo.site_args(realm="SUPREMM", statistic="cpu_idle", group_by="queue"), identity=identity)
    assert demo.data_requests == []


BY_PERSON = "performance statistics can't be broken down by person; use my_usage for your own jobs"


@pytest.mark.parametrize("dimension", ["person", "username", "pi"])
def test_site_usage_of_performance_is_not_grouped_by_person(demo, dimension):
    _performance_demo(demo)
    with pytest.raises(ValueError, match="can't be broken down by person"):
        site_usage(*demo.site_args(realm="SUPREMM", statistic="cpu_idle", group_by=dimension),
                   identity=FixedIdentity("jesse"))
    assert demo.data_requests == []


@pytest.mark.parametrize("dimension", ["person", "username", "pi"])
def test_site_usage_of_performance_is_not_filtered_by_person(demo, dimension):
    _performance_demo(demo)
    with pytest.raises(ValueError, match="can't be broken down by person"):
        site_usage(*demo.site_args(realm="SUPREMM", statistic="cpu_idle", group_by="queue",
                                   filters={dimension: "jesse"}), identity=FixedIdentity("jesse"))
    assert demo.data_requests == []


def test_site_usage_description_says_performance_is_not_broken_down_by_person():
    from xdmod_mcp.server import SITE_USAGE

    assert "aren't broken down by person" in SITE_USAGE
