from datetime import date

from helpers import call, call_raw, tool_names, tool_schema
from xdmod_mcp.identity import FixedIdentity, NoIdentity
from xdmod_mcp.server import build_server


def user_server(env, **kw):
    return build_server(*env.args(identity=FixedIdentity("jsmith"), **kw))


def test_per_user_tools_only_with_an_identity(server_env):
    assert {"describe_xdmod", "site_usage"} == tool_names(build_server(*server_env.args(identity=NoIdentity("off"))))
    assert {"find_my_job", "my_recent_jobs", "my_usage"} <= tool_names(user_server(server_env))


def test_no_tool_takes_a_username(server_env):
    server = user_server(server_env)
    for name in tool_names(server):
        props = set(tool_schema(server, name)["properties"])
        assert not props & {"username", "user", "identity", "person"}, name


def test_describe_says_per_user_is_off_and_why(server_env):
    text = call(build_server(*server_env.args(identity=NoIdentity("no XDMoD token is connected"))), "describe_xdmod")
    assert "Per-user answers are off" in text and "no XDMoD token is connected" in text


def test_describe_lists_statistics_and_freshness(server_env):
    text = call(user_server(server_env), "describe_xdmod")
    assert "job_count" in text and "Data through 2016-12-30" in text and "frearson" in text
    assert "built-in" not in text


def test_describe_without_a_token_says_the_list_is_built_in(server_env):
    text = call(build_server(*server_env.args(identity=NoIdentity("x"), token=None)), "describe_xdmod")
    assert "built-in" in text and "may offer more" in text


def test_find_my_job_states_its_freshness(server_env):
    text = call(user_server(server_env), "find_my_job", cluster="owens", job_id="2309582")
    assert "Data through" in text and "2309582" in text


def test_find_my_job_rejects_a_bad_date_as_a_tool_error(server_env):
    result = call_raw(user_server(server_env), "find_my_job", cluster="owens", job_id="1", started_at="yesterday")
    assert result.isError and "started_at" in result.content[0].text


def test_unknown_cluster_is_a_tool_error(server_env):
    result = call_raw(user_server(server_env), "my_recent_jobs", cluster="nowhere")
    assert result.isError and "unknown cluster 'nowhere'" in result.content[0].text


def test_my_recent_jobs_states_freshness(server_env):
    text = call(user_server(server_env), "my_recent_jobs", cluster="owens")
    assert "Data through 2016-12-30" in text and "2309582" in text


def test_site_usage_names_resources_not_ids(server_env):
    text = call(build_server(*server_env.args()), "site_usage", realm="Jobs", statistic="job_count",
                group_by="resource", start="2016-12-01", end="2016-12-31")
    assert "Data through 2016-12-30 (frearson)" in text and "(1)" not in text and "index.php#tg_usage" in text


def test_my_usage_defaults_to_every_cluster(server_env):
    text = call(user_server(server_env), "my_usage", realm="Jobs", statistic="job_count",
                group_by="resource", start="2016-12-01", end="2016-12-31")
    assert "frearson" in text and "mortorq" in text and "Data through" in text
    sent = [r for r in server_env.seen if r.url.params.get("dataset_type") == "aggregate"]
    assert [r.url.params["resource_filter"] for r in sent] == ["1", "2"]


def test_an_ambiguous_name_is_a_tool_error_with_candidates(server_env):
    result = call_raw(build_server(*server_env.args()), "site_usage", realm="Jobs", statistic="job_count",
                      group_by="person", start="2017-01-01", end="2017-01-01", filters={"person": "smith"})
    assert result.isError and "Smith, A" in result.content[0].text and "Smith, B" in result.content[0].text


def test_a_bad_date_is_a_tool_error(server_env):
    result = call_raw(build_server(*server_env.args()), "site_usage", realm="Jobs", statistic="job_count",
                      group_by="resource", start="2016/12/01", end="2016-12-31")
    assert result.isError and "YYYY-MM-DD" in result.content[0].text


def test_the_token_never_appears_in_answers(server_env):
    server = user_server(server_env)
    text = call(server, "describe_xdmod") + call(server, "my_recent_jobs", cluster="owens")
    assert "7.s" not in text
