#!/usr/bin/env bash
# Vendor the shared chart contract (schema, rules, fixtures) from xdmod-charts at a tag.
#
#   scripts/sync-xdmod-charts.sh TAG
#
# Clones XDMOD_CHARTS_REPO (default the public GitHub repo; a local clone's path works too)
# at TAG, replaces src/xdmod_mcp/xdmod_charts/{schema,rules,fixtures} and writes TAG and its
# commit to VERSION. TAG must be a tag, not a branch.
set -euo pipefail

if [[ $# -ne 1 ]]; then
  echo "usage: $0 TAG" >&2
  exit 2
fi
tag=$1
repo=${XDMOD_CHARTS_REPO:-https://github.com/connectci-platform/xdmod-charts.git}
dest="$(cd "$(dirname "$0")/.." && pwd)/src/xdmod_mcp/xdmod_charts"

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
git -c advice.detachedHead=false clone --quiet --depth 1 --branch "$tag" "$repo" "$tmp/xdmod-charts"
if ! git -C "$tmp/xdmod-charts" rev-parse -q --verify "refs/tags/$tag" >/dev/null; then
  echo "$tag is not a tag of $repo" >&2
  exit 1
fi
sha=$(git -C "$tmp/xdmod-charts" rev-parse "refs/tags/$tag^{commit}")

mkdir -p "$dest"
for dir in schema rules fixtures; do
  rm -rf "${dest:?}/$dir"
  cp -R "$tmp/xdmod-charts/$dir" "$dest/$dir"
done
printf '%s\n%s\n' "$tag" "$sha" > "$dest/VERSION"
echo "xdmod-charts $tag ($sha) vendored into $dest"
