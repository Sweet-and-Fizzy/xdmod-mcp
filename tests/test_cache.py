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


def test_a_linked_namespace_is_neither_read_nor_written(tmp_path):
    elsewhere = tmp_path / "elsewhere"; elsewhere.mkdir(mode=0o700)
    (tmp_path / "root").mkdir(mode=0o700)
    (tmp_path / "root" / "abc").symlink_to(elsewhere)
    planted = DiskCache(elsewhere.parent, "elsewhere"); planted.put("k", "planted")
    c = DiskCache(tmp_path / "root", "abc")
    assert c.get("k", timedelta(hours=1)) is None
    c.put("k2", "mine")
    assert DiskCache(elsewhere.parent, "elsewhere").get("k2", timedelta(hours=1)) is None


def test_a_namespace_another_account_owns_is_neither_read_nor_written(tmp_path, monkeypatch):
    from xdmod_mcp import cache

    c = DiskCache(tmp_path, "abc"); c.put("k", "planted")
    before = sorted(p.name for p in (tmp_path / "abc").iterdir())
    monkeypatch.setattr(cache.os, "getuid", lambda: (tmp_path / "abc").stat().st_uid + 1)
    assert c.get("k", timedelta(hours=1)) is None
    c.put("k2", "mine")
    assert sorted(p.name for p in (tmp_path / "abc").iterdir()) == before


def test_a_namespace_open_to_others_is_not_read_until_a_write_closes_it(tmp_path):
    c = DiskCache(tmp_path, "abc"); c.put("k", 1)
    (tmp_path / "abc").chmod(0o755)
    assert c.get("k", timedelta(hours=1)) is None
    c.put("k", 2)
    assert stat.S_IMODE((tmp_path / "abc").stat().st_mode) == 0o700 and c.get("k", timedelta(hours=1)) == 2


def test_a_linked_cache_root_is_neither_read_nor_written(tmp_path):
    real = tmp_path / "real"
    DiskCache(real, "abc").put("k", "planted")
    (tmp_path / "link").symlink_to(real)
    c = DiskCache(tmp_path / "link", "abc")
    assert c.get("k", timedelta(hours=1)) is None
    c.put("k2", "mine")
    assert DiskCache(real, "abc").get("k2", timedelta(hours=1)) is None


def test_a_cache_root_others_can_write_is_not_used(tmp_path):
    root = tmp_path / "shared"
    DiskCache(root, "abc").put("k", 1)
    root.chmod(0o777)
    try:
        assert DiskCache(root, "abc").get("k", timedelta(hours=1)) is None
    finally:
        root.chmod(0o700)


def test_an_entry_dated_in_the_future_has_expired(tmp_path):
    import time
    c = DiskCache(tmp_path, "abc"); c.put("k", 1)
    entry = next((tmp_path / "abc").iterdir())
    later = time.time() + 86400
    os.utime(entry, (later, later))
    assert c.get("k", timedelta(days=365)) is None


def test_a_linked_entry_inside_the_namespace_is_not_read(tmp_path):
    c = DiskCache(tmp_path, "abc"); c.put("k", 1)
    entry = next((tmp_path / "abc").iterdir())
    target = tmp_path / "planted.json"; target.write_text(json.dumps({"value": "planted"}))
    entry.unlink(); entry.symlink_to(target)
    assert c.get("k", timedelta(hours=1)) is None
