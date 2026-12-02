"""Site configuration: one TOML file with a single [site] table."""

from __future__ import annotations

import ipaddress
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit


class ConfigError(Exception):
    """The site config is missing a key, has an unknown key, or has a wrong type."""


MAX_JOB_WINDOW_DAYS = 60


@dataclass(frozen=True)
class Site:
    url: str
    name: str
    token_file: Path | None = None
    trusted_unix_user: bool = False
    clusters: dict[str, str] = field(default_factory=dict)
    cache_dir: Path = Path("~/.cache/xdmod-mcp").expanduser()
    job_window_days: int = 30
    max_raw_rows: int = 50000
    xdmod_time_zone: str | None = None  # the zone XDMoD's days are in, stated on charts

    def __post_init__(self):
        for key in ("job_window_days", "max_raw_rows"):
            value = getattr(self, key)
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ConfigError(f"'{key}' must be a positive integer")
        if self.job_window_days > MAX_JOB_WINDOW_DAYS:
            raise ConfigError(f"'job_window_days' must be at most {MAX_JOB_WINDOW_DAYS}")


_KEYS = {
    "url", "name", "token_file", "trusted_unix_user", "clusters",
    "cache_dir", "job_window_days", "max_raw_rows", "xdmod_time_zone",
}


def _typed(table: dict, key: str, kind: type, label: str):
    value = table[key]
    # bool is an int subclass; an int key must not accept true/false.
    if not isinstance(value, kind) or (kind is int and isinstance(value, bool)):
        raise ConfigError(f"'{key}' must be {label}")
    return value


def _check_url(url: str) -> str:
    """An https address, or http only to this host, so a token never crosses a network in clear."""
    parts = urlsplit(url)
    if parts.scheme == "https" and parts.hostname:
        return url
    if parts.scheme == "http" and parts.hostname:
        host = parts.hostname
        try:
            loopback = ipaddress.ip_address(host).is_loopback
        except ValueError:
            loopback = host == "localhost"
        if loopback:
            return url
    raise ConfigError("'url' must be an https address, or http only to localhost")


def load_site(path: Path) -> Site:
    try:
        with open(path, "rb") as f:
            data = tomllib.load(f)
    except OSError as e:
        raise ConfigError(f"cannot read {path}: {e}") from e
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"invalid TOML in {path}: {e}") from e

    table = data.get("site")
    if not isinstance(table, dict):
        raise ConfigError("missing [site] table")

    for key in table:
        if key not in _KEYS:
            raise ConfigError(f"unknown key '{key}' in [site]")
    for key in ("url", "name"):
        if key not in table:
            raise ConfigError(f"missing required key '{key}' in [site]")

    kwargs: dict = {
        "url": _check_url(_typed(table, "url", str, "a string").rstrip("/")),
        "name": _typed(table, "name", str, "a string"),
    }
    if "token_file" in table:
        kwargs["token_file"] = Path(_typed(table, "token_file", str, "a string")).expanduser()
    if "trusted_unix_user" in table:
        kwargs["trusted_unix_user"] = _typed(table, "trusted_unix_user", bool, "true or false")
    if "clusters" in table:
        clusters = _typed(table, "clusters", dict, "a table")
        if not all(isinstance(v, str) for v in clusters.values()):
            raise ConfigError("'clusters' values must be strings")
        kwargs["clusters"] = dict(clusters)
    if "cache_dir" in table:
        kwargs["cache_dir"] = Path(_typed(table, "cache_dir", str, "a string")).expanduser()
    for key in ("job_window_days", "max_raw_rows"):
        if key in table:
            kwargs[key] = _typed(table, key, int, "an integer")
    if "xdmod_time_zone" in table:
        kwargs["xdmod_time_zone"] = _typed(table, "xdmod_time_zone", str, "a string")
    return Site(**kwargs)
