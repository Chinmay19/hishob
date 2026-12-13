#!/usr/bin/env python3
"""Label a pull request as a two-way door (easy to undo) or a one-way door (hard to undo). The owner's PRs auto-merge on green CI once the local AI review of the head commit passed, unless they touch sensitive files (merged by hand); Dependabot's only if two-way.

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


def changed_lines(patch: str) -> list[str]:
    return [ln for ln in patch.splitlines() if ln[:1] in "+-" and not ln.startswith(("+++", "---"))]


def is_action_bump(f: dict, title: str, author: str, cfg: dict) -> bool:
    """A Dependabot bump of a GitHub Action version: only `uses:` lines change, and they name the same action."""
    rule = cfg.get("dependabot_action_bumps")
    name = f["filename"]
    if not rule or author != rule["author"] or not re.search(rule["title_regex"], title):
        return False
    if not any(fnmatch.fnmatch(name, pat) for pat in rule["paths"]) or name in rule["except"]:
        return False
    lines = changed_lines(f.get("patch") or "")
    if not lines or not all(re.search(rule["line_regex"], ln) for ln in lines):
        return False
    before = {re.sub(r"@.*", "", ln[1:].split("uses:", 1)[1].strip()) for ln in lines if ln[0] == "-"}
    after = {re.sub(r"@.*", "", ln[1:].split("uses:", 1)[1].strip()) for ln in lines if ln[0] == "+"}
    return before == after and bool(before)


def classify(files: list[dict], title: str, labels: set[str], author: str, draft: bool, cfg: dict, verdict: str = "none") -> dict:
    files = flatten(files)
    reasons: list[str] = []
    sensitive_hit = False                                      # protected path or schema/license change: always merged by hand

    if cfg["escalation_label"] in labels:
        reasons.append(f"labelled {cfg['escalation_label']}")
    if BREAKING.match(title) or "BREAKING CHANGE" in title:
        reasons.append("breaking change in the title")
    for pat in cfg.get("one_way_titles", []):
        if re.search(pat, title):
            reasons.append("release PR (cutting a release is a one-way door)")

    bumps = {f["filename"] for f in files if is_action_bump(f, title, author, cfg)}
    m = BUMP.search(title)
    if m and m.group(1) != m.group(2) and not (files and len(bumps) == len(files)):
        reasons.append(f"major dependency bump ({m.group(1)} -> {m.group(2)})")
        sensitive_hit = True

    for f in files:
        name = f["filename"]
        if name in bumps:
            continue                                    # routine action version bump: CI proves it, git reverts it
        for old_or_new in (name, f.get("previous_filename") or ""):          # a rename must not hide a protected file
            if old_or_new and any(fnmatch.fnmatch(old_or_new, pat) for pat in cfg["one_way_paths"]):
                reasons.append(f"touches protected path {old_or_new}")
                sensitive_hit = True
        for rule in cfg["one_way_patches"]:
            if name == rule["path"] and (not f.get("patch") or re.search(rule["regex"], f["patch"], re.M)):      # GitHub omits the patch of huge diffs: assume the worst
                reasons.append(f"{rule['why']} in {name}")
                sensitive_hit = True
        if cfg["removing_tests_is_one_way"] and f.get("status") == "removed" and name.startswith("tests/"):
            reasons.append(f"deletes test file {name}")
            sensitive_hit = True            # (tests can only be removed with a human looking)
    counted = [f for f in files if not any(fnmatch.fnmatch(f["filename"], pat) for pat in cfg.get("size_exempt_paths", []))]
    changed = sum(f.get("additions", 0) + f.get("deletions", 0) for f in counted)
    if len(counted) > cfg["max_files"]:
        reasons.append(f"large change: {len(counted)} files")
    if changed > cfg["max_changed_lines"]:
        reasons.append(f"large change: {changed} lines")

    sensitive = sensitive_hit or any(
        any(fnmatch.fnmatch(n, pat) for pat in cfg.get("sensitive_extra_paths", []))
        or any(n == rule["path"] and re.search(rule["regex"], f.get("patch") or "", re.M) for rule in cfg.get("sensitive_extra_patches", []))
        for f in files for n in (f["filename"], f.get("previous_filename") or "") if n)         # dependencies: a model verdict alone is not enough
    door = "one-way" if reasons else "two-way"
    trusted = author in cfg["trusted_authors"]
    # The owner's PRs (two-way or one-way) auto-merge once the local AI review of the exact head commit passed; other trusted authors
    # (Dependabot, which has no local reviewer) auto-merge only when the change is a two-way door.
    # Sensitive files (the gate itself, CI, privacy guard, migrations, license, deploy) are never merged on a model verdict alone.
    eligible = (verdict == "pass" and not sensitive) if author in cfg.get("review_required_authors", []) else door == "two-way"
    return {
        "door": door,
        "reasons": sorted(set(reasons)),
        "sensitive": sensitive,
        "auto_merge": trusted and eligible and not draft and cfg["escalation_label"] not in labels,
        "title_ok": bool(CONVENTIONAL.match(title)),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--files", type=Path, required=True)
    ap.add_argument("--title", required=True)
    ap.add_argument("--labels", default="")
    ap.add_argument("--author", default="")
    ap.add_argument("--draft", action="store_true")
    ap.add_argument("--verdict", default="none", choices=["pass", "fail", "none"], help="result of the local AI review of the head commit")
    ap.add_argument("--rules", type=Path, default=RULES)
    a = ap.parse_args(argv)
    res = classify(json.loads(a.files.read_text()), a.title, {x for x in a.labels.split(",") if x}, a.author, a.draft,
                   json.loads(a.rules.read_text()), a.verdict)
    print(f"door={res['door']}")
    print(f"verdict={a.verdict}")
    print(f"sensitive={'true' if res['sensitive'] else 'false'}")
    print(f"auto_merge={'true' if res['auto_merge'] else 'false'}")
    print(f"title_ok={'true' if res['title_ok'] else 'false'}")
    print("reasons=" + ("; ".join(res["reasons"]) or "none").replace("\n", " "))
    return 0


if __name__ == "__main__":
    sys.exit(main())
