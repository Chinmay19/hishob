"""The pre-commit guard must actually fail on the things it promises to block (runs in a throw-away git repo)."""
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture()
def repo(tmp_path):
    (tmp_path / "scripts").mkdir()
    shutil.copy(ROOT / "scripts" / "check_privacy.py", tmp_path / "scripts")
    (tmp_path / ".privacy-denylist").write_text("secretname\n")
    (tmp_path / ".gitignore").write_text(".privacy-denylist\n")      # as in the real repo
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    return tmp_path


def run(repo):
    return subprocess.run([sys.executable, "scripts/check_privacy.py", "--all"], cwd=repo, capture_output=True, text=True)


def test_clean_repo_passes(repo):
    (repo / "a.py").write_text("print('hello')\n")
    assert run(repo).returncode == 0


@pytest.mark.parametrize("name,content,expect", [
    ("notes.txt", "my friend SecretName paid\n", "denylisted term"),
    ("data.csv", "a,b\n", "forbidden file type"),
    ("export.xlsx", "x", "forbidden file type"),
    ("report.pdf", "x", "forbidden file type"),
    (".env", "ACCOUNT_A=1\n", "env file"),
    ("cfg.txt", "iban " + "NL91" + "ABNA0417164300" + " here\n", "check digits"),   # built at runtime so this file stays clean
])
def test_blocks(repo, name, content, expect):
    (repo / name).write_text(content)
    r = run(repo)
    assert r.returncode == 1 and expect in r.stderr


def test_synthetic_iban_and_example_env_are_allowed(repo):
    (repo / "ok.txt").write_text("NL00ABNA0100000011\n")
    (repo / ".env.example").write_text("ACCOUNT_A=NL00BUNQ2000000031\n")
    assert run(repo).returncode == 0


def test_missing_denylist_fails_locally_but_ci_flag_still_blocks_everything_else(repo):
    (repo / ".privacy-denylist").unlink()                       # CI has no personal denylist (it is never published)
    (repo / "a.py").write_text("print('hello')\n")
    local = run(repo)
    assert local.returncode == 1 and "personal-term scan is OFF" in local.stderr

    def ci():
        return subprocess.run([sys.executable, "scripts/check_privacy.py", "--all", "--allow-missing-denylist"],
                              cwd=repo, capture_output=True, text=True)
    assert ci().returncode == 0
    (repo / "export.csv").write_text("a,b\n")                   # other checks stay on in CI
    assert ci().returncode == 1 and "forbidden file type" in ci().stderr


def test_public_allowlist_masks_only_the_exact_phrases(repo):
    (repo / ".privacy-allow").write_text("# public\ncopyright (c) 2026 secretname\n")
    (repo / "LICENSE").write_text("Copyright (c) 2026 SecretName\n")
    assert run(repo).returncode == 0                           # the exact public phrase is fine
    (repo / "notes.txt").write_text("paid by SecretName on friday\n")
    r = run(repo)
    assert r.returncode == 1 and "notes.txt:1" in r.stderr and "LICENSE" not in r.stderr   # the same word elsewhere is not
    (repo / "notes.txt").write_text("Copyright (c) 2026 SecretName and SecretName again\n")
    assert run(repo).returncode == 1                           # allowance does not cover extra occurrences on the line
