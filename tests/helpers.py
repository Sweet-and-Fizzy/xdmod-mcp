"""Helpers for client tests: mock transports that record requests or return a fixed body."""
import asyncio
import threading
import time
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


class SlowRawStream(httpx.SyncByteStream):
    """A raw-data body that yields rows slowly, and records when it was closed."""

    def __init__(self, body: str, rows_per_beat: int = 100, beat: float = 0.025):
        self.lines = body.splitlines(keepends=True)
        self.rows_per_beat = rows_per_beat
        self.beat = beat
        self.closed = threading.Event()

    def __iter__(self):
        for n, line in enumerate(self.lines):
            if n and n % self.rows_per_beat == 0:
                time.sleep(self.beat)
            yield line.encode()

    def close(self) -> None:
        self.closed.set()


def recorder(seen: list, text: str, code: int = 200) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(code, text=text)

    return httpx.MockTransport(handler)


# -- driving an MCPServer in-process through the public mcp.Client -----------
# `mode` picks the protocol era the client speaks: "legacy" (initialize handshake)
# or "auto" (the current stateless spec, falling back to legacy).

def _run(server, mode: str, action):
    from mcp import Client

    async def go():
        async with Client(server, mode=mode) as client:
            return await action(client)

    return asyncio.run(go())


def list_tools(server, mode: str = "legacy"):
    return _run(server, mode, lambda c: c.list_tools()).tools


def tool_names(server, mode: str = "legacy") -> set[str]:
    return {t.name for t in list_tools(server, mode)}


def tool_schema(server, name: str, mode: str = "legacy") -> dict:
    return next(t.input_schema for t in list_tools(server, mode) if t.name == name)


def call_raw(server, name: str, mode: str = "legacy", **arguments):
    return _run(server, mode, lambda c: c.call_tool(name, arguments))


def call(server, name: str, mode: str = "legacy", **arguments) -> str:
    result = call_raw(server, name, mode, **arguments)
    assert not result.is_error, result.content[0].text
    return result.content[0].text
