# Contributing

hishob is a personal, privacy-first project; contributions and ideas are welcome.

## The one rule: no real data, ever
Code, tests, docs, screenshots, issues and PRs must only contain **synthetic** data (`python -m hishob demo-data`).
The `scripts/check_privacy.py` guard runs as a local pre-commit hook (`git config core.hooksPath .githooks`) and in CI.

## Setup
```bash
uv sync
uv run pytest
uv run ruff check .
./run_demo.sh            # builds a report from synthetic data
```

## Workflow
1. Pick or open an issue (epic -> story -> task). Stories have acceptance criteria.
2. Branch from `main`: `feature/<issue>-short-name`, `fix/<issue>-...`, `docs/...`, `chore/...`.
3. Commit with [Conventional Commits](https://www.conventionalcommits.org/): `feat:`, `fix:`, `docs:`, `test:`, `refactor:`, `chore:`, `ci:`.
   Use `feat!:` or a `BREAKING CHANGE:` footer for incompatible changes.
4. If the change is visible to a person, add a clickable HTML mockup to `docs/mockups/` (see `docs/mockups/README.md`).
5. Open a PR that says `Closes #<issue>`. CI (privacy guard, lint, tests on Python 3.11 and 3.13) must pass; PRs are squash-merged.
6. Releases are cut from `main` with semantic-version tags (`v0.2.0`).

## How PRs get merged
1. Branch from `main`. Commit; **`git push` runs the local AI review** (see below). Blocking findings stop the push: fix them, push again, the review re-runs.
2. Open a PR with a Conventional Commit title (it becomes the squash commit and drives the changelog). The push already posted the review verdict on the PR if it existed; otherwise run `python3 scripts/review_local.py --comment` once.
3. A bot labels the PR a **two-way door** (easy to undo) or a **one-way door** (hard to undo: schema/migrations, CI and privacy-guard changes, license, Docker/deploy files, breaking changes, major dependency bumps, deleting tests, very large code PRs) and comments why. Rules: `.github/door-rules.json`. The label is information only.
4. **Auto-merge turns on by itself** when the required checks can decide the merge:
   - the owner's PRs, one-way or two-way: when the verdict comment for the PR's *current head commit* says "no blocking findings". A new commit needs a new review. The merge is pinned to that reviewed commit.
   - **except sensitive files**, which the maintainer always merges by hand: `.github/**`, `.githooks/**`, the review and classifier scripts, the privacy guard, migrations, schema or license edits, Docker/deploy files, `release-please-config.json`. The bot comment says "Merge by hand".
   - Dependabot's PRs (no local reviewer): only if they are two-way.
   The PR then squash-merges as soon as the required checks are green: Privacy guard, Lint (ruff), Tests (Python 3.11 and 3.13), Demo report.
5. The label `needs-human-approval` (or `gh pr merge --disable-auto`) holds any PR back. Anyone else's PR and the release PR are merged by the maintainer by hand.

## Local AI review
`.githooks/pre-push` runs `scripts/review_local.py`: a separate headless Claude session (`claude -p`, your normal login, no API key, about $0.10-0.30 per review)
that reads the diff in a throw-away checkout of the pushed commit and returns findings. It gets only Read, Grep and Glob, not your home folder or the real checkout, and no hooks
or project settings from the reviewed commit. It checks privacy, correctness, migrations, tests, workflow security and needless complexity.
- `blocker` / `major` findings stop the push (exit code 3). Fix and push again. `SKIP_AI_REVIEW=1 git push` skips it once, but then no verdict exists and nothing auto-merges.
- A review of a diff over 150k characters, or one that lists no files it checked, is inconclusive: no verdict is posted, so nothing auto-merges.
- If the reviewer cannot run (CLI missing, timeout) the push goes through with a warning, and again nothing auto-merges without a verdict.
- The script, not the agent, posts the verdict comment (`<!-- ai-review-local sha=... -->`), so the agent never has GitHub access. Results are cached per base and commit; `--force` reviews again.

## Releases
Versions follow [SemVer](https://semver.org). `feat:` bumps the minor version (while below 1.0), `fix:` the patch, and a `!` or `BREAKING CHANGE` marks a breaking change.
After each merge to `main`, the **Release** workflow ([release-please](https://github.com/googleapis/release-please)) keeps one release PR open
(`chore(main): release X.Y.Z`) with the version bump and `CHANGELOG.md` built from the merged PR titles.
Merging it creates the `vX.Y.Z` tag and the GitHub Release. The release PR is always merged by the maintainer by hand, never automatically.
The workflow needs the repository setting **Settings > Actions > General > Allow GitHub Actions to create and approve pull requests**.
Because it opens the release PR with the default token, GitHub does not start CI on it by itself; closing and reopening the PR starts the checks.

## Licensing
The project is MIT-licensed today. By contributing you agree your contribution is licensed under the project's license,
and that the maintainer may change the project's license in the future (for example to a copyleft license).
