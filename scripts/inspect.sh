#!/usr/bin/env bash
# Check the server with the MCP Inspector CLI: tools/list, then one tools/call of describe_xdmod.
#
#   scripts/inspect.sh SITE_TOML [serve options, such as --insecure]
#
# Exits non-zero when the server fails to start, a request fails, or a result is a tool error.
# The server reads a token, if any, from the site file's token_file. This script does not pass
# XDMOD_MCP_TOKEN, because the Inspector would need it on its command line, where other local
# users can read it. Without a token only describe_xdmod and site_usage are listed.
set -euo pipefail

if [[ $# -lt 1 ]]; then
  echo "usage: $0 SITE_TOML [serve options]" >&2
  exit 2
fi
config=$1
shift
inspector=${INSPECTOR:-@modelcontextprotocol/inspector@2.16.0}
server=${XDMOD_MCP:-xdmod-mcp}

run() {
  npx -y "$inspector" --cli "$@" -- "$server" serve --config "$config" "${serve_args[@]+"${serve_args[@]}"}"
}
serve_args=("$@")

out=$(run --method tools/list)
names=$(printf '%s' "$out" | python3 -c 'import json, sys; print(" ".join(t["name"] for t in json.load(sys.stdin)["tools"]))')
echo "tools/list: $names"
[[ " $names " == *" describe_xdmod "* ]] || { echo "describe_xdmod is not listed" >&2; exit 1; }

out=$(run --method tools/call --tool-name describe_xdmod)
printf '%s' "$out" | python3 -c '
import json, sys
result = json.load(sys.stdin)
if result.get("isError"):
    print("describe_xdmod returned a tool error:", result["content"][0].get("text", ""), file=sys.stderr)
    sys.exit(1)
first = result["content"][0]
if first.get("type") != "text" or "structuredContent" not in result:
    print("describe_xdmod did not return text first with structured content", file=sys.stderr)
    sys.exit(1)
print("tools/call describe_xdmod:", first["text"].splitlines()[0])
'
echo "ok"
