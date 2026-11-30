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

## Tools

`describe_xdmod` lists what can be asked and how recent each cluster's data is. `site_usage` gives site-wide usage and works without a token. `find_my_job`, `my_recent_jobs` and `my_usage` answer for the signed-in user only.

## Per-user answers

The per-user tools appear only when the site config has `trusted_unix_user = true` and the server finds a token. The user is the operating system account the server runs as; it never comes from tool arguments. Set `trusted_unix_user` only in a config file that only root can write, since it decides whose data an answer shows.

The token is read from `token_file`, which should sit under the user's home with mode 600. A file readable by group or others is refused. A token is sent only in the `Authorization` header, never in a URL.

Without a token or without `trusted_unix_user`, the server still runs and the per-user tools are left out.

## Job answers

`find_my_job` ends in one of three states. `found` returns the job's details. `not_loaded_yet` means the job is newer than the data XDMoD has loaded, so it may appear later. `not_found` means no such job among your jobs. "Not found" also covers a job that exists but belongs to someone else, so the answer does not reveal other users' jobs. Every answer says how recent the cluster's data is.

## Public mode

With no token, the statistics, realms and group-bys come from a built-in list, because XDMoD's descriptor needs a token. With a token they come from XDMoD itself.

## Compatibility

| xdmod-mcp | Open XDMoD |
| --- | --- |
| 0.0.1 | 11.0.4 |

## Tests

`pytest` runs the unit tests. `XDMOD_URL=https://localhost:9007 pytest -m live` runs the live tests against an XDMoD loaded with its CI reference data; without `XDMOD_URL` they are skipped.

## License

LGPL-3.0. See `LICENSE`.
