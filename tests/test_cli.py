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
