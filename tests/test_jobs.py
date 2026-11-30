import time
from datetime import date, datetime, timedelta, timezone

import pytest

from xdmod_mcp.identity import NoIdentity
from xdmod_mcp.jobs import NoIdentityError, find_job, job_window, normalize_job_id, recent_jobs


@pytest.mark.parametrize("raw,expected", [("12345", ("12345", None)), ("12345_7", ("12345", "7")),
    ("12345[7]", ("12345", "7")), ("1234+0", ("1234", None)), ("12345.batch", None), ("abc", None)])
def test_normalize_job_id(raw, expected):
    assert normalize_job_id(raw) == expected


def test_window_runs_from_submit_to_start_plus_wallclock_padded():
    w = job_window(datetime(2017, 1, 1, 3), datetime(2017, 1, 1, 4), 3600 * 30, date(2017, 1, 9), 7)
    assert w == (date(2016, 12, 31), date(2017, 1, 3), "")


def test_window_never_reaches_past_today():
    assert job_window(None, datetime(2017, 1, 1), 10 ** 7, date(2017, 1, 2), 7)[1] == date(2017, 1, 2)


def test_window_without_a_submit_time_looks_back_the_default_days():
    assert job_window(None, None, None, date(2017, 1, 9), 7) == (date(2017, 1, 1), date(2017, 1, 9), "")


def test_a_future_time_is_rejected():
    with pytest.raises(ValueError, match="future"):
        job_window(None, datetime(2017, 2, 1), 3600, date(2017, 1, 9), 7)
    with pytest.raises(ValueError, match="future"):
        job_window(datetime(2017, 2, 1), None, None, date(2017, 1, 9), 7)


def test_a_time_one_day_after_today_is_allowed_for_time_zone_skew():
    today = date(2017, 1, 9)
    start, end, _ = job_window(datetime(2017, 1, 10, 1, 0), None, None, today, 7)
    assert start == date(2017, 1, 8) and end == today
    start, end, _ = job_window(None, datetime(2017, 1, 10, 1, 0), 3600, today, 7)
    assert end == today
    with pytest.raises(ValueError, match="future"):
        job_window(datetime(2017, 1, 11, 1, 0), None, None, today, 7)


def test_a_start_after_the_end_is_rejected():
    with pytest.raises(ValueError, match="after"):
        job_window(datetime(2017, 1, 5), datetime(2017, 1, 5), -3600 * 72, date(2017, 1, 9), 7)


def test_finds_the_job_with_one_username_and_one_resource(env):
    answer = find_job(*env.args(job_id="2309582"))
    assert answer.state == "found" and answer.job.exit_state
    assert answer.fresh_through == date(2017, 1, 1)
    assert env.seen[-1].url.params["filters[username]"] == "jsmith"
    assert env.seen[-1].url.params["filters[resource]"] == "1"
    requested = env.seen[-1].url.params["fields"].split(",")
    # XDMoD rejects the "(Timestamp)" label in `fields`, though it uses it in the output.
    assert not any("(Timestamp)" in f for f in requested)
    assert {"Local Job Id", "End Time", "Requested memory"} <= set(requested)


def test_finds_an_array_task_by_either_spelling(env):
    assert find_job(*env.args(job_id="2309600_3")).job.job_id == "2309600[3]"


def test_a_matching_submit_time_chooses_among_matches_and_a_lone_match_is_never_excluded(env):
    sub = datetime.fromtimestamp(1483228800 - 3600 * 20, timezone.utc)
    a = find_job(*env.args(submitted_at=sub))
    assert a.state == "found" and "submit time" not in a.note
    far = find_job(*env.args(submitted_at=datetime(2016, 12, 25)))
    assert far.state == "found" and "submit time" in far.note


def test_a_submit_time_picks_the_matching_job_among_several(env, monkeypatch):
    rows = [
        {"Local Job Id": "77", "Exit State": "FAILED", "Submit Time (Timestamp)": "1000", "End Time (Timestamp)": "900000"},
        {"Local Job Id": "77", "Exit State": "COMPLETED", "Submit Time (Timestamp)": "5000000", "End Time (Timestamp)": "6000000"},
    ]
    monkeypatch.setattr(env.client, "raw", lambda *a, **k: (rows, False))
    a = find_job(*env.args(job_id="77", submitted_at=datetime.fromtimestamp(1050, timezone.utc)))
    assert a.job.exit_state == "FAILED"
    b = find_job(*env.args(job_id="77", submitted_at=datetime.fromtimestamp(3000000, timezone.utc)))
    assert b.state == "found" and b.job.exit_state == "COMPLETED" and "submit time" in b.note


def test_a_naive_time_is_local_time(env, tz):
    tz("America/New_York")  # the job was submitted at 2016-12-30 23:00 local (04:00 UTC)
    a = find_job(*env.args(submitted_at=datetime(2016, 12, 30, 23, 0)))
    assert a.state == "found" and "submit time" not in a.note


def test_a_date_only_submit_time_only_anchors_the_window(env):
    a = find_job(*env.args(submitted_at=date(2016, 12, 31)))
    assert a.state == "found" and "submit time" not in a.note
    assert env.seen[-1].url.params["start_date"] == "2016-12-30"


def test_an_evening_time_with_an_offset_is_not_tomorrow(tz):
    tz("America/New_York")
    evening = datetime(2026, 11, 25, 20, 0, tzinfo=timezone(timedelta(hours=-5)))
    start, end, _ = job_window(evening, None, None, date(2026, 11, 25), 7)
    assert start == date(2026, 11, 24) and end == date(2026, 11, 25)
    with pytest.raises(ValueError, match="future"):
        job_window(datetime(2026, 11, 27, 1, 0, tzinfo=timezone(timedelta(hours=-5))), None, None, date(2026, 11, 25), 7)


def test_an_old_submit_date_gives_a_capped_window_with_a_note():
    start, end, note = job_window(datetime(2016, 6, 1), None, None, date(2017, 1, 9), 7)
    assert (start, end) == (date(2016, 5, 31), date(2016, 7, 31)) and "60 days" in note


def test_a_capped_window_reaches_the_request_and_the_note(env):
    a = find_job(*env.args(submitted_at=datetime(2016, 6, 1), started_at=None, wallclock_seconds=None, job_id="9999999"))
    params = env.seen[-1].url.params
    assert (params["start_date"], params["end_date"]) == ("2016-05-31", "2016-07-31") and "60 days" in a.note


def test_a_window_inside_the_cap_has_no_cap_note():
    assert job_window(datetime(2017, 1, 1), None, None, date(2017, 1, 9), 7)[2] == ""


def test_someone_elses_job_is_not_found(env):
    assert find_job(*env.args(job_id="9999999")).state == "not_found"


def test_missing_after_the_freshness_date_is_not_loaded_yet(env):
    a = find_job(*env.args(job_id="9999999", started_at=datetime(2017, 1, 3), fresh=date(2017, 1, 1)))
    assert a.state == "not_loaded_yet" and a.fresh_through == date(2017, 1, 1)


def test_unknown_id_format_is_not_found_with_the_reason(env):
    a = find_job(*env.args(job_id="12345.batch"))
    assert a.state == "not_found" and "format" in a.note and a.fresh_through == date(2017, 1, 1)
    assert not any(r.url.path.endswith("raw-data") for r in env.seen)


def test_a_capped_search_says_so(env, site):
    env.site = type(site)(url=site.url, name=site.name, clusters=site.clusters, max_raw_rows=2)
    a = find_job(*env.args(job_id="9999999"))
    assert a.state == "not_found" and "stopped at 2 rows" in a.note


def test_a_capped_search_that_is_not_loaded_yet_still_says_so(env, site):
    env.site = type(site)(url=site.url, name=site.name, clusters=site.clusters, max_raw_rows=2)
    a = find_job(*env.args(job_id="9999999", started_at=datetime(2017, 1, 3)))
    assert a.state == "not_loaded_yet" and "stopped at 2 rows" in a.note


def test_a_reused_job_id_returns_the_latest_ending_job_and_says_so(env, monkeypatch):
    rows = [
        {"Local Job Id": "77", "Exit State": "FAILED", "End Time (Timestamp)": "100"},
        {"Local Job Id": "77", "Exit State": "COMPLETED", "End Time (Timestamp)": "200"},
    ]
    monkeypatch.setattr(env.client, "raw", lambda *a, **k: (rows, False))
    a = find_job(*env.args(job_id="77"))
    assert a.job.exit_state == "COMPLETED" and "2 jobs" in a.note and "end time" in a.note


def test_missing_job_with_no_times_is_not_found_and_mentions_freshness(env):
    a = find_job(*env.args(job_id="9999999", started_at=None, wallclock_seconds=None))
    assert a.state == "not_found" and "2017-01-01" in a.note


def test_missing_job_with_unknown_freshness_stays_not_loaded_yet_and_says_so(env, monkeypatch):
    monkeypatch.setattr("xdmod_mcp.jobs.freshness", lambda *a, **k: None)
    a = find_job(*env.args(job_id="9999999", started_at=None, wallclock_seconds=None))
    assert a.state == "not_loaded_yet" and "unknown" in a.note


def test_no_identity_is_refused_with_its_reason(env):
    with pytest.raises(NoIdentityError, match="not enabled"):
        find_job(*env.args(identity=NoIdentity("this site has not enabled per-user answers")))
    assert env.seen == []


def test_recent_jobs_are_the_users_newest_first(env):
    rows, fresh, note = recent_jobs(*env.recent_args(days=14))
    ends = [r.ended for r in rows]
    assert rows and ends == sorted(ends, reverse=True) and fresh is not None
    assert env.seen[-1].url.params["filters[username]"] == "jsmith"
    assert env.seen[-1].url.params["filters[resource]"] == "1"


def test_recent_jobs_days_out_of_range_is_noted(env):
    _, _, note = recent_jobs(*env.recent_args(days=365))
    assert "60" in note


# -- each job's performance summary ------------------------------------------

def test_a_summarized_job_carries_its_measures(demo_supremm):
    answer = find_job(*demo_supremm.job_args(job_id="4300019"))
    perf = answer.job.performance
    assert answer.job.performance_state == "summarized"
    assert perf.peak_memory_of_node == pytest.approx(0.188, abs=0.01) and perf.cpu_user == pytest.approx(0.93)
    assert perf.cpu_system == pytest.approx(0.04) and perf.cpu_idle == pytest.approx(0.03)
    assert perf.gpu_utilization is None  # XDMoD left it empty: not recorded, not 0


def test_a_zero_gpu_utilization_is_a_measured_zero(demo_supremm):
    jobs, _, _ = recent_jobs(*demo_supremm.recent_args(days=7))
    train = next(j for j in jobs if j.job_id == "4300072")
    assert train.performance.gpu_utilization == 0


def test_a_job_without_a_summary_says_none_not_zero(demo_supremm):
    answer = find_job(*demo_supremm.job_args(job_id="4300059"))
    assert answer.job.performance_state == "none" and answer.job.performance is None


def test_the_performance_request_carries_one_username_and_one_resource(demo_supremm):
    find_job(*demo_supremm.job_args(job_id="4300019"))
    supremm = demo_supremm.raw_requests("SUPREMM")
    assert len(supremm) == 1
    assert supremm[0].url.params["filters[username]"] == "jesse" and supremm[0].url.params["filters[resource]"] == "13"


def test_a_same_id_summary_with_another_end_time_is_not_attached(demo_supremm_reused_id):
    answer = find_job(*demo_supremm_reused_id.job_args(job_id="4300019"))
    assert answer.job.performance_state == "none" and answer.job.performance is None


def test_no_supremm_realm_means_no_performance_request(demo):
    answer = find_job(*demo.job_args(job_id="4300019"))
    jobs, _, _ = recent_jobs(*demo.recent_args(days=7))
    assert demo.raw_requests("SUPREMM") == []
    assert answer.job.performance_state == "not_available" and answer.job.performance is None
    assert {j.performance_state for j in jobs} == {"not_available"}


def test_recent_jobs_make_one_performance_request_for_all(demo_supremm):
    jobs, _, _ = recent_jobs(*demo_supremm.recent_args(days=7))
    assert len(demo_supremm.raw_requests("SUPREMM")) == 1
    assert {j.job_id for j in jobs if j.performance_state == "summarized"} >= {"4300072", "4300073"}
    assert next(j for j in jobs if j.job_id == "4300059").performance_state == "none"


def test_requested_memory_unit_strings_become_bytes(demo):
    answer = find_job(*demo.job_args(job_id="4300019"))
    assert answer.job.requested_memory == 256 * 1024 ** 2
    jobs, _, _ = recent_jobs(*demo.recent_args(days=7))
    by_id = {j.job_id: j.requested_memory for j in jobs}
    assert by_id["4300014"] == 1024 ** 3 and by_id["4300073"] == 500 * 1024 ** 2


def test_the_performance_request_sends_the_field_aliases(demo_supremm):
    from xdmod_mcp.performance import PERF_FIELDS

    find_job(*demo_supremm.job_args(job_id="4300019"))
    sent = demo_supremm.raw_requests("SUPREMM")[0].url.params["fields"].split(",")
    assert sent == PERF_FIELDS
    assert sent[0] == "local_job_id" and "end_time_ts" in sent and "cpu_user" in sent
    assert "Local Job Id" not in sent


def test_a_failed_performance_read_leaves_the_jobs_unattached_and_says_so(demo_supremm):
    demo_supremm.raw_texts["SUPREMM"] = '{"success": false, "message": "boom"}'
    answer = find_job(*demo_supremm.job_args(job_id="4300019"))
    assert answer.state == "found" and answer.job.performance is None
    assert answer.job.performance_state == "unread"
    assert "XDMoD's performance summaries could not be read" in answer.note
    jobs, _, note = recent_jobs(*demo_supremm.recent_args(days=7))
    assert jobs and {j.performance_state for j in jobs} == {"unread"}
    assert "XDMoD's performance summaries could not be read" in note


def test_a_capped_performance_read_does_not_call_unmatched_jobs_none(demo_supremm, monkeypatch):
    import xdmod_mcp.jobs as jobs_module

    monkeypatch.setattr(jobs_module, "summaries", lambda *a, **k: ([], True))
    answer = find_job(*demo_supremm.job_args(job_id="4300019"))
    assert answer.job.performance_state == "unread"
    assert "the performance read stopped at" in answer.note


def test_summaries_say_when_the_row_cap_cut_them_short(demo_supremm):
    from xdmod_mcp.performance import summaries

    rows, capped = summaries(demo_supremm.client, "jesse", "13", date(2026, 11, 20), date(2026, 11, 30), 3)
    assert len(rows) == 3 and capped is True


def _array_job(job_id):
    from xdmod_mcp.answers import Job

    return Job.from_row({"Local Job Id": job_id, "End Time (Timestamp)": "1800000000"})


def _summary(job_id):
    return {"Local Job Id": job_id, "End Time (Timestamp)": "1800000000", "CPU User": "0.5"}


def test_an_array_task_matches_a_summary_that_spells_it_differently():
    from xdmod_mcp.jobs import attach

    for jobs_spelling, summary_spelling in (("12345_7", "12345[7]"), ("12345[7]", "12345_7")):
        job = _array_job(jobs_spelling)
        attach([job], [_summary(summary_spelling)])
        assert job.performance_state == "summarized" and job.performance.cpu_user == 0.5


def test_a_summary_with_only_the_parent_id_is_not_attached_to_an_array_task():
    from xdmod_mcp.jobs import attach

    job = _array_job("12345[7]")
    attach([job], [_summary("12345")])
    assert job.performance_state == "none" and job.performance is None
