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

## Two-way and one-way doors (how PRs get merged)
Every PR is classified automatically by the **Door gate** workflow (`.github/workflows/door.yml`, rules in `.github/door-rules.json`):

| | Two-way door | One-way door |
|---|---|---|
| Meaning | easy to undo; little harm if it goes wrong | hard or costly to undo |
| Examples | features, fixes, docs, tests, category rules, minor dependency bumps | database schema changes, CI/workflow or privacy-guard changes, license, Docker/deploy files, breaking changes (`feat!:`), major dependency bumps, deleting tests, very large code PRs |
| Merge | **auto-merges (squash) as soon as all required checks pass** | **waits for a human**: the `one-way-door` environment must be approved in the GitHub Actions UI |
| Who | PRs from the owner and Dependabot only; strangers' PRs always need a human | anyone's PR |

- Exceptions: Dependabot bumps of GitHub Actions versions (only `uses:` lines, never `door.yml`) are two-way even for majors; docs and markdown do not count toward the size limits.
- One-way PRs get a bot comment with the reasons and a direct link to the approval page. Approve under **Review deployments** on that run; a PR review approval does not count.
- Add the label `needs-human-approval` to force a PR into the one-way category.
- The classification is recomputed on every push; the labels `door:one-way` / `door:two-way` are set by the bot, do not edit them by hand.
- The workflow runs from the `main` branch (a PR cannot change its own classification) and never executes PR code.
- The PR title must be a Conventional Commit, because it becomes the squash commit and drives release notes.
- Required checks on `main`: Privacy guard, Lint, Tests (3.11, 3.13), Door gate.

## Releases
Versions follow [SemVer](https://semver.org). `feat:` bumps the minor version (while below 1.0), `fix:` the patch, and a `!` or `BREAKING CHANGE` marks a breaking change.
After each merge to `main`, the **Release** workflow ([release-please](https://github.com/googleapis/release-please)) keeps one release PR open
(`chore(main): release X.Y.Z`) with the version bump and `CHANGELOG.md` built from the merged PR titles.
Merging it creates the `vX.Y.Z` tag and the GitHub Release. A release PR is always a one-way door: it needs the maintainer's approval like any other.
The workflow needs the repository setting **Settings > Actions > General > Allow GitHub Actions to create and approve pull requests**.
Because it opens the release PR with the default token, GitHub does not start CI on it by itself; closing and reopening the PR starts the checks.

## Licensing
The project is MIT-licensed today. By contributing you agree your contribution is licensed under the project's license,
and that the maintainer may change the project's license in the future (for example to a copyleft license).
