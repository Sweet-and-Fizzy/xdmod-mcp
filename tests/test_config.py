from pathlib import Path

import pytest

from xdmod_mcp.config import ConfigError, load_site

FIXTURES = Path(__file__).parent / "fixtures"


def test_loads_a_site(tmp_path):
    site = load_site(FIXTURES / "site.toml")
    assert site.url == "https://localhost:9007" and site.clusters == {"owens": "frearson"}
    assert site.trusted_unix_user is True and site.job_window_days == 30


def test_unknown_key_is_refused(tmp_path):
    p = tmp_path / "s.toml"; p.write_text('[site]\nurl="https://x"\nname="X"\nturst_unix_user=true\n')
    with pytest.raises(ConfigError, match="turst_unix_user"):
        load_site(p)


def test_missing_url_is_refused(tmp_path):
    p = tmp_path / "s.toml"; p.write_text('[site]\nname="X"\n')
    with pytest.raises(ConfigError, match="url"):
        load_site(p)


def test_trusted_unix_user_defaults_off(tmp_path):
    p = tmp_path / "s.toml"; p.write_text('[site]\nurl="https://x/"\nname="X"\n')
    site = load_site(p)
    assert site.trusted_unix_user is False and site.url == "https://x"


@pytest.mark.parametrize("key,value", [
    ("job_window_days", "0"), ("job_window_days", "-3"), ("job_window_days", "61"),
    ("max_raw_rows", "0"), ("max_raw_rows", "-1"),
])
def test_window_and_row_limits_must_be_positive_and_the_window_at_most_60_days(tmp_path, key, value):
    p = tmp_path / "s.toml"; p.write_text(f'[site]\nurl="https://x"\nname="X"\n{key}={value}\n')
    with pytest.raises(ConfigError, match=key):
        load_site(p)


def test_the_limits_are_checked_on_the_site_itself_and_60_days_is_allowed():
    from xdmod_mcp.config import Site
    assert Site(url="https://x", name="X", job_window_days=60).job_window_days == 60
    with pytest.raises(ConfigError, match="max_raw_rows"):
        Site(url="https://x", name="X", max_raw_rows=0)
    with pytest.raises(ConfigError, match="job_window_days"):
        Site(url="https://x", name="X", job_window_days=61)


def test_xdmod_time_zone_is_optional_and_a_string(tmp_path):
    assert load_site(FIXTURES / "site.toml").xdmod_time_zone is None
    path = tmp_path / "site.toml"
    path.write_text('[site]\nurl = "https://x"\nname = "X"\nxdmod_time_zone = "America/New_York"\n')
    assert load_site(path).xdmod_time_zone == "America/New_York"
    path.write_text('[site]\nurl = "https://x"\nname = "X"\nxdmod_time_zone = 5\n')
    with pytest.raises(ConfigError, match="xdmod_time_zone"):
        load_site(path)


@pytest.mark.parametrize("url", ["http://xdmod.example.edu", "ftp://xdmod.example.edu", "xdmod.example.edu", "https://"])
def test_a_url_that_could_send_the_token_in_clear_is_refused(tmp_path, url):
    p = tmp_path / "s.toml"; p.write_text(f'[site]\nurl="{url}"\nname="X"\n')
    with pytest.raises(ConfigError, match="https"):
        load_site(p)


@pytest.mark.parametrize("url", ["http://localhost:9007", "http://127.0.0.1", "http://[::1]:8080", "https://xdmod.example.edu"])
def test_https_or_http_to_this_host_is_accepted(tmp_path, url):
    p = tmp_path / "s.toml"; p.write_text(f'[site]\nurl="{url}"\nname="X"\n')
    assert load_site(p).url == url


@pytest.mark.parametrize("url", ["http://localhost.evil.example", "http://localhost@evil.example", "http://0.0.0.0", "http://10.0.0.5"])
def test_http_that_only_looks_local_is_refused(tmp_path, url):
    p = tmp_path / "s.toml"; p.write_text(f'[site]\nurl="{url}"\nname="X"\n')
    with pytest.raises(ConfigError, match="https"):
        load_site(p)
