"""Helpers for client tests: mock transports that record requests or return a fixed body."""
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
