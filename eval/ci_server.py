"""Runs the xdmod-mcp server over stdio for the evaluation, against an XDMoD loaded with its
CI reference data.

It is `xdmod-mcp serve` with two differences the reference data needs. Today's date is pinned
(default 2017-01-05), because the data ends on 2017-01-01 and every tool measures "recent" from
today. And with a token, the signed-in user is the token's own XDMoD username rather than the
operating system account, because the evaluation's OS account has no jobs in XDMoD. A user's
token sees exactly one Jobs username, so the launcher reads it from XDMoD and refuses a token
that sees more or fewer.

The token comes only from the pipe named by --token-fd, as `serve --token-fd` reads it.
Logs go to standard error, and nothing here prints the token.
"""

import argparse
import logging
import sys
from datetime import date
from pathlib import Path

from xdmod_mcp.cache import DiskCache, namespace_for
from xdmod_mcp.client import Client
from xdmod_mcp.config import load_site
from xdmod_mcp.identity import _USERNAME, FixedIdentity, NoIdentity, read_token_fd
from xdmod_mcp.server import build_server

log = logging.getLogger("xdmod_mcp.eval")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ci_server")
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--insecure", action="store_true")
    parser.add_argument("--today", type=date.fromisoformat, default=date(2017, 1, 5))
    parser.add_argument("--token-fd", type=int)
    args = parser.parse_args(argv)

    logging.basicConfig(stream=sys.stderr, level=logging.WARNING, format="%(levelname)s %(message)s")
    site = load_site(args.config)
    token = None
    if args.token_fd is not None:
        token, reason = read_token_fd(args.token_fd)
        if token is None:
            log.error("%s", reason)
            return 1
    client = Client(site.url, token, verify=not args.insecure)
    if token is None:
        identity = NoIdentity("no XDMoD token is connected")
    else:
        names = [str(v.get("name")) for v in client.dimension_values("Jobs", "username")]
        if len(names) != 1:
            log.error("the token sees %d Jobs usernames; the evaluation needs a user's own token", len(names))
            return 1
        if not _USERNAME.fullmatch(names[0]):
            log.error("the token's username has characters per-user answers don't accept")
            return 1
        identity = FixedIdentity(names[0])
    cache = DiskCache(site.cache_dir, namespace_for(site.url, token))
    build_server(site, client, identity, cache, lambda: args.today).run("stdio")
    return 0


if __name__ == "__main__":
    sys.exit(main())
