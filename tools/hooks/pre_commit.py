"""Pre-commit step: leak check on the staged files.

Runs `leakcheck --strict` when a terms file exists. Without one (for example a
contributor who does not have the maintainer's private list) it still checks IBANs,
emails, home paths and private hosts, and warns that personal terms were skipped.
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tools import leakcheck  # noqa: E402


GITLINK_MODE = "160000"


def staged_files() -> list[str]:
    """Staged added/changed files, without submodule gitlinks (they have no blob to scan)."""
    out = subprocess.run(
        ["git", "diff", "--cached", "--raw", "--no-abbrev", "--no-renames", "-z", "--diff-filter=ACMR"],
        capture_output=True, check=True,
    ).stdout
    fields = out.decode("utf-8").split("\0")
    files = []
    # Without rename detection, each entry is ":<modes> <shas> <status>" and then the path.
    for meta, path in zip(fields[0::2], fields[1::2]):
        if meta.split()[1] != GITLINK_MODE:
            files.append(path)
    return files


def export_staged(files: list[str], dest: Path) -> list[str]:
    """Write the staged blob of each file under dest, keeping relative paths."""
    written = []
    for rel in files:
        blob = subprocess.run(["git", "show", f":{rel}"], capture_output=True, check=True).stdout
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(blob)
        written.append(rel)
    return written


def main() -> int:
    files = staged_files()
    if not files:
        return 0
    # A relative terms file is relative to the repository: resolve it before the chdir below.
    terms_env = os.environ.get("LEAKCHECK_TERMS_FILE")
    if terms_env:
        os.environ["LEAKCHECK_TERMS_FILE"] = str(Path(terms_env).expanduser().resolve())
    args = ["--strict"] if leakcheck.load_default_terms() is not None else []
    with tempfile.TemporaryDirectory(prefix="leakcheck-staged-") as tmp:
        root = Path(tmp)
        export_staged(files, root)
        # Scan from inside the copy, so findings read as repository paths.
        # Windows cannot delete a directory that is the current one, so go back
        # before the temporary copy is removed.
        origin = os.getcwd()
        os.chdir(root)
        try:
            return leakcheck.main(args + [f"./{rel}" for rel in files])
        finally:
            os.chdir(origin)


if __name__ == "__main__":
    sys.exit(main())
