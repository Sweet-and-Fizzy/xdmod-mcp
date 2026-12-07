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
from xdmod_mcp.identity import clean_token, identity_for, read_token, read_token_fd
from xdmod_mcp import __version__
from xdmod_mcp.server import build_server

log = logging.getLogger("xdmod_mcp")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="xdmod-mcp")
    parser.add_argument("--version", action="version", version=f"xdmod-mcp {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve", help="run the MCP server over stdio")
    serve.add_argument("--config", required=True, type=Path)
    serve.add_argument("--insecure", action="store_true", help="do not verify the XDMoD TLS certificate (self-signed test sites)")
    serve.add_argument("--token-fd", metavar="N", type=_descriptor, action=_Once, help="read the token from inherited socket N (written and closed by the host) instead of token_file")
    check = commands.add_parser("check-token", help="read a token from standard input, or --token-fd, and test it against XDMoD")
    check.add_argument("--config", required=True, type=Path)
    check.add_argument("--token-fd", metavar="N", type=_descriptor, action=_Once, help="read the token from inherited socket N (written and closed by the host) instead of standard input")
    check.add_argument("--expect-user", metavar="NAME", type=_nonblank, help="also check that the token's XDMoD account has this username")
    check.add_argument("--insecure", action="store_true", help="do not verify the XDMoD TLS certificate (self-signed test sites)")
    return parser


def _descriptor(value: str) -> int:
    # The message never repeats the value: a host that passes the token here by mistake
    # must not have it echoed to stderr.
    try:
        number = int(value)
    except ValueError:
        number = -1
    if not 3 <= number < 2**31:
        raise argparse.ArgumentTypeError("must be a descriptor number of 3 or higher")
    return number


class _Once(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None):
        if getattr(namespace, self.dest) is not None:
            parser.error(f"{option_string} may be given only once")
        setattr(namespace, self.dest, values)


def _nonblank(value: str) -> str:
    if not value.strip():
        raise argparse.ArgumentTypeError("must not be empty")
    return value


def _serve(config: Path, insecure: bool, token_fd: int | None = None) -> int:
    logging.basicConfig(stream=sys.stderr, level=logging.INFO, format="%(levelname)s %(message)s")
    # httpx logs every request at INFO, URL and query included, into the host's per-user server log.
    for name in ("httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.WARNING)
    if token_fd is not None:
        # The host asked to hand over a token, so failing to get one is its bug, not a reason
        # to serve without one.
        token, reason = read_token_fd(token_fd)
        if token is None:
            print(f"xdmod-mcp: {reason}", file=sys.stderr)
            return 1
    # The token is read before the config, so a bad config cannot leave it unread in the
    # host's pipe, where the host would see a broken pipe when the server exits.
    site = load_site(config)
    if token_fd is None:
        token, reason = read_token(site.token_file)
    if token is None:
        log.info("running without a token: %s", reason)
    if insecure:
        log.warning("TLS certificate verification is off (--insecure)")
    client = Client(site.url, token, verify=not insecure)
    cache = DiskCache(site.cache_dir, namespace_for(site.url, token))
    build_server(site, client, identity_for(site, token, reason), cache).run("stdio")
    return 0


def _check_token(config: Path, stdin: str | None, insecure: bool, expect_user: str | None = None, token_fd: int | None = None) -> int:
    if token_fd is not None:
        # Read before the config, as serve does, so a bad config cannot leave the token unread
        # in the host's socket.
        token, reason = read_token_fd(token_fd)
        if token is None:
            print(reason)
            return 1
    site = load_site(config)
    if token_fd is None:
        raw = (sys.stdin.buffer.read() if stdin is None else stdin.encode("utf-8")).strip()
        if not raw:
            print("no token was given on standard input")
            return 1
        token = clean_token(raw)
        if token is None:
            print("what was given on standard input is not a valid token")
            return 1
    if insecure:
        print("TLS certificate verification is off (--insecure)", file=sys.stderr)
    day = date.today() - timedelta(days=1)
    client = Client(site.url, token, verify=not insecure)
    try:
        client.raw("Jobs", day, day, {}, ["Local Job Id"], 1)
        # A token cannot be asked whose it is. The Jobs usernames it may see are its own account's
        # (or its group's or center's, for PI and staff tokens), so the expected user must be among them.
        names = [str(v.get("name")) for v in client.dimension_values("Jobs", "username")] if expect_user else []
    except XdmodError as e:
        print(str(e).replace(token, "[token]"))
        return 1
    if expect_user is None:
        print("ok")
        return 0
    if not names:
        print("ok, but the token's XDMoD account has no usernames")
        return 3
    if expect_user not in names:
        print(f"ok, but the token's XDMoD usernames do not include {expect_user}")
        return 3
    print("ok")
    return 0


def main(argv: list[str] | None = None, stdin: str | None = None) -> int:
    """`stdin` replaces standard input for check-token, for tests."""
    args = _parser().parse_args(argv)
    try:
        if args.command == "serve":
            return _serve(args.config, args.insecure, args.token_fd)
        return _check_token(args.config, stdin, args.insecure, args.expect_user, args.token_fd)
    except ConfigError as e:
        print(f"xdmod-mcp: {e}", file=sys.stderr if args.command == "serve" else sys.stdout)
        return 1
