#!/usr/bin/env bash
# Generates synthetic bank exports and builds a report from them. Contains no real data.
set -euo pipefail
cd "$(dirname "$0")"
# start clean so files from an older generator version can never mix in (only touches a folder we generated: it has truth.json)
if [ -f demo/truth.json ]; then rm -rf demo; fi
uv run python -m hishob demo-data --out demo >/dev/null
uv run python -m hishob --input demo --env demo/demo.env --rules examples/rules.demo.toml --out reports/demo-report.pdf
