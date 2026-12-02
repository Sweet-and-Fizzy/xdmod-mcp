import json
import re

import pytest

from helpers import call, call_raw, list_tools, tool_names, tool_schema
from xdmod_mcp.identity import FixedIdentity, NoIdentity
from xdmod_mcp.server import CHART_SHOWN, build_server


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
    assert result.is_error and "started_at" in result.content[0].text


def test_unknown_cluster_is_a_tool_error(server_env):
    result = call_raw(user_server(server_env), "my_recent_jobs", cluster="nowhere")
    assert result.is_error and "'nowhere'" in result.content[0].text and "owens, pitzer" in result.content[0].text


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
                      group_by="resource", start="2017-01-01", end="2017-01-01", filters={"queue": "batch"})
    assert result.is_error and "batch-a" in result.content[0].text and "batch-b" in result.content[0].text


def test_site_usage_is_never_broken_down_by_person_in_any_realm(server_env):
    for args in ({"group_by": "person"}, {"group_by": "resource", "filters": {"pi": "smith"}},
                 {"group_by": "username"}):
        result = call_raw(build_server(*server_env.args()), "site_usage", realm="Jobs", statistic="job_count",
                          start="2017-01-01", end="2017-01-01", **args)
        assert result.is_error and "can't be broken down by person" in result.content[0].text
    assert not [r for r in server_env.seen if r.url.params.get("dataset_type") == "aggregate"]


def test_a_bad_date_is_a_tool_error(server_env):
    result = call_raw(build_server(*server_env.args()), "site_usage", realm="Jobs", statistic="job_count",
                      group_by="resource", start="2016/12/01", end="2016-12-31")
    assert result.is_error and "YYYY-MM-DD" in result.content[0].text


def test_the_token_never_appears_in_answers(server_env):
    server = user_server(server_env)
    text = call(server, "describe_xdmod") + call(server, "my_recent_jobs", cluster="owens")
    assert "7.s" not in text


def test_an_expired_token_does_not_break_describe_or_site_usage(server_env):
    import httpx
    from xdmod_mcp.cache import DiskCache
    from xdmod_mcp.client import Client

    def serve(request):
        if request.url.params.get("operation") == "get_dw_descripter":
            return httpx.Response(401, json={"message": "expired"})
        return server_env._serve(request)

    client = Client("https://x", "7.s", transport=httpx.MockTransport(serve))
    server = build_server(server_env.site, client, FixedIdentity("jsmith"), DiskCache(server_env.tmp_path, "x"), lambda: server_env.today)
    text = call(server, "describe_xdmod")
    assert "built-in" in text and "expired" in text and "Data through" in text
    usage = call(server, "site_usage", realm="Jobs", statistic="job_count", group_by="resource", start="2016-12-01", end="2016-12-31")
    assert "Data through" in usage and "expired" in usage


def test_a_date_only_submitted_at_finds_the_job(server_env):
    text = call(user_server(server_env), "find_my_job", cluster="owens", job_id="2309582", submitted_at="2016-12-31")
    assert "Found job 2309582" in text


def test_find_my_job_asks_for_a_time_with_an_offset(server_env):
    server = user_server(server_env)
    tool = next(t for t in list_tools(server) if t.name == "find_my_job")
    assert "offset" in tool.description


def test_every_tool_is_annotated_read_only_with_a_title(server_env):
    for tool in list_tools(user_server(server_env)):
        a = tool.annotations
        assert (a.read_only_hint, a.destructive_hint, a.idempotent_hint, a.open_world_hint) == (True, False, True, False), tool.name
        assert tool.title, tool.name


def test_descriptions_say_when_to_use_and_what_they_do_not_return(server_env):
    import re

    for tool in list_tools(user_server(server_env)):
        d = tool.description
        assert len(re.findall(r"[.!?](\s|$)", d)) >= 4, tool.name
        assert re.search(r"\b(use|instead)\b", d, re.I), tool.name


# -- strict inputs, structured results and response formats ------------------

def test_every_tool_has_an_output_schema_and_described_inputs(server_env):
    for tool in list_tools(user_server(server_env)):
        assert tool.output_schema, tool.name
        props = tool.input_schema.get("properties", {})
        assert "response_format" in props
        for name, prop in props.items():
            assert prop.get("description"), f"{tool.name}.{name}"


def test_inputs_reject_extra_arguments_in_the_schema(server_env):
    server = user_server(server_env)
    for tool in list_tools(server):
        assert tool.input_schema.get("additionalProperties") is False, tool.name
    assert set(tool_schema(server, "describe_xdmod")["properties"]) == {"response_format"}


def test_constraints_are_in_the_schema(server_env):
    s = user_server(server_env)
    assert tool_schema(s, "my_recent_jobs")["properties"]["days"]["maximum"] == 60
    assert "pattern" in tool_schema(s, "site_usage")["properties"]["start"]
    assert tool_schema(s, "find_my_job")["properties"]["cluster"]["enum"] == ["owens", "pitzer"]


def test_concise_is_short_and_detailed_adds_the_json(server_env):
    s = user_server(server_env)
    concise = call_raw(s, "find_my_job", cluster="owens", job_id="2309582")
    detailed = call_raw(s, "find_my_job", cluster="owens", job_id="2309582", response_format="detailed")
    assert len(concise.content) == 1 and "Data through" in concise.content[0].text
    assert len(detailed.content) == 2 and json.loads(detailed.content[1].text)["state"] == "found"
    assert concise.structured_content["state"] == "found"


def test_structured_content_is_served_in_both_eras(server_env):
    for mode in ("legacy", "auto"):
        r = call_raw(user_server(server_env), "my_recent_jobs", mode=mode, cluster="owens")
        assert not r.is_error and r.structured_content["jobs"][0]["job_id"], mode


@pytest.mark.parametrize("tool,args,expect", [
    ("my_recent_jobs", {"cluster": "owens", "days": 365}, "days"),
    ("site_usage", {"realm": "Jobs", "statistic": "job_count", "group_by": "none", "start": "25/11/2026", "end": "2026-11-25", "filters": {}}, "start"),
    ("describe_xdmod", {"surprise": 1}, "surprise"),
])
def test_bad_inputs_are_tool_errors_that_name_the_field(server_env, tool, args, expect):
    r = call_raw(user_server(server_env), tool, **args)
    assert r.is_error and expect in r.content[0].text


@pytest.mark.parametrize("tool,args,valid", [
    ("my_recent_jobs", {"cluster": "owens", "days": 365}, "14"),
    ("site_usage", {"realm": "Jobs", "statistic": "job_count", "group_by": "none", "start": "25/11/2026", "end": "2026-11-25"}, "YYYY-MM-DD"),
    ("describe_xdmod", {"surprise": 1}, "response_format"),
    ("my_recent_jobs", {"cluster": "nowhere"}, "owens"),
    ("find_my_job", {"cluster": "owens"}, "job_id"),
])
def test_a_bad_input_error_shows_a_valid_value_without_a_traceback(server_env, tool, args, valid):
    text = call_raw(user_server(server_env), tool, **args).content[0].text
    assert valid in text and "Traceback" not in text and "errors.pydantic.dev" not in text


def test_a_large_result_is_truncated_with_a_hint(server_env_many_jobs):
    r = call_raw(server_env_many_jobs.server(), "my_recent_jobs", cluster="owens", days=60, response_format="detailed")
    assert r.structured_content["truncated"] and "fewer days" in r.content[0].text
    total = int(re.search(r"only the newest 50 of (\d+) jobs", r.content[0].text).group(1))
    assert f"The newest 50 of your {total} jobs on owens in the last 60 days" in r.content[0].text
    assert len(r.structured_content["jobs"]) == 50
    assert len(r.content[0].text) / 4 < 25000


def test_an_empty_answer_is_valid_and_states_freshness(server_env):
    r = call_raw(user_server(server_env), "my_recent_jobs", cluster="owens", days=1)
    assert r.structured_content["jobs"] == [] and r.structured_content["freshness"]


def test_usage_rows_are_capped_with_a_hint(server_env, monkeypatch):
    import xdmod_mcp.client as client_module

    many = [{"queue": f"q{n}", "job_count": str(n)} for n in range(150)]
    monkeypatch.setattr(client_module.Client, "aggregate", lambda self, *a, **k: many)
    r = call_raw(build_server(*server_env.args()), "site_usage", realm="Jobs", statistic="job_count",
                 group_by="queue", start="2016-12-01", end="2016-12-31")
    assert len(r.structured_content["rows"]) == 100 and r.structured_content["truncated"]
    assert "filter" in r.content[0].text and "group-by" in r.content[0].text


def test_describe_says_own_questions_cannot_be_answered_without_a_user(server_env):
    text = call(build_server(*server_env.args(identity=NoIdentity("no XDMoD token is connected"))), "describe_xdmod")
    assert "your own jobs or usage cannot be answered" in text


def test_job_times_are_in_the_users_time_zone_with_the_offset(tz):
    from datetime import datetime, timezone
    from xdmod_mcp.server import _when
    tz("America/New_York")
    assert _when(datetime(2017, 1, 1, 4, 30, tzinfo=timezone.utc)) == "2016-12-31 23:30 EST (UTC-05:00)"
    tz("Asia/Kolkata")
    assert _when(datetime(2017, 1, 1, 4, 30, tzinfo=timezone.utc)) == "2017-01-01 10:00 IST (UTC+05:30)"
    assert _when(None) == "unknown"


def test_a_job_missing_from_a_default_window_names_the_dates_and_how_to_widen(server_env):
    text = call(user_server(server_env), "find_my_job", cluster="owens", job_id="9999999")
    assert re.search(r"Job 9999999 on owens was not found in your jobs from \d{4}-\d\d-\d\d to \d{4}-\d\d-\d\d\.", text), text
    assert "give when it was submitted" in text
    assert "not found among your jobs" not in text


def test_a_job_missing_from_a_window_built_from_its_times_is_not_found(server_env):
    text = call(user_server(server_env), "find_my_job", cluster="owens", job_id="9999999",
                submitted_at="2016-12-29T10:00:00+00:00", started_at="2016-12-29T10:05:00+00:00", wallclock_seconds=3600)
    assert "Job 9999999 on owens was not found among your jobs." in text, text


# -- usage by period and its chart ------------------------------------------------

def test_text_rows_and_chart_series_are_the_same_groups_in_the_same_order(demo):
    demo.use_queues(11)
    r = call_raw(demo.server(), "site_usage", realm="Jobs", statistic="job_count", group_by="queue",
                 start="2026-11-02", end="2026-11-22", period="day")
    assert not r.is_error, r.content[0].text
    rows = r.structured_content["rows"]
    groups = [row["group"] for row in rows if row["period"] is None]
    series = [s["name"] for s in r.structured_content["chart"]["series"]]
    assert groups == series == [f"queue-{n:02d}" for n in range(11, 3, -1)]
    text = r.content[0].text
    assert [text.index(f"  {g}: ") for g in groups] == sorted(text.index(f"  {g}: ") for g in groups)
    assert "3 more groups left out" in text and r.structured_content["chart"]["others_count"] == 3
    assert "2026-11-02: 1" in text and len([row for row in rows if row["period"]]) == 8 * 21


def test_a_period_answer_is_not_cut_at_the_row_cap(demo):
    r = call_raw(demo.server(), "site_usage", realm="Jobs", statistic="job_count", group_by="resource",
                 start="2026-08-01", end="2026-11-22", period="day")
    assert not r.structured_content["truncated"] and len(r.structured_content["rows"]) > 100


def test_a_weekly_average_is_a_tool_error(demo):
    r = call_raw(demo.server(), "site_usage", realm="Jobs", statistic="avg_waitduration_hours", group_by="resource",
                 start="2026-11-02", end="2026-11-22", period="week")
    assert r.is_error and "weeks are offered only for totals" in r.content[0].text


def test_detailed_text_has_no_chart_field_but_structured_content_does(demo):
    r = call_raw(demo.server(), "site_usage", realm="Jobs", statistic="job_count", group_by="resource",
                 start="2026-11-02", end="2026-11-22", period="week", response_format="detailed")
    assert "chart" not in json.loads(r.content[1].text)
    assert r.structured_content["chart"]["unit"] == "Week"


def test_an_answer_without_a_chart_leaves_the_field_out(demo):
    r = call_raw(demo.server(), "site_usage", realm="Jobs", statistic="job_count", group_by="none",
                 start="2026-11-02", end="2026-11-22")
    assert "chart" not in r.structured_content


def test_my_usage_chart_link_is_null(demo):
    r = call_raw(demo.server(), "my_usage", realm="Jobs", statistic="job_count", group_by="none",
                 start="2026-11-02", end="2026-11-22", period="day")
    assert not r.is_error, r.content[0].text
    assert r.structured_content["chart"]["link"] is None
    assert [s["name"] for s in r.structured_content["chart"]["series"]] == ["owens", "hpc"]


def _my_usage_clusters(demo, clusters):
    return call_raw(demo.server(), "my_usage", realm="Jobs", statistic="job_count", group_by="none",
                    start="2026-11-02", end="2026-11-22", period="day", clusters=clusters)


@pytest.mark.parametrize("clusters", ["hpc", '["hpc"]', ["hpc"]])
def test_my_usage_clusters_takes_a_list_a_name_or_a_json_list(demo, clusters):
    r = _my_usage_clusters(demo, clusters)
    assert not r.is_error, r.content[0].text
    assert [s["name"] for s in r.structured_content["chart"]["series"]] == ["hpc"]


def test_my_usage_clusters_as_a_json_list_of_two_names(demo):
    r = _my_usage_clusters(demo, '["hpc", "owens"]')
    assert not r.is_error, r.content[0].text
    assert {s["name"] for s in r.structured_content["chart"]["series"]} == {"hpc", "owens"}


@pytest.mark.parametrize("clusters", ["nowhere", '["nowhere"]', '["hpc", "nowhere"]', "[1]", "[", '{"a": 1}', 5, [1]])
def test_my_usage_clusters_still_rejects_what_is_not_a_cluster_name(demo, clusters):
    r = _my_usage_clusters(demo, clusters)
    assert r.is_error and "clusters" in r.content[0].text and "hpc" in r.content[0].text


def test_my_usage_clusters_schema_allows_a_list_or_a_name_and_keeps_the_enum(demo):
    prop = tool_schema(demo.server(), "my_usage")["properties"]["clusters"]
    text = json.dumps(prop)
    assert '"array"' in text and '"string"' in text and '"hpc"' in text and '"owens"' in text


DEMO_CALL = {"realm": "Jobs", "statistic": "total_cpu_hours", "group_by": "resource",
             "start": "2026-11-01", "end": "2026-11-30"}


@pytest.mark.parametrize("clusters", ["hpc", '["hpc"]', ["hpc"], '["hpc", "owens"]', None])
def test_my_usage_published_schema_accepts_each_form_of_clusters(demo, clusters):
    import jsonschema

    schema = next(t.input_schema for t in list_tools(demo.server()) if t.name == "my_usage")
    jsonschema.validate({**DEMO_CALL, "clusters": clusters}, schema)


def test_my_usage_published_schema_still_limits_a_list_to_the_cluster_names(demo):
    import jsonschema

    schema = next(t.input_schema for t in list_tools(demo.server()) if t.name == "my_usage")
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate({**DEMO_CALL, "clusters": ["nowhere"]}, schema)


@pytest.mark.parametrize("clusters", ["hpc", '["hpc"]', ["hpc"]])
def test_my_usage_with_each_form_of_clusters_asks_only_resource_13(demo, clusters):
    r = call_raw(demo.server(), "my_usage", **DEMO_CALL, clusters=clusters)
    assert not r.is_error, r.content[0].text
    asked = {q.url.params["resource_filter"] for q in demo.data_requests if "username_filter" in q.url.params}
    assert asked == {"13"}


@pytest.mark.parametrize("clusters", ["nowhere", '["nowhere"]', '["hpc", "nowhere"]'])
def test_my_usage_unknown_name_in_a_string_gives_the_clear_error(demo, clusters):
    r = call_raw(demo.server(), "my_usage", **DEMO_CALL, clusters=clusters)
    text = r.content[0].text
    assert r.is_error and "`clusters" in text and "'nowhere'" in text and "use one of: hpc, owens" in text
    assert "Traceback" not in text and not demo.data_requests


@pytest.mark.parametrize("clusters", ["hpc,owens", " hpc , owens ", '"hpc"'])
def test_my_usage_clusters_takes_a_comma_list_or_a_json_string(demo, clusters):
    r = call_raw(demo.server(), "my_usage", **DEMO_CALL, clusters=clusters)
    assert not r.is_error, r.content[0].text
    wanted = {"hpc"} if clusters == '"hpc"' else {"hpc", "owens"}
    asked = {q.url.params["resource_filter"] for q in demo.data_requests if "username_filter" in q.url.params}
    assert asked == ({"13"} if wanted == {"hpc"} else {"13", "1"})


@pytest.mark.parametrize("clusters", ["[]", "[[\"hpc\"]]", "hpc,nowhere", ",", ""])
def test_my_usage_clusters_rejects_an_empty_or_nested_list(demo, clusters):
    r = call_raw(demo.server(), "my_usage", **DEMO_CALL, clusters=clusters)
    assert r.is_error and "Traceback" not in r.content[0].text and not demo.data_requests


def test_my_usage_clusters_with_a_repeated_name_asks_once(demo):
    r = call_raw(demo.server(), "my_usage", **DEMO_CALL, clusters=["hpc", "hpc"])
    assert not r.is_error
    asked = [q for q in demo.data_requests if "username_filter" in q.url.params and q.url.params["dataset_type"] == "aggregate"
             and q.url.params["statistic"] == "total_cpu_hours"]
    assert len(asked) == 1


def test_my_usage_clusters_description_names_the_clusters_and_says_omit_for_all(demo):
    prop = tool_schema(demo.server(), "my_usage")["properties"]["clusters"]
    string = next(b for b in prop["anyOf"] if b.get("type") == "string")
    assert "hpc" in string["description"] and "owens" in string["description"]
    assert "every cluster" in prop["description"] and "omit" in prop["description"].lower()
    assert "null" in prop["description"]


@pytest.mark.parametrize("period", ["total", "week"])
def test_my_usage_by_resource_text_names_the_resource_each_freshness_line_is_about(demo, period):
    demo.fresh = {"13": "2026-11-20", "1": "2026-11-05"}
    text = call(demo.server(), "my_usage", **{**DEMO_CALL, "statistic": "job_count"}, period=period)
    labels = [line.strip().split(":")[0] for line in text.splitlines() if line.startswith("  ") and not line.startswith("    ")]
    assert labels == ["owens (frearson)", "hpc"], text
    through = re.findall(r"Data through \S+ \((\w+)\)", text)
    assert sorted(through) == ["frearson", "hpc"]
    assert all(any(name in label for label in labels) for name in through)


def test_my_usage_with_null_clusters_asks_every_cluster_with_the_users_filter(demo):
    r = call_raw(demo.server(), "my_usage", **DEMO_CALL, clusters="null")
    assert not r.is_error, r.content[0].text
    sent = [q for q in demo.data_requests if q.url.params["statistic"] == "total_cpu_hours"]
    assert {q.url.params["resource_filter"] for q in sent} == {"13", "1"}
    assert all(q.url.params["username_filter"] == "jesse" for q in sent)


def test_usage_tools_take_a_period(demo):
    for name in ("site_usage", "my_usage"):
        prop = tool_schema(demo.server(), name)["properties"]["period"]
        assert prop["enum"] == ["total", "day", "week", "month"] and prop["default"] == "total"


def test_a_long_period_answer_cut_at_32_kib_keeps_its_freshness_and_notes(demo):
    # ood-agent cuts a tool's text at 32 KiB; the cut must take rows, never these lines.
    demo.use_queues(11)
    demo.fresh = {"13": "2026-11-22", "1": "2026-11-22"}
    text = call(demo.server(), "site_usage", realm="Jobs", statistic="job_count", group_by="queue",
                start="2025-10-25", end="2026-11-28", period="day")
    assert len(text.encode()) > 32 * 1024
    cut = text.encode()[: 32 * 1024].decode(errors="ignore")
    assert "Data through 2026-11-22" in cut
    assert "3 more groups left out" in cut
    assert text.index("Data through") < text.index("    2025-10-25:")


def test_an_ordered_bucket_answer_lists_every_bucket_in_the_charts_order(demo):
    r = call_raw(demo.server(), "site_usage", realm="Jobs", statistic="job_count", group_by="jobsize",
                 start="2026-11-02", end="2026-11-22")
    text = r.content[0].text
    names = [c["name"] for c in r.structured_content["chart"]["categories"]]
    assert [text.index(f"  {n}: job_count:") for n in names] == sorted(text.index(f"  {n}: job_count:") for n in names)
    assert "  2: job_count: 0" in text and "  257 - 512: job_count: 0" in text


def test_a_charted_answer_tells_the_model_the_user_sees_the_chart(demo):
    r = call_raw(demo.server(), "site_usage", realm="Jobs", statistic="job_count", group_by="resource",
                 start="2026-11-02", end="2026-11-22", period="week")
    assert not r.is_error and "chart" in r.structured_content
    first = r.content[0].text.splitlines()[0]
    assert first == CHART_SHOWN, first
    assert "2026-11-02" in r.content[0].text, "every value is still in the text"


def test_the_chart_line_states_a_fact_and_gives_no_instruction():
    # ood-agent's injection check flags tool output that tells the assistant what to do,
    # so the advice on summarizing lives in the tool descriptions instead.
    assert CHART_SHOWN == "The user sees this data as a chart with a table and CSV download below the answer."
    from xdmod_mcp.server import MY_USAGE, SITE_USAGE
    for description in (SITE_USAGE, MY_USAGE):
        assert "When the answer comes with a chart" in description
        assert "summarize what stands out" in description


def test_an_answer_without_a_chart_has_no_chart_line(demo):
    r = call_raw(demo.server(), "site_usage", realm="Jobs", statistic="job_count", group_by="none",
                 start="2026-11-02", end="2026-11-22")
    assert "chart" not in r.structured_content
    assert CHART_SHOWN not in r.content[0].text


def test_no_description_claims_the_tools_lack_job_performance_data():
    from xdmod_mcp import server as s
    for text in (s.DESCRIBE_XDMOD, s.SITE_USAGE, s.FIND_MY_JOB, s.MY_RECENT_JOBS, s.MY_USAGE):
        assert "don't give job performance data" not in text, text


def test_job_tool_descriptions_give_performance_and_name_the_limit_as_the_tools():
    from xdmod_mcp import server as s
    for text in (s.DESCRIBE_XDMOD, s.SITE_USAGE, s.FIND_MY_JOB, s.MY_RECENT_JOBS, s.MY_USAGE):
        assert "This version" not in text and "this version" not in text, text
        if text in (s.SITE_USAGE, s.MY_USAGE):
            assert "SUPREMM realm, give a role from describe_xdmod's performance list" in text, text
        elif text == s.DESCRIBE_XDMOD:
            assert "find_my_job and my_recent_jobs give each job's performance summary" in text, text
            assert "a limit of these tools, not of XDMoD" in text, text
        else:
            assert "These tools don't give job performance data" not in text, text
            assert "performance summary" in text and "share of the node's memory" in text, text
            assert "a limit of this tool, not of XDMoD" in text, text


def test_describe_reports_job_performance_when_the_site_has_it(server_env):
    server_env.descriptor = "get_dw_descripter_supremm.json"
    server = user_server(server_env)
    result = call_raw(server, "describe_xdmod")
    performance = result.structured_content["performance"]
    assert performance["available"] is True
    assert performance["statistics"]["cpu_idle"] == "avg_percent_cpu_idle"
    text = call(server, "describe_xdmod")
    assert re.search(r"^Job performance data: available", text, re.M)
    assert "cpu_idle → avg_percent_cpu_idle" in text


def test_describe_says_when_the_site_has_no_job_performance(server_env):
    server = user_server(server_env)
    performance = call_raw(server, "describe_xdmod").structured_content["performance"]
    assert performance["available"] is False
    assert "Job performance data: not available at this site" in call(server, "describe_xdmod")


def _job_text(env, job_id, **kw):
    return call(env.server(), "find_my_job", cluster="hpc", job_id=job_id, response_format="detailed",
                started_at=kw.get("started_at", "2026-11-28T16:08:28+00:00"), wallclock_seconds=20)


def test_find_my_job_gives_the_jobs_performance_and_names_what_it_asked_for(demo_supremm):
    text = _job_text(demo_supremm, "4300019")
    assert ("performance: CPU busy 93%, idle 3%; peak memory 19% of the node's memory "
            "(XDMoD measures against the node; this job asked for 256 MiB)") in text
    for word in ("efficient", "inefficient", "waste"):
        assert word not in text


def test_a_job_with_no_summary_says_so(demo_supremm):
    text = _job_text(demo_supremm, "4300059", started_at="2026-11-28T19:53:44+00:00")
    assert "performance: no performance summary (summaries can arrive later than accounting, and not every job gets one)" in text


def test_a_site_without_job_performance_adds_no_performance_line(demo):
    assert "performance" not in _job_text(demo, "4300019")


def test_recent_jobs_concise_line_gives_gpu_use(demo_supremm):
    text = call(demo_supremm.server(), "my_recent_jobs", cluster="hpc", days=7)
    line = next(l for l in text.splitlines() if l.startswith("4300072"))
    assert "GPU 0%" in line


def test_the_concise_recent_jobs_line_names_the_memory(demo_supremm):
    text = call(demo_supremm.server(), "my_recent_jobs", cluster="hpc", days=7)
    line = next(l for l in text.splitlines() if l.startswith("4300019"))
    assert ("peak memory 19% of the node's memory (XDMoD measures against the node; "
            "this job asked for 256 MiB)") in line


def test_the_concise_find_my_job_line_names_the_request_beside_the_memory(demo_supremm):
    text = call(demo_supremm.server(), "find_my_job", cluster="hpc", job_id="4300019",
                started_at="2026-11-28T16:08:28+00:00", wallclock_seconds=20)
    assert ("peak memory 19% of the node's memory (XDMoD measures against the node; "
            "this job asked for 256 MiB)") in text


def test_without_a_request_the_memory_says_the_basis_is_the_node(demo_supremm):
    from xdmod_mcp.answers import Job, JobPerformance
    from xdmod_mcp.server import _job_summary

    perf = JobPerformance.from_row({"Peak Memory Usage Ratio": "0.19", "CPU User": "50", "CPU Idle": "50"})
    job = Job(job_id="1", resource=None, queue=None, exit_state=None, exit_code=None, submitted=None, started=None,
              ended=None, cores=1, requested_cores=None, wall_seconds=None, requested_wall_seconds=None,
              memory_used=None, requested_memory=None, wait_seconds=None, performance=perf,
              performance_state="summarized")
    text = _job_summary(job)
    assert "peak memory 19% of the node's memory (XDMoD measures against the node, not the job's request)" in text
    assert "1 core," in text and "1 cores" not in text


def test_an_unreadable_summary_reads_as_could_not_be_read(demo_supremm):
    demo_supremm.raw_texts["SUPREMM"] = '{"success": false, "message": "boom"}'
    text = call(demo_supremm.server(), "my_recent_jobs", cluster="hpc", days=7)
    assert "performance summary could not be read" in text
    assert "XDMoD's performance summaries could not be read" in text
    assert "no performance summary" not in text


def test_a_job_that_ran_on_one_core_says_core(demo_supremm):
    text = _job_text(demo_supremm, "4300019")
    assert not re.search(r"\b1 cores\b", text)


def test_the_concise_line_with_no_cpu_says_cpu_use_not_recorded():
    from xdmod_mcp.answers import Job, JobPerformance
    from xdmod_mcp.server import _job_summary

    perf = JobPerformance.from_row({"Peak Memory Usage Ratio": "0.19"})
    job = Job(job_id="1", resource=None, queue=None, exit_state=None, exit_code=None, submitted=None, started=None,
              ended=None, cores=None, requested_cores=None, wall_seconds=None, requested_wall_seconds=None,
              memory_used=None, requested_memory=None, wait_seconds=None, performance=perf,
              performance_state="summarized")
    text = _job_summary(job)
    assert "CPU use not recorded" in text and "not recorded busy" not in text


def test_site_usage_of_performance_needs_a_signed_in_user(demo_supremm):
    r = call_raw(demo_supremm.server(NoIdentity("off")), "site_usage", realm="SUPREMM", statistic="cpu_idle",
                 group_by="queue", start="2026-11-02", end="2026-11-22")
    assert r.is_error and "performance statistics need a signed-in user" in r.content[0].text
    assert demo_supremm.data_requests == []


def test_a_usage_answer_for_a_role_names_the_statistic_and_its_label(demo_supremm):
    text = call(demo_supremm.server(), "my_usage", realm="SUPREMM", statistic="cpu_idle", group_by="none",
                start="2026-11-02", end="2026-11-22", clusters=["hpc"])
    assert "Your cpu_idle (avg_percent_cpu_idle: Avg CPU %: Idle: weighted by core-hour) by none" in text


def test_usage_rows_asked_for_by_role_are_read_by_the_statistic_id_they_stand_for():
    from datetime import date
    from xdmod_mcp.server import _usage
    from xdmod_mcp.usage import UsageAnswer

    answer = UsageAnswer([{"cluster": "hpc", "none": "SUPREMM", "avg_percent_cpu_idle": "18.8"}],
                         {}, None, end=date(2026, 11, 30))
    usage = _usage(answer, "cpu_idle", "none", str, "x", key="avg_percent_cpu_idle")
    assert usage.statistic == "cpu_idle" and usage.rows[0].value == 18.8


def test_weekly_rows_say_they_are_the_week_starting_that_monday(demo):
    # A bare date under "by week" left the model to guess, and it labelled the weeks as ending there.
    r = call_raw(demo.server(), "site_usage", realm="Jobs", statistic="job_count", group_by="resource",
                 start="2026-11-02", end="2026-11-22", period="week")
    text = r.content[0].text
    assert "by week (each week starts on the Monday given)" in text
    assert "    week of 2026-11-02: " in text
    assert "\n    2026-11-02: " not in text


def test_monthly_rows_name_the_month_and_daily_rows_stay_dates(demo):
    r = call_raw(demo.server(), "site_usage", realm="Jobs", statistic="job_count", group_by="resource",
                 start="2026-10-01", end="2026-11-22", period="month")
    assert "    month of 2026-11: " in r.content[0].text
    r = call_raw(demo.server(), "site_usage", realm="Jobs", statistic="job_count", group_by="resource",
                 start="2026-11-02", end="2026-11-08", period="day")
    assert "\n    2026-11-02: " in r.content[0].text


def test_a_last_week_cut_at_today_says_how_far_it_runs(demo):
    # The demo's today is Saturday 2026-11-28, so the week of 2026-11-23 holds six days.
    r = call_raw(demo.server(), "site_usage", realm="Jobs", statistic="job_count", group_by="resource",
                 start="2026-11-16", end="2026-11-28", period="week")
    assert "the week of 2026-11-23 runs only through 2026-11-28" in r.content[0].text


def test_whole_weeks_get_no_partial_note(demo):
    r = call_raw(demo.server(), "site_usage", realm="Jobs", statistic="job_count", group_by="resource",
                 start="2026-11-02", end="2026-11-22", period="week")
    assert "runs only through" not in r.content[0].text
