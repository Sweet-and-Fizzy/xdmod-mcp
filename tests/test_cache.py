import json
import os
import stat
from datetime import timedelta

from xdmod_mcp.cache import DiskCache, namespace_for


def test_cache_is_private_and_expires(tmp_path):
    c = DiskCache(tmp_path, "abc")
    c.put("k", {"a": 1})
    assert c.get("k", timedelta(hours=1)) == {"a": 1}
    assert stat.S_IMODE((tmp_path / "abc").stat().st_mode) == 0o700
    assert c.get("k", timedelta(seconds=0)) is None


def test_modes_ignore_the_umask(tmp_path):
    old = os.umask(0o000)
    try:
        c = DiskCache(tmp_path / "root", "abc")
        c.put("k", 1)
    finally:
        os.umask(old)
    files = list((tmp_path / "root" / "abc").iterdir())
    assert len(files) == 1
    assert stat.S_IMODE(files[0].stat().st_mode) == 0o600
    assert stat.S_IMODE((tmp_path / "root" / "abc").stat().st_mode) == 0o700


def test_corrupt_file_is_a_miss(tmp_path):
    c = DiskCache(tmp_path, "abc")
    c.put("k", 1)
    (path,) = (tmp_path / "abc").iterdir()
    path.write_text("{not json")
    assert c.get("k", timedelta(hours=1)) is None
    path.write_bytes(b"\xff\xfe")
    assert c.get("k", timedelta(hours=1)) is None
    path.unlink()
    assert c.get("k", timedelta(hours=1)) is None


def test_put_leaves_no_temporary_files_and_overwrites(tmp_path):
    c = DiskCache(tmp_path, "abc")
    c.put("k", 1)
    c.put("k", 2)
    assert c.get("k", timedelta(hours=1)) == 2
    assert len(list((tmp_path / "abc").iterdir())) == 1


def test_unusual_keys_stay_inside_the_directory(tmp_path):
    c = DiskCache(tmp_path, "abc")
    c.put("../../evil/key", 1)
    assert c.get("../../evil/key", timedelta(hours=1)) == 1
    assert [p for p in tmp_path.rglob("*") if p.is_file()][0].parent == tmp_path / "abc"


def test_namespace_hides_the_token_and_changes_with_it():
    a = namespace_for("https://x", "secret-token")
    assert len(a) == 16 and "secret" not in a
    assert a != namespace_for("https://x", "other")
    assert a != namespace_for("https://x", None)
    assert namespace_for("https://x", None) == namespace_for("https://x", None)
    assert namespace_for("https://x", None) != namespace_for("https://y", None)


def test_token_is_not_written_to_the_cache(tmp_path):
    c = DiskCache(tmp_path, namespace_for("https://x", "secret-token"))
    c.put("k", {"a": 1})
    for p in tmp_path.rglob("*"):
        assert "secret-token" not in str(p)
        if p.is_file():
            assert "secret-token" not in p.read_text()
    json.loads(next(p for p in tmp_path.rglob("*") if p.is_file()).read_text())


def test_existing_loose_directory_is_tightened(tmp_path):
    (tmp_path / "abc").mkdir(mode=0o755)
    os.chmod(tmp_path / "abc", 0o755)
    DiskCache(tmp_path, "abc").put("k", 1)
    assert stat.S_IMODE((tmp_path / "abc").stat().st_mode) == 0o700


def test_a_directory_created_by_another_process_in_between_is_fine(tmp_path, monkeypatch):
    real_exists = type(tmp_path).exists

    def racing_exists(self):
        found = real_exists(self)
        if self.name == "abc" and not found:
            self.mkdir(mode=0o755)  # the other process wins the race right after our check
        return found

    monkeypatch.setattr(type(tmp_path), "exists", racing_exists)
    c = DiskCache(tmp_path, "abc")
    c.put("k", 1)
    assert c.get("k", timedelta(hours=1)) == 1
    assert stat.S_IMODE((tmp_path / "abc").stat().st_mode) == 0o700


def test_a_failed_write_is_a_logged_warning_not_an_error(tmp_path, caplog):
    blocker = tmp_path / "blocked"; blocker.write_text("a file where the cache directory should be")
    c = DiskCache(blocker / "root", "abc")
    with caplog.at_level("WARNING"):
        c.put("k", 1)
    assert c.get("k", timedelta(hours=1)) is None
    assert len([r for r in caplog.records if r.levelname == "WARNING"]) == 1
