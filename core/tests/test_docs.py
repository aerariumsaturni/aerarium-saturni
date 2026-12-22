"""Structure of the public docs: English source, complete Italian mirror, hosting template,
contributor checklist. Content checks stay light on purpose; the point is that nothing
drifts silently (a page without its mirror, a guide missing a section, a personal detail)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from tools.leakcheck import load_default_terms

ROOT = Path(__file__).resolve().parents[2]
DOCS = ROOT / "docs"
# Folders of `docs/` that hold project records, not language trees.
NOT_LANGUAGES = {"architettura", "connettori", "decisioni", "superpowers"}
LANGUAGE_DIR = re.compile(r"^[a-z]{2,3}(-[A-Z]{2})?$")
PUBLIC_DOCS = ("docs/en", "docs/it")
FENCE = re.compile(r"^```")


def _pages(language: str) -> dict[str, Path]:
    base = DOCS / language
    return {p.relative_to(base).as_posix(): p for p in sorted(base.rglob("*.md"))}


def _headings(path: Path, level: int | None = None) -> list[str]:
    """Markdown headings outside code fences, as `## Title`."""
    found, fenced = [], False
    for line in path.read_text(encoding="utf-8").splitlines():
        if FENCE.match(line):
            fenced = not fenced
        elif not fenced and re.match(r"^#{1,6} ", line):
            if level is None or len(line.split()[0]) == level:
                found.append(line.strip())
    return found


def _command_blocks(path: Path) -> list[str]:
    """Shell blocks (```bash, ```powershell): commands are never translated.
    Other blocks (Python, JSON) may carry translated comments and strings."""
    blocks, current, tag = [], [], None
    for line in path.read_text(encoding="utf-8").splitlines():
        if FENCE.match(line):
            if tag is not None:
                if tag in ("bash", "powershell", "console"):
                    blocks.append("\n".join(current))
                current, tag = [], None
            else:
                tag = line[3:].strip() or "text"
        elif tag is not None:
            current.append(line)
    return blocks


def test_every_en_doc_has_it_mirror():
    english, italian = _pages("en"), _pages("it")
    assert english, "docs/en is empty"
    assert sorted(set(english) - set(italian)) == [], "pages missing from docs/it"
    assert sorted(set(italian) - set(english)) == [], "docs/it pages with no English source"


def test_it_mirror_has_the_same_structure_and_commands():
    """A mirror keeps the section count and every shell command (```bash / ```powershell blocks), which are never translated."""
    italian = _pages("it")
    for name, page in _pages("en").items():
        mirror = italian[name]
        assert len(_headings(page, 2)) == len(_headings(mirror, 2)), f"{name}: sections differ"
        assert _command_blocks(page) == _command_blocks(mirror), f"{name}: code blocks differ"


def test_other_doc_languages_declare_source_revision():
    others = [d for d in DOCS.iterdir() if d.is_dir() and d.name not in NOT_LANGUAGES
              and d.name not in ("en", "it") and LANGUAGE_DIR.match(d.name)]
    for folder in others:
        for page in folder.rglob("*.md"):
            first = next((ln for ln in page.read_text(encoding="utf-8").splitlines() if ln.strip()), "")
            assert first.startswith("translated-from:"), f"{page.relative_to(ROOT)}: first line must be translated-from: <git revision>"


def test_hosting_guides_follow_template():
    template = DOCS / "en" / "hosting" / "_template.md"
    required = _headings(template, 2)
    assert len(required) >= 8, "the template lost its sections"
    for lang in ("en", "it"):
        for guide in (DOCS / lang / "hosting").glob("*.md"):
            if guide.name in ("README.md", "_template.md"):
                continue
            have = _headings(guide, 2)
            assert len(have) == len(required), f"{guide.relative_to(ROOT)} does not follow the template"
    # a guide in English is the source: its headings are exactly the template's
    for guide in (DOCS / "en" / "hosting").glob("*.md"):
        if guide.name not in ("README.md", "_template.md"):
            assert _headings(guide, 2) == required, f"{guide.name}: headings differ from the template"


def test_hosting_index_states_the_safety_baseline():
    for lang in ("en", "it"):
        text = (DOCS / lang / "hosting" / "README.md").read_text(encoding="utf-8")
        assert "127.0.0.1" in text and ".env" in text and "docker compose up -d --build" in text


def test_contributing_checklist_mentions_platforms_i18n_secrets():
    texts = {"CONTRIBUTING.md": (ROOT / "CONTRIBUTING.md").read_text(encoding="utf-8"),
             "en": (DOCS / "en" / "contributing" / "checklist.md").read_text(encoding="utf-8"),
             "it": (DOCS / "it" / "contributing" / "checklist.md").read_text(encoding="utf-8")}
    for where in ("CONTRIBUTING.md", "en"):
        text = texts[where].lower()
        for needle in ("macos", "linux", "windows", "i18n", "docs/en", "docs/it", ".env.example",
                       "secret", "personal data", "hosting", "provider"):
            assert needle in text, f"{where}: checklist does not mention {needle!r}"
    for needle in ("macos", "linux", "windows", "docs/en", "docs/it", ".env.example", "provider"):
        assert needle in texts["it"].lower(), f"it checklist does not mention {needle!r}"
    assert "docs/en/contributing/checklist.md" in texts["CONTRIBUTING.md"]
    assert "docs/it/contributing/checklist.md" in texts["CONTRIBUTING.md"]


def test_public_docs_have_no_personal_details():
    # Generic patterns always run; the owner's private terms are added when the file exists.
    terms = load_default_terms() or []
    homes = ("/Us" + "ers/", "/ho" + "me/")
    pattern = re.compile(
        "|".join([r"\.ts\.net", *map(re.escape, homes), r"C:\\\\", *map(re.escape, terms)]),
        re.IGNORECASE,
    )
    files = [ROOT / "CONTRIBUTING.md"] + [p for d in PUBLIC_DOCS for p in (ROOT / d).rglob("*.md")]
    for page in files:
        hit = pattern.search(page.read_text(encoding="utf-8"))
        assert hit is None, f"{page.relative_to(ROOT)}: {hit.group(0)!r}"


def test_relative_links_in_public_docs_resolve():
    link = re.compile(r"\]\((?!https?://|#|mailto:)([^)#\s]+)")
    files = [ROOT / "CONTRIBUTING.md"] + [p for d in PUBLIC_DOCS for p in (ROOT / d).rglob("*.md")]
    for page in files:
        for target in link.findall(page.read_text(encoding="utf-8")):
            assert (page.parent / target).resolve().exists(), f"{page.relative_to(ROOT)}: broken link {target}"


def test_env_example_opens_with_the_quick_setup_note():
    head = "\n".join((ROOT / ".env.example").read_text(encoding="utf-8").splitlines()[:12])
    assert "docs/en/configuration.md" in head and "APP_LANGUAGE" in head


# --- getting started, upgrading and AGENTS.md ---------------------------------------------------

CHECK_MARK = {"en": "**Check:**", "it": "**Verifica:**"}


def test_new_pages_exist_in_both_languages():
    for lang in ("en", "it"):
        for name in ("getting-started.md", "upgrading.md"):
            assert (DOCS / lang / name).is_file(), f"docs/{lang}/{name} is missing"


@pytest.mark.parametrize("lang", ["en", "it"])
def test_every_check_in_getting_started_has_a_command(lang):
    page = DOCS / lang / "getting-started.md"
    mark, total = CHECK_MARK[lang], 0
    lines = page.read_text(encoding="utf-8").splitlines()
    for number, line in enumerate(lines):
        if not line.startswith(mark):
            continue
        total += 1
        # the next heading ends the Check; a ```bash block must open before it
        following = []
        for later in lines[number + 1:]:
            if later.startswith("#"):
                break
            following.append(later)
        assert any(ln.startswith("```bash") for ln in following), f"{lang} line {number + 1}: Check without a command"
    assert total >= 10, f"{lang}: expected a Check in every step, found {total}"


def test_getting_started_covers_every_step_and_provider():
    text = (DOCS / "en" / "getting-started.md").read_text(encoding="utf-8")
    for needle in ("Copy-Item .env.example .env", "cp .env.example .env", "docker compose up -d --build",
                   "cli migrate", "cli doctor", "scheduler --list", "compose.claude-cli.yml",
                   "anthropic-api", "ibkr", "enablebanking", "alpiancsv", "benchmark", "ecb"):
        assert needle in text, f"getting-started does not mention {needle!r}"
    assert not re.search(r"^\s*(\./|python |pip |\.venv)", "\n".join(_command_blocks(DOCS / "en" / "getting-started.md")),
                         re.M), "user-facing commands are docker compose only"


def test_upgrading_carries_the_migration_rules():
    text = (DOCS / "en" / "upgrading.md").read_text(encoding="utf-8")
    for needle in ("COMPOSE_PROJECT_NAME", "my-old-project", "--baseline", "docker compose down",
                   "systemd", "cron", "launchd", "Task Scheduler", "Rollback", "<project>-<service>-1",
                   "docker compose up -d --build", "run --rm --build"):
        assert needle in text, f"upgrading does not mention {needle!r}"


def test_upgrading_orders_the_baseline_before_the_full_start():
    text = (DOCS / "en" / "upgrading.md").read_text(encoding="utf-8")
    text = text[text.index("## From an older install"):]
    order = [text.index(c) for c in ("up -d postgres", "run --rm --build cli migrate --baseline NNN",
                                     "cli migrate\n", "up -d --build\n")]
    assert order == sorted(order), "the baseline must run on the database alone, before the full start"


def test_getting_started_documents_the_redirect_url_and_the_restart_rule():
    text = (DOCS / "en" / "getting-started.md").read_text(encoding="utf-8")
    assert "https://localhost:8443/callback" in text
    assert "no restart is needed" not in text and "docker compose up -d" in text


def test_agents_md_is_a_checklist_for_agents():
    text = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
    for needle in ("doctor", ".env", "--baseline", "secrets/", "backups/", "data/", "pytest",
                   "leakcheck", "Signed-off-by", "git commit -s", "per day", "docker compose up -d postgres",
                   "INGESTION_SKIP", "https://localhost:8443/callback"):
        assert needle in text, f"AGENTS.md does not mention {needle!r}"
    assert re.search(r"^1\. ", text, re.M) and re.search(r"^10\. ", text, re.M)


def test_readmes_point_to_getting_started():
    assert "docs/en/getting-started.md" in (ROOT / "README.md").read_text(encoding="utf-8")
    assert "docs/it/getting-started.md" in (ROOT / "README.it.md").read_text(encoding="utf-8")
    assert "AGENTS.md" in (ROOT / "CONTRIBUTING.md").read_text(encoding="utf-8")


def test_configuration_documents_scheduler_ai_and_project_name():
    for lang in ("en", "it"):
        text = (DOCS / lang / "configuration.md").read_text(encoding="utf-8")
        for needle in ("SCHEDULE_INGEST", "SCHEDULER_JOB_TIMEOUT_MINUTES", "AI_LLM_PROVIDER",
                       "ANTHROPIC_API_KEY", "COMPOSE_PROJECT_NAME", "migrate"):
            assert needle in text, f"{lang}/configuration.md does not mention {needle!r}"


def test_hosting_baseline_mentions_the_scheduler():
    for lang in ("en", "it"):
        assert "scheduler" in (DOCS / lang / "hosting" / "README.md").read_text(encoding="utf-8").lower()


@pytest.mark.parametrize("lang", ["en", "it"])
def test_upgrading_step_4_moves_secrets_data_and_backups(lang):
    text = (DOCS / lang / "upgrading.md").read_text(encoding="utf-8")
    step = text[text.index("4. **"):text.index("5. **")]
    for needle in ("`.env`", "`secrets/`", "`data/`", "`backups/`", "`config/`", "find secrets data backups config -type f",
                   "Resolve-Path -Relative", "eb_session.json", "admin.json"):
        assert needle in step, f"{lang}/upgrading.md step 4 does not mention {needle!r}"
    agents = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
    assert "`secrets/`, `data/`, `backups/` and `config/`" in agents


@pytest.mark.parametrize("lang", ["en", "it"])
def test_the_no_metabase_overlay_is_documented_with_the_separators(lang):
    for page in ("getting-started.md", "upgrading.md", "hosting/README.md"):
        text = (DOCS / lang / page).read_text(encoding="utf-8")
        assert "compose.no-metabase.yml" in text, f"{lang}/{page}"
    text = (DOCS / lang / "getting-started.md").read_text(encoding="utf-8")
    assert "COMPOSE_PATH_SEPARATOR" in text and "--profile metabase" in text


def test_the_no_metabase_overlay_is_in_env_example_and_agents():
    env = (ROOT / ".env.example").read_text(encoding="utf-8")
    assert "Extra Compose files" in env and "compose.no-metabase.yml" in env
    assert "COMPOSE_PATH_SEPARATOR" in env
    assert "compose.no-metabase.yml" in (ROOT / "AGENTS.md").read_text(encoding="utf-8")


@pytest.mark.parametrize("lang", ["en", "it"])
def test_configuration_warns_that_a_past_schedule_or_an_older_dump_runs_a_job_at_once(lang):
    text = (DOCS / lang / "configuration.md").read_text(encoding="utf-8")
    section = text[text.index("SCHEDULE_INGEST"):]
    assert "SCHEDULE_INGEST" in section and "dump" in section
    marker = "extra bank access" if lang == "en" else "un accesso alla banca in più"
    assert marker in section


# --- the settings page ---------------------------------------------------------------------------

CALLBACK = "/settings/connectors/callback"


def _read(lang: str, name: str) -> str:
    return (DOCS / lang / name).read_text(encoding="utf-8")


def _section(text: str, start: str, end: str | None = None) -> str:
    """The text from the heading `start` to the next heading of the same level."""
    begin = text.index(start)
    stop = text.index(end, begin + len(start)) if end else len(text)
    return text[begin:stop]


@pytest.mark.parametrize("lang", ["en", "it"])
def test_getting_started_walks_the_settings_page_first(lang):
    text = _read(lang, "getting-started.md")
    for needle in ("http://127.0.0.1:3001", "docker compose logs control", "SETTINGS PAGE",
                   "control.password", CALLBACK, "Flex", "Enable Banking", "CSV"):
        assert needle in text, f"{lang}/getting-started.md does not mention {needle!r}"
    # the page comes before the per-provider sections, and each provider keeps a terminal way
    assert text.index("docker compose logs control") < text.index("ENABLEBANKING_APP_ID")
    assert text.count("docker compose run --rm cli enablebanking consenso rinnova") == 1
    # the secrets are typed in the page, never in the chat: the page says where they go
    assert "five names" not in text and "cinque nomi" not in text


@pytest.mark.parametrize("lang", ["en", "it"])
def test_configuration_says_what_the_page_changes_and_what_stays_in_env(lang):
    text = _read(lang, "configuration.md")
    for needle in ("config/settings.json", "config/admin.json", "reset-password", "12", "POSTGRES_PASSWORD",
                   "SCHEDULE_INGEST", "NOTIFY_EMAIL_SMTP_HOST", "AI_LLM_PROVIDER", "BACKUP_RETENTION_DAYS",
                   "APP_BASE_URL", "ALPIAN_UPLOAD_TOKEN", "IBKR_FLEX_TOKEN", "ENABLEBANKING_APP_ID"):
        assert needle in text, f"{lang}/configuration.md does not mention {needle!r}"
    assert "docker compose run --rm cli reset-password" in text
    # the bank access limit and the unavailable "Update now"
    update = "Update now" if lang == "en" else "Aggiorna ora"
    assert update in text and "4" in text


@pytest.mark.parametrize("lang", ["en", "it"])
def test_upgrading_covers_the_settings_page(lang):
    text = _read(lang, "upgrading.md")
    for needle in ("`config/`", "016", "APP_BASE_URL", CALLBACK, "docker compose up -d --build",
                   "docker compose run --rm cli migrate"):
        assert needle in text, f"{lang}/upgrading.md does not mention {needle!r}"
    seven = "seven services" if lang == "en" else "sette servizi"
    six = "six" if lang == "en" else "sei"
    assert seven in text and six in text


@pytest.mark.parametrize("lang", ["en", "it"])
def test_the_hosting_baseline_protects_the_settings_page(lang):
    text = _read(lang, "hosting/README.md")
    for needle in ("X-Forwarded-Proto", "Host", "`control`", "config/", "127.0.0.1"):
        assert needle in text, f"{lang}/hosting/README.md does not mention {needle!r}"


def test_agents_md_keeps_secrets_out_of_the_chat_and_knows_the_settings_service():
    text = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
    for needle in ("config/", "reset-password", "016", "control.reachable", "control.password",
                   "docker compose logs control", "http://127.0.0.1:3001", CALLBACK, "seven"):
        assert needle in text, f"AGENTS.md does not mention {needle!r}"
    never = text[text.index("## Never read or print"):text.index("## Stand up a dashboard")]
    assert "`config/`" in never and "setup code" in never and "password" in never


def test_readmes_mention_the_settings_page():
    for name, page in (("README.md", "docs/en/getting-started.md"), ("README.it.md", "docs/it/getting-started.md")):
        text = (ROOT / name).read_text(encoding="utf-8")
        assert "/settings" in text or "gear" in text.lower() or "ingranaggio" in text.lower(), name
        quick = text[text.index("docker compose run --rm cli doctor"):]
        assert "3001" in quick and ("gear" in quick.lower() or "ingranaggio" in quick.lower()), f"{name}: quick start"
