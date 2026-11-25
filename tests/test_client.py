import pytest

from xdmod_mcp.client import Client, TokenNotReceived, TokenRejected, UnexpectedResponse, XdmodError
from helpers import D, body, fixture, fixture_text, recorder, status


def test_token_only_in_the_header():
    seen = []
    c = Client("https://x", "7.secret", transport=recorder(seen, fixture("get_dimension_resource.json")))
    c.dimension_values("Jobs", "resource")
    assert seen[0].headers["authorization"] == "Bearer 7.secret"
    assert "7.secret" not in str(seen[0].url) and "Bearer" not in str(seen[0].url)


def test_a_token_never_goes_with_public_user_true():
    seen = []
    Client("https://x", "7.secret", transport=recorder(seen, fixture("get_dimension_resource.json"))).dimension_values("Jobs", "resource")
    assert seen[0].url.params["public_user"] == "false"


def test_public_client_sends_no_token():
    seen = []
    Client("https://x", "7.secret", transport=recorder(seen, fixture("get_dimension_resource.json"))).public.dimension_values("Jobs", "resource")
    assert "authorization" not in seen[0].headers and seen[0].url.params["public_user"] == "true"


def test_dimension_values_returns_rows():
    rows = Client("https://x", None, transport=body(fixture("get_dimension_resource.json"))).dimension_values("Jobs", "resource")
    assert [r["id"] for r in rows] == ["1", "2", "3"] and rows[0]["name"]


def test_aggregate_sends_filters_and_returns_records():
    seen = []
    c = Client("https://x", "7.s", transport=recorder(seen, fixture("get_data_aggregate.json")))
    rows = c.aggregate("Jobs", "job_count", "resource", D, D, {"resource": ["1", "2"]}, timeseries=True)
    p = seen[0].url.params
    assert rows[0] == {"resource": "mortorq", "job_count": "26240"}
    assert p["operation"] == "get_data" and p["format"] == "jsonstore" and p["dataset_type"] == "timeseries"
    assert p["resource_filter"] == "1,2" and p["start_date"] == "2017-01-01"


def test_descriptor_returns_json():
    assert Client("https://x", None, transport=body('{"totalCount":0}')).descriptor() == {"totalCount": 0}


def test_raw_sends_filters_and_fields():
    seen = []
    Client("https://x", "7.s", transport=recorder(seen, fixture_text("raw_jobs.txt"))).raw(
        "Jobs", D, D, {"resource": ["1", "2"]}, ["Local Job Id", "Resource"], 10)
    p = seen[0].url.params
    assert p["filters[resource]"] == "1,2" and p["fields"] == "Local Job Id,Resource" and p["start_date"] == "2017-01-01"


def test_raw_skips_chunk_size_lines_and_caps_rows():
    rows, capped = Client("https://x", "7.s", transport=body(fixture_text("raw_jobs.txt"))).raw("Jobs", D, D, {}, None, max_rows=2)
    assert len(rows) == 2 and capped and set(rows[0]) >= {"Local Job Id", "Resource"}


def test_raw_under_the_cap_is_not_capped():
    rows, capped = Client("https://x", "7.s", transport=body(fixture_text("raw_jobs.txt"))).raw("Jobs", D, D, {}, None, max_rows=50)
    assert len(rows) == 5 and not capped


def test_401_with_a_token_is_token_rejected():
    with pytest.raises(TokenRejected):
        Client("https://x", "7.s", transport=status(401, '{"message":"Invalid token."}')).raw("Jobs", D, D, {}, None, 10)


def test_expired_token_is_token_rejected():
    with pytest.raises(TokenRejected, match="reconnect"):
        Client("https://x", "7.s", transport=status(401, '{"message":"Token expired."}')).dimension_values("Jobs", "resource")


def test_no_token_provided_while_sending_one_is_a_site_problem():
    with pytest.raises(TokenNotReceived, match="site configuration"):
        Client("https://x", "7.s", transport=status(401, '{"message":"No token provided."}')).raw("Jobs", D, D, {}, None, 10)


def test_html_is_an_unexpected_response():
    with pytest.raises(UnexpectedResponse):
        Client("https://x", None, transport=status(200, "<html>login</html>")).dimension_values("Jobs", "resource")


def test_errors_never_contain_the_token():
    with pytest.raises(XdmodError) as e:
        Client("https://x", "7.secret", transport=status(500, "boom 7.secret")).dimension_values("Jobs", "resource")
    assert "secret" not in str(e.value)


def test_json_error_message_has_the_token_removed():
    with pytest.raises(XdmodError) as e:
        Client("https://x", "7.secret", transport=status(500, '{"message":"bad 7.secret here"}')).dimension_values("Jobs", "resource")
    assert "secret" not in str(e.value) and "bad" in str(e.value)


def test_raw_without_a_token_is_refused_before_sending():
    seen = []
    with pytest.raises(XdmodError, match="needs an XDMoD token"):
        Client("https://x", None, transport=recorder(seen, "")).raw("Jobs", D, D, {}, None, 10)
    assert seen == []
