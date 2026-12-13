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
4. Open a PR that says `Closes #<issue>`. CI (privacy guard, lint, tests on Python 3.11 and 3.13) must pass; PRs are squash-merged.
5. Releases are cut from `main` with semantic-version tags (`v0.2.0`).

## How PRs get merged
1. Branch from `main`, open a PR with a Conventional Commit title (it becomes the squash commit and drives the changelog).
2. A bot labels the PR and comments whether it is a **two-way door** (easy to undo) or a **one-way door** (hard to undo: schema/migrations, CI and privacy-guard changes, license, Docker/deploy files, breaking changes, major dependency bumps, deleting tests, very large code PRs) and why. Rules: `.github/door-rules.json`.
3. **Two-way** PRs from the owner and Dependabot **auto-merge (squash) as soon as the required checks are green**: Privacy guard, Lint (ruff), Tests (Python 3.11 and 3.13), Demo report. Add the label `needs-human-approval` (or run `gh pr merge --disable-auto`) to hold one back.
4. **One-way** PRs never auto-merge: they wait until the maintainer merges them by hand, which is the approval. So do anyone else's PR and the release PR.

## AI review
Every PR from the owner (not Dependabot or the release bot) gets an independent review from the **AI review** workflow: a fresh Claude session with
read-only tools and none of the author's context. It checks, in order, privacy (real personal data), correctness, migrations, tests, workflow security and
needless complexity, then posts one comment with findings. It fails the required check **AI review** only for `blocker` or `major` findings; minor
findings and nits are advisory. It needs the repository secret `ANTHROPIC_API_KEY`. Fix the finding and push, and the review re-runs.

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
