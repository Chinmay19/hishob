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
2. The required checks must pass: Privacy guard, Lint (ruff), Tests (Python 3.11 and 3.13), Demo report.
3. Squash-merge it. There is no separate approval step; `main` is protected only by those checks, and a PR is required.

## Releases
Versions follow [SemVer](https://semver.org). `feat:` bumps the minor version (while below 1.0), `fix:` the patch, and a `!` or `BREAKING CHANGE` marks a breaking change.
After each merge to `main`, the **Release** workflow ([release-please](https://github.com/googleapis/release-please)) keeps one release PR open
(`chore(main): release X.Y.Z`) with the version bump and `CHANGELOG.md` built from the merged PR titles.
Merging it creates the `vX.Y.Z` tag and the GitHub Release. Releases are always merged by the maintainer, never automatically.
The workflow needs the repository setting **Settings > Actions > General > Allow GitHub Actions to create and approve pull requests**.
Because it opens the release PR with the default token, GitHub does not start CI on it by itself; closing and reopening the PR starts the checks.

## Licensing
The project is MIT-licensed today. By contributing you agree your contribution is licensed under the project's license,
and that the maintainer may change the project's license in the future (for example to a copyleft license).
