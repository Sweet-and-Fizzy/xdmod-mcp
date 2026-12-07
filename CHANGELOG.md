# Changelog

All notable changes to xdmod-mcp are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.2.0] - 2026-12-07

### Added

- `check-token --token-fd N` reads the token from an inherited socket, as `serve --token-fd N` does, so a host can check a token the same way it passes it to the server. ood-agent's `connect.check` does this with `pass_as: fd`, its default.

## [0.1.0] - 2026-12-02

The first public release, built against Open XDMoD 11.0.4. It needs Python 3.11 or newer and is licensed under the LGPL-3.0.

### Added

- An MCP server over standard input and output, `xdmod-mcp serve --config site.toml`, configured by one TOML site file that maps the cluster names users know to XDMoD's resources. The site's XDMoD address must be https, or http only to localhost, and plain http never goes through a proxy.
- `describe_xdmod`, which lists what can be asked, how recent each cluster's data is, and whether the site has job performance data.
- `site_usage`, site-wide usage by statistic and group-by, which works without a token from a built-in list of statistics and from XDMoD's own list with one. It is never broken down by person, user or PI.
- `find_my_job`, `my_recent_jobs` and `my_usage`, which answer for the signed-in user only. They appear only when the site file sets `trusted_unix_user = true`, which takes the user from the operating-system account the server runs as and never from tool arguments, and when the server has the user's XDMoD API token. The account name must be letters, digits, `.`, `_`, `-` or `@`, and every per-user request carries that username and one resource. `find_my_job` answers `found`, `not_loaded_yet` or `not_found`, and "not found" also covers another user's job, so an answer never reveals one.
- Usage by `day`, `week` or `month`, with the top 8 groups ranked over the range, whole Monday-to-Sunday weeks summed from XDMoD's days, an empty value rather than 0 for a period with nothing counted or not yet loaded, and limits of 400 days, 260 weeks or 240 months.
- Job performance from XDMoD's SUPReMM realm where a site has it: CPU use and idle, peak memory beside the job's own request, GPU use, and the application, plus plain role names such as `cpu_idle` and `peak_memory` in place of a site's statistic IDs.
- Charts. An answer worth drawing carries an [xdmod-charts](https://github.com/connectci-platform/xdmod-charts) `ChartPayload` version 1 in its structured content, built from the same rows as the text. The `detailed` JSON text leaves it out, so chart data stays out of the model's context.
- A token passed on an inherited socket with `serve --token-fd N`, read once and closed, or read from a `token_file` the user owns and only the user can read (mode 600 or stricter). The server never reads a token from its environment or command line, and sends it only in the `Authorization` header.
- A cache of XDMoD's descriptor and data freshness between turns, in `~/.cache/xdmod-mcp` by default, used only when its directory and entries are the user's own.
- TLS verified with the certifi CA bundle. A site whose XDMoD certificate comes from an internal CA sets `SSL_CERT_FILE`, and `--insecure` turns verification off for a test site, with a warning.
- `xdmod-mcp --version`.
- `xdmod-mcp check-token`, which checks a token without printing it, and with `--expect-user NAME` whether it belongs to that account.
- Tool annotations that mark every tool read-only and closed-world, so a host can run them without asking.
- An evaluation over an OpenAI-compatible endpoint, with research questions whose answers are checked, a held-out set, and results, in `eval/`.

[Unreleased]: https://github.com/Sweet-and-Fizzy/xdmod-mcp/compare/v0.2.0...HEAD
[0.2.0]: https://github.com/Sweet-and-Fizzy/xdmod-mcp/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/Sweet-and-Fizzy/xdmod-mcp/releases/tag/v0.1.0
