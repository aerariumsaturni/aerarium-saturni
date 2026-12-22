"""Install the repository's git hooks: points core.hooksPath at tools/hooks.

Usage: python -m tools.install_hooks [--repo DIR]
Exit codes: 0 installed, 2 not a git repository.
"""
from __future__ import annotations

import argparse
import os
import stat
import subprocess
import sys
from pathlib import Path

HOOKS_DIR = "tools/hooks"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="install_hooks", description=__doc__.splitlines()[0])
    ap.add_argument("--repo", type=Path, default=Path.cwd())
    ns = ap.parse_args(argv)
    repo = ns.repo.resolve()
    probe = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "--git-dir"], capture_output=True, text=True
    )
    if probe.returncode != 0:
        print(f"install_hooks: {repo} is not a git repository", file=sys.stderr)
        return 2
    subprocess.run(["git", "-C", str(repo), "config", "core.hooksPath", HOOKS_DIR], check=True)
    hook = repo / HOOKS_DIR / "pre-commit"
    if hook.is_file() and os.name != "nt":
        hook.chmod(hook.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    print(f"git hooks installed: core.hooksPath = {HOOKS_DIR}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
