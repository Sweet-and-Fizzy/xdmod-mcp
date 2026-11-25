"""Run against a real Open XDMoD with its CI reference data (jobs ending 2016-12-30 to 2017-01-01).

Set XDMOD_URL to run them: XDMOD_URL=https://localhost:9007 pytest -m live
"""
import re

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


def _total(text: str) -> float:
    numbers = re.findall(r"-?\d[\d,]*\.?\d*", text)
    assert numbers, text
    return float(numbers[0].replace(",", ""))


def test_my_usage_is_narrower_than_the_site_on_real_xdmod(live):
    user, cluster, _ = live.a_user_with_a_job()
    server = live.server(FixedIdentity(user))
    mine = call(server, "my_usage", realm="Jobs", statistic="job_count", group_by="none",
                start=CI_START, end=CI_END, clusters=[cluster])
    site = call(server, "site_usage", realm="Jobs", statistic="job_count", group_by="none",
                start=CI_START, end=CI_END, filters={"resource": "frearson"})
    assert 0 < _total(mine) < _total(site), (mine, site)
