"""A private on-disk cache. The MCP client starts a new server process for
every conversation turn, so anything worth keeping between turns lives here.

The namespace is a hash of the site URL and the token, so nothing about the
token can be read from a path and a changed token gets a fresh cache.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import secrets
import stat
import time
from datetime import timedelta
from pathlib import Path
from typing import Any


log = logging.getLogger("xdmod_mcp.cache")


def namespace_for(site_url: str, token: str | None) -> str:
    return hashlib.sha256((site_url + (token or "public")).encode()).hexdigest()[:16]


class DiskCache:
    """`root` must be the user's own, such as the default `~/.cache/xdmod-mcp`, and not a
    directory other accounts share."""

    def __init__(self, root: Path, namespace: str):
        self._root = Path(root)
        self._namespace = namespace
        self._dir = self._root / namespace

    def _name(self, key: str) -> str:
        return hashlib.sha256(key.encode()).hexdigest() + ".json"

    def _path(self, key: str) -> Path:
        return self._dir / self._name(key)

    def _ensure_root(self) -> None:
        # Create each missing level with 0700 (another process may create it first).
        missing = [p for p in (self._root, *self._root.parents) if not p.exists()]
        for path in reversed(missing):
            path.mkdir(mode=0o700, exist_ok=True)

    def _own_dir(self, fd: int, what: str) -> bool:
        st = os.fstat(fd)
        if stat.S_ISDIR(st.st_mode) and st.st_uid == os.getuid():
            return True
        log.warning("not using the cache in %s: %s is not this account's own directory", self._root, what)
        return False

    def _open_dir(self, tighten: bool, create: bool = False) -> int | None:
        """A descriptor for the namespace directory, reached through a descriptor for the cache
        root. Both must be real directories (not links) owned by this account, the root writable
        by no one else and the namespace closed to everyone else, so neither can be swapped after
        the check. `tighten` sets 0700 on a namespace this account owns but an older version or
        the umask left looser."""
        try:
            root_fd = os.open(self._root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        except OSError:
            return None
        try:
            if not self._own_dir(root_fd, "the cache directory"):
                return None
            if os.fstat(root_fd).st_mode & 0o022:
                log.warning("not using the cache in %s: other accounts can write to it", self._root)
                return None
            if create:
                try:
                    os.mkdir(self._namespace, 0o700, dir_fd=root_fd)
                except FileExistsError:
                    pass
            try:
                fd = os.open(self._namespace, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=root_fd)
            except OSError:
                return None
        finally:
            os.close(root_fd)
        if not self._own_dir(fd, "its namespace"):
            os.close(fd)
            return None
        if os.fstat(fd).st_mode & 0o077:
            if tighten:
                os.fchmod(fd, 0o700)
            else:
                os.close(fd)
                return None
        return fd

    def get(self, key: str, max_age: timedelta) -> Any | None:
        dir_fd = self._open_dir(tighten=False)
        if dir_fd is None:
            return None
        try:
            fd = os.open(self._name(key), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dir_fd)
            with os.fdopen(fd, "rb") as f:
                st = os.fstat(f.fileno())
                if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid():
                    return None
                age = time.time() - st.st_mtime
                if age >= max_age.total_seconds() or age < -60:  # a time in the future never expires
                    return None
                return json.loads(f.read())["value"]
        except (OSError, ValueError, KeyError, TypeError):
            return None
        finally:
            os.close(dir_fd)

    def put(self, key: str, value: Any) -> None:
        """Best effort: a full or read-only home directory must not fail the answer."""
        try:
            self._ensure_root()
            dir_fd = self._open_dir(tighten=True, create=True)
            if dir_fd is None:
                return
            try:
                tmp = f".{secrets.token_hex(8)}.tmp"
                fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=dir_fd)
                try:
                    with os.fdopen(fd, "w") as f:
                        json.dump({"value": value}, f)
                    os.replace(tmp, self._name(key), src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
                except BaseException:
                    try:
                        os.unlink(tmp, dir_fd=dir_fd)
                    except OSError:
                        pass
                    raise
            finally:
                os.close(dir_fd)
        except OSError as e:
            log.warning("could not write the cache in %s (%s); continuing without it", self._dir, e.strerror or type(e).__name__)
