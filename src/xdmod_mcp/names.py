"""Matching a name the user typed to one of XDMoD's filter IDs."""

from __future__ import annotations

MAX_CANDIDATES = 10


class Ambiguous(Exception):
    def __init__(self, text: str, candidates: list[str]):
        super().__init__(f"'{text}' matches more than one name: {', '.join(candidates)}")
        self.text = text
        self.candidates = candidates


class NoMatch(Exception):
    def __init__(self, text: str):
        super().__init__(f"nothing is named '{text}'")
        self.text = text


def match(values: list[dict], text: str) -> str:
    """The id of the one value named `text` (ignoring case), else the one whose name
    contains it. Several matches are reported, never guessed between."""
    wanted = text.strip().lower()
    if not wanted:
        raise ValueError("the name to match is empty")
    named = [(str(v["name"]), str(v["id"])) for v in values]
    for found in (
        [p for p in named if p[0].lower() == wanted],
        [p for p in named if wanted in p[0].lower()],
    ):
        if len(found) == 1:
            return found[0][1]
        if found:
            raise Ambiguous(text.strip(), [name for name, _ in found[:MAX_CANDIDATES]])
    raise NoMatch(text.strip())
