# Reference

How xdmod-mcp's answers work, for site staff checking them and for anyone building on the server. The [README](../README.md) covers installing and connecting it.

## How recent the data is

XDMoD loads accounting data on a schedule, so its newest day can be behind today. `describe_xdmod` says how recent each cluster's data is, and every job answer and usage answer says so too. A cluster's data runs through the last day in the past 60 on which XDMoD's public view counted jobs on it, so a cluster idle for 60 days reads as unknown.

## Calling the tools

Every tool returns text for the model and the same answer as structured content, which matches the tool's output schema. `response_format` is `concise`, the default, or `detailed`, which gives a fuller text and adds the answer as JSON in a second text part.

- `find_my_job` takes the cluster and the scheduler's job ID, in the form `123`, `123_7`, `123[7]` or `123+1`. The job's submit time, start time and how long it ran are optional. With a submit or start time, the search runs from that day to the job's end, or today, for at most 60 days. With neither, it covers the last `job_window_days` days. The submit time also picks among several jobs with one ID when it is within two minutes of one of them. A time without a UTC offset is read in the server's time zone, so a host should set `TZ` to the user's zone, as ood-agent does.
- `my_recent_jobs` looks 1 to 60 days back, 14 by default, and lists at most the newest 50 jobs.
- `my_usage` covers every configured cluster unless `clusters` names some.
- A usage answer lists at most 100 rows and says how to narrow the request when it leaves some out. Any answer longer than about 100,000 characters is cut and says so.
- A name in a filter is matched to XDMoD's names, loosely, and a name that matches several gives up to 10 candidates to choose from.
- Reading a user's jobs can take a while at a busy site. The server reports how many rows it has read, about once a second, to a client that asks for progress, and a cancelled call stops reading.

## Job answers

`find_my_job` ends in one of three states:

| State | Meaning |
|---|---|
| `found` | The job's details |
| `not_loaded_yet` | The job is newer than the data XDMoD has loaded, so it may appear later |
| `not_found` | No such job among the user's jobs. This also covers a job that belongs to someone else, so an answer never reveals another user's job |

When the search window is a default, `find_my_job` says so. `my_recent_jobs` lists the user's jobs that ended in the last 1 to 60 days, newest first.

## Usage by period

`site_usage` and `my_usage` take `period`. `total`, the default, gives each row's value over the whole range, and `day`, `week` or `month` adds its value in every period.

- By period, the groups are ranked once by their value over the range, and only the top 8 are given, the number of colours a chart can tell apart. The answer says how many more were left out. In `my_usage` across several clusters, each cluster's groups are ranked on their own.
- XDMoD has no weeks, so a week answer counts whole weeks from Monday to Sunday, cut at today, and sums XDMoD's days. Weeks are offered only for totals such as core-hours or jobs. An average or a distinct count can't be summed across days, so ask for those by day or month.
- XDMoD counts a month request in whole months, so a month answer runs from the first of the start's month to the end of the end's month, cut at today, and says so.
- For an average, a period in which nothing was counted, such as a day with no job starts for the average wait, has no value rather than XDMoD's 0. The server fetches the average's own count alongside it to tell the two apart. A total's period after XDMoD's latest loaded day, or after a group's own data stops, has no value too, so an answer never reports a 0 that is really data not loaded yet.
- One answer lists at most 400 days, 260 weeks or 240 months. A longer range is refused with a message naming a coarser period.
- A period answer puts its freshness lines and notes right after its heading, before the rows, so a client that cuts long tool text loses rows, never those lines.

`site_usage` is never broken down by person, user or PI, and `describe_xdmod` marks those groupings as `my_usage` only.

## Charts

An answer worth drawing also carries `chart` in its structured content: an [xdmod-charts](https://github.com/connectci-platform/xdmod-charts) `ChartPayload` version 1 built from the same rows in the same order, so the text and the chart never disagree. It is left out when there is nothing to draw, such as an empty range or a single value.

- A total draws ranked bars. For a bucketed grouping such as `jobsize`, `jobwalltime` or `jobwaittime`, it draws vertical bars in XDMoD's bucket order, an empty bucket of a total is drawn as 0, and the text lists the buckets the same way.
- A period draws lines.
- `my_usage` with no grouping draws one bar or line per cluster. With a grouping it charts one cluster's groups, and across several clusters it has no chart.
- The chart links to XDMoD's Usage tab only for an unfiltered `site_usage` answer.
- The JSON text of `response_format: "detailed"` leaves `chart` out, so the chart's data stays out of the model's context.

## Job performance

Where a site's XDMoD has job performance data (the SUPReMM realm), `describe_xdmod` says so in its `performance` block, and the job tools add each job's performance summary:

- how busy the CPUs were, and how idle
- peak memory, as a share of the node's memory, since that is what XDMoD measures it against, shown beside the job's own memory request so the two aren't confused
- GPU use, where the job had GPUs. On sites where XDMoD's GPU statistic is the first GPU's utilization, the figure reflects that GPU only
- the application XDMoD recognized

`find_my_job` gives the full line and `my_recent_jobs` a short one. The answer gives XDMoD's numbers as measures and passes no judgment on the job.

Not every job has a summary. Summaries can arrive later than accounting, and some jobs never get one. A job without one reads "no performance summary", which is a different case from a measure XDMoD left empty, which reads "not recorded". At a site with no job performance data the line is left out.

`site_usage` and `my_usage` take plain names for realm `SUPREMM` in place of a site's statistic IDs: `cpu_user`, `cpu_idle`, `cpu_imbalance`, `peak_memory`, `memory_per_core`, `gpu_use` and `wall_time_accuracy`. `describe_xdmod` lists which statistic each maps to at the site, and any the site lacks. `site_usage` on this realm needs a token, and XDMoD shows performance only for the jobs the account may see, which for most people is their own.

## Without a token

XDMoD's list of statistics, realms and groupings needs a token. With no token, the server uses a built-in list instead and says so. With a token it uses XDMoD's own. When XDMoD rejects the token, because it expired or was revoked, the server falls back to the built-in list, and the per-user tools answer that the user should connect XDMoD again.

## Behavior an integrator needs

- The site file's `url` and `name` are required, an unknown key is refused, and a site file with an error stops the server with exit status 1.
- XDMoD's list of statistics is cached for 24 hours and each cluster's freshness for 6 hours, per token, in `cache_dir`.
- A request to XDMoD times out after 120 seconds, or 10 seconds to connect.
- For an https address, the server honors `HTTPS_PROXY`, `NO_PROXY`, `SSL_CERT_FILE` and `SSL_CERT_DIR` from its environment. ood-agent passes only the variables a server's `env` lists, beside a few basics such as `PATH` and `TZ`.
- An account name must be letters, digits, `.`, `_`, `-` or `@`, at most 64 characters, for the per-user tools to appear.

## Passing a token on a socket

A host that launches the server and holds the token in memory passes it with `serve --token-fd N`, and can pass it to `check-token --token-fd N` the same way:

1. The host opens a socket pair, not a pipe. In Node, `stdio: ['pipe', 'pipe', 'pipe', 'pipe']` gives descriptor 3 as one. In Python, `socket.socketpair()` gives one, with the child's end passed through `subprocess.Popen(..., pass_fds=[fd])`.
2. It gives the child its end as descriptor `N`, which must be 3 or higher, since 0 to 2 carry MCP and logs.
3. It writes the token and a newline, and closes its end or shuts it down for writing.

The server reads the token before anything else, to end of file within five seconds, and closes the descriptor. It refuses to start, or `check-token` exits 1 with the reason, if the descriptor isn't a socket, is empty, holds more than 4 KiB, or holds anything but printable ASCII without spaces. A FIFO is refused because, on Linux, another process of the same user can reopen it through `/proc/<pid>/fd` and read the token first, and a socket can't be reopened that way. `token_file` is then ignored, and `check-token` does not read standard input.

The server never reads a token from its environment or command line, because other processes of the same user can read both from `/proc` for as long as it runs, even after a variable is removed.
