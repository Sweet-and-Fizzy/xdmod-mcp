"""Helpers for client tests: mock transports that record requests or return a fixed body."""
import asyncio
from datetime import date
from pathlib import Path

import httpx

D = date(2017, 1, 1)
FIXTURES = Path(__file__).parent / "fixtures"


def fixture_text(name: str) -> str:
    return (FIXTURES / name).read_text()


def fixture(name: str) -> str:
    return fixture_text(name)


def body(text: str, code: int = 200) -> httpx.MockTransport:
    return httpx.MockTransport(lambda request: httpx.Response(code, text=text))


def status(code: int, text: str) -> httpx.MockTransport:
    return body(text, code)


def recorder(seen: list, text: str, code: int = 200) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(code, text=text)

    return httpx.MockTransport(handler)


# -- driving a FastMCP server in-process through its public API ---------------

def tool_names(server) -> set[str]:
    return {t.name for t in asyncio.run(server.list_tools())}


def tool_schema(server, name: str) -> dict:
    return next(t.inputSchema for t in asyncio.run(server.list_tools()) if t.name == name)


def call_raw(server, name: str, **arguments):
    from mcp.types import CallToolRequest, CallToolRequestParams

    handler = server._mcp_server.request_handlers[CallToolRequest]
    request = CallToolRequest(method="tools/call", params=CallToolRequestParams(name=name, arguments=arguments))
    return asyncio.run(handler(request)).root


def call(server, name: str, **arguments) -> str:
    result = call_raw(server, name, **arguments)
    assert not result.isError, result.content[0].text
    return result.content[0].text
