import json
from datetime import date, datetime, timedelta
from pathlib import Path

import httpx
import pytest

from xdmod_mcp.cache import DiskCache
from xdmod_mcp.catalog import load_catalog
from xdmod_mcp.client import Client
from xdmod_mcp.config import Site
from xdmod_mcp.identity import FixedIdentity
from xdmod_mcp import cli
from xdmod_mcp.resources import Resources
from helpers import body, fixture, fixture_text


@pytest.fixture
def site() -> Site:
    return Site(url="https://x", name="Test", clusters={"owens": "frearson"})


@pytest.fixture
def public_resources_client() -> Client:
    return Client("https://x", None, transport=body(fixture("get_dimension_resource.json")))


class JobsEnv:
    """A recording client serving the user's raw jobs, the resource list and a freshness date."""

    def __init__(self, tmp_path, site: Site, fresh: date = date(2017, 1, 1)):
        self.seen: list[httpx.Request] = []
        self.site = site
        self.fresh = fresh
        self.cache = DiskCache(tmp_path, "jobs")
        self.client = Client("https://x", "7.s", transport=httpx.MockTransport(self._serve))
        self.resources = Resources(site, self.client)

    def _serve(self, request: httpx.Request) -> httpx.Response:
        self.seen.append(request)
        path = request.url.path
        if path.endswith("raw-data"):
            return httpx.Response(200, text=fixture_text("raw_jobs_user.txt"))
        if request.url.params.get("operation") == "get_dimension":
            return httpx.Response(200, text=fixture("get_dimension_resource.json"))
        records = [{"day": (self.fresh - timedelta(days=n)).isoformat(), "dimension_column_0": "10"} for n in (2, 1, 0)]
        return httpx.Response(200, text=json.dumps({"success": True, "records": records}))

    def args(self, **overrides) -> tuple:
        o = {
            "identity": FixedIdentity("jsmith"), "cluster": "owens", "job_id": "2309582",
            "submitted_at": None, "started_at": datetime(2016, 12, 31, 12), "wallclock_seconds": 3600,
            "today": date(2017, 1, 9),
        }
        o.update(overrides)
        self.fresh = o.pop("fresh", self.fresh)
        return (self.client, self.resources, o["identity"], o["cluster"], o["job_id"], o["submitted_at"],
                o["started_at"], o["wallclock_seconds"], o["today"], self.site, self.cache)

    def recent_args(self, **overrides) -> tuple:
        o = {"identity": FixedIdentity("jsmith"), "cluster": "owens", "days": 14, "today": date(2017, 1, 9)}
        o.update(overrides)
        return (self.client, self.resources, o["identity"], o["cluster"], o["days"], o["today"], self.site, self.cache)


@pytest.fixture
def env(tmp_path, site) -> JobsEnv:
    return JobsEnv(tmp_path, site)


class UsageEnv:
    """A recording client serving aggregate usage, the resource list and a freshness date."""

    def __init__(self, tmp_path):
        self.seen: list[httpx.Request] = []
        self.records: list[dict] | None = None
        self.site = Site(url="https://x", name="Test", clusters={"owens": "frearson", "pitzer": "mortorq"})
        self.cache = DiskCache(tmp_path, "usage")
        self.client = Client("https://x", "7.s", transport=httpx.MockTransport(self._serve))
        self.catalog = load_catalog(self.client.public, self.cache)
        self.resources = Resources(self.site, self.client)

    def _serve(self, request: httpx.Request) -> httpx.Response:
        self.seen.append(request)
        params = request.url.params
        if params.get("operation") == "get_dimension":
            return httpx.Response(200, text=fixture("get_dimension_resource.json"))
        if params.get("dataset_type") == "timeseries":
            records = [{"day": "2016-12-30", "dimension_column_0": "10"}]
            return httpx.Response(200, text=json.dumps({"success": True, "records": records}))
        if self.records is not None:
            return httpx.Response(200, text=json.dumps({"success": True, "records": self.records}))
        return httpx.Response(200, text=fixture("get_data_aggregate.json"))

    @property
    def data_requests(self) -> list[httpx.Request]:
        return [r for r in self.seen if r.url.params.get("dataset_type") == "aggregate"]

    def _query(self, **overrides) -> dict:
        o = {
            "realm": "Jobs", "statistic": "job_count", "group_by": "resource",
            "start": date(2016, 12, 1), "end": date(2016, 12, 31), "today": date(2017, 1, 9),
        }
        o.update(overrides)
        return o

    def args(self, **overrides) -> tuple:
        o = {"identity": FixedIdentity("jsmith"), "clusters": ["owens"], **self._query(**overrides)}
        return (self.client, self.catalog, self.resources, o["identity"], o["clusters"], o["realm"],
                o["statistic"], o["group_by"], o["start"], o["end"], o["today"], self.cache)

    def site_args(self, filters: dict[str, str] | None = None, **overrides) -> tuple:
        o = self._query(**overrides)
        return (self.client, self.catalog, o["realm"], o["statistic"], o["group_by"], o["start"], o["end"],
                filters or {}, self.site, o["today"], self.cache)


@pytest.fixture
def usage_env(tmp_path) -> UsageEnv:
    return UsageEnv(tmp_path)


PEOPLE = [{"id": "11", "name": "Smith, A"}, {"id": "12", "name": "Smith, B"}]


def serve_xdmod(request: httpx.Request) -> httpx.Response:
    """The recorded fixtures behind every XDMoD endpoint the server and CLI touch."""
    params = request.url.params
    if request.url.path.endswith("raw-data"):
        return httpx.Response(200, text=fixture_text("raw_jobs_user.txt"))
    if params.get("operation") == "get_dimension":
        if params.get("dimension_id") == "person":
            return httpx.Response(200, text=json.dumps({"data": PEOPLE}))
        return httpx.Response(200, text=fixture("get_dimension_resource.json"))
    if params.get("operation") == "get_dw_descripter":
        return httpx.Response(200, text=fixture("get_dw_descripter.json"))
    if params.get("dataset_type") == "timeseries":
        records = [{"day": "2016-12-30", "dimension_column_0": "10"}]
        return httpx.Response(200, text=json.dumps({"success": True, "records": records}))
    return httpx.Response(200, text=fixture("get_data_aggregate.json"))


class ServerEnv:
    """Arguments for build_server over the recorded fixtures."""

    def __init__(self, tmp_path):
        self.seen: list[httpx.Request] = []
        self.tmp_path = tmp_path
        self.site = Site(url="https://x", name="Test", clusters={"owens": "frearson", "pitzer": "mortorq"})
        self.today = date(2017, 1, 9)

    def _serve(self, request: httpx.Request) -> httpx.Response:
        self.seen.append(request)
        return serve_xdmod(request)

    def args(self, identity=None, token: str | None = "7.s") -> tuple:
        client = Client("https://x", token, transport=httpx.MockTransport(self._serve))
        cache = DiskCache(self.tmp_path, "server")
        return (self.site, client, identity or FixedIdentity("jsmith"), cache, lambda: self.today)


@pytest.fixture
def server_env(tmp_path) -> ServerEnv:
    return ServerEnv(tmp_path)


class CliEnv:
    def __init__(self, config: Path):
        self.config = str(config)


@pytest.fixture
def cli_env(tmp_path, monkeypatch) -> CliEnv:
    config = tmp_path / "site.toml"
    config.write_text(fixture_text("site.toml"))
    real = cli.Client
    monkeypatch.setattr(cli, "Client", lambda *a, **k: real(*a, **k, transport=httpx.MockTransport(serve_xdmod)))
    return CliEnv(config)
