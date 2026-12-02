# Contributing to xdmod-mcp

Contributions are welcome, from a bug report to a change. The most useful right now are reports from sites that try it: your Open XDMoD version, which assistant and model you used, and where answers went wrong. [Open an issue](https://github.com/Sweet-and-Fizzy/xdmod-mcp/issues), and report security problems privately as [SECURITY.md](SECURITY.md#reporting-a-vulnerability) describes.

## Development

```sh
python3.11 -m venv .venv
.venv/bin/pip install -e '.[test,eval]'
.venv/bin/pytest              # unit tests
```

The live tests are mostly for maintainers. They run against a local Open XDMoD loaded with its CI reference data, such as a container built from Open XDMoD's own CI setup. Set `XDMOD_URL` to its address and `XDMOD_PROBE` to a helper module for that test instance whose `api_token(account)` mints an API token for a CI account, then run `.venv/bin/pytest -m live`. Without both they are skipped.

`eval/README.md` covers the evaluation, which needs an OpenAI-compatible endpoint and, for the tasks run as the CI `usr` account, the same helper passed as `--probe`.

`scripts/inspect.sh site.toml [serve options]` runs the MCP Inspector's command line (`npx @modelcontextprotocol/inspector --cli`, which needs Node) against `xdmod-mcp serve --config site.toml`. It lists the tools and calls `describe_xdmod`, and exits non-zero if the server doesn't start, a request fails, or the call returns a tool error. Options after the site file go to `serve`, such as `--insecure` for a test site. The Inspector can't pass a token on a socket, so the server reads `token_file`. `scripts/inspect.sh eval/site.toml --insecure` checks the local test XDMoD.

## Releasing

1. In a pull request, set the new version as `__version__` in `src/xdmod_mcp/__init__.py`, move the changes under `## [Unreleased]` in `CHANGELOG.md` to a `## [x.y.z] - YYYY-MM-DD` section dated for the release, and add the version to the README's compatibility table.
2. Once it is merged and CI has passed on `main`, run the Release workflow from the Actions tab with that version.

The workflow checks the version and the changelog section, builds the wheel and the source archive, installs the wheel into a fresh virtualenv and starts it, and publishes a GitHub release with both files and the changelog section as its notes. A tag is never moved: a bad release is fixed by a new version.
