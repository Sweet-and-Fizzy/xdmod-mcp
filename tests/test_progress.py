"""Slow raw-data searches report progress and can be cancelled, in both protocol eras."""
import logging
import re

import anyio
import httpx
import mcp
import pytest

from helpers import D, SlowRawStream, body, fixture_text, recorder
from xdmod_mcp.client import Cancelled, Client, XdmodError


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.mark.anyio
async def test_a_slow_search_reports_progress(slow_server_env):
    seen = []
    async with mcp.Client(slow_server_env.server(), mode="auto") as c:
        await c.call_tool("my_recent_jobs", {"cluster": "owens", "days": 7},
                          progress_callback=lambda p, total, msg: seen.append((p, msg)))
    assert seen and all(b[0] > a[0] for a, b in zip(seen, seen[1:]))


@pytest.mark.anyio
async def test_cancelling_stops_the_search_and_the_server_stays_usable(slow_server_env):
    async with mcp.Client(slow_server_env.server(), mode="auto") as c:
        with anyio.move_on_after(0.5):
            await c.call_tool("my_recent_jobs", {"cluster": "owens", "days": 7})
        assert slow_server_env.stream_closed_within(1.0)
        assert (await c.call_tool("describe_xdmod", {})).is_error is False


@pytest.mark.anyio
@pytest.mark.parametrize("mode", ["legacy", "auto"])
async def test_progress_counts_rows_names_the_window_and_comes_at_most_once_a_second(slow_server_env, mode):
    seen = []

    async def record(progress, total, message):
        seen.append((anyio.current_time(), progress, total, message))

    async with mcp.Client(slow_server_env.server(), mode=mode) as c:
        result = await c.call_tool("find_my_job", {"cluster": "owens", "job_id": "3000000"}, progress_callback=record)
    assert not result.is_error and "Found job 3000000" in result.content[0].text
    assert len(seen) >= 2
    assert all(b[1] > a[1] for a, b in zip(seen, seen[1:]))
    assert all(b[0] - a[0] >= 0.9 for a, b in zip(seen, seen[1:]))
    assert all(total is None and progress % 1000 == 0 for _, progress, total, _ in seen)
    assert re.fullmatch(r"read [\d,]+ of your jobs from XDMoD, searching \d{4}-\d\d-\d\d to 2017-01-09", seen[0][3])


@pytest.mark.anyio
@pytest.mark.parametrize("mode", ["legacy", "auto"])
async def test_a_cancelled_search_returns_at_once_and_stops_reading_long_before_the_end(slow_server_env, mode, caplog):
    caplog.set_level(logging.DEBUG, logger="mcp")
    async with mcp.Client(slow_server_env.server(), mode=mode) as c:
        started = anyio.current_time()
        with anyio.move_on_after(0.5) as scope:
            await c.call_tool("my_recent_jobs", {"cluster": "owens", "days": 7})
        assert scope.cancelled_caught and anyio.current_time() - started < 1.0
        # Waiting in a worker thread leaves the event loop free to deliver the cancellation.
        assert await anyio.to_thread.run_sync(slow_server_env.stream_closed_within, 1.0)
        # The whole body takes about three seconds to stream, so it was not simply read to the end.
        assert anyio.current_time() - started < 1.8
        assert (await c.call_tool("describe_xdmod", {})).is_error is False
    # Nothing was sent for the cancelled request: the client would log a late response as dropped.
    assert "late request id" not in caplog.text


@pytest.mark.anyio
async def test_a_search_nobody_asked_progress_for_still_answers(slow_server_env):
    async with mcp.Client(slow_server_env.server(), mode="auto") as c:
        result = await c.call_tool("find_my_job", {"cluster": "owens", "job_id": "3000000"})
    assert not result.is_error and "Found job 3000000" in result.content[0].text


def test_raw_reports_every_thousand_rows(slow_server_env):
    counts = []
    client = Client("https://x", "7.s", transport=body(slow_server_env.body))
    rows, capped = client.raw("Jobs", D, D, {}, None, max_rows=50_000, on_row=counts.append)
    assert len(rows) == 10_000 and not capped
    assert counts == list(range(1000, 10_001, 1000))


def test_raw_stops_when_asked_and_closes_the_stream(slow_server_env):
    checks = []

    def should_stop():
        checks.append(1)
        return len(checks) > 50

    stream = SlowRawStream(slow_server_env.body)
    client = Client("https://x", "7.s", transport=httpx.MockTransport(lambda r: httpx.Response(200, stream=stream)))
    with pytest.raises(Cancelled):
        client.raw("Jobs", D, D, {}, None, max_rows=50_000, should_stop=should_stop)
    assert stream.closed.is_set()


def test_cancelled_is_not_an_xdmod_error():
    # An XdmodError becomes a tool error; a cancelled search must not become any answer.
    assert not issubclass(Cancelled, XdmodError)


def test_raw_keeps_skipping_chunk_size_lines_with_callbacks():
    rows, _ = Client("https://x", "7.s", transport=body(fixture_text("raw_jobs.txt"))).raw(
        "Jobs", D, D, {}, None, max_rows=50, on_row=lambda n: None, should_stop=lambda: False,
    )
    assert rows


def _authorizations(request: httpx.Request) -> list[str]:
    return request.headers.get_list("authorization")


@pytest.mark.anyio
@pytest.mark.parametrize("mode", ["legacy", "auto"])
async def test_two_slow_searches_at_once_both_answer_with_their_own_token(slow_server_env, mode):
    results = {}
    async with mcp.Client(slow_server_env.server(), mode=mode) as c:

        async def run(name, arguments):
            results[name] = await c.call_tool(name, arguments)

        started = anyio.current_time()
        async with anyio.create_task_group() as tg:
            tg.start_soon(run, "my_recent_jobs", {"cluster": "owens", "days": 7})
            tg.start_soon(run, "find_my_job", {"cluster": "owens", "job_id": "3000000"})
        elapsed = anyio.current_time() - started
    recent, found = results["my_recent_jobs"], results["find_my_job"]
    assert not recent.is_error and "of your 193 jobs on owens in the last 7 days" in recent.content[0].text
    assert not found.is_error and "Found job 3000000" in found.content[0].text
    # Each stream takes about three seconds, so reading them one after the other would take six.
    assert elapsed < 5.5
    raw = [r for r in slow_server_env.seen if r.url.path.endswith("raw-data")]
    assert len(raw) == 2
    assert all(_authorizations(r) == ["Bearer 7.s"] for r in raw)
    assert all(len(_authorizations(r)) <= 1 for r in slow_server_env.seen)
    assert all("7.s" not in str(r.url) for r in slow_server_env.seen)


@pytest.mark.anyio
@pytest.mark.parametrize("mode", ["legacy", "auto"])
async def test_two_describe_calls_at_once_on_a_cold_cache_agree(slow_server_env, mode):
    texts = []
    async with mcp.Client(slow_server_env.server(), mode=mode) as c:

        async def run():
            result = await c.call_tool("describe_xdmod", {})
            assert not result.is_error
            texts.append(result.content[0].text)

        async with anyio.create_task_group() as tg:
            tg.start_soon(run)
            tg.start_soon(run)
    assert len(texts) == 2 and texts[0] == texts[1] and "XDMoD at Test" in texts[0]
    assert slow_server_env.seen
    for request in slow_server_env.seen:
        public = request.url.params.get("public_user") == "true"
        assert _authorizations(request) == ([] if public else ["Bearer 7.s"])


def test_raw_cancelled_before_it_starts_sends_nothing():
    seen = []
    with pytest.raises(Cancelled):
        Client("https://x", "7.s", transport=recorder(seen, fixture_text("raw_jobs.txt"))).raw(
            "Jobs", D, D, {}, None, max_rows=50, should_stop=lambda: True,
        )
    assert seen == []
