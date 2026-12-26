"""Leak check: keep personal data out of the repository.

Scans files for IBANs, personal emails, home directory paths, private hosts
and a private list of terms kept outside the repository. Printed tokens are
masked, so the tool never echoes a full personal term.

Usage: python -m tools.leakcheck [--strict] [--terms FILE] [--binary-ok GLOB ...] PATH...
Exit codes: 0 clean, 1 findings, 2 usage error (or, with --strict, no terms file).
"""
from __future__ import annotations

import argparse
import fnmatch
import os
import re
import sys
import unicodedata
from dataclasses import dataclass
from pathlib import Path

DEFAULT_TERMS_FILE = Path("~/.config/aerarium-saturni/leak-terms.txt")
# Folders a contributor's tools create and git ignores (the virtual environment holds thousands of
# packages' author emails, the caches hold test names): a working-tree scan skips them.
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", ".pytest_cache", ".next"}

# Binary files that may be published. Globs are matched, anchored, against the path
# relative to each scan root (a file given as a path is relative to the working
# directory when it is a relative path, else just its name). "**/" also matches no folder.
DEFAULT_BINARY_OK = ("brand/**/*.png", "web/public/**")

# Publicly documented example IBANs (country registries and bank docs).
# They carry no personal data and are used in fixtures, so they are ignored.
DOCUMENTED_TEST_IBANS = frozenset(
    {
        "DE89370400440532013000",
        "GB82WEST12345698765432",
        "CH9300762011623852957",
    }
)


@dataclass(frozen=True)
class Finding:
    path: str
    line: int
    kind: str  # iban | email | home_path | private_host | term | unscanned
    token: str


# Groups may be separated by spaces, dashes or no-break spaces (a few of them in a row).
IBAN_SEPARATORS = " \\-\u00a0"
IBAN_CANDIDATE = re.compile(
    r"(?<![A-Za-z0-9])[A-Z]{2}\d{2}(?:[" + IBAN_SEPARATORS + r"]{0,8}[A-Z0-9]){11,30}(?![A-Za-z0-9])",
    re.IGNORECASE,
)
# The checksum of a package in a lockfile (`sha512-` and base64): random letters and digits, and
# now and then a run of them passes the IBAN check.
_PACKAGE_CHECKSUM = re.compile(r"\bsha(?:256|384|512)-[A-Za-z0-9+/]{43,}={0,2}")
_IBAN_SEPARATOR_STRIP = re.compile("[" + IBAN_SEPARATORS + "]")
# The domain must end in an alphabetic TLD of 2+ letters ("pkg@1.2.3" is not an email).
EMAIL = re.compile(
    r"[A-Za-z0-9._%+-]+@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,})(?![A-Za-z0-9-])"
)
# Addresses that are not personal: git remotes and file names like "img@2x.png".
EMAIL_ALLOWED = frozenset({"git@github.com"})
# Only the pixel-density suffix of an asset name ("2x.png") is exempt, so real TLDs
# (including ones that double as file extensions) are never skipped.
ASSET_SUFFIX = re.compile(r"^\d+x\.(?:png|jpe?g|gif|svg|webp|avif|ico|bmp)$", re.IGNORECASE)
# Built from pieces so this file does not contain a literal home directory.
_UNIX_HOME = "|".join(re.escape(p) for p in ("/Us" + "ers/", "/ho" + "me/"))
HOME_PATH = re.compile(r"(?:" + _UNIX_HOME + r"|[A-Za-z]:\\Us" + r"ers\\)[^\s/\\\"'`]+")
# Default Docker bridge gateway: identical on every Docker host, so not a private address.
PRIVATE_IP_ALLOWED = frozenset({"172.17.0.1"})
TS_NET = re.compile(r"[A-Za-z0-9.-]+\.ts\.net\b")
PRIVATE_IP = re.compile(
    r"(?<![\d.])(?:10\.\d{1,3}|192\.168|172\.(?:1[6-9]|2\d|3[01])|100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7]))"
    r"\.\d{1,3}\.\d{1,3}(?![\d.])"
)


def _mod97_ok(iban: str) -> bool:
    rearranged = iban[4:] + iban[:4]
    try:
        digits = "".join(str(int(c, 36)) for c in rearranged)
    except ValueError:
        return False
    return int(digits) % 97 == 1


def _ibans(line: str) -> list[str]:
    found = []
    for m in IBAN_CANDIDATE.finditer(_PACKAGE_CHECKSUM.sub("", line)):
        compact = _IBAN_SEPARATOR_STRIP.sub("", m.group(0)).upper()
        for end in range(min(len(compact), 34), 14, -1):
            cand = compact[:end]
            if _mod97_ok(cand):
                if cand not in DOCUMENTED_TEST_IBANS:
                    found.append(cand)
                break
    return found


def _normalize(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(c for c in decomposed if not unicodedata.combining(c)).casefold()


def _mask(token: str) -> str:
    return token[:2] + "…"


def load_terms(path: Path | None) -> list[str] | None:
    """Return the terms (one per non-empty line), or None if no file exists."""
    if path is None:
        return None
    path = Path(path).expanduser()
    if not path.is_file():
        return None
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    terms = []
    for ln in lines:
        ln = ln.strip()
        if ln.startswith("#") or not _normalize(ln).strip():
            continue
        terms.append(ln)
    return terms


def load_default_terms() -> list[str] | None:
    """Terms from $LEAKCHECK_TERMS_FILE or the default private file; None when absent."""
    return load_terms(Path(os.environ.get("LEAKCHECK_TERMS_FILE") or DEFAULT_TERMS_FILE))


def _iter_files(paths: list[Path]):
    """Yield (file, path relative to its scan root, as POSIX) for every file under paths."""
    for root in paths:
        root = Path(root)
        if root.is_file():
            rel = root.name if root.is_absolute() else Path(os.path.normpath(root)).as_posix()
            yield root, rel
            continue
        for p in sorted(root.rglob("*")):
            rel = p.relative_to(root).parts
            if any(part in SKIP_DIRS for part in rel):
                continue
            if p.is_file():
                yield p, "/".join(rel)


def _binary_allowed(rel: str, patterns: list[str]) -> bool:
    for g in patterns:
        for variant in {g, g.replace("**/", "")}:
            if fnmatch.fnmatchcase(rel, variant):
                return True
    return False


def scan_paths(paths: list[Path], terms: list[str], binary_ok: list[str]) -> list[Finding]:
    norm_terms = [(t, _normalize(t)) for t in terms if t.strip()]
    findings: list[Finding] = []
    for path, rel in _iter_files(paths):
        name = path.as_posix()
        data = path.read_bytes()
        if b"\x00" in data[:8192]:
            if not _binary_allowed(rel, binary_ok):
                findings.append(Finding(name, 0, "unscanned", path.suffix or path.name))
            continue
        text = data.decode("utf-8", errors="replace")
        for lineno, line in enumerate(text.splitlines(), start=1):
            for iban in _ibans(line):
                findings.append(Finding(name, lineno, "iban", iban))
            for m in EMAIL.finditer(line):
                domain = m.group(1).lower()
                if m.group(0).lower() in EMAIL_ALLOWED:
                    continue
                if ASSET_SUFFIX.match(domain):
                    continue
                if domain == "example.com" or domain.endswith(".example.com"):
                    continue
                if domain.endswith("noreply.github.com"):
                    continue
                findings.append(Finding(name, lineno, "email", m.group(0)))
            for m in HOME_PATH.finditer(line):
                findings.append(Finding(name, lineno, "home_path", m.group(0)))
            for rx in (TS_NET, PRIVATE_IP):
                for m in rx.finditer(line):
                    if m.group(0) in PRIVATE_IP_ALLOWED:
                        continue
                    findings.append(Finding(name, lineno, "private_host", m.group(0)))
            nline = _normalize(line)
            for original, nt in norm_terms:
                if nt in nline:
                    findings.append(Finding(name, lineno, "term", original))
    return findings


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="leakcheck", description=__doc__.splitlines()[0])
    ap.add_argument("--strict", action="store_true", help="fail (exit 2) if the terms file is missing")
    ap.add_argument("--terms", type=Path, default=None, help="terms file")
    ap.add_argument(
        "--binary-ok", action="append", default=None, metavar="GLOB",
        help=f"binary file glob to allow (default: {', '.join(DEFAULT_BINARY_OK)})",
    )
    ap.add_argument("paths", nargs="+", type=Path, metavar="PATH")
    args = ap.parse_args(argv)

    for p in args.paths:
        if not p.exists():
            print(f"leakcheck: no such path: {p}", file=sys.stderr)
            return 2

    terms_path = args.terms or Path(os.environ.get("LEAKCHECK_TERMS_FILE") or DEFAULT_TERMS_FILE)
    terms = load_terms(terms_path)
    if terms is None:
        if args.strict:
            print("leakcheck: terms file not found (required with --strict)", file=sys.stderr)
            return 2
        print("leakcheck: warning: terms file not found, personal terms not checked", file=sys.stderr)
        terms = []

    try:
        findings = scan_paths(args.paths, terms, args.binary_ok or list(DEFAULT_BINARY_OK))
    except OSError as exc:
        print(f"leakcheck: cannot read {exc.filename or 'a file'}: {exc.strerror or exc}", file=sys.stderr)
        return 2
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    for f in findings:
        print(f"{f.path}:{f.line}: {f.kind}: {_mask(f.token)}")
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
