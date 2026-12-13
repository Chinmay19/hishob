#!/usr/bin/env python3
"""Does this PR's head commit have a passing local AI review? Used by .github/workflows/door.yml (standard library only).

  python3 scripts/ai_verdict.py --comments comments.json --owner Chinmay19 --sha <head sha>     # prints pass | fail | none

`comments.json` is `gh api --paginate --slurp repos/OWNER/REPO/issues/N/comments`. Only comments written by the repository owner count, and
only a marker that names exactly this commit: a verdict for an older commit is `none`.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

MARKER = re.compile(r"<!-- ai-review-local sha=([0-9a-f]{40}) blocking=(true|false) -->")      # used with .match(): the marker is the very first thing in the comment


def flatten(items: list) -> list[dict]:
    out: list[dict] = []
    for item in items:
        out.extend(item if isinstance(item, list) else [item])
    return out


def verdict(comments: list, owner: str, sha: str) -> str:
    best = None                                                  # newest matching comment wins
    for c in flatten(comments):
        if (c.get("user") or {}).get("login") != owner:
            continue
        m = MARKER.match(c.get("body") or "")                    # anchored at the start of the body; render_comment() also neutralises forged ones
        if m and m.group(1) == sha:
            stamp = c.get("updated_at") or c.get("created_at") or ""
            if best is None or stamp >= best[0]:
                best = (stamp, m.group(2))
    if best is None:
        return "none"
    return "fail" if best[1] == "true" else "pass"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--comments", type=Path, required=True)
    ap.add_argument("--owner", required=True)
    ap.add_argument("--sha", required=True)
    a = ap.parse_args(argv)
    print(verdict(json.loads(a.comments.read_text()), a.owner, a.sha))
    return 0


if __name__ == "__main__":
    sys.exit(main())
