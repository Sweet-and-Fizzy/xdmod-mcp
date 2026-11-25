import httpx

from xdmod_mcp import cli
from xdmod_mcp.client import Client
from xdmod_mcp.cli import main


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
