#!/usr/bin/env python3
"""Fail if anything that must never be published is about to be committed.

  python3 scripts/check_privacy.py --staged   # what `git commit` would record (used by the pre-commit hook)
  python3 scripts/check_privacy.py --all      # everything git would track right now (tracked + untracked, not ignored)
  .privacy-allow (tracked, public): exact phrases that are meant to be public (e.g. the license copyright line, repo URLs);
  they are removed from the text before the denylist is applied, so the same words stay blocked everywhere else.
  add --allow-missing-denylist in CI, where the personal denylist (deliberately never published) does not exist

Checks:
  1. forbidden files: bank exports (*.csv, *.xls*), databases, .env files, PDFs (except the synthetic docs/sample-report.pdf)
  2. personal terms listed in the local, gitignored `.privacy-denylist` (one term per line, case-insensitive)
  3. IBAN-shaped strings whose check digits are not "00" (the synthetic data always uses 00)
Standard library only; works on Python 3.9+.
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ALLOWED_PDFS = {"docs/sample-report.pdf"}
FORBIDDEN_SUFFIXES = {".csv", ".xls", ".xlsx", ".db", ".sqlite", ".sqlite3", ".pdf"}
IBAN = re.compile(r"\b[A-Z]{2}\d{2}[A-Z]{4}\d{10}\b")
SKIP_CONTENT = {"uv.lock"}


def git(*args: str) -> list[str]:
    out = subprocess.run(["git", *args], cwd=ROOT, check=True, capture_output=True, text=True).stdout
    return [line for line in out.splitlines() if line]


def candidates(mode: str) -> list[str]:
    if mode == "--staged":
        return git("diff", "--cached", "--name-only", "--diff-filter=ACMR")
    return git("ls-files", "-co", "--exclude-standard")


def main() -> int:
    args = sys.argv[1:]
    allow_missing = "--allow-missing-denylist" in args
    modes = [a for a in args if a in {"--staged", "--all"}]
    if len(modes) > 1 or any(a not in {"--staged", "--all", "--allow-missing-denylist"} for a in args):
        print(__doc__)
        return 2
    mode = modes[0] if modes else "--staged"
    deny_file = ROOT / ".privacy-denylist"
    terms = [t.strip().lower() for t in deny_file.read_text().splitlines() if t.strip() and not t.startswith("#")] if deny_file.is_file() else []
    allow_file = ROOT / ".privacy-allow"
    public = [t.strip().lower() for t in allow_file.read_text().splitlines() if t.strip() and not t.startswith("#")] if allow_file.is_file() else []
    problems: list[str] = []
    if not terms and allow_missing:
        print("note: no .privacy-denylist here, personal-term scan skipped (the local pre-commit hook does it)", file=sys.stderr)
    elif not terms:
        problems.append(".privacy-denylist is missing or empty: personal-term scan is OFF (create it: one term per line)")

    for rel in candidates(mode):
        path = ROOT / rel
        name = path.name
        if name == ".env" or (name.startswith(".env.") and name != ".env.example"):
            problems.append(f"{rel}: env file")
        if path.suffix.lower() in FORBIDDEN_SUFFIXES and rel not in ALLOWED_PDFS:
            problems.append(f"{rel}: forbidden file type {path.suffix}")
        if not path.is_file() or rel in SKIP_CONTENT:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue                      # binary: covered by the suffix rules above
        low = text.lower()
        for phrase in public:                       # same length is not needed: line numbers come from `low` after this
            low = low.replace(phrase, " " * len(phrase))
        for term in terms:
            if term in low:
                line = next(i for i, row in enumerate(low.splitlines(), 1) if term in row)
                problems.append(f"{rel}:{line}: contains denylisted term '{term}'")
        for m in IBAN.finditer(text):
            if m.group()[2:4] != "00":
                line = text[: m.start()].count("\n") + 1
                problems.append(f"{rel}:{line}: IBAN-like value whose check digits are not 00 (real account number?)")

    if problems:
        print("PRIVACY CHECK FAILED:", file=sys.stderr)
        for p in problems:
            print("  " + p, file=sys.stderr)
        return 1
    print(f"privacy check ok ({mode[2:]}, {len(terms)} denylist terms)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
