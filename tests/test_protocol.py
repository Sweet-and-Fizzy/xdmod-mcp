import mcp
import pytest

from xdmod_mcp import __version__
from xdmod_mcp.client import Client
from xdmod_mcp.identity import FixedIdentity
from xdmod_mcp.server import build_server


@pytest.fixture
def anyio_backend():
    return "asyncio"


ERAS = {"legacy": "2025-11-25", "auto": "2026-07-28"}


@pytest.mark.anyio
@pytest.mark.parametrize("mode", ["legacy", "auto"])
async def test_both_eras_list_the_tools_in_a_fixed_order(server_env, mode):
    async with mcp.Client(build_server(*server_env.args(identity=FixedIdentity("jsmith"))), mode=mode) as c:
        assert c.protocol_version == ERAS[mode]
        tools = (await c.list_tools()).tools
    assert [t.name for t in tools] == ["describe_xdmod", "site_usage", "find_my_job", "my_recent_jobs", "my_usage"]


@pytest.mark.anyio
@pytest.mark.parametrize("mode", ["legacy", "auto"])
async def test_server_reports_version_and_instructions(server_env, mode):
    async with mcp.Client(build_server(*server_env.args()), mode=mode) as c:
        assert c.server_info.version == __version__
        assert "describe_xdmod" in (c.instructions or "")


@pytest.mark.anyio
@pytest.mark.parametrize("mode", ["legacy", "auto"])
async def test_a_tool_call_succeeds_in_both_eras(server_env, mode):
    async with mcp.Client(build_server(*server_env.args()), mode=mode) as c:
        result = await c.call_tool("describe_xdmod", {})
    assert not result.is_error and "XDMoD at" in result.content[0].text


def test_public_client_is_cached():
    c = Client("https://x", "7.s")
    assert c.public is c.public


def _instructions(server_env, identity) -> str:
    async def go():
        async with mcp.Client(build_server(*server_env.args(identity=identity)), mode="legacy") as c:
            return c.instructions or ""

    import asyncio
    return asyncio.run(go())


def test_instructions_ask_for_the_data_date(server_env):
    text = _instructions(server_env, FixedIdentity("jsmith"))
    assert "Data through" in text and "find_my_job" in text


def test_without_a_user_the_instructions_name_no_per_user_tool(server_env):
    from xdmod_mcp.identity import NoIdentity

    text = _instructions(server_env, NoIdentity("no XDMoD token is connected"))
    assert "no XDMoD token is connected" in text and "own jobs" in text
    assert not any(name in text for name in ("find_my_job", "my_recent_jobs", "my_usage"))
