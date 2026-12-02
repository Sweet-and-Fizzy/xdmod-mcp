import importlib.util
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "release_notes.py"
spec = importlib.util.spec_from_file_location("release_notes", SCRIPT)
release_notes = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release_notes)

CHANGELOG = """# Changelog

## [Unreleased]

## [0.2.0] - 2027-01-10

### Fixed

- Something.

## [0.1.0] - 2026-12-02

The first release.

[Unreleased]: https://example.invalid/compare/v0.2.0...HEAD
[0.2.0]: https://example.invalid/v0.2.0
"""


def test_a_section_runs_to_the_next_heading():
    assert release_notes.section(CHANGELOG, "0.2.0") == "### Fixed\n\n- Something."


def test_the_last_section_stops_at_the_link_definitions():
    assert release_notes.section(CHANGELOG, "0.1.0") == "The first release."


def test_a_version_without_a_dated_section_has_no_notes():
    assert release_notes.section(CHANGELOG, "0.3.0") is None
    assert release_notes.section("## [0.3.0]\n\nUndated.\n", "0.3.0") is None


def test_the_shipped_changelog_has_notes_for_the_package_version(capsys):
    assert release_notes.main([release_notes.package_version()]) == 0
    assert capsys.readouterr().out.strip()


def test_a_version_other_than_the_package_version_is_refused(capsys):
    assert release_notes.main(["99.0.0"]) == 1
    assert "not 99.0.0" in capsys.readouterr().err


def test_a_heading_with_trailing_space_or_a_carriage_return_still_matches():
    assert release_notes.section("## [1.0.0] - 2027-01-01 \r\n\nNotes.\n", "1.0.0") == "Notes."


def test_usage_errors_exit_1(capsys):
    assert release_notes.main([]) == 1
    assert release_notes.main(["1.0"]) == 1
    assert "usage" in capsys.readouterr().err


def test_the_package_version_without_a_section_is_refused(monkeypatch, capsys):
    monkeypatch.setattr(release_notes, "package_version", lambda: "9.9.9")
    assert release_notes.main(["9.9.9"]) == 1
    assert "no dated section for 9.9.9" in capsys.readouterr().err
