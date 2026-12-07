# xdmod-mcp

xdmod-mcp lets an AI assistant answer questions from a site's [Open XDMoD](https://open.xdmod.org). It is an [MCP](https://modelcontextprotocol.io) server, so any assistant that can start MCP servers can use it, such as [ood-agent](https://github.com/Sweet-and-Fizzy/ood-agent) in Open OnDemand or Claude Code on a login node.

With it, a researcher can ask questions like these and get answers drawn from XDMoD, with how recent the data is:

- "Why did my job 4300019 fail?"
- "What have I run in the last week, and how busy were the CPUs?"
- "How many core-hours did I use on each cluster last month?"
- "How busy has the cluster been this week, day by day?"

Answers worth drawing come with a chart, which ood-agent shows beside the conversation.

It only reads from XDMoD, and answers about a user's own jobs never include anyone else's. What it reads goes to whichever model the assistant uses, so a site chooses that model with XDMoD's data in mind. It is built against Open XDMoD 11.0.4.

## Tools

| Tool | What it answers | Needs the user's XDMoD token |
|---|---|---|
| `describe_xdmod` | What can be asked, which clusters there are, and how recent each one's data is | No |
| `site_usage` | Usage across the whole site, by statistic, grouping and period. Never broken down by person | No, except for job performance |
| `find_my_job` | One of the user's jobs: its state, exit code, times, resources and, where the site has it, performance | Yes |
| `my_recent_jobs` | The user's jobs that ended in the last 1 to 60 days, 14 by default | Yes |
| `my_usage` | The user's own usage, by statistic, grouping and period, across one or more clusters | Yes |

Without a token, the server still runs and offers the site-wide tools. [Reference](docs/reference.md) describes the answers in detail: periods, charts, job states and performance.

## Install

This part is for the site's administrators.

Install xdmod-mcp on a host where each user runs as their own account: the Open OnDemand host, where ood-agent starts it, or a login node, where an assistant such as Claude Code starts it. Answers about a user's own jobs use the account the server runs as, so don't install it on the XDMoD host itself for that use, since a shared service there can't tell who is asking.

The site's XDMoD must serve its public Usage data, such as the list of resources and job counts, to requests without a login, as a default install does. The server reads the resource list and how recent each cluster's data is that way, even for per-user answers.

It needs Python 3.11 or newer. On RHEL and Rocky 8 and 9 the system Python is older, so install Python 3.11 from AppStream and give the server its own virtualenv, as root:

```sh
dnf install python3.11
python3.11 -m venv /opt/xdmod-mcp
/opt/xdmod-mcp/bin/pip install https://github.com/Sweet-and-Fizzy/xdmod-mcp/releases/download/v0.1.0/xdmod_mcp-0.1.0-py3-none-any.whl
```

The command is then `/opt/xdmod-mcp/bin/xdmod-mcp`, and `xdmod-mcp --version` says which version is installed. Each release on the [releases page](https://github.com/Sweet-and-Fizzy/xdmod-mcp/releases) has a wheel and a source archive, and [CHANGELOG.md](CHANGELOG.md) says what changed. To upgrade, install the newer wheel into the same virtualenv.

### The site file

Put the site's settings in `/etc/xdmod-mcp/site.toml`, owned by root and readable by users. xdmod-mcp keeps its own settings rather than reading Open OnDemand's, so a site without Open OnDemand configures it the same way.

```toml
[site]
url = "https://xdmod.example.edu"
name = "Example University"
token_file = "~/.xdmod-token"
trusted_unix_user = true

[site.clusters]
cluster1 = "resource-a"
```

| Setting | Meaning |
|---|---|
| `url` | The site's XDMoD address, the same host as `OOD_XDMOD_HOST` at a site that shows XDMoD on the Open OnDemand Dashboard. It must be https, or http only to `localhost` |
| `name` | The site's name, as answers say it |
| `[site.clusters]` | The cluster names users know, each mapped to its resource name in XDMoD |
| `trusted_unix_user` | Turns on the per-user tools, for the account the server runs as. See [Per-user answers](#per-user-answers) |
| `token_file` | Where a user's XDMoD token is read from when the host doesn't pass one, such as `~/.xdmod-token` |
| `cache_dir` | Optional. Where answers are cached between turns, by default `~/.cache/xdmod-mcp`. It must be the user's own, never a directory accounts share |
| `job_window_days` | Optional. How many days `find_my_job` searches when neither the job's submit time nor its start time is given, by default 30 and at most 60 |
| `max_raw_rows` | Optional. The most job rows one request reads, by default 50000 |
| `xdmod_time_zone` | Optional. The time zone XDMoD counts its days in, such as `"America/New_York"`. Charts state it when it is set |

xdmod-mcp verifies XDMoD's certificate with the certifi CA bundle, not the system trust store. If the certificate comes from an internal CA, set `SSL_CERT_FILE` to the system bundle, such as `/etc/pki/tls/certs/ca-bundle.crt` on RHEL and Rocky, in the environment xdmod-mcp runs in. Under ood-agent, set it in the per-user server's environment with `pun_custom_env` in `/etc/ood/config/nginx_stage.yml` and list it in the server's `env`.

## Connecting an assistant

### ood-agent

Add xdmod-mcp under `servers` in ood-agent's settings. ood-agent's [tool servers guide](https://github.com/Sweet-and-Fizzy/ood-agent/blob/main/docs/tool-servers.md) has the settings, and its Connect XDMoD button lets a user paste their token, which ood-agent keeps in memory and hands to xdmod-mcp.

### Claude Code, or another assistant on a login node

Register the server for your own account, in every directory:

```sh
claude mcp add --scope user xdmod -- /opt/xdmod-mcp/bin/xdmod-mcp serve --config /etc/xdmod-mcp/site.toml
```

For answers about your own jobs, create an API token in XDMoD under My Profile, and save it in the site file's `token_file`, readable only by you. Paste the token, press Enter, then Ctrl-D:

```sh
(umask 077; cat > ~/.xdmod-token)
```

An editor that saves by writing a new file can leave the token readable by others, and the server then refuses it. XDMoD keeps one API token per account, so creating a new one stops the old one working wherever it was used, and a token expires after the period the site sets.

## Per-user answers

The per-user tools, `find_my_job`, `my_recent_jobs` and `my_usage`, appear only when the site file sets `trusted_unix_user = true` and the server has the user's XDMoD token.

The user is the operating-system account the server runs as. It never comes from a tool argument, so a model can't ask about anyone else. Set `trusted_unix_user` only in a site file that only root can write, and only on hosts where each user runs as their own account. What an answer can show is still decided by the user's own XDMoD token. The setting only says whose username the requests carry. The account name must be letters, digits, `.`, `_`, `-` or `@`.

The token reaches the server one of two ways. A host that holds it in memory, as ood-agent does, passes it on an inherited socket with `serve --token-fd N`, which [Reference](docs/reference.md#passing-a-token-on-a-socket) describes. Otherwise the server reads `token_file`, which must be owned by the user and readable only by them. The server never reads a token from its environment or command line, and sends it to XDMoD only in the `Authorization` header. [SECURITY.md](SECURITY.md) covers what the server protects and how.

## Commands

`xdmod-mcp serve --config site.toml` runs the server over standard input and output, as assistants start it. Logs go to standard error.

`xdmod-mcp check-token --config site.toml` reads a token from standard input, or from an inherited socket with `--token-fd N` as `serve` does, in which case standard input is not read, makes one small request, and prints `ok` or the reason XDMoD gave. It never prints the token. With `--expect-user NAME` it also checks that the token can see `NAME`'s jobs. XDMoD won't say whose a token is, so the check reads the usernames the token is allowed to see: a user's own token sees only that account, and a PI or staff token sees its group's or center's. It exits 0 when `NAME` is among them, 3 when it isn't, and 1 when the token doesn't work or can't be read, with the reason on its last line. A staff token that can see more than 10,000 usernames may not list `NAME`, and then exits 3. ood-agent uses it to warn when a pasted token belongs to someone else.

Both take `--insecure`, which turns off certificate checks for a test XDMoD with a self-signed certificate, and logs a warning.

## Compatibility

| xdmod-mcp | Open XDMoD |
| --- | --- |
| 0.1.0 | 11.0.4 |
| 0.2.0 | 11.0.4 |

## Contributing

[CONTRIBUTING.md](CONTRIBUTING.md) covers development, the tests, the evaluation in `eval/`, and releasing. Report security problems privately, as [SECURITY.md](SECURITY.md#reporting-a-vulnerability) describes.

## License

LGPL-3.0. See [LICENSE](LICENSE).
