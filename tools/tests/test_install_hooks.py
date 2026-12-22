"""Tests for the pre-commit hook and its installer."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from tools import install_hooks

TOOLS = Path(__file__).resolve().parents[1]
HOOK_SCRIPT = TOOLS / "hooks" / "pre_commit.py"


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True
    ).stdout


def init_repo(path: Path) -> Path:
    path.mkdir()
    git(path, "init", "-q")
    return path


def run_hook(repo: Path, terms: Path) -> subprocess.CompletedProcess:
    env = {**os.environ, "LEAKCHECK_TERMS_FILE": str(terms)}
    return subprocess.run(
        [sys.executable, str(HOOK_SCRIPT)], cwd=repo, env=env, capture_output=True, text=True
    )


def test_installer_sets_hooks_path(tmp_path):
    repo = init_repo(tmp_path / "r")
    assert install_hooks.main(["--repo", str(repo)]) == 0
    assert git(repo, "config", "core.hooksPath").strip() == "tools/hooks"


def test_installer_rejects_a_non_repository(tmp_path):
    assert install_hooks.main(["--repo", str(tmp_path)]) == 2


def test_hook_wrapper_is_a_posix_shell_script_that_finds_python():
    wrapper = (TOOLS / "hooks" / "pre-commit").read_text(encoding="utf-8")
    assert wrapper.startswith("#!/bin/sh\n")
    for name in ("python3", "python", "py -3"):
        assert name in wrapper
    assert "pre_commit.py" in wrapper
    assert b"\r" not in (TOOLS / "hooks" / "pre-commit").read_bytes()


def test_hook_blocks_a_staged_term(tmp_path):
    repo = init_repo(tmp_path / "r")
    terms = tmp_path / "terms.txt"
    terms.write_text("zzcanary\n", encoding="utf-8")
    (repo / "a.txt").write_text("has zzcanary inside\n", encoding="utf-8")
    git(repo, "add", "a.txt")
    result = run_hook(repo, terms)
    assert result.returncode == 1
    assert "a.txt" in result.stdout


def test_hook_ignores_unstaged_files_and_passes_clean(tmp_path):
    repo = init_repo(tmp_path / "r")
    terms = tmp_path / "terms.txt"
    terms.write_text("zzcanary\n", encoding="utf-8")
    (repo / "ok.txt").write_text("fine\n", encoding="utf-8")
    (repo / "dirty.txt").write_text("zzcanary\n", encoding="utf-8")
    git(repo, "add", "ok.txt")
    assert run_hook(repo, terms).returncode == 0


def test_hook_without_terms_file_warns_but_still_scans(tmp_path):
    repo = init_repo(tmp_path / "r")
    (repo / "a.txt").write_text("fine\n", encoding="utf-8")
    git(repo, "add", "a.txt")
    result = run_hook(repo, tmp_path / "missing.txt")
    assert result.returncode == 0
    assert "terms" in result.stderr
    home = "/Us" + "ers/someone/x"
    (repo / "b.txt").write_text(home + "\n", encoding="utf-8")
    git(repo, "add", "b.txt")
    assert run_hook(repo, tmp_path / "missing.txt").returncode == 1


def test_hook_with_nothing_staged_passes(tmp_path):
    repo = init_repo(tmp_path / "r")
    assert run_hook(repo, tmp_path / "t.txt").returncode == 0


def test_hook_scans_the_staged_blob_not_the_working_copy(tmp_path):
    repo = init_repo(tmp_path / "r")
    terms = tmp_path / "terms.txt"
    terms.write_text("zzcanary\n", encoding="utf-8")
    target = repo / "a.txt"
    target.write_text("has zzcanary inside\n", encoding="utf-8")
    git(repo, "add", "a.txt")
    target.write_text("clean now\n", encoding="utf-8")  # the working copy is clean again
    result = run_hook(repo, terms)
    assert result.returncode == 1
    assert "a.txt" in result.stdout


def test_hook_passes_when_the_staged_blob_is_clean_but_the_working_copy_is_not(tmp_path):
    repo = init_repo(tmp_path / "r")
    terms = tmp_path / "terms.txt"
    terms.write_text("zzcanary\n", encoding="utf-8")
    target = repo / "a.txt"
    target.write_text("clean\n", encoding="utf-8")
    git(repo, "add", "a.txt")
    target.write_text("zzcanary in an unstaged edit\n", encoding="utf-8")
    assert run_hook(repo, terms).returncode == 0


def test_hook_skips_a_staged_submodule_gitlink(tmp_path):
    repo = init_repo(tmp_path / "r")
    terms = tmp_path / "terms.txt"
    terms.write_text("zzcanary\n", encoding="utf-8")
    (repo / "ok.txt").write_text("fine\n", encoding="utf-8")
    git(repo, "add", "ok.txt")
    # A gitlink has no blob in this repository: `git show :sub` would fail on it.
    git(repo, "update-index", "--add", "--cacheinfo",
        "160000,1111111111111111111111111111111111111111,sub")
    assert run_hook(repo, terms).returncode == 0


def test_hook_resolves_a_relative_terms_file_before_changing_directory(tmp_path):
    repo = init_repo(tmp_path / "r")
    (repo / "terms.txt").write_text("zzcanary\n", encoding="utf-8")
    (repo / "a.txt").write_text("has zzcanary inside\n", encoding="utf-8")
    git(repo, "add", "a.txt")
    env = {**os.environ, "LEAKCHECK_TERMS_FILE": "terms.txt"}
    result = subprocess.run(
        [sys.executable, str(HOOK_SCRIPT)], cwd=repo, env=env, capture_output=True, text=True
    )
    assert result.returncode == 1
    assert "a.txt" in result.stdout
