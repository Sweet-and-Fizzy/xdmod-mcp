from datetime import date, datetime, timezone

import pytest

from xdmod_mcp.identity import NoIdentity
from xdmod_mcp.jobs import NoIdentityError, find_job, job_window, normalize_job_id, recent_jobs


@pytest.mark.parametrize("raw,expected", [("12345", ("12345", None)), ("12345_7", ("12345", "7")),
    ("12345[7]", ("12345", "7")), ("1234+0", ("1234", None)), ("12345.batch", None), ("abc", None)])
def test_normalize_job_id(raw, expected):
    assert normalize_job_id(raw) == expected


def test_window_runs_from_submit_to_start_plus_wallclock_padded():
    w = job_window(datetime(2017, 1, 1, 3), datetime(2017, 1, 1, 4), 3600 * 30, date(2017, 1, 9), 7)
    assert w == (date(2016, 12, 31), date(2017, 1, 3))


def test_window_never_reaches_past_today():
    assert job_window(None, datetime(2017, 1, 1), 10 ** 7, date(2017, 1, 2), 7)[1] == date(2017, 1, 2)


def test_window_without_a_submit_time_looks_back_the_default_days():
    assert job_window(None, None, None, date(2017, 1, 9), 7) == (date(2017, 1, 1), date(2017, 1, 9))


def test_a_start_after_the_end_is_rejected():
    with pytest.raises(ValueError, match="after"):
        job_window(datetime(2017, 1, 5), datetime(2017, 1, 5), -3600 * 72, date(2017, 1, 9), 7)


def test_finds_the_job_with_one_username_and_one_resource(env):
    answer = find_job(*env.args(job_id="2309582"))
    assert answer.state == "found" and answer.job["Exit State"]
    assert answer.fresh_through == date(2017, 1, 1)
    assert env.seen[-1].url.params["filters[username]"] == "jsmith"
    assert env.seen[-1].url.params["filters[resource]"] == "1"
    assert set(answer.job) <= set(env.seen[-1].url.params["fields"].split(","))


def test_finds_an_array_task_by_either_spelling(env):
    assert find_job(*env.args(job_id="2309600_3")).job["Local Job Id"] == "2309600[3]"


def test_a_matching_submit_time_is_required_when_given(env):
    sub = datetime.fromtimestamp(1483228800 - 3600 * 20, timezone.utc)
    assert find_job(*env.args(submitted_at=sub)).state == "found"
    assert find_job(*env.args(submitted_at=datetime(2016, 12, 25))).state == "not_found"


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
    assert a.state == "not_found" and "2" in a.note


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
