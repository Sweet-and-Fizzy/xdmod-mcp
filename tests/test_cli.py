import os
import shutil
from pathlib import Path

import httpx
import pytest

from xdmod_mcp import cli
from xdmod_mcp.client import Client
from xdmod_mcp.cli import main
from xdmod_mcp.identity import read_token, read_token_fd


def test_check_token_reports_ok_and_never_echoes_the_token(cli_env, capsys):
    assert main(["check-token", "--config", cli_env.config], stdin="7.secret\n") == 0
    out = capsys.readouterr()
    assert out.out.strip() == "ok" and "secret" not in out.out + out.err


def test_check_token_with_no_input_is_an_error(cli_env, capsys):
    assert main(["check-token", "--config", cli_env.config], stdin="  \n") == 1
    assert "no token" in capsys.readouterr().out


def test_check_token_prints_the_error_without_the_token(cli_env, capsys, monkeypatch):
    real = Client
    rejected = httpx.MockTransport(lambda r: httpx.Response(401, json={"message": "bad 7.secret"}))
    monkeypatch.setattr(cli, "Client", lambda url, token, **k: real(url, token, transport=rejected))
    assert main(["check-token", "--config", cli_env.config], stdin="7.secret\n") == 1
    out = capsys.readouterr()
    assert "revoked" in out.out and "secret" not in out.out + out.err


def test_a_bad_config_is_reported(tmp_path, capsys):
    assert main(["check-token", "--config", str(tmp_path / "missing.toml")], stdin="7.s\n") == 1
    assert "cannot read" in capsys.readouterr().out


def test_check_token_insecure_turns_verification_off_and_warns(cli_env, capsys, monkeypatch):
    seen = {}
    patched = cli.Client
    monkeypatch.setattr(cli, "Client", lambda url, token, **k: seen.update(k) or patched(url, token, **k))
    assert main(["check-token", "--config", cli_env.config, "--insecure"], stdin="7.secret\n") == 0
    out = capsys.readouterr()
    assert seen["verify"] is False and "--insecure" in out.err and "secret" not in out.out + out.err


def test_serve_carries_the_token_file_reason_to_the_user_and_prints_nothing(cli_env, tmp_path, capsys, monkeypatch):
    from mcp.server.mcpserver import MCPServer
    from helpers import call

    token_file = tmp_path / "token"; token_file.write_text("7.secret\n"); token_file.chmod(0o644)
    config = tmp_path / "serve.toml"
    config.write_text(
        f'[site]\nurl = "https://localhost:9007"\nname = "Local"\ntrusted_unix_user = true\n'
        f'token_file = "{token_file}"\ncache_dir = "{tmp_path / "cache"}"\n[site.clusters]\nowens = "frearson"\n'
    )
    built = []
    real_build = cli.build_server
    monkeypatch.setattr(cli, "build_server", lambda *a, **k: built.append(real_build(*a, **k)) or built[-1])
    monkeypatch.setattr(MCPServer, "run", lambda self, *a, **k: None)
    assert main(["serve", "--config", str(config)]) == 0
    text = call(built[0], "describe_xdmod")
    assert "readable by others" in text and "secret" not in text
    assert capsys.readouterr().out == ""


def _pipe_with(data: bytes, close: bool = True) -> tuple[int, int]:
    r, w = os.pipe()
    os.write(w, data)
    if close:
        os.close(w)
    return r, w


def _is_closed(fd: int) -> bool:
    try:
        os.fstat(fd)
    except OSError:
        return True
    return False


def test_read_token_fd_reads_strips_and_closes_the_pipe():
    r, _ = _pipe_with(b" 7.s \n")
    assert read_token_fd(r) == ("7.s", "")
    assert _is_closed(r)


def test_an_empty_token_pipe_is_an_error_and_is_closed():
    r, _ = _pipe_with(b"  \n")
    token, reason = read_token_fd(r)
    assert token is None and "no token" in reason and _is_closed(r)


def test_an_oversized_token_pipe_is_refused():
    r, _ = _pipe_with(b"7." + b"x" * 5000)
    token, reason = read_token_fd(r)
    assert token is None and "too large" in reason and "xxxx" not in reason and _is_closed(r)


def test_a_token_fd_that_is_a_regular_file_is_refused(tmp_path):
    f = tmp_path / "t"; f.write_text("7.secret\n")
    fd = os.open(f, os.O_RDONLY)
    token, reason = read_token_fd(fd)
    assert token is None and "not a pipe or socket" in reason and "secret" not in reason and _is_closed(fd)


def test_a_token_fd_that_is_not_open_is_an_error():
    r, _ = _pipe_with(b"")
    os.close(r)
    token, reason = read_token_fd(r)
    assert token is None and f"descriptor {r} is not open" in reason


def test_a_token_pipe_whose_writer_never_finishes_times_out():
    r, w = _pipe_with(b"7.part", close=False)
    try:
        token, reason = read_token_fd(r, timeout=0.2)
        assert token is None and "did not finish" in reason and "part" not in reason and _is_closed(r)
    finally:
        os.close(w)


def test_read_token_fd_accepts_a_socketpair_as_node_creates_for_stdio_pipes():
    import socket

    ours, theirs = socket.socketpair()
    ours.sendall(b"7.sock\n"); ours.shutdown(socket.SHUT_WR)
    fd = theirs.detach()
    try:
        assert read_token_fd(fd) == ("7.sock", "") and _is_closed(fd)
    finally:
        ours.close()


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_read_token_fd_reads_what_node_writes_to_a_fourth_stdio_pipe(tmp_path):
    import subprocess
    import sys

    child = (f"import sys; sys.path.insert(0, {str(Path(__file__).parent.parent / 'src')!r}); "
             "from xdmod_mcp.identity import read_token_fd; t, r = read_token_fd(3); print(t, r == '')")
    script = ("const c = require('child_process').spawn(process.argv[1], ['-c', process.argv[2]], "
              "{stdio: ['ignore', 'inherit', 'inherit', 'pipe']}); c.stdio[3].end('7.node\\n');")
    out = subprocess.run(["node", "-e", script, sys.executable, child], capture_output=True, text=True, timeout=30)
    assert out.stdout.split() == ["7.node", "True"], out.stderr


@pytest.mark.parametrize("fd", [0, 1, 2, -1])
def test_read_token_fd_refuses_the_standard_streams_and_negatives(fd):
    token, reason = read_token_fd(fd)
    assert token is None and "3 or higher" in reason
    os.fstat(1)  # stdout was not closed


def test_read_token_fd_works_above_fd_setsize():
    import resource

    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    high = 1500
    if soft <= high:
        if hard != resource.RLIM_INFINITY and hard <= high:
            pytest.skip("cannot raise the descriptor limit")
        resource.setrlimit(resource.RLIMIT_NOFILE, (high + 10, hard))
    r, _ = _pipe_with(b"7.high\n")
    try:
        os.dup2(r, high)
    finally:
        os.close(r)
    assert read_token_fd(high) == ("7.high", "") and _is_closed(high)


@pytest.mark.parametrize("data", [b"7.a\nmore\n", b"7.a b", b"7.\xff\xfe", b"7.caf\xc3\xa9"])
def test_a_token_with_spaces_newlines_or_non_ascii_is_refused_from_a_pipe(data):
    r, _ = _pipe_with(data)
    token, reason = read_token_fd(r)
    assert token is None and "not a valid token" in reason and "7." not in reason


def test_a_token_with_inner_whitespace_is_refused_from_a_file(tmp_path):
    f = tmp_path / "t"; f.write_text("7.a\nmore\n"); f.chmod(0o600)
    token, reason = read_token(f)
    assert token is None and "valid token" in reason and "7.a" not in reason


def test_serve_reads_the_token_from_the_fd_over_the_token_file(cli_env, capsys):
    r, _ = _pipe_with(b"7.frompipe\n")
    seen = cli_env.capture_serve("--token-fd", str(r))
    assert seen.token == "7.frompipe" and _is_closed(r)
    out = capsys.readouterr()
    assert "frompipe" not in out.out + out.err


def test_serve_refuses_to_start_when_the_token_fd_gives_no_token(cli_env, capsys):
    from mcp.server.mcpserver import MCPServer

    r, _ = _pipe_with(b"")
    cli_env._monkeypatch.setattr(MCPServer, "run", lambda self, *a, **k: pytest.fail("served without the token"))
    assert main(["serve", "--config", cli_env.config, "--token-fd", str(r)]) == 1
    assert "no token" in capsys.readouterr().err


def test_serve_ignores_a_token_in_its_environment(cli_env, monkeypatch):
    monkeypatch.setenv("XDMOD_MCP_TOKEN", "7.fromenv")
    monkeypatch.setenv("XDMOD_API_TOKEN", "7.fromenv")
    assert cli_env.capture_serve().token is None


def test_serve_without_any_token_names_the_source_tried(cli_env, caplog):
    caplog.set_level("INFO")
    assert cli_env.capture_serve().token is None
    assert "no token file is configured" in caplog.text


@pytest.mark.parametrize("user,code,text", [("jsmith", 0, "ok"), ("someoneelse", 3, "do not include someoneelse")])
def test_check_token_expect_user(cli_env, capsys, user, code, text):
    assert main(["check-token", "--config", cli_env.config, "--expect-user", user], stdin="7.s\n") == code
    assert text in capsys.readouterr().out


@pytest.mark.parametrize("blank", ["", "  "])
def test_check_token_rejects_a_blank_expect_user(cli_env, capsys, blank):
    with pytest.raises(SystemExit) as e:
        main(["check-token", "--config", cli_env.config, "--expect-user", blank], stdin="7.s\n")
    assert e.value.code == 2 and "must not be empty" in capsys.readouterr().err


def test_check_token_with_no_usernames_says_so(cli_env_no_usernames, capsys):
    assert main(["check-token", "--config", cli_env_no_usernames.config, "--expect-user", "jsmith"], stdin="7.s\n") == 3
    assert "no usernames" in capsys.readouterr().out


def test_check_token_expect_user_with_a_bad_token_is_still_an_error(cli_env, capsys, monkeypatch):
    real = Client
    rejected = httpx.MockTransport(lambda r: httpx.Response(401, json={"message": "bad"}))
    monkeypatch.setattr(cli, "Client", lambda url, token, **k: real(url, token, transport=rejected))
    assert main(["check-token", "--config", cli_env.config, "--expect-user", "jsmith"], stdin="7.s\n") == 1
    assert "revoked" in capsys.readouterr().out
