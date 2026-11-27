import time
from datetime import date, datetime, timedelta, timezone

import pytest

from xdmod_mcp.identity import NoIdentity
from xdmod_mcp.jobs import NoIdentityError, find_job, job_window, normalize_job_id, recent_jobs


@pytest.fixture
def tz(monkeypatch):
    """Set the process time zone, as the host that launches tool servers does."""
    def use(name):
        monkeypatch.setenv("TZ", name)
        time.tzset()
    yield use
    monkeypatch.undo()
    time.tzset()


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
    assert answer.state == "found" and answer.job["Exit State"]
    assert answer.fresh_through == date(2017, 1, 1)
    assert env.seen[-1].url.params["filters[username]"] == "jsmith"
    assert env.seen[-1].url.params["filters[resource]"] == "1"
    requested = env.seen[-1].url.params["fields"].split(",")
    # XDMoD rejects the "(Timestamp)" label in `fields`, though it uses it in the output.
    assert not any("(Timestamp)" in f for f in requested)
    assert {f.removesuffix(" (Timestamp)") for f in answer.job} <= set(requested)


def test_finds_an_array_task_by_either_spelling(env):
    assert find_job(*env.args(job_id="2309600_3")).job["Local Job Id"] == "2309600[3]"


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
    assert a.job["Exit State"] == "FAILED"
    b = find_job(*env.args(job_id="77", submitted_at=datetime.fromtimestamp(3000000, timezone.utc)))
    assert b.state == "found" and b.job["Exit State"] == "COMPLETED" and "submit time" in b.note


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
    assert a.job["Exit State"] == "COMPLETED" and "2 jobs" in a.note and "end time" in a.note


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
    ends = [r["End Time (Timestamp)"] for r in rows]
    assert rows and ends == sorted(ends, reverse=True) and fresh is not None
    assert env.seen[-1].url.params["filters[username]"] == "jsmith"
    assert env.seen[-1].url.params["filters[resource]"] == "1"


def test_recent_jobs_days_out_of_range_is_noted(env):
    _, _, note = recent_jobs(*env.recent_args(days=365))
    assert "60" in note
