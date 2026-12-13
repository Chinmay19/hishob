#!/usr/bin/env bash
# Generates synthetic bank exports and builds a report from them. Contains no real data.
set -euo pipefail
cd "$(dirname "$0")"
uv run python -m hishob demo-data --out demo >/dev/null
uv run python -m hishob --input demo --env demo/demo.env --rules examples/rules.demo.toml --out reports/demo-report.pdf
