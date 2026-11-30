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
import tempfile
import time
from datetime import timedelta
from pathlib import Path
from typing import Any


log = logging.getLogger("xdmod_mcp.cache")


def namespace_for(site_url: str, token: str | None) -> str:
    return hashlib.sha256((site_url + (token or "public")).encode()).hexdigest()[:16]


class DiskCache:
    def __init__(self, root: Path, namespace: str):
        self._dir = Path(root) / namespace

    def _path(self, key: str) -> Path:
        return self._dir / (hashlib.sha256(key.encode()).hexdigest() + ".json")

    def _ensure_dir(self) -> None:
        # Create each missing level with 0700 (another process may create it first),
        # then chmod the namespace directory so neither the umask nor an older
        # directory can leave it looser.
        missing = [p for p in (self._dir, *self._dir.parents) if not p.exists()]
        for path in reversed(missing):
            path.mkdir(mode=0o700, exist_ok=True)
        os.chmod(self._dir, 0o700)

    def get(self, key: str, max_age: timedelta) -> Any | None:
        try:
            path = self._path(key)
            if time.time() - path.stat().st_mtime >= max_age.total_seconds():
                return None
            return json.loads(path.read_text())["value"]
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def put(self, key: str, value: Any) -> None:
        """Best effort: a full or read-only home directory must not fail the answer."""
        try:
            self._ensure_dir()
            fd, tmp = tempfile.mkstemp(dir=self._dir, suffix=".tmp")
            try:
                with os.fdopen(fd, "w") as f:
                    json.dump({"value": value}, f)
                os.chmod(tmp, 0o600)
                os.replace(tmp, self._path(key))
            except BaseException:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
                raise
        except OSError as e:
            log.warning("could not write the cache in %s (%s); continuing without it", self._dir, e.strerror or type(e).__name__)
