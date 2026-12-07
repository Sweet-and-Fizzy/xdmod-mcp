# Security

What xdmod-mcp protects, what it relies on the site for, and how to report a problem.

## What runs as the user

xdmod-mcp runs as the user who started it, usually as a child of an assistant such as ood-agent or Claude Code on an Open OnDemand host or a login node. It only reads from XDMoD. Every tool is marked read-only and closed-world, it reaches only the XDMoD address in the site file, and it can see nothing the user's own XDMoD token could not.

## Who the user is

The per-user tools, `find_my_job`, `my_recent_jobs` and `my_usage`, take the user from the operating-system account the server runs as. They never take it from a tool argument, so a model cannot ask for another account's data. They appear only when the site file sets `trusted_unix_user = true`, so keep that file where only root can write it, such as `/etc/xdmod-mcp/site.toml`, and set it only on hosts where each user runs as their own account. The setting says whose username per-user requests carry. What an answer can show is still decided by the user's own XDMoD token. An account name must be letters, digits, `.`, `_`, `-` or `@`, or the per-user tools are left out. Don't install the server on the XDMoD host for per-user use, since a shared service there cannot tell who is asking.

Every per-user request to XDMoD names exactly one username and one resource. `site_usage` is never broken down by person, user or PI. `find_my_job` answers "not found" for a job that belongs to someone else, the same as for a job that doesn't exist, so an answer never reveals another user's job.

## Tokens

The server needs the user's own XDMoD API token for the per-user tools. It reads the token once, either from an inherited socket with `serve --token-fd N` or from `token_file`, which must be a regular file the user owns and only the user can read. It never reads a token from its environment or command line, where other processes of the same user could read it, and it sends the token only in the `Authorization` header, never in a URL. `xdmod-mcp check-token` never prints the token.

A host that holds the token in memory, as ood-agent does, should pass it with `--token-fd` over a socket, to `serve` and to `check-token` alike. Both refuse a FIFO, an empty descriptor, or anything over 4 KiB.

## The cache

XDMoD's descriptor and data freshness are cached between conversation turns under `cache_dir`, by default `~/.cache/xdmod-mcp`. `cache_dir` must be the user's own, never a directory accounts share. Each site and token gets its own directory inside it, named by a hash so the path reveals nothing about the token. Directories are created mode 700 and files mode 600, and the cache is used only when its directories and entries are the user's own, real directories and files rather than links.

## The XDMoD address and TLS

The site's XDMoD address must be https, or http only to localhost, and plain http never goes through a proxy from the environment. Redirects are not followed. The server verifies XDMoD's certificate with the certifi CA bundle. A site with an internal CA sets `SSL_CERT_FILE` to its bundle. `--insecure` turns verification off, for a test XDMoD with a self-signed certificate only, and logs a warning.

## What the model sees

Tool answers carry XDMoD's data, including names such as queues, resources and applications, to whichever model the assistant uses. Use a model endpoint the site trusts with that data.

## Reporting a vulnerability

Please report security problems through [GitHub's private vulnerability reporting](https://github.com/Sweet-and-Fizzy/xdmod-mcp/security/advisories/new), which keeps the report private until a fix is published, rather than in a public issue.
