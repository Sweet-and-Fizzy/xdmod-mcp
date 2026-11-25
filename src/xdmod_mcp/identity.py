"""Who the user is. Identity comes only from the OS user the server process runs as,
and only when the site has turned that on in its own config. It never comes from
tool arguments or the model."""

from __future__ import annotations

import os
import pwd
from pathlib import Path
from typing import Protocol

from xdmod_mcp.config import Site


class Identity(Protocol):
    def username(self) -> str | None: ...

    def reason(self) -> str:
        """Why there is no username, for tool answers."""
        ...


class UnixIdentity:
    def username(self) -> str | None:
        return pwd.getpwuid(os.getuid()).pw_name

    def reason(self) -> str:
        return ""


class NoIdentity:
    def __init__(self, reason: str):
        self._reason = reason

    def username(self) -> str | None:
        return None

    def reason(self) -> str:
        return self._reason


class FixedIdentity:
    """For tests and the integration suite only. Nothing in the CLI or config builds one."""

    def __init__(self, username: str):
        self._username = username

    def username(self) -> str | None:
        return self._username

    def reason(self) -> str:
        return ""


def identity_for(site: Site, token: str | None) -> Identity:
    if not site.trusted_unix_user:
        return NoIdentity("this site has not enabled per-user answers")
    if not token:
        return NoIdentity("no XDMoD token is connected")
    return UnixIdentity()


def read_token(path: Path | None) -> tuple[str | None, str]:
    """Return (token, "") or (None, reason). The token never appears in a reason."""
    if path is None:
        return None, "no token file is configured"
    try:
        mode = path.stat().st_mode
    except FileNotFoundError:
        return None, f"the token file {path} does not exist"
    except OSError:
        return None, f"the token file {path} could not be read"
    if mode & 0o007:
        return None, f"the token file {path} is readable by others"
    if mode & 0o070:
        return None, f"the token file {path} is readable by group members"
    try:
        token = path.read_text().strip()
    except OSError:
        return None, f"the token file {path} could not be read"
    if not token:
        return None, f"the token file {path} is empty"
    return token, ""
