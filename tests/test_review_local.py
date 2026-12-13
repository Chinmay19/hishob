"""The local AI reviewer: everything around the model (worktree, cache, exit codes, fail-open) is tested with a fake runner."""
import json
import os
import subprocess
from pathlib import Path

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
    r = {"summary": "Looks fine.", "findings": [], "files_read": ["a.py"]}
    r.update(over)
    return r


def test_clean_review_passes_and_runs_in_a_throwaway_checkout_of_the_head_commit(repo):
    root, base, head = repo
    seen = {}

    def runner(work, prompt, **kw):
        seen["files"] = sorted(p.name for p in work.iterdir() if p.name != ".git")
        seen["head"] = sh(work, "rev-parse", "HEAD")
        seen["work"] = work
        seen["prompt"] = prompt
        return ok()
    lines = []
    assert rl.review(head, base, root, runner=runner, out=lines.append) == 0
    assert seen["files"] == ["a.py"] and seen["head"] == head
    assert head[:10] in seen["prompt"] and base[:10] in seen["prompt"] and "-x = 1" in seen["prompt"]
    assert not seen["work"].exists()                                   # checkout removed afterwards
    assert sh(root, "worktree", "list").count("\n") == 0                            # and unregistered
    assert any("ok." in ln for ln in lines)


def test_blocker_or_major_findings_block_but_minor_ones_do_not(repo):
    root, base, head = repo
    finding = {"severity": "major", "file": "a.py", "line": 1, "issue": "Wrong value.", "suggestion": "Use 1."}
    lines = []
    assert rl.review(head, base, root, runner=lambda w, p, **k: ok(findings=[finding]), out=lines.append) == rl.EXIT_BLOCKING
    text = "\n".join(lines)
    assert "[major] a.py:1: Wrong value. -> Use 1." in text and "SKIP_AI_REVIEW=1" in text
    minor = {"severity": "nit", "file": "a.py", "issue": "taste"}
    assert rl.review(head, base, root, force=True, runner=lambda w, p, **k: ok(findings=[minor]), out=lambda s: None) == 0


def test_the_result_is_cached_per_commit_and_force_reviews_again(repo):
    root, base, head = repo
    calls = []

    def runner(work, prompt, **kw):
        calls.append(1)
        return ok()
    rl.review(head, base, root, runner=runner, out=lambda s: None)
    rl.review(head, base, root, runner=runner, out=lambda s: None)
    assert len(calls) == 1                                             # second push of the same commit is free
    rl.review(head, base, root, force=True, runner=runner, out=lambda s: None)
    assert len(calls) == 2


def test_a_cached_blocking_result_keeps_blocking(repo):
    root, base, head = repo
    rl.review(head, base, root, runner=lambda w, p, **k: ok(summary="bad", findings=[{"severity": "blocker", "file": "a.py", "issue": "leak"}]), out=lambda s: None)
    assert rl.review(head, base, root, runner=lambda w, p, **k: pytest.fail("must not run"), out=lambda s: None) == rl.EXIT_BLOCKING


def test_when_the_reviewer_cannot_run_the_push_is_not_blocked(repo):
    root, base, head = repo

    def broken(work, prompt, **kw):
        raise rl.ReviewUnavailable("timeout")
    lines = []
    assert rl.review(head, base, root, runner=broken, out=lines.append) == 0
    assert any("SKIPPED" in ln and "timeout" in ln for ln in lines)
    assert not list((root / ".git" / "ai-review").glob("*.json"))        # a failed run is not cached
    assert sh(root, "worktree", "list").count("\n") == 0                 # checkout cleaned up even on failure


def test_nothing_to_review_when_head_equals_base(repo):
    root, base, head = repo
    assert rl.review(base, base, root, runner=lambda w, p, **k: pytest.fail("must not run"), out=lambda s: None) == 0


def test_default_base_is_the_merge_base_with_main(repo):
    root, base, head = repo
    assert rl.default_base(root, head) == base


def test_report_lists_the_worst_findings_first():
    r = ok(findings=[
        {"severity": "nit", "file": "z.py", "issue": "n"}, {"severity": "blocker", "file": "a.py", "line": 3, "issue": "b"},
        {"severity": "minor", "file": "m.py", "issue": "m"}])
    text = rl.format_report(r, "abcdef1234567")
    assert text.index("[blocker]") < text.index("[minor]") < text.index("[nit]")
    assert "AI review of abcdef1234: BLOCKING" in text


def test_the_reviewer_may_only_read_and_cannot_reach_home_or_the_real_checkout(tmp_path):
    assert set(rl.ALLOWED_TOOLS.split(",")) == {"Read", "Grep", "Glob"}   # no Bash (git --output / --no-index), Write or Edit
    json.dumps(rl.SCHEMA)                                                # the schema is valid JSON
    rules = rl.deny_rules(tmp_path / "repo")
    for tool in ("Read", "Grep", "Glob"):
        assert f"{tool}(~/**)" in rules
        assert f"{tool}(//{str((tmp_path / 'repo').resolve()).lstrip('/')}/**)" in rules


def test_the_claude_command_is_locked_down(tmp_path, monkeypatch):
    seen = {}

    class P:
        stdout = json.dumps({"structured_output": {"summary": "s", "findings": []}, "total_cost_usd": 0.1})
        stderr = ""
        returncode = 0

    def fake_run(cmd, **kw):
        seen["cmd"], seen["kw"] = cmd, kw
        return P()
    monkeypatch.setattr(rl.shutil, "which", lambda name: "/bin/claude")
    monkeypatch.setattr(rl.subprocess, "run", fake_run)
    rl.run_claude(tmp_path, "the prompt", deny=["Read(~/**)"])
    cmd = seen["cmd"]
    flag = lambda name: cmd[cmd.index(name) + 1]                                # noqa: E731
    assert flag("--tools") == "Read,Grep,Glob"                                  # the whole built-in tool set, not just a pre-approval
    assert "--strict-mcp-config" in cmd and "--mcp-config" not in cmd           # no MCP servers at all
    assert flag("--permission-mode") == "dontAsk" and flag("--setting-sources") == "user"
    denied = cmd[cmd.index("--disallowedTools") + 1:]
    assert set(rl.NEVER_TOOLS) <= set(denied) and "Read(~/**)" in denied and {"Bash", "Write", "Edit"} <= set(denied)
    assert seen["kw"]["input"] == "the prompt" and "the prompt" not in cmd      # prompt via stdin, not argv


def test_a_cache_that_cannot_be_written_does_not_lose_a_blocking_result(repo, monkeypatch):
    root, base, head = repo
    blocker = ok(findings=[{"severity": "blocker", "file": "a.py", "issue": "b"}])
    real_write = Path.write_text

    def failing_write(self, *a, **k):
        if "ai-review" in str(self):
            raise OSError("read-only")
        return real_write(self, *a, **k)
    monkeypatch.setattr(Path, "write_text", failing_write)
    lines = []
    assert rl.review(head, base, root, runner=lambda w, p, **k: blocker, out=lines.append) == rl.EXIT_BLOCKING
    assert any("could not cache" in ln for ln in lines)


def test_the_pre_push_hook_blocks_only_on_exit_code_3():
    hook = (Path(__file__).parent.parent / ".githooks" / "pre-push").read_text()
    assert "-eq 3" in hook and "command -v python3" in hook and "|| exit 1" not in hook


def test_blocking_is_decided_from_the_findings_not_the_models_flag(repo):
    root, base, head = repo
    nit_only = ok(findings=[{"severity": "nit", "file": "a.py", "issue": "n"}])
    nit_only["blocking"] = True                                           # the model lies or is confused
    assert rl.review(head, base, root, runner=lambda w, p, **k: nit_only, out=lambda s: None) == 0
    blocker = ok(findings=[{"severity": "blocker", "file": "a.py", "issue": "b"}])
    blocker["blocking"] = False
    assert rl.review(head, base, root, force=True, runner=lambda w, p, **k: blocker, out=lambda s: None) == rl.EXIT_BLOCKING


def test_the_cache_is_keyed_by_base_and_head(repo):
    root, base, head = repo
    sh(root, "checkout", "-q", "main")
    (root / "b.py").write_text("y = 1\n")
    sh(root, "add", "-A")
    sh(root, "commit", "-q", "-m", "main moved")
    new_base = sh(root, "rev-parse", "HEAD")
    calls = []

    def runner(work, prompt, **kw):
        calls.append(prompt)
        return ok()
    rl.review(head, base, root, runner=runner, out=lambda s: None)
    rl.review(head, new_base, root, runner=runner, out=lambda s: None)     # same commit, different base: reviewed again
    assert len(calls) == 2


def test_git_trouble_and_a_corrupt_cache_never_block_a_push(repo):
    root, base, head = repo
    lines = []
    assert rl.review(head, "0" * 40, root, runner=lambda w, p, **k: ok(), out=lines.append) == 0     # invalid base
    assert any("SKIPPED" in ln for ln in lines)
    cache = root / ".git" / "ai-review"
    cache.mkdir(exist_ok=True)
    (cache / f"{base[:12]}-{head}.json").write_text("{not json")
    calls = []
    assert rl.review(head, base, root, runner=lambda w, p, **k: calls.append(1) or ok(), out=lambda s: None) == 0
    assert calls == [1]                                                    # the broken entry was discarded and the review re-run


def test_the_prompt_contains_the_diff_and_marks_truncation():
    prompt = rl.build_prompt("b" * 40, "h" * 40, diff="+new line\n", log="abc1 change")
    assert "+new line" in prompt and "abc1 change" in prompt and "truncated" not in prompt
    big = rl.build_prompt("b" * 40, "h" * 40, diff="x" * (rl.MAX_DIFF_CHARS + 5))
    assert "truncated" in big


def test_skip_env_var_skips(monkeypatch, capsys):
    monkeypatch.setenv("SKIP_AI_REVIEW", "1")
    assert rl.main([]) == 0 and "skipped" in capsys.readouterr().out


def test_a_malformed_result_or_odd_bytes_never_crash_or_block(repo, tmp_path, monkeypatch):
    root, base, head = repo
    bad = {"summary": "s", "findings": [{"severity": "catastrophic", "file": "a.py", "issue": "x"}]}

    class P:
        stdout = json.dumps({"structured_output": bad})
        stderr = ""
        returncode = 0
    monkeypatch.setattr(rl.shutil, "which", lambda n: "/bin/claude")
    monkeypatch.setattr(rl.subprocess, "run", lambda *a, **k: P())
    with pytest.raises(rl.ReviewUnavailable, match="malformed"):
        rl.run_claude(tmp_path, "p")
    monkeypatch.undo()

    def explode(work, prompt, **kw):
        raise UnicodeDecodeError("utf-8", b"\xff", 0, 1, "bad byte")
    lines = []
    assert rl.review(head, base, root, runner=explode, out=lines.append) == 0
    assert any("SKIPPED (UnicodeDecodeError)" in ln for ln in lines)


def test_main_fails_open_outside_a_git_repository(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("SKIP_AI_REVIEW", raising=False)
    assert rl.main([]) == 0 and "SKIPPED" in capsys.readouterr().out


def test_non_utf8_bytes_in_a_diff_do_not_break_the_git_helper(repo):
    root, base, head = repo
    (root / "latin.txt").write_bytes("caf\xe9\n".encode("latin-1"))
    sh(root, "add", "-A")
    sh(root, "commit", "-q", "-m", "latin-1 file")
    assert "caf" in rl.git("diff", f"{base}...HEAD", cwd=root)


def test_a_hook_shipped_in_the_reviewed_commit_never_runs(repo):
    root, base, head = repo
    hooks = root / ".githooks"
    hooks.mkdir()
    marker = root.parent / "hook-ran"
    hook = hooks / "post-checkout"
    hook.write_text(f"#!/bin/sh\ntouch {marker}\n")
    hook.chmod(0o755)
    sh(root, "add", "-A")
    sh(root, "commit", "-q", "-m", "ships a hook")
    sh(root, "config", "core.hooksPath", ".githooks")              # the same setting this repo uses
    new_head = sh(root, "rev-parse", "HEAD")
    assert rl.review(new_head, base, root, runner=lambda w, p, **k: ok(), out=lambda s: None) == 0
    assert not marker.exists()


def test_the_pre_push_hook_really_blocks_only_on_exit_code_3(tmp_path):
    hook = Path(__file__).parent.parent / ".githooks" / "pre-push"
    root = tmp_path / "r"
    (root / "scripts").mkdir(parents=True)
    sh(root, "init", "-q")
    stdin = "refs/heads/feature " + "a" * 40 + " refs/heads/feature " + "0" * 40 + "\n"
    for code, pushes in [(0, True), (1, True), (3, False)]:
        (root / "scripts" / "review_local.py").write_text(f"import sys; sys.exit({code})\n")
        r = subprocess.run(["bash", str(hook)], cwd=root, input=stdin, text=True, capture_output=True,
                           env={**os.environ, "SKIP_AI_REVIEW": ""})
        assert (r.returncode == 0) is pushes, (code, r.returncode, r.stderr)


def test_the_reviewer_is_told_to_be_terse_and_the_schema_enforces_it():
    prompt = rl.build_prompt("b" * 40, "h" * 40)
    assert "TERSE" in prompt and "at most 5 findings" in prompt and "no nits" in prompt
    props = rl.SCHEMA["properties"]
    assert props["findings"]["maxItems"] == 5 and props["summary"]["maxLength"] <= 160
    item = props["findings"]["items"]["properties"]
    assert item["issue"]["maxLength"] <= 160 and "nit" not in item["severity"]["enum"]


def test_the_report_and_the_pr_comment_are_compact():
    r = {"summary": "One bug.", "findings": [{"severity": "major", "file": "a.py", "line": 3, "issue": "Off by one.", "suggestion": "Use <="},
                                              {"severity": "minor", "file": "b.py", "issue": "Odd name."}]}
    assert rl.format_report(r, "h" * 40).count("\n") == 2                      # one header line + one line per finding
    comment = rl.render_comment(r, "h" * 40)
    assert comment.count("\n") == 3 and len(comment) < 400


def test_truncated_or_unsubstantiated_reviews_are_not_conclusive():
    base = {"summary": "ok", "findings": [], "files_read": ["a.py"]}
    assert rl.conclusive(base)
    assert not rl.conclusive({**base, "_truncated": True})
    assert not rl.conclusive({**base, "files_read": []})
    assert not rl.conclusive({"summary": "ok", "findings": []})
    assert not rl.conclusive({**base, "files_read": [""]})
    assert "files_read" in rl.SCHEMA["required"]


def test_main_posts_no_verdict_for_an_inconclusive_review(monkeypatch, capsys):
    posted = []
    monkeypatch.setattr(rl, "review_with_result", lambda *a, **k: (0, {"summary": "ok", "findings": [], "files_read": [], "_truncated": False}))
    monkeypatch.setattr(rl, "post_to_pr", lambda *a, **k: posted.append(1))
    monkeypatch.setattr(rl, "default_base", lambda *a, **k: "b" * 40)
    monkeypatch.setattr(rl, "git", lambda *a, **k: "x" * 40)
    assert rl.main(["--comment", "--branch", "feat"]) == 0
    assert posted == []
    assert "inconclusive" in capsys.readouterr().out
