#!/usr/bin/env python3
"""Classify a pull request as a two-way door (easy to undo -> auto-merge when CI passes) or a one-way door (needs a human).

Used by .github/workflows/door.yml; the rules live in .github/door-rules.json. Standard library only.

  python3 scripts/classify_door.py --files pr_files.json --title "feat: ..." --labels "a,b" --author someone [--draft]

`pr_files.json` is the output of `gh api --paginate --slurp repos/OWNER/REPO/pulls/N/files`. Prints key=value lines
(door, auto_merge, title_ok, reasons) suitable for $GITHUB_OUTPUT.
"""
from __future__ import annotations

import argparse
import fnmatch
import json
import re
import sys
from pathlib import Path

RULES = Path(__file__).resolve().parent.parent / ".github" / "door-rules.json"
CONVENTIONAL = re.compile(r"^(feat|fix|docs|test|refactor|chore|ci|perf|build|revert|style)(\([^)]+\))?!?: \S")
BREAKING = re.compile(r"^[a-z]+(\([^)]*\))?!:")
BUMP = re.compile(r"[Bb]ump .+ from v?(\d+)[^ ]* to v?(\d+)")


def flatten(files: list) -> list[dict]:
    out: list[dict] = []
    for item in files:
        out.extend(item if isinstance(item, list) else [item])       # --slurp wraps each page in a list
    return out


def classify(files: list[dict], title: str, labels: set[str], author: str, draft: bool, cfg: dict) -> dict:
    files = flatten(files)
    reasons: list[str] = []

    if cfg["escalation_label"] in labels:
        reasons.append(f"labelled {cfg['escalation_label']}")
    if BREAKING.match(title) or "BREAKING CHANGE" in title:
        reasons.append("breaking change in the title")
    m = BUMP.search(title)
    if m and m.group(1) != m.group(2):
        reasons.append(f"major dependency bump ({m.group(1)} -> {m.group(2)})")

    for f in files:
        name = f["filename"]
        if any(fnmatch.fnmatch(name, pat) for pat in cfg["one_way_paths"]):
            reasons.append(f"touches protected path {name}")
        for rule in cfg["one_way_patches"]:
            if name == rule["path"] and re.search(rule["regex"], f.get("patch") or "", re.M):
                reasons.append(f"{rule['why']} in {name}")
        if cfg["removing_tests_is_one_way"] and f.get("status") == "removed" and name.startswith("tests/"):
            reasons.append(f"deletes test file {name}")
    changed = sum(f.get("additions", 0) + f.get("deletions", 0) for f in files)
    if len(files) > cfg["max_files"]:
        reasons.append(f"large change: {len(files)} files")
    if changed > cfg["max_changed_lines"]:
        reasons.append(f"large change: {changed} lines")

    door = "one-way" if reasons else "two-way"
    trusted = author in cfg["trusted_authors"]
    return {
        "door": door,
        "reasons": sorted(set(reasons)),
        "auto_merge": door == "two-way" and trusted and not draft,
        "title_ok": bool(CONVENTIONAL.match(title)),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--files", type=Path, required=True)
    ap.add_argument("--title", required=True)
    ap.add_argument("--labels", default="")
    ap.add_argument("--author", default="")
    ap.add_argument("--draft", action="store_true")
    ap.add_argument("--rules", type=Path, default=RULES)
    a = ap.parse_args(argv)
    res = classify(json.loads(a.files.read_text()), a.title, {x for x in a.labels.split(",") if x}, a.author, a.draft,
                   json.loads(a.rules.read_text()))
    print(f"door={res['door']}")
    print(f"auto_merge={'true' if res['auto_merge'] else 'false'}")
    print(f"title_ok={'true' if res['title_ok'] else 'false'}")
    print("reasons=" + ("; ".join(res["reasons"]) or "none").replace("\n", " "))
    return 0


if __name__ == "__main__":
    sys.exit(main())
