from pathlib import Path

import pytest

from xdmod_mcp.config import ConfigError, load_site

FIXTURES = Path(__file__).parent / "fixtures"


def test_loads_a_site(tmp_path):
    site = load_site(FIXTURES / "site.toml")
    assert site.url == "https://localhost:9007" and site.clusters == {"owens": "frearson"}
    assert site.trusted_unix_user is True and site.job_window_days == 7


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
