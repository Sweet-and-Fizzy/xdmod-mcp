"""Print a version's CHANGELOG.md section, for its release notes.

    python scripts/release_notes.py 0.1.0

Exits 1 when the version is not X.Y.Z, is not the package's __version__, or has no dated section of its own.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def package_version() -> str:
    text = (ROOT / "src" / "xdmod_mcp" / "__init__.py").read_text()
    match = re.search(r'^__version__ = "([^"]+)"$', text, re.M)
    if not match:
        raise SystemExit("no __version__ in src/xdmod_mcp/__init__.py")
    return match.group(1)


def section(changelog: str, version: str) -> str | None:
    heading = re.compile(rf"^## \[{re.escape(version)}\] - \d{{4}}-\d{{2}}-\d{{2}}[ \t\r]*$", re.M)
    start = heading.search(changelog)
    if not start:
        return None
    rest = changelog[start.end():]
    end = re.search(r"^(## |\[[^\]]+\]: )", rest, re.M)
    body = rest[: end.start()] if end else rest
    return body.strip() or None


def main(argv: list[str]) -> int:
    if len(argv) != 1 or not re.fullmatch(r"\d+\.\d+\.\d+", argv[0]):
        print("usage: release_notes.py X.Y.Z", file=sys.stderr)
        return 1
    version = argv[0]
    if package_version() != version:
        print(f"__version__ is {package_version()}, not {version}", file=sys.stderr)
        return 1
    notes = section((ROOT / "CHANGELOG.md").read_text(), version)
    if notes is None:
        print(f"CHANGELOG.md has no dated section for {version}", file=sys.stderr)
        return 1
    print(notes)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
