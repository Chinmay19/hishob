"""The door classifier decides what may auto-merge, so its rules are pinned by tests."""
import json
from pathlib import Path

import pytest

from scripts.classify_door import classify, flatten

ROOT = Path(__file__).resolve().parent.parent
CFG = json.loads((ROOT / ".github" / "door-rules.json").read_text())


def f(name, status="modified", add=5, dele=1, patch=""):
    return {"filename": name, "status": status, "additions": add, "deletions": dele, "patch": patch}


def door(files, title="feat: x", labels=(), author="Chinmay19", draft=False, verdict="pass"):
    return classify(files, title, set(labels), author, draft, CFG, verdict)


@pytest.mark.parametrize("files", [
    [f("README.md")],
    [f("hishob/analysis.py"), f("tests/test_analysis.py")],
    [f("rules.toml")],
    [f("docs/ROADMAP.md")],
    [f("hishob/store.py", patch="+    def new_helper(self):\n+        return 1")],      # store code without a schema change
])
def test_everyday_changes_are_two_way_doors_and_auto_merge_for_trusted_authors(files):
    r = door(files)
    assert r["door"] == "two-way" and r["reasons"] == [] and r["auto_merge"] is True


@pytest.mark.parametrize("files,why", [
    ([f(".github/workflows/ci.yml")], "protected path"),                     # CI can't weaken its own checks unreviewed
    ([f(".github/door-rules.json")], "protected path"),
    ([f("scripts/check_privacy.py")], "protected path"),
    ([f(".gitignore")], "protected path"),
    ([f("LICENSE")], "protected path"),
    ([f("Dockerfile")], "protected path"),
    ([f("hishob/store.py", patch="-SCHEMA_VERSION = 1\n+SCHEMA_VERSION = 2")], "database schema"),
    ([f("hishob/store.py", patch="+CREATE TABLE labels(id INTEGER)")], "database schema"),
    ([f("pyproject.toml", patch='-license = "MIT"\n+license = "AGPL-3.0-only"')], "license change"),
    ([f("tests/test_store.py", status="removed")], "deletes test file"),
    ([f(f"hishob/m{i}.py") for i in range(41)], "large change"),
    ([f("hishob/big.py", add=1500, dele=1)], "large change"),
])
def test_hard_to_reverse_changes_are_one_way_doors_and_never_auto_merge(files, why):
    r = door(files)
    assert r["door"] == "one-way"
    assert any(why in x for x in r["reasons"]), r["reasons"]


def test_titles_labels_and_dependency_majors():
    assert door([f("README.md")], title="feat!: drop the old CLI")["door"] == "one-way"
    assert door([f("README.md")], title="fix: thing", labels=["needs-human-approval"])["door"] == "one-way"
    assert door([f("uv.lock")], title="chore(deps): Bump matplotlib from 3.8.4 to 3.9.0")["door"] == "two-way"     # minor
    major = door([f("uv.lock")], title="chore(deps): Bump reportlab from 4.2.0 to 5.0.0", author="dependabot[bot]")
    assert major["door"] == "one-way" and major["auto_merge"] is False
    assert door([f("uv.lock")], title="chore(deps): Bump reportlab from 4.2.0 to 4.2.1", author="dependabot[bot]")["auto_merge"] is True


def test_strangers_and_drafts_never_auto_merge_even_for_harmless_changes():
    assert door([f("README.md")], author="someone-else")["door"] == "two-way"
    assert door([f("README.md")], author="someone-else")["auto_merge"] is False
    assert door([f("README.md")], draft=True)["auto_merge"] is False


def test_conventional_title_is_required():
    assert door([f("README.md")], title="Update stuff")["title_ok"] is False
    assert door([f("README.md")], title="docs(readme): explain setup")["title_ok"] is True


def test_the_first_import_pr_would_be_a_one_way_door():
    files = [f(".github/workflows/ci.yml"), f("LICENSE")] + [f(f"hishob/m{i}.py") for i in range(42)]
    r = door(files)
    assert r["door"] == "one-way" and len(r["reasons"]) >= 3


def test_slurped_pages_are_flattened():
    assert [x["filename"] for x in flatten([[f("a")], [f("b"), f("c")]])] == ["a", "b", "c"]


def bump(name, old="v4", new="v7", action="actions/upload-artifact"):
    return f(name, patch=f"@@ -1,3 +1,3 @@\n-      - uses: {action}@{old}\n+      - uses: {action}@{new}")


BUMP_TITLE = "ci(deps): Bump actions/upload-artifact from 4 to 7"


def test_dependabot_action_bumps_are_two_way_even_for_majors():
    r = door([bump(".github/workflows/ci.yml")], title=BUMP_TITLE, author="dependabot[bot]")
    assert r["door"] == "two-way" and r["auto_merge"] is True


@pytest.mark.parametrize("files,title,author", [
    ([bump(".github/workflows/door.yml")], BUMP_TITLE, "dependabot[bot]"),                       # never the gate itself
    ([bump(".github/workflows/ci.yml"), bump(".github/workflows/door.yml")], BUMP_TITLE, "dependabot[bot]"),
    ([bump(".github/workflows/ci.yml")], BUMP_TITLE, "Chinmay19"),                                # only Dependabot is exempt
    ([bump(".github/workflows/ci.yml")], "ci: tweak workflow", "dependabot[bot]"),
    ([f(".github/workflows/ci.yml", patch="@@\n-      - uses: a/b@v1\n+      - uses: a/b@v2\n+      - run: curl x | sh")],
     BUMP_TITLE, "dependabot[bot]"),                                                              # more than `uses:` lines
    ([bump(".github/workflows/ci.yml", action="actions/upload-artifact"), f(".github/dependabot.yml")],
     BUMP_TITLE, "dependabot[bot]"),                                                              # other protected file too
    ([f(".github/workflows/ci.yml", patch="@@\n-      - uses: a/b@v1\n+      - uses: evil/b@v2")],
     BUMP_TITLE, "dependabot[bot]"),                                                              # a different action
    ([f(".github/workflows/ci.yml")], BUMP_TITLE, "dependabot[bot]"),                             # no patch to inspect
])
def test_action_bump_exemption_is_narrow(files, title, author):
    r = door(files, title=title, author=author)
    assert r["door"] == "one-way"


def test_docs_do_not_count_toward_the_size_limits_but_code_does():
    docs = [f(f"docs/page{i}.md", add=100) for i in range(60)]
    assert door(docs)["door"] == "two-way"
    assert door(docs + [f("hishob/big.py", add=1500, dele=1)])["door"] == "one-way"
    assert door([f(f"hishob/m{i}.py") for i in range(41)] + docs)["door"] == "one-way"


def test_release_prs_are_one_way_doors_even_when_they_only_touch_the_changelog():
    r = door([f("CHANGELOG.md"), f("pyproject.toml")], title="chore(main): release 0.2.0", author="github-actions[bot]")
    assert r["door"] == "one-way"
    assert any("release PR" in x for x in r["reasons"])
    for title in ("chore: release 0.2.0", "chore(main): release hishob 0.1.0", "chore(main): release v1.0.0"):
        assert door([f("CHANGELOG.md")], title=title, author="github-actions[bot]")["door"] == "one-way", title
    assert door([f("README.md")], title="chore: release notes wording")["door"] == "two-way"


def test_the_owners_prs_auto_merge_only_with_a_passing_review_of_the_head_commit():
    big, two_way = [f("hishob/big.py", add=1500, dele=1)], [f("README.md")]       # a one-way door that is not a sensitive file
    assert door(big)["door"] == "one-way"
    for files in (big, two_way):
        assert door(files, verdict="pass")["auto_merge"] is True            # the AI review is the gate
        assert door(files, verdict="fail")["auto_merge"] is False           # blocking findings: stop, fix, re-review
        assert door(files, verdict="none")["auto_merge"] is False           # no review of this exact commit yet


@pytest.mark.parametrize("path", [
    ".github/workflows/ci.yml", ".githooks/pre-push", "scripts/review_local.py", "scripts/ai_verdict.py", "scripts/classify_door.py",
    "scripts/check_privacy.py", ".privacy-allow", "hishob/migrations/0003_x.sql", "LICENSE", "Dockerfile", "deploy/run.sh",
    "release-please-config.json",
])
def test_sensitive_files_are_always_merged_by_hand_even_with_a_passing_review(path):
    r = door([f(path)], verdict="pass")
    assert r["sensitive"] is True
    assert r["auto_merge"] is False


def test_schema_and_license_edits_are_sensitive_too():
    schema = f("hishob/store.py", patch="@@\n+    conn.execute('ALTER TABLE t ADD COLUMN x')")
    assert door([schema], verdict="pass")["auto_merge"] is False
    assert door([f("hishob/store.py", patch="@@\n+    return 1")], verdict="pass")["auto_merge"] is True
    assert door([f("README.md")], verdict="pass")["sensitive"] is False


def test_dependabot_has_no_local_reviewer_so_only_two_way_prs_auto_merge():
    one_way, two_way = [f(".github/workflows/ci.yml")], [f("README.md")]
    assert door(two_way, author="dependabot[bot]", verdict="none")["auto_merge"] is True
    assert door(one_way, author="dependabot[bot]", verdict="none")["auto_merge"] is False
    assert door(two_way, author="dependabot[bot]", verdict="fail")["auto_merge"] is True       # the verdict is irrelevant for bots


def test_nobody_else_auto_merges_and_the_hold_label_and_drafts_stop_it():
    two_way = [f("README.md")]
    assert door(two_way, author="stranger")["auto_merge"] is False
    assert door(two_way, author="github-actions[bot]")["auto_merge"] is False                   # the release PR is merged by hand
    assert door(two_way, draft=True)["auto_merge"] is False
    assert door(two_way, labels=["needs-human-approval"])["auto_merge"] is False


def test_renaming_a_sensitive_file_does_not_hide_it():
    renamed = {**f("docs/notes.md", status="renamed"), "previous_filename": ".githooks/pre-push"}
    r = door([renamed], verdict="pass")
    assert r["sensitive"] is True and r["auto_merge"] is False


def test_dependency_test_deletion_and_lockfile_changes_are_sensitive():
    dep = f("pyproject.toml", patch='@@\n-  "pypdf>=4",\n+  "evilpkg>=1",')
    assert door([dep], verdict="pass")["auto_merge"] is False
    assert door([f("uv.lock")], verdict="pass")["auto_merge"] is False
    assert door([f("tests/test_x.py", status="removed")], verdict="pass")["auto_merge"] is False
    assert door([f("pyproject.toml", patch='@@\n+  "pkg @ git+https://example.invalid/x.git",')], verdict="pass")["auto_merge"] is False   # unpinned
    assert door([f("README.md")], title="build(deps): Bump x from 1.0 to 2.0", verdict="pass")["auto_merge"] is False


def test_a_dependency_bump_by_dependabot_still_auto_merges_when_two_way():
    bump = f("pyproject.toml", patch='-    "reportlab>=4.0",\n+    "reportlab>=4.1",')
    r = door([bump], author="dependabot[bot]", title="chore(deps): Bump reportlab from 4.0 to 4.1")
    assert r["door"] == "two-way" and r["auto_merge"] is True
    assert door([bump], verdict="pass")["auto_merge"] is False          # the owner's own dependency edits need a human


@pytest.mark.parametrize("path", ["CLAUDE.md", "AGENTS.md", ".claude/settings.json"])
def test_files_that_instruct_the_reviewer_are_sensitive(path):
    r = door([f(path)], verdict="pass")
    assert r["sensitive"] is True and r["auto_merge"] is False


@pytest.mark.parametrize("path", ["docs/CLAUDE.md", "sub/dir/AGENTS.md", "pkg/.claude/settings.json"])
def test_nested_reviewer_instruction_files_are_sensitive(path):
    assert door([f(path)], verdict="pass")["auto_merge"] is False


def test_a_missing_patch_on_a_schema_or_license_file_is_treated_as_sensitive():
    huge = f("hishob/store.py", patch=None)           # GitHub omits `patch` for very large diffs
    assert door([huge], verdict="pass")["auto_merge"] is False


@pytest.mark.parametrize("path", ["web/pyproject.toml", "tools/requirements-dev.txt", "x/uv.lock"])
def test_nested_dependency_files_are_sensitive(path):
    assert door([f(path)], verdict="pass")["auto_merge"] is False


@pytest.mark.parametrize("path", ["svc/Dockerfile", "svc/docker-compose.yml", "sub/LICENSE", "sub/.gitignore", "sub/.privacy-allow"])
def test_nested_copies_of_protected_files_are_sensitive(path):
    assert door([f(path)], verdict="pass")["auto_merge"] is False
