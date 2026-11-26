# xdmod-mcp

xdmod-mcp is an MCP server that gives an AI assistant tools for a site's Open XDMoD. It is a prototype of the "assistant module" layer proposed to the XDMoD team, built against Open XDMoD 11.0.4 as released.

## Install

```
pip install -e .
```

Python 3.11 or newer. Add `.[test]` to also install the test dependencies.

## Site configuration

One TOML file with a `[site]` table.

```toml
[site]
url = "https://xdmod.example.edu"
name = "Example University"
token_file = "~/.xdmod-token"
trusted_unix_user = true

[site.clusters]
owens = "frearson"
```

`clusters` maps the cluster name users know to the resource name in XDMoD. `cache_dir` (default `~/.cache/xdmod-mcp`), `job_window_days` (default 7) and `max_raw_rows` (default 50000) are optional.

## Commands

`xdmod-mcp serve --config site.toml` runs the MCP server over standard input and output. Logs go to standard error. `--insecure` turns off TLS certificate verification, for a test site with a self-signed certificate; it logs a warning.

`xdmod-mcp check-token --config site.toml` reads a token from standard input, makes one small request, and prints `ok` or the reason XDMoD gave. It never prints the token. It accepts `--insecure` with the same meaning.

With `--expect-user NAME` it also checks whose token it is. XDMoD will not say, so the check reads the Jobs `username` values the token is allowed to see: a user's own token sees only that account's username, and a PI or staff token sees its group's or center's. It prints `ok` and exits 0 when `NAME` is among them, and exits 3 with a message when it is not or when the account has no usernames. A token that does not work still prints the reason and exits 1. A host that launches the server can use this when a user connects a token, to warn that it belongs to someone else.

## Tools

`describe_xdmod` lists what can be asked and how recent each cluster's data is. `site_usage` gives site-wide usage and works without a token. `find_my_job`, `my_recent_jobs` and `my_usage` answer for the signed-in user only.

## Per-user answers

The per-user tools appear only when the site config has `trusted_unix_user = true` and the server finds a token. The user is the operating system account the server runs as; it never comes from tool arguments. Set `trusted_unix_user` only in a config file that only root can write, since it decides whose data an answer shows.

A host that launches the server and holds the token in memory passes it with `serve --token-fd N`. The host opens a socketpair (Node's `stdio: ['pipe', 'pipe', 'pipe', 'pipe']` gives descriptor 3 as one), gives the child its end as descriptor `N`, writes the token and a newline, and closes or shuts down its own end. `N` must be 3 or higher, since 0 to 2 carry MCP and logs. The server reads the token before anything else, to end of file within five seconds, and closes the descriptor. It refuses to start if the descriptor is not a socket, is empty, holds more than 4 KiB, or holds anything but printable ASCII without spaces. A FIFO is refused because, on Linux, another process of the same user can reopen it through `/proc/<pid>/fd` and read the token first; a socket cannot be reopened that way. `token_file` is then ignored. The server never reads a token from its environment or its command line: other processes of the same user can read both from `/proc` for as long as it runs, even after a variable is removed.

Without `--token-fd`, the token is read from `token_file`, which should sit under the user's home with mode 600. A file readable by group or others is refused. A token is sent only in the `Authorization` header, never in a URL.

Without a token or without `trusted_unix_user`, the server still runs and the per-user tools are left out.

## Job answers

`find_my_job` ends in one of three states. `found` returns the job's details. `not_loaded_yet` means the job is newer than the data XDMoD has loaded, so it may appear later. `not_found` means no such job among your jobs. "Not found" also covers a job that exists but belongs to someone else, so the answer does not reveal other users' jobs. Every answer says how recent the cluster's data is.

## Public mode

With no token, the statistics, realms and group-bys come from a built-in list, because XDMoD's descriptor needs a token. With a token they come from XDMoD itself.

## Compatibility

| xdmod-mcp | Open XDMoD |
| --- | --- |
| 0.0.1 | 11.0.4 |
| 0.1.0 | 11.0.4 |

## Checking with the MCP Inspector

`scripts/inspect.sh site.toml [serve options]` runs the MCP Inspector's command line (`npx @modelcontextprotocol/inspector --cli`, which needs Node) against `xdmod-mcp serve --config site.toml`. It asks for `tools/list` and makes one `tools/call` of `describe_xdmod`, and exits non-zero if the server does not start, a request fails, or the call returns a tool error. Options after the site file go to `serve`, such as `--insecure` for a test site. The server reads its token, if any, from the site file's `token_file`; the Inspector cannot pass a token pipe. `scripts/inspect.sh eval/site.toml --insecure` checks the local test XDMoD.

## Evaluation

`eval/` holds an evaluation of the tools with a model over an OpenAI-compatible endpoint: research questions with checked answers, a held-out set, and the results. See `eval/README.md`. `pip install -e '.[eval]'` adds what it needs.

## Tests

`pytest` runs the unit tests. `XDMOD_URL=https://localhost:9007 pytest -m live` runs the live tests against an XDMoD loaded with its CI reference data; without `XDMOD_URL` they are skipped.

## License

LGPL-3.0. See `LICENSE`.
