"""The command line: `serve` runs the MCP server over stdio, `check-token` tests a token.

stdout belongs to the MCP protocol while serving, so every log line goes to stderr.
Nothing here prints or logs a token.
"""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import date, timedelta
from pathlib import Path

from xdmod_mcp.cache import DiskCache, namespace_for
from xdmod_mcp.client import Client, XdmodError
from xdmod_mcp.config import ConfigError, load_site
from xdmod_mcp.identity import identity_for, read_token
from xdmod_mcp.server import build_server

log = logging.getLogger("xdmod_mcp")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="xdmod-mcp")
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve", help="run the MCP server over stdio")
    serve.add_argument("--config", required=True, type=Path)
    serve.add_argument("--insecure", action="store_true", help="do not verify the XDMoD TLS certificate (self-signed test sites)")
    check = commands.add_parser("check-token", help="read a token from standard input and test it against XDMoD")
    check.add_argument("--config", required=True, type=Path)
    check.add_argument("--insecure", action="store_true", help="do not verify the XDMoD TLS certificate (self-signed test sites)")
    return parser


def _serve(config: Path, insecure: bool) -> int:
    logging.basicConfig(stream=sys.stderr, level=logging.INFO, format="%(levelname)s %(message)s")
    site = load_site(config)
    token, reason = read_token(site.token_file)
    if token is None:
        log.info("running without a token: %s", reason)
    if insecure:
        log.warning("TLS certificate verification is off (--insecure)")
    client = Client(site.url, token, verify=not insecure)
    cache = DiskCache(site.cache_dir, namespace_for(site.url, token))
    build_server(site, client, identity_for(site, token, reason), cache).run("stdio")
    return 0


def _check_token(config: Path, stdin: str | None, insecure: bool) -> int:
    site = load_site(config)
    token = (sys.stdin.read() if stdin is None else stdin).strip()
    if not token:
        print("no token was given on standard input")
        return 1
    if insecure:
        print("TLS certificate verification is off (--insecure)", file=sys.stderr)
    day = date.today() - timedelta(days=1)
    try:
        Client(site.url, token, verify=not insecure).raw("Jobs", day, day, {}, ["Local Job Id"], 1)
    except XdmodError as e:
        print(str(e).replace(token, "[token]"))
        return 1
    print("ok")
    return 0


def main(argv: list[str] | None = None, stdin: str | None = None) -> int:
    """`stdin` replaces standard input for check-token, for tests."""
    args = _parser().parse_args(argv)
    try:
        if args.command == "serve":
            return _serve(args.config, args.insecure)
        return _check_token(args.config, stdin, args.insecure)
    except ConfigError as e:
        print(f"xdmod-mcp: {e}", file=sys.stderr if args.command == "serve" else sys.stdout)
        return 1
