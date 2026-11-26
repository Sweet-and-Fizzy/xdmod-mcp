"""Who the user is. Identity comes only from the OS user the server process runs as,
and only when the site has turned that on in its own config. It never comes from
tool arguments or the model."""

from __future__ import annotations

import os
import pwd
import stat
from collections.abc import MutableMapping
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
        try:
            return pwd.getpwuid(os.getuid()).pw_name
        except KeyError:
            return None  # fail closed: no name, no per-user answers

    def reason(self) -> str:
        return "" if self.username() else "this account has no passwd entry"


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


def identity_for(site: Site, token: str | None, token_reason: str = "") -> Identity:
    if not site.trusted_unix_user:
        return NoIdentity("this site has not enabled per-user answers")
    if not token:
        return NoIdentity(token_reason or "no XDMoD token is connected")
    return UnixIdentity()


_MAX_TOKEN_BYTES = 4096
TOKEN_ENV = "XDMOD_MCP_TOKEN"


def token_from_environment(environ: MutableMapping[str, str]) -> str | None:
    """The token the host that launches the server passed in the environment. It is removed
    from `environ` so nothing the process starts later inherits it; None when unset or blank."""
    value = environ.pop(TOKEN_ENV, "").strip()
    return value or None


def read_token(path: Path | None) -> tuple[str | None, str]:
    """Return (token, "") or (None, reason). The token never appears in a reason.

    The file is opened once and judged by its descriptor, so it cannot change between
    the checks and the read. O_NONBLOCK keeps a FIFO from hanging the open, and the
    read is bounded."""
    if path is None:
        return None, "no token file is configured"
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
    except FileNotFoundError:
        return None, f"the token file {path} does not exist"
    except OSError:
        return None, f"the token file {path} could not be read"
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            return None, f"the token file {path} is not a regular file"
        if st.st_mode & 0o007:
            return None, f"the token file {path} is readable by others"
        if st.st_mode & 0o070:
            return None, f"the token file {path} is readable by group members"
        try:
            raw = os.read(fd, _MAX_TOKEN_BYTES + 1)
        except OSError:
            return None, f"the token file {path} could not be read"
    finally:
        os.close(fd)
    if len(raw) > _MAX_TOKEN_BYTES:
        return None, f"the token file {path} is too large to be a token"
    token = raw.decode("utf-8", errors="replace").strip()
    if not token:
        return None, f"the token file {path} is empty"
    return token, ""
