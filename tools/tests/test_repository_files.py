"""The community files and the CI of the repository."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[2]

COMMUNITY_FILES = [
    "LICENSE",
    "README.md",
    "README.it.md",
    "CONTRIBUTING.md",
    "CODE_OF_CONDUCT.md",
    "SECURITY.md",
    ".github/ISSUE_TEMPLATE/bug_report.yml",
    ".github/ISSUE_TEMPLATE/provider_request.yml",
    ".github/ISSUE_TEMPLATE/translation.yml",
    ".github/ISSUE_TEMPLATE/config.yml",
    ".github/pull_request_template.md",
    ".github/CODEOWNERS",
    ".github/workflows/tests.yml",
    ".github/workflows/leak-gate.yml",
    ".github/workflows/dco.yml",
]
TOOL_FILES = [
    "tools/publish_check.py",
    "tools/install_hooks.py",
    "tools/hooks/pre-commit",
    "tools/hooks/pre_commit.py",
]
TAGLINE = "The treasury of your accounts, kept by you."
TAGLINE_IT = "Il tesoro dei tuoi conti, custodito da te."
BANNED = ("revolutionize", "seamless", "30 apps", "rivoluziona")
MAINTAINER = "Created and maintained by [@just-alfa](https://github.com/just-alfa)."


def read(rel: str) -> str:
    return (REPO / rel).read_text(encoding="utf-8")


@pytest.mark.parametrize("rel", COMMUNITY_FILES)
def test_repository_has_file(rel):
    assert (REPO / rel).is_file(), rel


@pytest.mark.parametrize("rel", TOOL_FILES)
def test_tools_has_file(rel):
    assert (REPO / rel).is_file(), rel


def test_license_is_agpl_3():
    text = read("LICENSE")
    assert text.startswith("                    GNU AFFERO GENERAL PUBLIC LICENSE") or \
        text.lstrip().startswith("GNU AFFERO GENERAL PUBLIC LICENSE")
    assert "Version 3, 19 November 2007" in text[:400]


def sections(rel: str) -> list[str]:
    fenced, found = False, []
    for line in read(rel).splitlines():
        if line.startswith("```"):
            fenced = not fenced
        elif not fenced and line.startswith("## "):
            found.append(line)
    return found


def test_readmes_have_the_same_number_of_sections():
    assert len(sections("README.md")) == len(sections("README.it.md")) >= 8


def test_readme_content():
    en, it = read("README.md"), read("README.it.md")
    assert TAGLINE in en and TAGLINE_IT in it
    assert "Alpian is imported from its CSV export, because Enable Banking does not support Alpian" in en
    for text in (en, it):
        assert "brand/logo/lockup-light.svg" in text and "brand/logo/lockup-dark.svg" in text
        assert "*aerarium Saturni*" in text
        assert {f"brand/providers/{p.name}" for p in (Path(__file__).resolve().parents[2] / "brand" / "providers").glob("*.svg")} <= set(
            re.findall(r'src="([^"]+)"', text))
    assert MAINTAINER in en and "@just-alfa" in it
    assert "Copy-Item .env.example .env" in en and "cp .env.example .env" in en
    assert "docker compose up -d" in en and "docker compose up -d" in it
    assert "docs/en" in en and "docs/it" in it
    assert "Italian" in en and "italiano" in it.lower()


@pytest.mark.parametrize("rel", ["README.md", "README.it.md", "CONTRIBUTING.md",
                                 "SECURITY.md", "CODE_OF_CONDUCT.md"])
def test_no_banned_words(rel):
    text = read(rel).lower()
    for word in BANNED:
        assert word not in text, (rel, word)


def test_contributing_covers_the_brief():
    text = read("CONTRIBUTING.md")
    for needle in ("git commit -s", "developercertificate.org", "python -m pytest",
                   "tools.leakcheck", "docs/en/contributing/checklist.md",
                   "writing-a-provider", "translations", "hosting", "tools.install_hooks",
                   "macOS", "Linux", "Windows"):
        assert needle in text, needle


def test_code_of_conduct_is_covenant_2_1_without_email():
    text = read("CODE_OF_CONDUCT.md")
    assert "Contributor Covenant" in text and "version 2.1" in text
    assert "@" not in text.replace("@just-alfa", "")
    assert "private reporting" in text


def test_security_policy():
    text = read("SECURITY.md")
    assert "main" in text and "Report a vulnerability" in text
    assert ".env" in text


def test_codeowners():
    assert "* @just-alfa" in read(".github/CODEOWNERS")


def workflow(name: str) -> dict:
    return yaml.safe_load(read(f".github/workflows/{name}.yml"))


@pytest.mark.parametrize("name", ["tests", "leak-gate", "dco"])
def test_workflows_parse(name):
    data = workflow(name)
    assert data["jobs"]


@pytest.mark.parametrize("rel", [
    ".github/ISSUE_TEMPLATE/bug_report.yml", ".github/ISSUE_TEMPLATE/provider_request.yml",
    ".github/ISSUE_TEMPLATE/translation.yml", ".github/ISSUE_TEMPLATE/config.yml"])
def test_issue_templates_parse(rel):
    assert isinstance(yaml.safe_load(read(rel)), dict)


def test_tests_workflow_matrix():
    wf = workflow("tests")
    job = next(iter(wf["jobs"].values()))
    by_hand, automatic = re.findall(r"'(\[.*?\])'", job["strategy"]["matrix"]["os"])
    assert json.loads(by_hand) == ["ubuntu-latest", "macos-latest", "windows-latest"]
    assert json.loads(automatic) == ["ubuntu-latest", "windows-latest"]
    assert "workflow_dispatch" in (wf.get(True) or wf["on"])
    text = read(".github/workflows/tests.yml")
    for needle in ("3.13", "pip install -r requirements-dev.txt", "python -m pytest -q",
                   "npm ci", "npm test"):
        assert needle in text, needle


def test_leak_gate_workflow():
    text = read(".github/workflows/leak-gate.yml")
    assert "LEAKCHECK_TERMS" in text and "--strict" in text
    assert re.search(r"zricethezav/gitleaks:v[\d.]+@sha256:[0-9a-f]{64}\s", text)
    triggers = workflow("leak-gate").get(True) or workflow("leak-gate")["on"]
    assert "push" in triggers and "pull_request" in triggers


WORKFLOWS = ["tests", "leak-gate", "dco"]


def test_only_official_actions_pinned_by_commit():
    for name in WORKFLOWS:
        lines = [ln for ln in read(f".github/workflows/{name}.yml").splitlines() if "uses:" in ln]
        assert lines
        for line in lines:
            assert re.search(r"uses: actions/[a-z-]+@[0-9a-f]{40} # v\d+\.\d+\.\d+$", line), line


@pytest.mark.parametrize("name", WORKFLOWS)
def test_workflows_can_only_read_the_repository(name):
    data = workflow(name)
    assert data["permissions"] == {"contents": "read"}
    assert not [job for job in data["jobs"].values() if "permissions" in job]


def dco_script() -> str:
    steps = workflow("dco")["jobs"]["dco"]["steps"]
    run = next(st["run"] for st in steps if "run" in st)
    m = re.search(r"<<'PY'\n(.*?)\nPY\n", run, re.S)
    assert m, "dco.yml needs an inline python step"
    return m.group(1)


def commit(repo: Path, msg: str, name="Ada Test", email="ada@example.com") -> str:
    (repo / "f.txt").write_text(msg, encoding="utf-8")
    env = {**os.environ, "GIT_AUTHOR_NAME": name, "GIT_AUTHOR_EMAIL": email,
           "GIT_COMMITTER_NAME": name, "GIT_COMMITTER_EMAIL": email}
    subprocess.run(["git", "add", "f.txt"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", msg], cwd=repo, check=True, env=env)
    return subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, check=True,
                          capture_output=True, text=True).stdout.strip()


def run_dco(repo: Path, base: str, head: str) -> subprocess.CompletedProcess:
    script = repo.parent / "dco_script.py"
    script.write_text(dco_script(), encoding="utf-8")
    env = {**os.environ, "BASE_SHA": base, "HEAD_SHA": head}
    return subprocess.run([sys.executable, str(script)], cwd=repo, env=env,
                          capture_output=True, text=True)


def test_dco_step_accepts_signed_and_rejects_unsigned(tmp_path):
    repo = tmp_path / "r"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    base = commit(repo, "base")
    signed = commit(repo, "signed\n\nSigned-off-by: Ada Test <ada@example.com>")
    assert run_dco(repo, base, signed).returncode == 0
    wrong = commit(repo, "other\n\nSigned-off-by: Bob Else <bob@example.com>")
    result = run_dco(repo, base, wrong)
    assert result.returncode == 1 and wrong[:7] in result.stdout
    plain = commit(repo, "plain")
    assert run_dco(repo, signed, plain).returncode == 1


def test_readme_license_section_and_required_setting():
    for rel in ("README.md", "README.it.md"):
        text = read(rel)
        assert "SPDX-License-Identifier: AGPL-3.0-or-later" in text, rel
        assert "Copyright © Aerarium Saturni contributors" in text, rel
        assert "POSTGRES_PASSWORD" in text, rel


def test_repo_paths_use_the_organization():
    for rel in COMMUNITY_FILES:
        if rel != "LICENSE":
            assert "github.com/just-alfa/" not in read(rel), rel
    assert "github.com/aerariumsaturni/aerarium-saturni" in read("README.md")


def test_gitattributes_keeps_lf_for_text_sources():
    lines = [ln.split() for ln in (REPO / ".gitattributes").read_text(encoding="utf-8").splitlines()
             if ln.strip() and not ln.lstrip().startswith("#")]
    rules = {parts[0]: set(parts[1:]) for parts in lines}
    for pattern in ("*.sh", "*.py", "*.json", "*.md", "*.yml"):
        assert {"text", "eol=lf"} <= rules.get(pattern, set()), pattern
