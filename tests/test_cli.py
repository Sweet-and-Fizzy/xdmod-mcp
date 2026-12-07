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
    """A socketpair as Node makes for a stdio 'pipe': (our read fd, the host's fd)."""
    import socket

    host, ours = socket.socketpair()
    host.sendall(data)
    if close:
        host.shutdown(socket.SHUT_WR)
    w = host.detach()
    if close:
        os.close(w)
    return ours.detach(), w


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
    assert token is None and "not a socket" in reason and "secret" not in reason and _is_closed(fd)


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


def test_a_fifo_is_refused_since_another_process_could_reopen_it_through_proc():
    r, w = os.pipe()
    os.write(w, b"7.fifo\n"); os.close(w)
    token, reason = read_token_fd(r)
    assert token is None and "not a socket" in reason and _is_closed(r)


def test_a_huge_fd_number_is_an_error_not_a_crash():
    token, reason = read_token_fd(1 << 40)
    assert token is None and "not open" in reason


def test_a_4096_byte_token_with_its_newline_is_accepted():
    r, _ = _pipe_with(b"7." + b"a" * 4094 + b"\n")
    token, _ = read_token_fd(r)
    assert token is not None and len(token) == 4096


@pytest.mark.parametrize("command", ["serve", "check-token"])
@pytest.mark.parametrize("value", ["42.deadbeefcafef00d", "-1", "2", "1099511627776"])
def test_a_bad_token_fd_argument_is_refused_without_echoing_it(cli_env, capsys, command, value):
    with pytest.raises(SystemExit) as e:
        main([command, "--config", cli_env.config, "--token-fd", value])
    err = capsys.readouterr().err
    assert e.value.code == 2 and "--token-fd" in err and "deadbeef" not in err


def test_token_fd_given_twice_is_refused(cli_env, capsys):
    r1, _ = _pipe_with(b"7.one\n")
    r2, _ = _pipe_with(b"7.two\n")
    with pytest.raises(SystemExit) as e:
        main(["serve", "--config", cli_env.config, "--token-fd", str(r1), "--token-fd", str(r2)])
    assert e.value.code == 2 and "only once" in capsys.readouterr().err
    os.close(r1); os.close(r2)


def test_serve_reads_the_token_before_the_config_so_a_bad_config_still_drains_it(tmp_path, capsys):
    r, _ = _pipe_with(b"7.drained\n")
    assert main(["serve", "--config", str(tmp_path / "missing.toml"), "--token-fd", str(r)]) == 1
    assert _is_closed(r) and "drained" not in capsys.readouterr().err


@pytest.mark.parametrize("data", ["42.dead\xc3\xa9x\n", "42.a b\n"])
def test_check_token_refuses_a_malformed_token_without_sending_it(cli_env, capsys, data):
    seen = []
    real = cli.Client
    cli_env._monkeypatch.setattr(cli, "Client", lambda *a, **k: seen.append(1) or real(*a, **k))
    assert main(["check-token", "--config", cli_env.config], stdin=data) == 1
    assert "not a valid token" in capsys.readouterr().out and seen == []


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


def test_serve_keeps_httpx_request_lines_out_of_the_log(cli_env):
    import logging

    loggers = [logging.getLogger(n) for n in ("httpx", "httpcore")]
    saved = [lg.level for lg in loggers]
    for lg in loggers:
        lg.setLevel(logging.NOTSET)
    try:
        cli_env.capture_serve()
        assert [lg.level for lg in loggers] == [logging.WARNING, logging.WARNING]
    finally:
        for lg, level in zip(loggers, saved):
            lg.setLevel(level)


def test_version_prints_the_package_version(capsys):
    from xdmod_mcp import __version__

    with pytest.raises(SystemExit) as e:
        main(["--version"])
    assert e.value.code == 0 and capsys.readouterr().out.strip() == f"xdmod-mcp {__version__}"



def _recording_client(cli_env) -> list:
    seen = []
    real = cli.Client
    cli_env._monkeypatch.setattr(cli, "Client", lambda url, token, **k: seen.append(token) or real(url, token, **k))
    return seen


@pytest.mark.parametrize("user,code,text", [("jsmith", 0, "ok"), ("someoneelse", 3, "do not include someoneelse")])
def test_check_token_reads_the_token_from_a_socket_as_ood_agent_passes_it(cli_env, capsys, user, code, text):
    seen = _recording_client(cli_env)
    r, _ = _pipe_with(b"7.secret\n")
    args = ["check-token", "--config", cli_env.config, "--expect-user", user, "--token-fd", str(r)]
    assert main(args, stdin="7.fromstdin\n") == code
    out = capsys.readouterr()
    assert seen == ["7.secret"] and _is_closed(r)
    assert text in out.out.splitlines()[-1] and "secret" not in out.out + out.err


@pytest.mark.parametrize("data", [b"42.dead\xc3\xa9x\n", b"42.a b\n"])
def test_check_token_refuses_a_malformed_token_on_the_socket_without_sending_it(cli_env, capsys, data):
    seen = _recording_client(cli_env)
    r, _ = _pipe_with(data)
    assert main(["check-token", "--config", cli_env.config, "--token-fd", str(r)]) == 1
    assert "not a valid token" in capsys.readouterr().out.splitlines()[-1] and seen == []


def test_check_token_with_an_empty_socket_says_why_on_its_last_line(cli_env, capsys):
    r, _ = _pipe_with(b"  \n")
    assert main(["check-token", "--config", cli_env.config, "--token-fd", str(r)]) == 1
    assert "no token was written" in capsys.readouterr().out.splitlines()[-1] and _is_closed(r)


def test_check_token_refuses_a_token_fd_that_is_not_a_socket(cli_env, capsys, tmp_path):
    f = tmp_path / "t"; f.write_text("7.secret\n")
    fd = os.open(f, os.O_RDONLY)
    assert main(["check-token", "--config", cli_env.config, "--token-fd", str(fd)]) == 1
    out = capsys.readouterr().out
    assert "not a socket" in out.splitlines()[-1] and "secret" not in out and _is_closed(fd)


def test_check_token_prints_an_xdmod_error_without_the_token_from_the_socket(cli_env, capsys):
    real = Client
    rejected = httpx.MockTransport(lambda r: httpx.Response(401, json={"message": "bad 7.secret"}))
    cli_env._monkeypatch.setattr(cli, "Client", lambda url, token, **k: real(url, token, transport=rejected))
    r, _ = _pipe_with(b"7.secret\n")
    assert main(["check-token", "--config", cli_env.config, "--token-fd", str(r)]) == 1
    out = capsys.readouterr()
    assert "revoked" in out.out and "secret" not in out.out + out.err


def test_check_token_reads_the_socket_even_when_the_config_is_bad(tmp_path, capsys):
    r, _ = _pipe_with(b"7.secret\n")
    assert main(["check-token", "--config", str(tmp_path / "missing.toml"), "--token-fd", str(r)]) == 1
    out = capsys.readouterr()
    assert "cannot read" in out.out and "secret" not in out.out + out.err and _is_closed(r)
