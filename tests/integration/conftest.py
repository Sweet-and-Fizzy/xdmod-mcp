"""Live fixtures: a real Open XDMoD, chosen by XDMOD_URL. Without it every live test is skipped.

Tokens come from the probe's helper for the local test container and are never printed or stored.
"""
import importlib.util
import os
import sys
from datetime import date
from pathlib import Path

import pytest

from xdmod_mcp import cli
from xdmod_mcp.cache import DiskCache
from xdmod_mcp.client import Client
from xdmod_mcp.config import Site
from xdmod_mcp.identity import FixedIdentity
from xdmod_mcp.server import build_server

# A helper module for the local test XDMoD that mints API tokens for its CI accounts. It is not
# part of this package; XDMOD_PROBE names it.
PROBE = os.environ.get("XDMOD_PROBE", "")
CI_START, CI_END = "2016-12-30", "2017-01-01"  # the CI reference data


def pytest_collection_modifyitems(config, items):
    if os.environ.get("XDMOD_URL") and PROBE:
        return
    skip = pytest.mark.skip(reason="XDMOD_URL and XDMOD_PROBE are not both set")
    for item in items:
        if "live" in item.keywords:
            item.add_marker(skip)


def _probe():
    spec = importlib.util.spec_from_file_location("xdmod_probe_client", Path(PROBE).expanduser())
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Live:
    def __init__(self, tmp_path: Path):
        self.url = os.environ["XDMOD_URL"]
        self.tmp_path = tmp_path
        self.probe = _probe()
        self._admin_token: str | None = None
        self.site = Site(
            url=self.url, name="CI XDMoD", trusted_unix_user=True,
            clusters={"owens": "frearson", "robertson": "robertson"}, cache_dir=tmp_path / "cache",
        )

    def usr_token(self) -> str:
        return self.probe.api_token("usr")

    def _admin(self) -> str:
        # Not `mgr`: the Jobs username dimension is empty for that role. `cd` lists every username.
        if self._admin_token is None:
            self._admin_token = self.probe.api_token("cd")
        return self._admin_token

    def server(self, identity):
        """A server whose client holds an admin token, so any chosen username can be queried."""
        client = Client(self.url, self._admin(), verify=False)
        cache = DiskCache(self.site.cache_dir, "live")
        return build_server(self.site, client, identity, cache, lambda: date(2017, 1, 5))

    def user_server(self, token: str, username: str):
        """A server as production runs it: the client holds the user's own `usr` token."""
        client = Client(self.url, token, verify=False)
        cache = DiskCache(self.site.cache_dir, "live-user")
        return build_server(self.site, client, FixedIdentity(username), cache, lambda: date(2017, 1, 5))

    def usr_user(self) -> tuple[str, str, list[dict]]:
        """The `usr` token, its own username (on 11.0.4 a usr token's Jobs username dimension is
        exactly that one value), and its jobs on robertson in the CI window."""
        token = self.usr_token()
        names = self.probe.dimension_values(token, "Jobs", "username")
        assert len(names) == 1, "a usr token should see only its own username"
        username = str(names[0]["name"])
        resource = next(str(v["id"]) for v in self.probe.dimension_values(token, "Jobs", "resource") if v["name"] == "robertson")
        rows = self.probe.raw_jobs(token, "2016-12-01", CI_END, {"username": [username], "resource": [resource]})
        if not rows:
            pytest.fail("the usr account has no jobs on robertson in the CI data")
        return token, username, rows

    def demo_parts(self) -> tuple[Site, Client, DiskCache]:
        """The demo site, a client holding a `cd` token minted for this call, and its cache. The token is
        kept in memory only and revoked by `close_demo`."""
        session = self.probe.login("cd")
        self._demo_session = session
        session.delete(f"{self.url}/rest/users/current/api/token", timeout=self.probe.TIMEOUT)
        r = session.post(f"{self.url}/rest/users/current/api/token", timeout=self.probe.TIMEOUT)
        r.raise_for_status()
        site = Site(url=self.url, name="Demo XDMoD", trusted_unix_user=True,
                    clusters={"hpc": "hpc"}, cache_dir=self.tmp_path / "demo-cache")
        client = Client(self.url, r.json()["data"]["token"], verify=False)
        return site, client, DiskCache(site.cache_dir, "live-demo")

    def demo_server(self, username: str = "jesse"):
        """A server for the demo data (made-up jobs of jesse on hpc), dated November 2026. Its client
        holds a `cd` token minted for this call, used for the demo's made-up user, and revoked
        when the caller is done with `close_demo`."""
        site, client, cache = self.demo_parts()
        return build_server(site, client, FixedIdentity(username), cache, lambda: date(2026, 11, 30))

    def close_demo(self) -> None:
        session = getattr(self, "_demo_session", None)
        if session is not None:
            session.delete(f"{self.url}/rest/users/current/api/token", timeout=self.probe.TIMEOUT)
            self._demo_session = None

    def check_token(self, token: str, expect_user: str | None = None) -> int:
        config = self.tmp_path / "site.toml"
        config.write_text(
            f'[site]\nurl = "{self.url}"\nname = "CI XDMoD"\ncache_dir = "{self.tmp_path / "cache"}"\n'
            '[site.clusters]\nowens = "frearson"\n'
        )
        extra = ["--expect-user", expect_user] if expect_user else []
        return cli.main(["check-token", "--config", str(config), "--insecure", *extra], stdin=token + "\n")

    # -- choosing users and jobs from real data -----------------------------

    def _frearson_id(self) -> str:
        values = self.probe.dimension_values(self._admin(), "Jobs", "resource")
        return next(str(v["id"]) for v in values if v["name"] == "frearson")

    def _usernames(self) -> list[str]:
        return [str(v["name"]) for v in self.probe.dimension_values(self._admin(), "Jobs", "username")]

    def _jobs_of(self, username: str) -> list[dict]:
        return self.probe.raw_jobs(
            self._admin(), CI_START, CI_END,
            {"username": [username], "resource": [self._frearson_id()]},
        )

    def a_user_with_a_job(self) -> tuple[str, str, str]:
        for username in self._usernames():
            rows = self._jobs_of(username)
            if rows:
                return username, "owens", str(rows[0]["Local Job Id"])
        pytest.fail("no username has jobs on frearson in the CI window")

    def a_job_of_someone_else(self, user: str, cluster: str) -> tuple[str, str, str]:
        for username in self._usernames():
            if username == user:
                continue
            rows = self._jobs_of(username)
            if rows:
                return username, cluster, str(rows[0]["Local Job Id"])
        pytest.fail("no other username has jobs on frearson in the CI window")


@pytest.fixture
def live(tmp_path):
    live = Live(tmp_path)
    try:
        yield live
    finally:
        live.close_demo()
