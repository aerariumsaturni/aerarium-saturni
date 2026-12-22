"""Publish gate: the checks a tree must pass before it goes public.

Usage: python -m tools.publish_check [ROOT] [--only a,b,c,c2,d]
Exit codes: 0 every check passed, 1 at least one failed.

  (a) leakcheck --strict (needs the private terms file, see CONTRIBUTING.md)
  (b) core/tests/test_portability.py and core/tests/test_docs.py
  (c) user docs have no OS-specific commands and no absolute home paths. The hosting guides
      (docs/<lang>/hosting/) are about one kind of host, so they may use its commands (`sudo`,
      `apt`, `systemctl`); the home-path rule still applies to them.
  (c2) files other than tests name no runbook, job folder, mount point or name prefix of one
      particular host. The X-Vault-Token header and the vault.* storage keys are not flagged.
  (d) no Italian-only text in the web UI and in the report package.
"""
from __future__ import annotations

import argparse
import ast
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

from tools import leakcheck

# "brew " and "apt " count only as commands (followed by a verb), so prose like "an apt
# choice" is not flagged.
DOC_COMMANDS = re.compile(
    r"\b(?:systemctl|launchctl|sudo)\b"
    r"|\b(?:brew|apt|apt-get) +(?:install|update|upgrade|remove|tap|search|list|get|services)\b"
)
ITALIAN_WORDS = re.compile(
    r"\b(?:il|la|di|che|non|per|sono|conti|spese|mese)\b", re.IGNORECASE
)
ITALIAN_MIN_HITS = 2
ITALIAN_AREAS = ("web/app", "web/components", "report")
WEB_SUFFIXES = {".ts", ".tsx", ".js", ".jsx", ".mjs"}
SKIP_PARTS = {"node_modules", ".next", "__pycache__", ".pytest_cache", ".venv", "venv"}


@dataclass
class Result:
    key: str
    title: str
    ok: bool
    detail: str = ""
    counts: dict[str, int] = field(default_factory=dict)


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def check_leakcheck(root: Path) -> Result:
    title = "leakcheck --strict"
    terms = leakcheck.load_default_terms()
    if terms is None:
        return Result("a", title, False, "terms file not found (required with --strict)")
    findings = leakcheck.scan_paths([root], terms, list(leakcheck.DEFAULT_BINARY_OK))
    for f in findings[:20]:
        print(f"  {f.path}:{f.line}: {f.kind}: {leakcheck._mask(f.token)}")
    return Result("a", title, not findings, counts={"findings": len(findings)})


def check_pytest(root: Path) -> Result:
    title = "portability and docs tests"
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "core/tests/test_portability.py",
         "core/tests/test_docs.py"],
        cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    summary = (proc.stdout.strip().splitlines() or [""])[-1]
    counts = {k: int(n) for n, k in re.findall(r"(\d+) (passed|failed|skipped|error)", summary)}
    return Result("b", title, proc.returncode == 0, summary, counts)


def _doc_files(root: Path) -> list[Path]:
    files = sorted(root.glob("README*"))
    for lang in ("en", "it"):
        base = root / "docs" / lang
        if base.is_dir():
            files += sorted(p for p in base.rglob("*") if p.suffix in {".md", ".txt"})
    return [p for p in files if p.is_file()]


def check_docs_portable(root: Path) -> Result:
    title = "user docs free of OS-specific commands and home paths"
    findings = 0
    for path in _doc_files(root):
        rules = ((leakcheck.HOME_PATH,) if "hosting" in path.relative_to(root).parts
                 else (DOC_COMMANDS, leakcheck.HOME_PATH))
        for n, line in enumerate(_read(path).splitlines(), start=1):
            for rx in rules:
                for m in rx.finditer(line):
                    findings += 1
                    print(f"  {path.relative_to(root).as_posix()}:{n}: {m.group(0).strip()}")
    return Result("c", title, findings == 0, counts={"findings": findings})


# Written with character classes so this file does not match its own rule. "vault" followed by a
# dash is a name prefix (containers, units, paths); the `x-vault-token` header is a behaviour
# identifier that installed clients send, so a preceding "x-" exempts it.
HOST_REFERENCES = re.compile(
    r"runbooks[/]|jobs[/]linux|[/]mnt[/]|(?<![xX]-)vault[-]", re.IGNORECASE
)


def _is_test_file(rel: Path) -> bool:
    name = rel.name
    return ("tests" in rel.parts or name.startswith(("test_", "conftest"))
            or ".test." in name or ".spec." in name)


def check_host_references(root: Path) -> Result:
    title = "files free of host-specific references"
    findings = 0
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root)
        if SKIP_PARTS & set(rel.parts) or ".git" in rel.parts or not path.is_file():
            continue
        if _is_test_file(rel):
            continue
        data = path.read_bytes()
        if b"\x00" in data[:8192]:
            continue
        for n, line in enumerate(data.decode("utf-8", errors="replace").splitlines(), start=1):
            for m in HOST_REFERENCES.finditer(line):
                findings += 1
                print(f"  {rel.as_posix()}:{n}: {m.group(0)}")
    return Result("c2", title, findings == 0, counts={"findings": findings})


_BLOCK_COMMENT = re.compile(r"/\*.*?\*/", re.S)
_LINE_COMMENT = re.compile(r"(?<![:\"'`\\])//[^\n]*")
_JS_STRING = re.compile(r"\"(?:[^\"\\\n]|\\.)*\"|'(?:[^'\\\n]|\\.)*'|`(?:[^`\\]|\\.)*`")
_JSX_TEXT = re.compile(r">([^<>{}=]+)<")


def _italian(text: str) -> bool:
    return len(ITALIAN_WORDS.findall(text)) >= ITALIAN_MIN_HITS


_MODULE_SPECIFIER = re.compile(r"""\bfrom\s+(["'])[^"'\n]+\1|\bimport\(\s*(["'])[^"'\n]+\2\s*\)""")


def _without_interpolations(literal: str) -> str:
    """A template literal with its `${...}` blocks removed (braces may nest)."""
    out, depth, i = [], 0, 0
    while i < len(literal):
        if literal.startswith("${", i):
            depth, i = depth + 1, i + 2
        elif depth and literal[i] == "{":
            depth, i = depth + 1, i + 1
        elif depth and literal[i] == "}":
            depth, i = depth - 1, i + 1
        else:
            if not depth:
                out.append(literal[i])
            i += 1
    return "".join(out)


def _path_like(literal: str) -> bool:
    """A URL path or an import alias ("/spese?month=...", "@/components/x"): a name that has to
    stay as it is, not a text."""
    inner = _without_interpolations(literal[1:-1])
    return re.fullmatch(r"(?:@/|/)\S*", inner) is not None


def _web_literals(source: str) -> list[str]:
    source = _LINE_COMMENT.sub("", _BLOCK_COMMENT.sub("", source))
    source = _MODULE_SPECIFIER.sub("", source)
    strings = [m.group(0) for m in _JS_STRING.finditer(source)]
    return [s for s in strings if not _path_like(s)] + _JSX_TEXT.findall(source)


def _python_literals(source: str) -> list[str]:
    tree = ast.parse(source)
    docstrings: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            first = node.body[0] if node.body else None
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                docstrings.add(id(first.value))
    return [
        n.value for n in ast.walk(tree)
        if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docstrings
    ]


def check_italian_text(root: Path) -> Result:
    title = "Italian-only text in the web UI and the report"
    counts = {area: 0 for area in ITALIAN_AREAS}
    for area in ITALIAN_AREAS:
        base = root / area
        if not base.is_dir():
            continue
        if area == "report":
            files = sorted(base.glob("*.py"))
        else:
            files = sorted(p for p in base.rglob("*")
                           if p.suffix in WEB_SUFFIXES and not SKIP_PARTS & set(p.parts))
        for path in files:
            try:
                literals = (_python_literals(_read(path)) if path.suffix == ".py"
                            else _web_literals(_read(path)))
            except SyntaxError:
                continue
            counts[area] += sum(1 for s in literals if _italian(s))
    total = sum(counts.values())
    return Result("d", title, total == 0, f"{total} Italian text(s)", counts)


CHECKS = {
    "a": check_leakcheck,
    "b": check_pytest,
    "c": check_docs_portable,
    "c2": check_host_references,
    "d": check_italian_text,
}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="publish_check", description=__doc__.splitlines()[0])
    ap.add_argument("root", nargs="?", type=Path, default=Path("."))
    ap.add_argument("--only", default="", help="comma-separated checks to run, e.g. a,c")
    ns = ap.parse_args(argv)
    root = ns.root.resolve()
    if not root.is_dir():
        print(f"publish_check: no such directory: {root}", file=sys.stderr)
        return 2
    keys = [k for k in CHECKS if not ns.only or k in ns.only.split(",")]
    failed = 0
    for key in keys:
        r = CHECKS[key](root)
        counts = ", ".join(f"{k}={v}" for k, v in r.counts.items())
        extra = "; ".join(x for x in (r.detail, counts) if x)
        print(f"{'PASS' if r.ok else 'FAIL'} ({key}) {r.title}" + (f": {extra}" if extra else ""))
        failed += not r.ok
    print(f"{len(keys) - failed} of {len(keys)} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
