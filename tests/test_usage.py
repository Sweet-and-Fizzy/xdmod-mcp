from datetime import date

import pytest

from xdmod_mcp.identity import NoIdentity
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
