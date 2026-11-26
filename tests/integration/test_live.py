"""Run against a real Open XDMoD with its CI reference data (jobs ending 2016-12-30 to 2017-01-01).

Set XDMOD_URL to run them: XDMOD_URL=https://localhost:9007 pytest -m live
"""
import re
from datetime import datetime, timedelta, timezone

import pytest

from helpers import call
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
