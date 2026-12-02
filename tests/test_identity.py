import os
import pwd
from dataclasses import replace

from xdmod_mcp.identity import FixedIdentity, NoIdentity, UnixIdentity, identity_for, read_token


def test_unix_identity_only_when_the_site_trusts_it_and_a_token_exists(site):
    assert isinstance(identity_for(replace(site, trusted_unix_user=True), "7.s"), UnixIdentity)
    assert identity_for(replace(site, trusted_unix_user=False), "7.s").username() is None
    assert "no XDMoD token" in identity_for(replace(site, trusted_unix_user=True), None).reason()


def test_an_untrusting_site_says_per_user_answers_are_off(site):
    assert "not enabled per-user answers" in identity_for(replace(site, trusted_unix_user=False), "7.s").reason()


def test_unix_identity_is_the_process_user():
    assert UnixIdentity().username() == pwd.getpwuid(os.getuid()).pw_name


def test_fixed_and_no_identity():
    assert FixedIdentity("jsmith").username() == "jsmith"
    assert NoIdentity("because").username() is None and NoIdentity("because").reason() == "because"


def test_a_token_file_readable_by_others_is_not_used(tmp_path):
    p = tmp_path / "token"; p.write_text("7.s\n"); p.chmod(0o644)
    token, reason = read_token(p)
    assert token is None and "readable by others" in reason


def test_a_token_file_readable_by_group_is_not_used(tmp_path):
    p = tmp_path / "token"; p.write_text("7.s\n"); p.chmod(0o640)
    token, reason = read_token(p)
    assert token is None and "7.s" not in reason and "group" in reason


def test_a_private_token_file_is_read_and_stripped(tmp_path):
    p = tmp_path / "token"; p.write_text("7.s\n"); p.chmod(0o600)
    assert read_token(p) == ("7.s", "")


def test_unset_missing_and_empty_token_files_each_have_a_reason(tmp_path):
    empty = tmp_path / "empty"; empty.write_text(" \n"); empty.chmod(0o600)
    reasons = [read_token(None)[1], read_token(tmp_path / "nope")[1], read_token(empty)[1]]
    assert all(reasons) and len(set(reasons)) == 3
    assert read_token(None)[0] is None and read_token(tmp_path / "nope")[0] is None and read_token(empty)[0] is None


def test_an_unreadable_token_file_has_its_own_reason_and_never_leaks_the_token(tmp_path):
    p = tmp_path / "token"; p.write_text("7.s\n"); p.chmod(0)
    try:
        token, reason = read_token(p)
    finally:
        p.chmod(0o600)
    if os.getuid() == 0:
        return  # root can read anything
    assert token is None and "7.s" not in reason and "could not be read" in reason


def test_a_fifo_at_the_token_path_returns_promptly_with_a_reason(tmp_path):
    p = tmp_path / "token"; os.mkfifo(p, 0o600)
    token, reason = read_token(p)
    assert token is None and "not a regular file" in reason


def test_a_directory_at_the_token_path_is_not_a_token(tmp_path):
    p = tmp_path / "token"; p.mkdir(); p.chmod(0o700)
    token, reason = read_token(p)
    assert token is None and "not a regular file" in reason


def test_a_symlink_is_judged_by_its_target(tmp_path):
    target = tmp_path / "real"; target.write_text("7.s\n"); target.chmod(0o600)
    link = tmp_path / "link"; link.symlink_to(target)
    assert read_token(link) == ("7.s", "")
    target.chmod(0o644)
    assert "readable by others" in read_token(link)[1]


def test_an_oversized_token_file_is_refused_without_reading_it_whole(tmp_path):
    p = tmp_path / "token"; p.write_text("7." + "a" * 100_000); p.chmod(0o600)
    token, reason = read_token(p)
    assert token is None and "too large" in reason and "aaaa" not in reason


def test_a_uid_without_a_passwd_entry_fails_closed(monkeypatch):
    def missing(uid):
        raise KeyError(uid)

    monkeypatch.setattr(pwd, "getpwuid", missing)
    identity = UnixIdentity()
    assert identity.username() is None and "no passwd entry" in identity.reason()


def test_the_token_reason_is_used_when_the_site_trusts_the_unix_user(site):
    trusting = replace(site, trusted_unix_user=True)
    assert "readable by others" in identity_for(trusting, None, "the token file x is readable by others").reason()
    assert "no XDMoD token" in identity_for(trusting, None).reason()
    assert "not enabled" in identity_for(replace(site, trusted_unix_user=False), None, "whatever").reason()


def test_a_name_xdmod_could_read_as_more_than_one_value_gets_no_per_user_answers(monkeypatch):
    from xdmod_mcp import identity

    for name in ("alice,bob", "alice bob", "alice'", ""):
        monkeypatch.setattr(identity.pwd, "getpwuid", lambda uid, n=name: type("P", (), {"pw_name": n})())
        who = UnixIdentity()
        assert who.username() is None and who.reason()


def test_a_token_file_another_account_owns_is_refused(tmp_path, monkeypatch):
    from xdmod_mcp import identity

    p = tmp_path / "token"; p.write_text("7.secret\n"); p.chmod(0o600)
    monkeypatch.setattr(identity.os, "getuid", lambda: p.stat().st_uid + 1)
    token, reason = read_token(p)
    assert token is None and "not owned by this account" in reason and "secret" not in reason


def test_only_plain_account_names_get_per_user_answers(monkeypatch):
    from xdmod_mcp import identity

    for name, ok in (("alice", True), ("jsmith@example.edu", True), ("a.b-c_d", True), ("a" * 64, True),
                     ("a" * 65, False), ("alice\n", False), ("ålice", False), ("al ice", False), ("a;b", False)):
        monkeypatch.setattr(identity.pwd, "getpwuid", lambda uid, n=name: type("P", (), {"pw_name": n})())
        assert (UnixIdentity().username() == name) is ok, name
