"""The one module that talks to XDMoD.

Security rules kept here: the token goes only in the Authorization header,
never in a URL, an error message or a log; a request with a token always
sends public_user=false; errors are built from XDMoD's own `message` field
with the token removed and never include request URLs.
"""

from __future__ import annotations

import json
import re
import threading
from collections.abc import Callable
from datetime import date

from urllib.parse import quote, quote_plus

import httpx


class XdmodError(Exception):
    """A request to XDMoD failed."""


class TokenRejected(XdmodError):
    """XDMoD rejected the token (revoked or expired)."""


class TokenNotReceived(XdmodError):
    """XDMoD saw no token although one was sent."""


class UnexpectedResponse(XdmodError):
    """XDMoD returned something other than JSON where JSON was expected."""


class Cancelled(Exception):
    """The caller stopped a raw-data read. Not an XdmodError: a cancelled request gets no answer at all."""


_REJECTED = "your XDMoD connection has expired or was revoked; reconnect"
_NOT_RECEIVED = "a proxy in front of XDMoD removed the Authorization header; this is a site configuration problem"
_METRIC_EXPLORER = "/controllers/metric_explorer.php"
_USER_INTERFACE = "/controllers/user_interface.php"
_RAW_DATA = "/rest/v1/warehouse/raw-data"
ROWS_PER_REPORT = 1000


def _token_forms(token: str) -> list[str]:
    _, dot, secret = token.partition(".")
    parts = [token] + ([secret] if dot and len(secret) >= 8 else [])
    forms = set()
    for part in parts:
        forms |= {part, quote(part, safe=""), quote_plus(part), json.dumps(part)[1:-1], repr(part)[1:-1]}
    return sorted(forms, key=len, reverse=True)


class Client:
    def __init__(
        self,
        base_url: str,
        token: str | None,
        transport: httpx.BaseTransport | None = None,
        timeout: float = 120,
        verify: bool = True,
    ):
        """`verify=False` turns TLS certificate checking off, for a site with a
        self-signed certificate such as the local test container."""
        self._base_url = base_url.rstrip("/")
        self._token = token
        self._transport = transport
        self._timeout = timeout
        self._verify = verify
        self._public: Client | None = None
        self._public_lock = threading.Lock()
        # A proxy from the environment is used only for https: plain http goes no further than
        # this host, so a token must not be handed to a proxy in clear. Redirects are never followed.
        self._http = httpx.Client(
            base_url=self._base_url, transport=transport, timeout=httpx.Timeout(timeout, connect=10), verify=verify,
            trust_env=self._base_url.startswith("https://"), follow_redirects=False,
        )

    @property
    def has_token(self) -> bool:
        return self._token is not None

    @property
    def public(self) -> Client:
        # One shared client, created once: httpx.Client is thread-safe for requests,
        # and tools run concurrently in threads.
        with self._public_lock:
            if self._public is None:
                self._public = Client(self._base_url, None, self._transport, self._timeout, self._verify)
            return self._public

    # -- requests -----------------------------------------------------------

    def _request(self, path: str, params: dict) -> httpx.Request:
        params = {**params, "public_user": "false" if self._token else "true"}
        headers = {"Authorization": f"Bearer {self._token}"} if self._token else {}
        return self._http.build_request("GET", path, params=params, headers=headers)

    def _scrub(self, text: str) -> str:
        """`text` with every form of the token XDMoD or a proxy might echo replaced: the whole
        token or its secret part (after the user id and dot), as is, URL-encoded, or escaped
        as JSON or a Python repr, in any letter case."""
        if not self._token:
            return text
        for form in _token_forms(self._token):
            text = re.sub(re.escape(form), "[token]", text, flags=re.IGNORECASE)
        return text

    def _message(self, response: httpx.Response) -> str:
        try:
            data = json.loads(response.text)
        except ValueError:
            return ""
        message = data.get("message") if isinstance(data, dict) else None
        return self._scrub(message) if isinstance(message, str) else ""

    def _check(self, response: httpx.Response) -> None:
        code = response.status_code
        if code < 400:
            return
        message = self._message(response)
        if self._token and code == 401:
            if "no token provided" in message.lower():
                raise TokenNotReceived(_NOT_RECEIVED)
            raise TokenRejected(_REJECTED)
        raise XdmodError(f"XDMoD returned HTTP {code}" + (f": {message}" if message else ""))

    def _send(self, path: str, params: dict, stream: bool = False) -> httpx.Response:
        try:
            return self._http.send(self._request(path, params), stream=stream)
        except httpx.HTTPError as e:
            raise XdmodError(f"could not reach XDMoD ({type(e).__name__})") from None

    def _json(self, path: str, params: dict) -> dict:
        response = self._send(path, params)
        self._check(response)
        try:
            data = response.json()
        except ValueError:
            raise UnexpectedResponse("XDMoD returned something that is not JSON") from None
        if not isinstance(data, dict):
            raise UnexpectedResponse("XDMoD returned JSON in an unexpected shape")
        if data.get("success") is False:
            raise XdmodError(self._scrub(str(data.get("message") or "XDMoD reported a failure")))
        return data

    # -- operations ---------------------------------------------------------

    def dimension_values(self, realm: str, dimension: str) -> list[dict]:
        data = self._json(_METRIC_EXPLORER, {
            "operation": "get_dimension", "dimension_id": dimension, "realm": realm,
            "start": 0, "limit": 10000,
        })
        return data.get("data", [])

    def dimension_order(self, realm: str, dimension: str) -> tuple[list[str], bool]:
        """A dimension's value names in XDMoD's own order, which for a bucketed dimension such as
        jobsize is bucket order, and whether that is every value (XDMoD's totalCount)."""
        data = self._json(_METRIC_EXPLORER, {
            "operation": "get_dimension", "dimension_id": dimension, "realm": realm,
            "start": 0, "limit": 10000,
        })
        names = [str(v["name"]) for v in data.get("data", []) if v.get("name") is not None]
        try:
            complete = int(data["totalCount"]) <= len(names)
        except (KeyError, TypeError, ValueError):
            complete = False
        return names, complete

    def descriptor(self) -> dict:
        return self._json(_METRIC_EXPLORER, {"operation": "get_dw_descripter"})

    def aggregate(
        self, realm: str, statistic: str, group_by: str, start: date, end: date,
        filters: dict[str, list[str]], timeseries: bool = False,
        aggregation_unit: str = "Auto",
    ) -> list[dict]:
        """The answer's records."""
        return self.data(realm, statistic, group_by, start, end, filters, timeseries, aggregation_unit).get("records", [])

    def data(
        self, realm: str, statistic: str, group_by: str, start: date, end: date,
        filters: dict[str, list[str]], timeseries: bool = False,
        aggregation_unit: str = "Auto",
    ) -> dict:
        """The whole jsonstore answer. A timeseries needs its `columns`: each `header` names a
        series as "[<name>] <statistic label>", and `metaData.fields` holds only `dimension_column_N`."""
        params = {
            "operation": "get_data", "realm": realm, "group_by": group_by,
            "statistic": statistic, "start_date": start.isoformat(), "end_date": end.isoformat(),
            "dataset_type": "timeseries" if timeseries else "aggregate",
            "format": "jsonstore", "aggregation_unit": aggregation_unit,
        }
        params.update({f"{dim}_filter": ",".join(ids) for dim, ids in filters.items()})
        return self._json(_USER_INTERFACE, params)

    def raw(
        self, realm: str, start: date, end: date, filters: dict[str, list[str]],
        fields: list[str] | None, max_rows: int,
        on_row: Callable[[int], None] | None = None, should_stop: Callable[[], bool] | None = None,
    ) -> tuple[list[dict], bool]:
        """Rows and whether `max_rows` cut them short. `on_row` is told the count every 1,000 rows;
        `should_stop` is checked before the request is sent and between lines; when it is true
        Cancelled is raised (after closing the stream, once one is open). A line that is slow to arrive is not interrupted."""
        if not self._token:
            raise XdmodError("raw data needs an XDMoD token")
        params = {"realm": realm, "start_date": start.isoformat(), "end_date": end.isoformat()}
        if fields:
            params["fields"] = ",".join(fields)
        params.update({f"filters[{dim}]": ",".join(ids) for dim, ids in filters.items()})

        # A cancel during the steps before this one must not start a query XDMoD would keep running.
        if should_stop is not None and should_stop():
            raise Cancelled("the raw data read was cancelled")
        response = self._send(_RAW_DATA, params, stream=True)
        try:
            if response.status_code >= 400:
                response.read()
            self._check(response)
            header: list | None = None
            rows: list[dict] = []
            for line in response.iter_lines():
                if should_stop is not None and should_stop():
                    raise Cancelled("the raw data read was cancelled")
                if line.startswith("{"):
                    # XDMoD sends the 200 before running the query, so a later
                    # failure arrives as a JSON error body inside the stream.
                    raise XdmodError(self._stream_error(line))
                # Behind php-fpm the body also carries chunk-size lines; only arrays are data.
                if not line.startswith("["):
                    continue
                try:
                    values = json.loads(line)
                except ValueError:
                    raise UnexpectedResponse("XDMoD returned a malformed raw data line") from None
                if header is None:
                    header = values
                    continue
                if len(rows) >= max_rows:
                    return rows, True
                rows.append(dict(zip(header, values)))
                if on_row is not None and len(rows) % ROWS_PER_REPORT == 0:
                    on_row(len(rows))
            if header is None:
                raise UnexpectedResponse("XDMoD returned no raw data header")
            return rows, False
        except httpx.HTTPError as e:
            raise XdmodError(f"could not reach XDMoD ({type(e).__name__})") from None
        finally:
            response.close()

    def _stream_error(self, line: str) -> str:
        try:
            data = json.loads(line)
        except ValueError:
            data = None
        message = data.get("message") if isinstance(data, dict) else None
        return self._scrub(message) if isinstance(message, str) and message else "XDMoD reported an error while streaming raw data"
