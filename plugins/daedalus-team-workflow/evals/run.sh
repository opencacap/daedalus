#!/usr/bin/env bash
# The naming eval runs in an isolated client with no dependency marketplaces.
set -euo pipefail

plugin=$(cd "$(dirname "$0")/.." && pwd)
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
mkdir -p "$tmp/.claude-plugin"
cp -R "$plugin/hooks" "$plugin/rules" "$plugin/skills" "$plugin/evals" "$tmp"
python3 - "$plugin/.claude-plugin/plugin.json" "$tmp/.claude-plugin/plugin.json" <<'PY'
import json
import sys
from pathlib import Path

manifest = json.loads(Path(sys.argv[1]).read_text())
del manifest["dependencies"]
Path(sys.argv[2]).write_text(json.dumps(manifest))
PY
claude plugin eval "$tmp" "$@"
