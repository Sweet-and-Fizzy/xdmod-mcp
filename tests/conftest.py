import time
import json
from datetime import date, datetime, timedelta, timezone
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
from helpers import SlowRawStream, body, fixture, fixture_text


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
                o["started_at"], o["wallclock_seconds"], o["today"], self.site, self.cache, _catalog_from("get_dw_descripter.json"))

    def recent_args(self, **overrides) -> tuple:
        o = {"identity": FixedIdentity("jsmith"), "cluster": "owens", "days": 14, "today": date(2017, 1, 9)}
        o.update(overrides)
        return (self.client, self.resources, o["identity"], o["cluster"], o["days"], o["today"], self.site, self.cache,
                _catalog_from("get_dw_descripter.json"))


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
QUEUES = [{"id": "21", "name": "batch-a"}, {"id": "22", "name": "batch-b"}]


def serve_xdmod(request: httpx.Request, descriptor: str = "get_dw_descripter.json") -> httpx.Response:
    """The recorded fixtures behind every XDMoD endpoint the server and CLI touch."""
    params = request.url.params
    if request.url.path.endswith("raw-data"):
        return httpx.Response(200, text=fixture_text("raw_jobs_user.txt"))
    if params.get("operation") == "get_dimension":
        if params.get("dimension_id") == "person":
            return httpx.Response(200, text=json.dumps({"data": PEOPLE}))
        if params.get("dimension_id") == "queue":
            return httpx.Response(200, text=json.dumps({"data": QUEUES}))
        if params.get("dimension_id") == "username":
            return httpx.Response(200, text=json.dumps({"data": [{"id": "5", "name": "jsmith"}]}))
        return httpx.Response(200, text=fixture("get_dimension_resource.json"))
    if params.get("operation") == "get_dw_descripter":
        return httpx.Response(200, text=fixture(descriptor))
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
        self.descriptor = "get_dw_descripter.json"

    def _serve(self, request: httpx.Request) -> httpx.Response:
        self.seen.append(request)
        return serve_xdmod(request, self.descriptor)

    def args(self, identity=None, token: str | None = "7.s") -> tuple:
        client = Client("https://x", token, transport=httpx.MockTransport(self._serve))
        cache = DiskCache(self.tmp_path, "server")
        return (self.site, client, identity or FixedIdentity("jsmith"), cache, lambda: self.today)

    def server(self, identity=None):
        from xdmod_mcp.server import build_server

        return build_server(*self.args(identity=identity))


@pytest.fixture
def server_env(tmp_path) -> ServerEnv:
    return ServerEnv(tmp_path)


def many_raw_jobs(count: int, last_end: date) -> str:
    """A raw-data body like raw_jobs_user.txt with `count` jobs for the user, one ending each hour back from `last_end`."""
    lines = fixture_text("raw_jobs_user.txt").splitlines()
    header = next(json.loads(l) for l in lines if l.startswith("["))
    template = dict(zip(header, [json.loads(l) for l in lines if l.startswith("[")][1]))
    end = int(datetime(last_end.year, last_end.month, last_end.day).timestamp())
    out = [json.dumps(header)]
    for n in range(count):
        row = dict(template)
        ended = end - n * 3600
        row.update({"Local Job Id": str(3000000 + n), "End Time (Timestamp)": str(ended),
                    "Start Time (Timestamp)": str(ended - 7200), "Submit Time (Timestamp)": str(ended - 7800)})
        out.append(json.dumps([row[h] for h in header]))
    return "\n".join(out) + "\n"


class ManyJobsServerEnv(ServerEnv):
    """The server over the recorded fixtures, except that raw data holds many more jobs than an answer lists."""

    def _serve(self, request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("raw-data"):
            self.seen.append(request)
            return httpx.Response(200, text=many_raw_jobs(120, self.today))
        return super()._serve(request)


@pytest.fixture
def server_env_many_jobs(tmp_path) -> ManyJobsServerEnv:
    return ManyJobsServerEnv(tmp_path)


class CliEnv:
    def __init__(self, config: Path, monkeypatch=None):
        self.config = str(config)
        self._monkeypatch = monkeypatch

    def capture_serve(self, *extra: str):
        """Run `serve` with the server and Client stubbed; return what the Client was built with."""
        from types import SimpleNamespace
        from mcp.server.mcpserver import MCPServer

        seen = SimpleNamespace(token="unset")
        real = cli.Client
        self._monkeypatch.setattr(cli, "Client", lambda url, token, **k: setattr(seen, "token", token) or real(url, token, **k))
        self._monkeypatch.setattr(MCPServer, "run", lambda self, *a, **k: None)
        assert cli.main(["serve", "--config", self.config, *extra]) == 0
        return seen


@pytest.fixture
def cli_env(tmp_path, monkeypatch) -> CliEnv:
    config = tmp_path / "site.toml"
    config.write_text(fixture_text("site.toml"))
    real = cli.Client
    monkeypatch.setattr(cli, "Client", lambda *a, **k: real(*a, **k, transport=httpx.MockTransport(serve_xdmod)))
    return CliEnv(config, monkeypatch)


@pytest.fixture
def cli_env_no_usernames(tmp_path, monkeypatch) -> CliEnv:
    """An XDMoD whose Jobs username dimension is empty for the token, as it is for a `mgr` account."""
    config = tmp_path / "site.toml"
    config.write_text(fixture_text("site.toml"))

    def serve(request: httpx.Request) -> httpx.Response:
        if request.url.params.get("dimension_id") == "username":
            return httpx.Response(200, text=json.dumps({"data": []}))
        return serve_xdmod(request)

    real = cli.Client
    monkeypatch.setattr(cli, "Client", lambda *a, **k: real(*a, **k, transport=httpx.MockTransport(serve)))
    return CliEnv(config, monkeypatch)


class SlowServerEnv(ServerEnv):
    """The server over the recorded fixtures, except that raw data streams 10,000 jobs over about three seconds."""

    ROWS = 10_000

    def __init__(self, tmp_path):
        super().__init__(tmp_path)
        self.body = many_raw_jobs(self.ROWS, self.today)
        self.streams: list[SlowRawStream] = []

    def _serve(self, request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("raw-data"):
            self.seen.append(request)
            stream = SlowRawStream(self.body)
            self.streams.append(stream)
            return httpx.Response(200, stream=stream)
        return super()._serve(request)

    def stream_closed_within(self, seconds: float) -> bool:
        """Whether the last raw-data stream was closed, waiting up to `seconds` for it. This blocks the
        calling thread, so an async test on the JSON-RPC path runs it in a worker thread."""
        return bool(self.streams) and self.streams[-1].closed.wait(seconds)


@pytest.fixture
def slow_server_env(tmp_path) -> SlowServerEnv:
    return SlowServerEnv(tmp_path)


@pytest.fixture
def tz(monkeypatch):
    """Set the process time zone, as the host that launches tool servers does."""
    def use(name):
        monkeypatch.setenv("TZ", name)
        time.tzset()
    yield use
    monkeypatch.undo()
    time.tzset()


DEMO_RESOURCES = {"13": "hpc", "1": "frearson"}


class DemoEnv:
    """The recorded xdmod-11 answers for the demo cluster `hpc` and `frearson`, 2026-11-02 to 2026-11-22.

    `queues`, when set, replaces site-wide usage by queue with that many synthetic queues, each
    worth its position, so a ranking has more groups than a chart can show.
    """

    def __init__(self, tmp_path):
        self.seen: list[httpx.Request] = []
        self.empty = False
        self.queues: list[tuple[str, str, int]] | None = None  # (id, name, value)
        self.fresh: dict[str, str] = {}  # resource ID -> the last day its freshness probe finds jobs
        self.stop: dict[str, str] = {}  # series name -> the last day the usage timeseries keeps for it
        self.range_counts: dict[str, str] = {}  # resource name -> its started_job_count over the range
        # Job counts by job size, in the order the aggregate gives them: by value, not by bucket,
        # and with no "2" bucket. XDMoD's bucket order is get_dimension's (get_dimension_jobsize.json).
        self.buckets: list[tuple[str, str]] = [("5 - 8", "420"), ("1", "70"), ("9 - 16", "20"), ("3 - 4", "7")]
        self.tmp_path = tmp_path
        self.site = Site(url="https://xdmod.example", name="Demo", clusters={"hpc": "hpc", "owens": "frearson"},
                         xdmod_time_zone="America/New_York")
        self.today = date(2026, 11, 28)
        self.cache = DiskCache(tmp_path, "demo")
        self.client = Client("https://xdmod.example", "7.s", transport=httpx.MockTransport(self.serve))
        self.descriptor = "get_dw_descripter.json"
        self.catalog = load_catalog(self.client, self.cache)
        self.resources = Resources(self.site, self.client)
        self.raw_texts = {"Jobs": fixture_text("raw_jobs_jesse_hpc.txt"), "SUPREMM": fixture_text("raw_supremm_user.txt")}

    def use_supremm(self, gpu: bool = True) -> None:
        """Serve the descriptor of an XDMoD with the SUPREMM realm; without `gpu`, minus every GPU-use statistic."""
        from xdmod_mcp.performance import ROLES

        self.descriptor = "get_dw_descripter_supremm.json"
        self.cache = DiskCache(self.tmp_path, "supremm")  # the server must not read the plain descriptor cached earlier
        self.catalog = load_catalog(self.client, self.cache)
        if not gpu:
            for sid in ROLES["gpu_use"]:
                self.catalog.realms["SUPREMM"].statistics.pop(sid, None)

    def use_queues(self, count: int) -> None:
        self.queues = [(f"q{n}", f"queue-{n:02d}", n) for n in range(1, count + 1)]

    def serve(self, request: httpx.Request) -> httpx.Response:
        self.seen.append(request)
        p = request.url.params
        if request.url.path.endswith("raw-data"):
            return httpx.Response(200, text=self.raw_texts[p["realm"]])
        if p.get("operation") == "get_dw_descripter":
            return httpx.Response(200, text=fixture(self.descriptor))
        if p.get("operation") == "get_dimension":
            if p.get("dimension_id") == "jobsize":
                return httpx.Response(200, text=fixture("get_dimension_jobsize.json"))
            if p.get("dimension_id") == "queue":
                queues = self.queues or [("q1", "cpu", 0), ("q2", "gpu", 0), ("q3", "debug", 0)]
                return httpx.Response(200, json={"data": [{"id": i, "name": n} for i, n, _ in queues]})
            return httpx.Response(200, text=fixture("get_dimension_resource_demo.json"))
        timeseries = p.get("dataset_type") == "timeseries"
        group_by, statistic, user = p.get("group_by"), p.get("statistic"), "username_filter" in p
        if self._freshness_probe(request) and p.get("resource_filter") in self.fresh:
            day = self.fresh[p["resource_filter"]]
            return httpx.Response(200, json={"success": True, "records": [{"day": day, "dimension_column_0": "1"}]})
        response = self._answer(request, timeseries, group_by, statistic, user)
        if timeseries and p.get("aggregation_unit") == "Month" and not self._freshness_probe(request):
            # The recorded answers are daily; a month answer sums them, keyed as XDMoD keys months.
            data = json.loads(response.text)
            months: dict[str, dict] = {}
            for record in data.get("records", []):
                month = months.setdefault(record["day"][:7], {"month": record["day"][:7]})
                for key, value in record.items():
                    if key != "day":
                        month[key] = str(float(month.get(key, 0)) + float(value))
            data["records"] = list(months.values())
            data["columns"] = [{"header": "Month", "dataIndex": "month"} if c["dataIndex"] == "day" else c
                               for c in data.get("columns", [])]
            return httpx.Response(200, json=data)
        if timeseries and self.stop and not self._freshness_probe(request):
            data = json.loads(response.text)
            names = {c["dataIndex"]: c["header"][1:].split("] ")[0] for c in data.get("columns", [])}
            for record in data.get("records", []):
                for key in [k for k in record if k != "day"]:
                    # A series is named by its header, or by the resource the request is narrowed to.
                    stopped = next((n for n in (names.get(key), DEMO_RESOURCES.get(p.get("resource_filter", "")))
                                    if n in self.stop), None)
                    if stopped and record["day"] > self.stop[stopped]:
                        del record[key]
            return httpx.Response(200, json=data)
        return response

    def _answer(self, request, timeseries, group_by, statistic, user) -> httpx.Response:
        p = request.url.params
        if self.empty and not self._freshness_probe(request):
            return httpx.Response(200, text=fixture(f"get_data_{'timeseries' if timeseries else 'aggregate'}_empty.json"))
        if self.queues is not None and group_by == "queue" and not user:
            return httpx.Response(200, json=self._queue_answer(p, timeseries))
        if group_by == "jobsize" and not timeseries:
            return httpx.Response(200, json={"success": True,
                                             "records": [{"jobsize": n, statistic: v} for n, v in self.buckets]})
        resource = DEMO_RESOURCES.get(p.get("resource_filter", ""), "hpc")
        if p.get("realm") == "SUPREMM" and not timeseries:
            if user and group_by == "resource":
                value = {"hpc": "31.5", "frearson": "62.25"}[resource]
                return httpx.Response(200, json={"success": True, "records": [{"resource": resource, statistic: value}]})
            if user:
                return httpx.Response(200, text=fixture("get_data_aggregate_supremm_user.json"))
            records = [{group_by: "cpu", statistic: "31.5"}, {group_by: "gpu", statistic: "62.25"}]
            return httpx.Response(200, json={"success": True, "records": records})
        if statistic == "total_cpu_hours" and user and group_by == "none":
            hours = {"hpc": "120.5", "frearson": "80.25"}[resource]
            return httpx.Response(200, json={"success": True, "records": [{"none": "Screwdriver", statistic: hours}]})
        if user and group_by == "resource" and not timeseries and statistic in ("job_count", "total_cpu_hours"):
            # Narrowed to one user and one resource, the only group is that resource.
            count = {"job_count": {"hpc": "34", "frearson": "38"}, "total_cpu_hours": {"hpc": "120.5", "frearson": "80.25"}}[statistic][resource]
            return httpx.Response(200, json={"success": True, "records": [{"resource": resource, statistic: count}]})
        if timeseries:
            if statistic == "avg_waitduration_hours":
                return httpx.Response(200, text=fixture("get_data_timeseries_day_resource_average.json"))
            if statistic == "started_job_count" and not user:
                return httpx.Response(200, text=fixture("get_data_timeseries_day_resource_started.json"))
            if user:
                name = f"none_user_{resource}" if group_by == "none" else "queue_user"
                return httpx.Response(200, text=fixture(f"get_data_timeseries_day_{name}.json"))
            return httpx.Response(200, text=fixture("get_data_timeseries_day_resource_total.json"))
        if statistic == "started_job_count" and not timeseries:
            records = [{"resource": n, statistic: c} for n, c in self.range_counts.items()]
            return httpx.Response(200, json={"success": True, "records": records})
        if statistic == "avg_waitduration_hours":
            records = [{"resource": "frearson", statistic: "0.9"}, {"resource": "hpc", statistic: "0.6"}]
            return httpx.Response(200, json={"success": True, "records": records})
        if user:
            name = f"none_user_{resource}" if group_by == "none" else "queue_user"
            return httpx.Response(200, text=fixture(f"get_data_aggregate_{name}.json"))
        return httpx.Response(200, text=fixture("get_data_aggregate_resource_demo.json"))

    def _queue_answer(self, params, timeseries: bool) -> dict:
        if not timeseries:
            ranked = sorted(self.queues, key=lambda q: -q[2])
            return {"success": True, "records": [{"queue": n, "job_count": str(v)} for _, n, v in ranked]}
        wanted = params.get("queue_filter", "").split(",")
        names = {i: n for i, n, _ in self.queues}
        columns = [{"header": "Day", "dataIndex": "day"}]
        record = {"day": "2026-11-02"}
        for n, qid in enumerate(wanted):
            columns.append({"header": f"[{names[qid]}] Number of Jobs Ended", "dataIndex": f"dimension_column_{n}"})
            record[f"dimension_column_{n}"] = "1"
        return {"success": True, "records": [record], "columns": columns}

    def _freshness_probe(self, request: httpx.Request) -> bool:
        """The daily job counts over the last 60 days that say how recent a resource's data is."""
        return request.url.params.get("start_date") == (self.today - timedelta(days=60)).isoformat()

    @property
    def timeseries_requests(self) -> list[httpx.Request]:
        """The usage tools' own timeseries requests, without the freshness probes."""
        return [r for r in self.seen if r.url.params.get("dataset_type") == "timeseries" and not self._freshness_probe(r)]

    @property
    def data_requests(self) -> list[httpx.Request]:
        return [r for r in self.seen if r.url.params.get("operation") == "get_data"]

    def site_args(self, filters: dict[str, str] | None = None, **overrides) -> tuple:
        o = {"realm": "Jobs", "statistic": "job_count", "group_by": "resource",
             "start": date(2026, 11, 2), "end": date(2026, 11, 22)}
        o.update(overrides)
        return (self.client, self.catalog, o["realm"], o["statistic"], o["group_by"], o["start"], o["end"],
                filters or {}, self.site, self.today, self.cache)

    def args(self, clusters=("hpc", "owens"), **overrides) -> tuple:
        o = {"realm": "Jobs", "statistic": "job_count", "group_by": "none",
             "start": date(2026, 11, 2), "end": date(2026, 11, 22)}
        o.update(overrides)
        return (self.client, self.catalog, self.resources, FixedIdentity("jesse"), list(clusters), o["realm"],
                o["statistic"], o["group_by"], o["start"], o["end"], self.today, self.cache)

    def raw_requests(self, realm: str) -> list[httpx.Request]:
        return [r for r in self.seen if r.url.path.endswith("raw-data") and r.url.params["realm"] == realm]

    def job_args(self, job_id: str = "4300019", **overrides) -> tuple:
        """find_job's arguments for jesse's jobs on hpc; 4300019 started 2026-11-28 16:08:28 UTC and ran 20 seconds."""
        o = {"started_at": datetime(2026, 11, 28, 16, 8, 28, tzinfo=timezone.utc), "wallclock_seconds": 20,
             "today": date(2026, 11, 30)}
        o.update(overrides)
        return (self.client, self.resources, FixedIdentity("jesse"), "hpc", job_id, None, o["started_at"],
                o["wallclock_seconds"], o["today"], self.site, self.cache, self.catalog)

    def recent_args(self, days: int = 7) -> tuple:
        return (self.client, self.resources, FixedIdentity("jesse"), "hpc", days, date(2026, 11, 30), self.site,
                self.cache, self.catalog)

    def server(self, identity=None):
        from xdmod_mcp.server import build_server

        return build_server(self.site, self.client, identity or FixedIdentity("jesse"), self.cache, lambda: self.today)


@pytest.fixture
def demo(tmp_path) -> DemoEnv:
    return DemoEnv(tmp_path)


@pytest.fixture
def demo_supremm(demo) -> DemoEnv:
    demo.use_supremm()
    return demo


@pytest.fixture
def demo_supremm_reused_id(demo_supremm) -> DemoEnv:
    """4300019's summary, with an end time a day later: the same ID on another run."""
    text = demo_supremm.raw_texts["SUPREMM"]
    demo_supremm.raw_texts["SUPREMM"] = text.replace("1795882128", str(1795882128 + 86400))
    return demo_supremm


def _catalog_from(name: str):
    from xdmod_mcp.catalog import _from_descriptor, _local

    return _from_descriptor(json.loads(fixture(name)), _local())


@pytest.fixture
def supremm_catalog():
    return _catalog_from("get_dw_descripter_supremm.json")


@pytest.fixture
def jobs_only_catalog():
    return _catalog_from("get_dw_descripter.json")
