"""Run against a real Open XDMoD with its CI reference data (jobs ending 2016-12-30 to 2017-01-01).

Set XDMOD_URL to run them: XDMOD_URL=https://localhost:9007 pytest -m live
"""
import re
from datetime import datetime, timedelta, timezone

import pytest

from helpers import call, call_raw
from xdmod_mcp.identity import FixedIdentity, NoIdentity

pytestmark = pytest.mark.live

CI_START, CI_END = "2016-12-30", "2017-01-01"


def test_find_my_job_on_real_xdmod(live):
    user, cluster, job_id = live.a_user_with_a_job()
    text = call(live.server(FixedIdentity(user)), "find_my_job", cluster=cluster, job_id=job_id)
    assert job_id in text and "Data through" in text


def test_another_users_job_is_not_found_on_real_xdmod(live):
    user, cluster, _ = live.a_user_with_a_job()
    _, _, other_job = live.a_job_of_someone_else(user, cluster)
    text = call(live.server(FixedIdentity(user)), "find_my_job", cluster=cluster, job_id=other_job)
    assert "not found" in text.lower()


def test_site_usage_on_real_xdmod(live):
    text = call(
        live.server(NoIdentity("off")), "site_usage", realm="Jobs", statistic="job_count",
        group_by="resource", start=CI_START, end=CI_END, filters={},
    )
    assert "frearson" in text.lower()


def test_check_token_on_real_xdmod(live):
    assert live.check_token(live.usr_token()) == 0 and live.check_token("1.nope") == 1


def test_check_token_expect_user_on_real_xdmod(live):
    token, username, _ = live.usr_user()
    other = next(n for n in live._usernames() if n != username)
    assert live.check_token(token, expect_user=username) == 0
    assert live.check_token(token, expect_user=other) == 3


def _job_count(text: str) -> float:
    """The job_count of the first row, read by its label ("job_count: 14")."""
    m = re.search(r"\bjob_count: ([\d,]+(?:\.\d+)?)", text)
    assert m, text
    return float(m.group(1).replace(",", ""))


def test_my_usage_is_narrower_than_the_site_on_real_xdmod(live):
    user, cluster, _ = live.a_user_with_a_job()
    server = live.server(FixedIdentity(user))
    mine = call(server, "my_usage", realm="Jobs", statistic="job_count", group_by="none",
                start=CI_START, end=CI_END, clusters=[cluster])
    site = call(server, "site_usage", realm="Jobs", statistic="job_count", group_by="none",
                start=CI_START, end=CI_END, filters={"resource": "frearson"})
    assert 0 < _job_count(mine) < _job_count(site), (mine, site)


# -- as production runs it: the server holds the user's own `usr` token ----------

def _iso(timestamp: str, hours: int) -> str:
    return datetime.fromtimestamp(int(timestamp), timezone(timedelta(hours=hours))).isoformat()


def test_find_my_job_with_a_usr_token_and_the_times_of_the_job(live):
    token, username, rows = live.usr_user()
    server = live.user_server(token, username)
    row = rows[0]
    job_id, wall = str(row["Local Job Id"]), int(row["Wall Time"])
    # An evening offset west of UTC, as a user would write the times.
    with_offset = call(
        server, "find_my_job", cluster="robertson", job_id=job_id, wallclock_seconds=wall,
        submitted_at=_iso(row["Submit Time (Timestamp)"], -5), started_at=_iso(row["Start Time (Timestamp)"], -5),
    )
    assert f"Found job {job_id}" in with_offset and "Data through" in with_offset
    date_only = call(
        server, "find_my_job", cluster="robertson", job_id=job_id,
        submitted_at=_iso(row["Submit Time (Timestamp)"], 0)[:10],
    )
    assert f"Found job {job_id}" in date_only


def test_my_usage_with_a_usr_token_is_narrower_than_the_site(live):
    token, username, _ = live.usr_user()
    server = live.user_server(token, username)
    mine = call(server, "my_usage", realm="Jobs", statistic="job_count", group_by="none",
                start=CI_START, end=CI_END, clusters=["robertson"])
    site = call(server, "site_usage", realm="Jobs", statistic="job_count", group_by="none",
                start=CI_START, end=CI_END, filters={"resource": "robertson"})
    assert 0 < _job_count(mine) < _job_count(site), (mine, site)


# -- job performance, on the demo data: made-up jobs of jesse on hpc ----------------

def test_describe_says_job_performance_is_available_on_real_xdmod(live):
    text = call(live.demo_server(), "describe_xdmod")
    assert "Job performance data: available" in text, text


def test_find_my_job_gives_the_performance_summary_on_real_xdmod(live):
    result = call_raw(live.demo_server(), "find_my_job", cluster="hpc", job_id="4300019")
    assert not result.is_error, result.content[0].text
    job = result.structured_content["job"]
    assert job["performance_state"] == "summarized"
    assert 0.15 <= job["performance"]["peak_memory_of_node"] <= 0.25, job["performance"]
    assert "of the node's memory" in result.content[0].text


def test_my_usage_cpu_idle_on_real_xdmod(live):
    text = call(live.demo_server(), "my_usage", realm="SUPREMM", statistic="cpu_idle", group_by="none",
                start="2026-11-01", end="2026-11-30", clusters=["hpc"])
    rows = re.findall(r"^  hpc: cpu_idle: ([\d.,]+)", text, re.M)
    assert len(rows) == 1 and float(rows[0].replace(",", "")) > 0, text


def _jobs_ids(rows):
    from xdmod_mcp.jobs import normalize_job_id

    return {normalize_job_id(str(row["Local Job Id"])) for row in rows}


def test_every_performance_summary_belongs_to_a_job_of_the_signed_in_user_on_real_xdmod(live):
    from datetime import date

    from xdmod_mcp.jobs import REQUEST_FIELDS
    from xdmod_mcp.performance import summaries
    from xdmod_mcp.resources import Resources, user_filters

    site, client, cache = live.demo_parts()
    first, last = date(2026, 11, 1), date(2026, 11, 30)
    resource_id = Resources(site, client).resource_id("hpc")
    job_rows, _ = client.raw("Jobs", first, last, user_filters("jesse", resource_id), REQUEST_FIELDS, site.max_raw_rows)
    owned = _jobs_ids(job_rows)
    assert owned, "jesse has jobs on hpc in the demo window"

    perf_rows, capped = summaries(client, "jesse", resource_id, first, last, site.max_raw_rows)
    assert perf_rows and not capped
    assert _jobs_ids(perf_rows) <= owned, "a summary came back for a job that is not in jesse's own Jobs rows"

    server = live.demo_server()
    recent = call_raw(server, "my_recent_jobs", cluster="hpc", days=60)
    assert not recent.is_error, recent.content[0].text
    attached = [j for j in recent.structured_content["jobs"] if j["performance_state"] == "summarized"]
    assert attached
    from xdmod_mcp.jobs import normalize_job_id
    assert {normalize_job_id(j["job_id"]) for j in attached} <= owned
