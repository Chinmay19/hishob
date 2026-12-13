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

## Licensing
The project is MIT-licensed today. By contributing you agree your contribution is licensed under the project's license,
and that the maintainer may change the project's license in the future (for example to a copyleft license).
