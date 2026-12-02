# xdmod-mcp

xdmod-mcp is an MCP server that gives an AI assistant tools for a site's Open XDMoD. It is a prototype of the "assistant module" layer proposed to the XDMoD team, built against Open XDMoD 11.0.4 as released.

## Install

Install it on a host where users run as their own cluster account: the Open OnDemand host, where ood-agent starts it, or a login node, where Claude Code or another assistant that starts MCP servers itself can use it. Answers about a user's own jobs trust the Unix account the server runs as, so that is the only kind of host where `trusted_unix_user` should be on. Don't install it on the XDMoD server for per-user use; a server there cannot tell who is asking.

It needs Python 3.11 or newer. On RHEL and Rocky 8 and 9 the system Python is older, so use the AppStream package and give the server its own virtualenv, as root:

```
dnf install python3.11
python3.11 -m venv /opt/xdmod-mcp
/opt/xdmod-mcp/bin/pip install /path/to/xdmod-mcp
```

The command is then `/opt/xdmod-mcp/bin/xdmod-mcp`. Put the site file below at `/etc/xdmod-mcp/site.toml`, owned by root and readable by users. The package keeps its own settings there rather than in OnDemand's configuration, so a site without OnDemand configures it the same way.

xdmod-mcp verifies TLS with the certifi CA bundle, not the system trust store. A site whose XDMoD certificate comes from an internal CA sets `SSL_CERT_FILE` to the system bundle, such as `/etc/pki/tls/certs/ca-bundle.crt` on RHEL and Rocky, in the environment xdmod-mcp runs in. Under ood-agent that means setting it in the PUN environment with `pun_custom_env` in `/etc/ood/config/nginx_stage.yml` and listing it in the server's `env`.

For development, `pip install -e '.[test]'` in a checkout, and add `eval` for the evaluation.

## Site configuration

One TOML file with a `[site]` table. `url` is the site's XDMoD address, the same host as `OOD_XDMOD_HOST` at a site that has turned on OnDemand's XDMoD widgets. It must be `https`, or `http` only to `localhost`.

```toml
[site]
url = "https://xdmod.example.edu"
name = "Example University"
token_file = "~/.xdmod-token"
trusted_unix_user = true

[site.clusters]
owens = "frearson"
```

`clusters` maps the cluster name users know to the resource name in XDMoD. `cache_dir` (default `~/.cache/xdmod-mcp`, and always a directory of the user's own, never one accounts share), `job_window_days` (default 30, the days `find_my_job` searches when no job times are given) and `max_raw_rows` (default 50000) are optional. `xdmod_time_zone`, such as `"America/New_York"`, is the zone XDMoD's days are counted in; when it is set, charts state it.

## Commands

`xdmod-mcp serve --config site.toml` runs the MCP server over standard input and output. Logs go to standard error. `--insecure` turns off TLS certificate verification, for a test site with a self-signed certificate; it logs a warning.

`xdmod-mcp check-token --config site.toml` reads a token from standard input, makes one small request, and prints `ok` or the reason XDMoD gave. It never prints the token. It accepts `--insecure` with the same meaning.

With `--expect-user NAME` it also checks whose token it is. XDMoD will not say, so the check reads the Jobs `username` values the token is allowed to see: a user's own token sees only that account's username, and a PI or staff token sees its group's or center's. It prints `ok` and exits 0 when `NAME` is among them, and exits 3 with a message when it is not or when the account has no usernames. A token that does not work still prints the reason and exits 1. A host that launches the server can use this when a user connects a token, to warn that it belongs to someone else.

## Tools

`describe_xdmod` lists what can be asked and how recent each cluster's data is. `site_usage` gives site-wide usage and works without a token. It is never broken down by person, user or PI. `find_my_job`, `my_recent_jobs` and `my_usage` answer for the signed-in user only.

## Usage by period, and charts

`site_usage` and `my_usage` take `period`: `total` (the default) gives each row's value over the whole range, and `day`, `week` or `month` adds its value in every period. By period, the groups are ranked once by their value over the range and only the top 8 are given, the number of colours a chart can tell apart; the answer says how many more were left out. In `my_usage` across several clusters, each cluster's groups are ranked on their own. XDMoD has no weeks, so a week answer counts whole weeks from Monday to Sunday, cut at today, and sums XDMoD's days. Weeks are offered only for totals such as core-hours or jobs; an average or a distinct count can't be summed across days, so ask by day or month. XDMoD counts a month request in whole months, so a month answer runs from the first of the start's month to the end of the end's month, cut at today, and says so. For an average, a period in which nothing was counted, such as a day with no job starts for the average wait, has no value rather than XDMoD's 0; the server fetches the average's own count alongside it to tell the two apart. A total's period after XDMoD's latest loaded day, or after a group's own data stops, has no value too, as the chart leaves it empty, so the text never reports a 0 that is really data not loaded yet. One answer lists at most 400 days, 260 weeks or 240 months: a line of 400 points still reads, the text stays a bounded list of rows per group, and a longer range is refused with a message naming a coarser period. A period answer puts its freshness lines and notes right after its heading, before the rows, so a client that cuts long tool text loses rows and never those lines.

An answer that is worth drawing also carries `chart` in its structured content, an [xdmod-charts](https://github.com/connectci-platform/xdmod-charts) `ChartPayload` version 1 built from the same rows in the same order, so the text and the chart never disagree. It is left out when there is nothing to draw, such as an empty range or a single value. A total draws ranked bars, or for a bucketed dimension such as `jobsize`, `jobwalltime` or `jobwaittime` vertical bars in XDMoD's bucket order (from its dimension list, with an empty bucket of a total drawn as 0, and the text lists the buckets the same way), and a period draws lines. `my_usage` with no group-by draws one bar or line per cluster; with a group-by it charts one cluster's groups, and across several clusters it has no chart. The chart links to the XDMoD Usage tab only for an unfiltered `site_usage` answer. The JSON text of `response_format: "detailed"` leaves `chart` out, so the chart's data stays out of the model's context.

## Per-user answers

The per-user tools appear only when the site config has `trusted_unix_user = true` and the server finds a token. The user is the operating system account the server runs as; it never comes from tool arguments. Set `trusted_unix_user` in a site file only root can write, such as `/etc/xdmod-mcp/site.toml`, and set it only where each user runs as their own account. What an answer can show is still decided by the user's own XDMoD token: the setting only says whose username the per-user requests carry. A user's account name must be letters, digits, `.`, `_`, `-` or `@`.

A host that launches the server and holds the token in memory passes it with `serve --token-fd N`. The host opens a socketpair (Node's `stdio: ['pipe', 'pipe', 'pipe', 'pipe']` gives descriptor 3 as one), gives the child its end as descriptor `N`, writes the token and a newline, and closes or shuts down its own end. `N` must be 3 or higher, since 0 to 2 carry MCP and logs. The server reads the token before anything else, to end of file within five seconds, and closes the descriptor. It refuses to start if the descriptor is not a socket, is empty, holds more than 4 KiB, or holds anything but printable ASCII without spaces. A FIFO is refused because, on Linux, another process of the same user can reopen it through `/proc/<pid>/fd` and read the token first; a socket cannot be reopened that way. `token_file` is then ignored. The server never reads a token from its environment or its command line: other processes of the same user can read both from `/proc` for as long as it runs, even after a variable is removed.

Without `--token-fd`, the token is read from `token_file`, which should sit under the user's home with mode 600. A file the user doesn't own, or one readable by group or others, is refused. A token is sent only in the `Authorization` header, never in a URL.

Without a token or without `trusted_unix_user`, the server still runs and the per-user tools are left out.

## Job answers

`find_my_job` ends in one of three states. `found` returns the job's details. `not_loaded_yet` means the job is newer than the data XDMoD has loaded, so it may appear later. `not_found` means no such job among your jobs. "Not found" also covers a job that exists but belongs to someone else, so the answer does not reveal other users' jobs. Every answer says how recent the cluster's data is.

## Job performance

Where a site's XDMoD has job performance data (the SUPReMM realm), `describe_xdmod` says so in its `performance` block, and the job tools add each job's performance summary: how busy the CPUs were and how idle, peak memory, GPU use where the job had GPUs (on sites where XDMoD's GPU statistic is the first GPU's utilization, that figure reflects that GPU only), and the application XDMoD recognized. `find_my_job` gives the full line and `my_recent_jobs` a short one. Peak memory is a share of the node's memory, because that is what XDMoD measures it against. The job's own memory request is shown beside it, so the two numbers are not mistaken for each other. The answer gives XDMoD's numbers as measures and passes no judgment on the job.

Not every job has a summary. Summaries can arrive later than accounting, and some jobs never get one. A job without one reads "no performance summary" and is a different case from a measure that XDMoD left empty, which reads "not recorded". At a site with no job performance data the line is left out.

`site_usage` and `my_usage` take plain role names for realm `SUPREMM` in place of a site's statistic IDs: `cpu_user`, `cpu_idle`, `cpu_imbalance`, `peak_memory`, `memory_per_core`, `gpu_use` and `wall_time_accuracy`. `describe_xdmod` lists which statistic each role maps to at the site, and any role the site lacks. Per-user requests always carry the signed-in user's username and one resource. `site_usage` on this realm needs a token, and XDMoD shows performance only for the jobs the account may see, which for most people is their own jobs. Performance statistics can't be broken down by person in `site_usage`; use `my_usage` for your own jobs.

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
