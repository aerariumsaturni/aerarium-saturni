"""Tests for the leak check. All data here is invented."""
from __future__ import annotations

from pathlib import Path

import pytest

from tools import leakcheck
from tools.leakcheck import Finding, load_terms, scan_paths


def make_iban(country: str, bban: str) -> str:
    """Build an IBAN with a computed, valid mod-97 check."""
    rearranged = bban + country + "00"
    digits = "".join(str(int(c, 36)) for c in rearranged)
    check = 98 - int(digits) % 97
    return f"{country}{check:02d}{bban}"


# Fixture strings are assembled at runtime so this file passes its own scan.
AT = "@"
MAIL_HOST = "mailhost" + ".test"
UNIX_HOME = "/Us" + "ers/"
LINUX_HOME = "/ho" + "me/"
WIN_HOME = "C:" + "\\Us" + "ers\\"
TS_HOST = "foo.tail1234." + "ts" + ".net"
LAN_IP = "192.168" + ".1.20"
INVENTED = make_iban("DE", "12345678" + "9876543210")


def write(tmp_path: Path, name: str, text: str) -> Path:
    p = tmp_path / name
    p.write_text(text, encoding="utf-8")
    return p


def kinds(findings: list[Finding]) -> set[str]:
    return {f.kind for f in findings}


def test_iban_compact_and_spaced_detected(tmp_path):
    spaced = " ".join(INVENTED[i:i + 4] for i in range(0, len(INVENTED), 4))
    p = write(tmp_path, "a.txt", f"x {INVENTED}\ny {spaced}\n")
    found = scan_paths([p], [], [])
    assert [f.kind for f in found] == ["iban", "iban"]
    assert [f.line for f in found] == [1, 2]


def test_iban_failing_mod97_ignored(tmp_path):
    p = write(tmp_path, "a.txt", "DE00 0000 0000 0000 0000 00\n")
    assert scan_paths([p], [], []) == []


def test_documented_test_ibans_ignored(tmp_path):
    p = write(
        tmp_path,
        "a.txt",
        "DE89370400440532013000\nGB82 WEST 1234 5698 7654 32\nCH93 0076 2011 6238 5295 7\n",
    )
    assert scan_paths([p], [], []) == []


def test_email_flagged_except_example_and_noreply(tmp_path):
    p = write(
        tmp_path,
        "a.txt",
        "x" + AT + "example.com\n128475841+just-alfa" + AT + "users.noreply.github.com\n"
        "jane" + AT + MAIL_HOST + "\n",
    )
    found = scan_paths([p], [], [])
    assert [(f.kind, f.line) for f in found] == [("email", 3)]


def test_home_paths(tmp_path):
    p = write(tmp_path, "a.txt", UNIX_HOME + "jane/x\n" + LINUX_HOME + "jane\n" + WIN_HOME + "jane\n")
    found = scan_paths([p], [], [])
    assert [(f.kind, f.line) for f in found] == [("home_path", 1), ("home_path", 2), ("home_path", 3)]


def test_private_hosts(tmp_path):
    p = write(tmp_path, "a.txt", TS_HOST + "\n" + LAN_IP + "\n127.0.0.1\n")
    found = scan_paths([p], [], [])
    assert [(f.kind, f.line) for f in found] == [("private_host", 1), ("private_host", 2)]


def test_docker_bridge_gateway_is_not_flagged(tmp_path):
    other = "172.17" + ".0.2"
    p = write(tmp_path, "a.txt", "bind 172.17.0.1\n" + other + "\n")
    found = scan_paths([p], [], [])
    assert [(f.kind, f.line) for f in found] == [("private_host", 2)]


def test_terms_case_and_accent_insensitive(tmp_path):
    p = write(tmp_path, "a.txt", "hello JANE DOÉ here\n")
    found = scan_paths([p], ["jane doe"], [])
    assert [f.kind for f in found] == ["term"]


def test_binary_unscanned_unless_allowed(tmp_path):
    p = tmp_path / "img.png"
    p.write_bytes(b"\x89PNG\x00\x01\x02")
    found = scan_paths([p], [], [])
    assert [f.kind for f in found] == ["unscanned"]
    assert scan_paths([p], [], ["*.png"]) == []


def test_strict_without_terms_file_exits_2(tmp_path, monkeypatch):
    write(tmp_path, "a.txt", "clean\n")
    monkeypatch.setenv("LEAKCHECK_TERMS_FILE", str(tmp_path / "missing.txt"))
    assert leakcheck.main(["--strict", str(tmp_path)]) == 2


def test_lenient_without_terms_file_warns_exit_0(tmp_path, monkeypatch, capsys):
    write(tmp_path, "a.txt", "clean\n")
    monkeypatch.setenv("LEAKCHECK_TERMS_FILE", str(tmp_path / "missing.txt"))
    assert leakcheck.main([str(tmp_path)]) == 0
    assert "warning" in capsys.readouterr().err.lower()


def test_output_masks_tokens(tmp_path, capsys):
    terms = write(tmp_path, "terms.txt", "zebrafish\n")
    d = tmp_path / "tree"
    d.mkdir()
    write(d, "a.txt", "a zebrafish b\n")
    assert leakcheck.main(["--terms", str(terms), str(d)]) == 1
    out = capsys.readouterr().out
    assert "zebrafish" not in out
    assert "ze…" in out


def test_load_terms(tmp_path):
    assert load_terms(None) is None
    assert load_terms(tmp_path / "nope") is None
    t = write(tmp_path, "t.txt", "Alpha\n\n  beta \n")
    assert load_terms(t) == ["Alpha", "beta"]


def test_skips_git_dir(tmp_path):
    (tmp_path / ".git").mkdir()
    write(tmp_path / ".git", "c", "jane" + AT + MAIL_HOST + "\n")
    assert scan_paths([tmp_path], [], []) == []


def test_email_not_fired_by_lookalikes(tmp_path):
    p = write(
        tmp_path,
        "a.txt",
        "git" + AT + "github.com\npkg" + AT + "1.2.3\nimg" + AT + "2x.png\n"
        "real.person" + AT + "mailhost.org\n",
    )
    found = scan_paths([p], [], [])
    assert [(f.kind, f.line) for f in found] == [("email", 4)]


def test_iban_lowercase_detected(tmp_path):
    low = INVENTED.lower()
    spaced = " ".join(low[i:i + 4] for i in range(0, len(low), 4))
    mixed = INVENTED[:6] + INVENTED[6:].lower()
    p = write(tmp_path, "a.txt", f"{low}\n{spaced}\n{mixed}\n")
    assert [(f.kind, f.line) for f in scan_paths([p], [], [])] == [("iban", 1), ("iban", 2), ("iban", 3)]


def test_load_terms_skips_comments_and_blank_after_normalisation(tmp_path):
    t = write(tmp_path, "t.txt", "# a comment\nreal\n\u0301\n   \n#another\n")
    assert load_terms(t) == ["real"]


def test_pycache_skipped(tmp_path):
    d = tmp_path / "__pycache__"
    d.mkdir()
    (d / "m.pyc").write_bytes(b"\x00\x01")
    assert scan_paths([tmp_path], [], []) == []


@pytest.mark.parametrize("folder", [".venv", "venv", ".pytest_cache", ".next", "node_modules"])
def test_tool_folders_skipped(tmp_path, folder):
    (tmp_path / folder).mkdir()
    # an address of a real-looking domain, put together here so this file stays clean itself
    write(tmp_path / folder, "a.txt", "someone" + "@" + "example.org\n")
    assert scan_paths([tmp_path], [], []) == []
    (tmp_path / "plain").mkdir()
    write(tmp_path / "plain", "a.txt", "someone" + "@" + "example.org\n")
    assert kinds(scan_paths([tmp_path], [], [])) == {"email"}


def test_unreadable_file_exits_2(tmp_path, monkeypatch, capsys):
    f = write(tmp_path, "a.txt", "clean\n")
    monkeypatch.setenv("LEAKCHECK_TERMS_FILE", str(write(tmp_path, "t.txt", "zzz\n")))
    real = Path.read_bytes

    def boom(self):
        if self.name == "a.txt":
            raise PermissionError(13, "Permission denied", str(self))
        return real(self)

    monkeypatch.setattr(Path, "read_bytes", boom)
    assert leakcheck.main([str(f)]) == 2
    assert "cannot read" in capsys.readouterr().err


def test_email_with_extension_like_tld_still_fires(tmp_path):
    p = write(tmp_path, "a.txt", "someone" + AT + "startup.md\nsomeone" + AT + "site.js\n")
    assert [(f.kind, f.line) for f in scan_paths([p], [], [])] == [("email", 1), ("email", 2)]


@pytest.mark.parametrize(
    "sep", ["", " ", "  ", "-", "\u00a0", " - "],
    ids=["compact", "space", "double-space", "dash", "nbsp", "spaced-dash"],
)
def test_iban_group_separators(tmp_path, sep):
    assert INVENTED not in leakcheck.DOCUMENTED_TEST_IBANS
    grouped = sep.join(INVENTED[i:i + 4] for i in range(0, len(INVENTED), 4))
    p = write(tmp_path, "a.txt", f"pay to {grouped} now\n")
    found = scan_paths([p], [], [])
    assert [(f.kind, f.token) for f in found] == [("iban", INVENTED)]


def test_default_binary_allow_list_covers_brand_and_web_public(tmp_path):
    for rel in ("brand/logo.png", "brand/sub/logo.png", "web/public/a/b.ico"):
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"\x89PNG\x00\x01")
    other = tmp_path / "docs" / "x.png"
    other.parent.mkdir()
    other.write_bytes(b"\x89PNG\x00\x01")
    found = scan_paths([tmp_path], [], list(leakcheck.DEFAULT_BINARY_OK))
    assert [Path(f.path).relative_to(tmp_path).as_posix() for f in found] == ["docs/x.png"]


def _binary(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\x89PNG\x00\x01")


def test_binary_allow_list_is_anchored_at_the_scan_root(tmp_path):
    _binary(tmp_path / "docs" / "brand" / "x.png")
    _binary(tmp_path / "a" / "web" / "public" / "x.bin")
    _binary(tmp_path / "brand" / "logo" / "x.png")
    found = scan_paths([tmp_path], [], list(leakcheck.DEFAULT_BINARY_OK))
    flagged = sorted(Path(f.path).relative_to(tmp_path).as_posix() for f in found)
    assert flagged == ["a/web/public/x.bin", "docs/brand/x.png"]


def test_absolute_scan_root_inside_web_public_grants_nothing(tmp_path):
    root = tmp_path / "web" / "public" / "work"
    _binary(root / "x.bin")
    found = scan_paths([root], [], list(leakcheck.DEFAULT_BINARY_OK))
    assert [f.kind for f in found] == ["unscanned"]


def test_relative_file_root_is_matched_from_the_working_directory(tmp_path, monkeypatch):
    # The pre-commit hook scans staged files as ./<path> from inside a copy of the tree.
    _binary(tmp_path / "brand" / "logo" / "x.png")
    _binary(tmp_path / "docs" / "brand" / "x.png")
    monkeypatch.chdir(tmp_path)
    allowed = scan_paths([Path("./brand/logo/x.png")], [], list(leakcheck.DEFAULT_BINARY_OK))
    assert allowed == []
    denied = scan_paths([Path("./docs/brand/x.png")], [], list(leakcheck.DEFAULT_BINARY_OK))
    assert [f.kind for f in denied] == ["unscanned"]


def test_a_package_checksum_is_not_an_iban(tmp_path):
    checksum = '"integrity": "sha512-' + INVENTED + "/" + "a1B2" * 16 + '=="'
    assert scan_paths([write(tmp_path, "package-lock.json", checksum)], [], []) == []
    after = write(tmp_path, "other.json", checksum + ' "account": "' + INVENTED + '"')
    assert kinds(scan_paths([after], [], [])) == {"iban"}
