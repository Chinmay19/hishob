"""The local AI reviewer: everything around the model (worktree, cache, exit codes, fail-open) is tested with a fake runner."""
import json
import os
import subprocess

import pytest

from scripts import review_local as rl


def sh(cwd, *args):
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"}
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True, env=env).stdout.strip()


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    sh(root, "init", "-q", "-b", "main")
    sh(root, "config", "core.hooksPath", "/dev/null")
    (root / "a.py").write_text("x = 1\n")
    sh(root, "add", "-A")
    sh(root, "commit", "-q", "-m", "base")
    base = sh(root, "rev-parse", "HEAD")
    sh(root, "checkout", "-q", "-b", "feature")
    (root / "a.py").write_text("x = 2\n")
    sh(root, "commit", "-q", "-am", "change")
    return root, base, sh(root, "rev-parse", "HEAD")


def ok(**over):
    r = {"blocking": False, "summary": "Looks fine.", "findings": []}
    r.update(over)
    return r


def test_clean_review_passes_and_runs_in_a_throwaway_checkout_of_the_head_commit(repo):
    root, base, head = repo
    seen = {}

    def runner(work, prompt):
        seen["files"] = sorted(p.name for p in work.iterdir() if p.name != ".git")
        seen["head"] = sh(work, "rev-parse", "HEAD")
        seen["work"] = work
        seen["prompt"] = prompt
        return ok()
    lines = []
    assert rl.review(head, base, root, runner=runner, out=lines.append) == 0
    assert seen["files"] == ["a.py"] and seen["head"] == head
    assert head[:10] in seen["prompt"] and base in seen["prompt"]
    assert not seen["work"].exists()                                   # checkout removed afterwards
    assert "worktree" not in sh(root, "worktree", "list").replace(str(root), "")   # and unregistered
    assert any("no blocking findings" in ln for ln in lines)


def test_blocker_or_major_findings_block_but_minor_ones_do_not(repo):
    root, base, head = repo
    finding = {"severity": "major", "file": "a.py", "line": 1, "issue": "Wrong value.", "suggestion": "Use 1."}
    lines = []
    assert rl.review(head, base, root, runner=lambda w, p: ok(blocking=True, findings=[finding]), out=lines.append) == 1
    text = "\n".join(lines)
    assert "[major] a.py:1: Wrong value." in text and "-> Use 1." in text and "SKIP_AI_REVIEW=1" in text
    minor = {"severity": "nit", "file": "a.py", "issue": "taste"}
    assert rl.review(head, base, root, force=True, runner=lambda w, p: ok(findings=[minor]), out=lambda s: None) == 0


def test_the_result_is_cached_per_commit_and_force_reviews_again(repo):
    root, base, head = repo
    calls = []

    def runner(work, prompt):
        calls.append(1)
        return ok()
    rl.review(head, base, root, runner=runner, out=lambda s: None)
    rl.review(head, base, root, runner=runner, out=lambda s: None)
    assert len(calls) == 1                                             # second push of the same commit is free
    rl.review(head, base, root, force=True, runner=runner, out=lambda s: None)
    assert len(calls) == 2


def test_a_cached_blocking_result_keeps_blocking(repo):
    root, base, head = repo
    rl.review(head, base, root, runner=lambda w, p: ok(blocking=True, summary="bad"), out=lambda s: None)
    assert rl.review(head, base, root, runner=lambda w, p: pytest.fail("must not run"), out=lambda s: None) == 1


def test_when_the_reviewer_cannot_run_the_push_is_not_blocked(repo):
    root, base, head = repo

    def broken(work, prompt):
        raise rl.ReviewUnavailable("timeout")
    lines = []
    assert rl.review(head, base, root, runner=broken, out=lines.append) == 0
    assert any("SKIPPED" in ln and "timeout" in ln for ln in lines)
    assert not (root / ".git" / "ai-review" / f"{head}.json").exists()   # a failed run is not cached
    assert sh(root, "worktree", "list").count("\n") == 0                 # checkout cleaned up even on failure


def test_nothing_to_review_when_head_equals_base(repo):
    root, base, head = repo
    assert rl.review(base, base, root, runner=lambda w, p: pytest.fail("must not run"), out=lambda s: None) == 0


def test_default_base_is_the_merge_base_with_main(repo):
    root, base, head = repo
    assert rl.default_base(root, head) == base


def test_report_lists_the_worst_findings_first():
    r = ok(blocking=True, findings=[
        {"severity": "nit", "file": "z.py", "issue": "n"}, {"severity": "blocker", "file": "a.py", "line": 3, "issue": "b"},
        {"severity": "minor", "file": "m.py", "issue": "m"}])
    text = rl.format_report(r, "abcdef1234567")
    assert text.index("[blocker]") < text.index("[minor]") < text.index("[nit]")
    assert "AI review of abcdef1234: BLOCKING FINDINGS" in text


def test_the_reviewer_may_only_read():
    tools = rl.ALLOWED_TOOLS.split(",")
    assert not {"Write", "Edit", "Bash"} & set(tools)                    # no bare Bash, Write or Edit
    assert all(t.startswith("Bash(git ") for t in tools if t.startswith("Bash"))
    json.dumps(rl.SCHEMA)                                                # the schema is valid JSON


def test_skip_env_var_skips(monkeypatch, capsys):
    monkeypatch.setenv("SKIP_AI_REVIEW", "1")
    assert rl.main([]) == 0 and "skipped" in capsys.readouterr().out
