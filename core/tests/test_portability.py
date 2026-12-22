"""Static portability rules for new public code (macOS, Linux and Windows).

Scans `core/`, `monitor/`, `control/` and `connectors/*/provider.py` (whatever exists), so
later modules inherit the rules without editing this test. Fails on:
- `subprocess` calls to OS tools (`sh`, `bash`, `df`, `stat`, `systemctl`, `cmd`, `powershell`)
  or with `shell=True`, and `os.system` / `os.popen`;
- text-mode `open(...)`, `Path.open(...)`, `read_text()` / `write_text()` without `encoding=`;
- string literals that look like absolute OS paths (`/home/`, `/Users/`, `C:\\`, `~/`),
  outside test modules (tests may name them to assert their absence).
"""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OS_TOOLS = {"sh", "bash", "zsh", "df", "stat", "systemctl", "cmd", "cmd.exe",
            "powershell", "pwsh"}
SUBPROCESS_FUNCS = {"run", "call", "check_call", "check_output", "Popen"}
PATH_MARKERS = ("/home/", "/Users/", "C:\\")


def _files() -> list[Path]:
    found: list[Path] = []
    for folder in ("core", "monitor", "control"):
        base = ROOT / folder
        if base.is_dir():
            found += [p for p in base.rglob("*.py") if "__pycache__" not in p.parts]
    found += sorted((ROOT / "connectors").glob("*/provider.py"))
    return sorted(found)


def _kw(call: ast.Call, name: str) -> ast.expr | None:
    return next((k.value for k in call.keywords if k.arg == name), None)


def _first_word(node: ast.expr) -> str | None:
    if isinstance(node, (ast.List, ast.Tuple)) and node.elts:
        node = node.elts[0]
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return node.value
        return None
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value.split()[0] if node.value.split() else None
    return None


def _mode(call: ast.Call, position: int) -> str | None:
    node = _kw(call, "mode")
    if node is None and len(call.args) > position:
        node = call.args[position]
    if node is None:
        return "r"
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None  # computed mode: can't tell, don't flag


def scan_source(source: str, is_test: bool = False) -> list[str]:
    """Return one message per portability problem found in `source`."""
    problems: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Call):
            func = node.func
            name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", None)
            owner = func.value.id if isinstance(func, ast.Attribute) and isinstance(
                func.value, ast.Name) else None
            if owner == "os" and name in ("system", "popen"):
                problems.append(f"line {node.lineno}: os.{name}")
            if owner == "subprocess" and name in SUBPROCESS_FUNCS:
                shell = _kw(node, "shell")
                if isinstance(shell, ast.Constant) and shell.value is True:
                    problems.append(f"line {node.lineno}: subprocess with shell=True")
                argv0 = _first_word(node.args[0]) if node.args else None
                if argv0 and Path(argv0).name.lower() in OS_TOOLS:
                    problems.append(f"line {node.lineno}: subprocess calls OS tool {argv0!r}")
            if name == "open" and _kw(node, "encoding") is None:
                # builtin open(file, mode); Path.open(mode)
                mode = _mode(node, 1 if isinstance(func, ast.Name) else 0)
                if mode is not None and "b" not in mode:
                    problems.append(f"line {node.lineno}: text-mode open without encoding=")
            if name in ("read_text", "write_text") and isinstance(func, ast.Attribute):
                if _kw(node, "encoding") is None and not (
                        name == "read_text" and node.args) and not (
                        name == "write_text" and len(node.args) > 1):
                    problems.append(f"line {node.lineno}: {name}() without encoding=")
        if not is_test and isinstance(node, ast.Constant) and isinstance(node.value, str):
            text = node.value
            if any(m in text for m in PATH_MARKERS) or text.startswith("~/"):
                problems.append(f"line {node.lineno}: OS-specific path literal {text[:40]!r}")
    return problems


def test_checker_flags_bad_snippets():
    bad = "\n".join([
        "import os, subprocess",
        "subprocess.run(['df', '-h'])",
        "subprocess.check_output('systemctl status x', shell=True)",
        "os.system('ls')",
        "open('f.txt')",
        "open('f.txt', 'w')",
        "p.read_text()",
        "p.write_text('x')",
        "BASE = '/" + "home/someone/data'",  # split so the literal is not in this file
        "OTHER = '~/data'",
    ])
    problems = scan_source(bad)
    assert len(problems) == 10, problems


def test_checker_accepts_portable_code():
    good = "\n".join([
        "import subprocess, sys",
        "subprocess.run([sys.executable, '-m', 'x'])",
        "open('f.txt', encoding='utf-8')",
        "open('f.bin', 'rb')",
        "p.open('w', encoding='utf-8')",
        "p.read_text(encoding='utf-8')",
        "p.write_text('x', encoding='utf-8')",
        "p.read_bytes()",
        "DATA = 'data/inbox'",
    ])
    assert scan_source(good) == []


def test_new_code_is_portable():
    problems = []
    for f in _files():
        is_test = "tests" in f.relative_to(ROOT).parts
        for p in scan_source(f.read_text(encoding="utf-8"), is_test=is_test):
            problems.append(f"{f.relative_to(ROOT)} {p}")
    assert not problems, "\n".join(problems)
