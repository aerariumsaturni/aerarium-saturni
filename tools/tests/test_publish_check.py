"""Tests for the publish gate. Every tree here is invented."""
from __future__ import annotations

from pathlib import Path

from tools import publish_check as pc


def write(root: Path, rel: str, text: str) -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def test_italian_jsx_text_is_counted_and_english_is_not(tmp_path):
    write(tmp_path, "web/app/page.tsx",
          "export default function P() { return <p>Il saldo non è per il mese</p>; }\n")
    write(tmp_path, "web/components/Box.tsx",
          "export const B = () => <p>The balance of the month</p>;\n")
    result = pc.check_italian_text(tmp_path)
    assert not result.ok
    assert result.counts == {"web/app": 1, "web/components": 0, "report": 0}


def test_italian_string_literals_in_ts_and_python(tmp_path):
    write(tmp_path, "web/app/x.ts", 'export const label = "Spese del mese per la casa";\n')
    write(tmp_path, "report/render.py",
          '"""Docstring con il testo che non conta per il mese."""\n'
          'TITLE = "Le spese sono nel mese"\n'
          'OK = "Net worth by month"\n')
    result = pc.check_italian_text(tmp_path)
    assert result.counts["web/app"] == 1
    assert result.counts["report"] == 1


def test_one_hit_is_not_enough_and_comments_are_ignored(tmp_path):
    write(tmp_path, "web/app/x.ts",
          '// il commento non conta per niente, di nessuno\n'
          'export const a = "Totale per account";\n'
          'export const b = "Home";\n')
    result = pc.check_italian_text(tmp_path)
    assert result.ok
    assert sum(result.counts.values()) == 0


def test_urls_and_module_paths_are_names_not_texts(tmp_path):
    # the URLs of the pages stay as they are ("/spese"), and so do the folders they are imported from
    write(tmp_path, "web/app/spese/page.tsx",
          'import SpeseView from "@/components/spese/Spese";\n'
          'export const href = (mese: string, categoria: string) =>\n'
          '  `/spese?${new URLSearchParams(mese ? { month: mese, categoria } : { month: mese })}`;\n'
          'export const link = "/investimenti?range=MAX";\n')
    assert pc.check_italian_text(tmp_path).ok
    # a real text that merely contains a path word is still counted
    write(tmp_path, "web/app/x.ts", 'export const t = "Apri la pagina /spese per il mese";\n')
    assert pc.check_italian_text(tmp_path).counts["web/app"] == 1


def test_english_only_tree_passes(tmp_path):
    write(tmp_path, "web/app/page.tsx", "export const P = () => <h1>Net worth</h1>;\n")
    assert pc.check_italian_text(tmp_path).ok


def test_docs_with_systemctl_fail(tmp_path):
    write(tmp_path, "docs/en/setup.md", "Run:\n\n    systemctl enable foo\n")
    write(tmp_path, "docs/it/x.md", "Niente da vedere.\n")
    write(tmp_path, "README.md", "Fine.\n")
    result = pc.check_docs_portable(tmp_path)
    assert not result.ok
    assert result.counts["findings"] == 1


def test_docs_with_sudo_brew_apt_and_home_path_fail(tmp_path):
    home = "/Us" + "ers/someone/x"
    write(tmp_path, "README.md", "sudo make\nbrew install x\napt install y\n")
    write(tmp_path, "README.it.md", f"vedi {home}\nlaunchctl load x\n")
    result = pc.check_docs_portable(tmp_path)
    assert result.counts["findings"] == 5


def test_hosting_guides_may_use_their_hosts_commands_but_not_home_paths(tmp_path):
    write(tmp_path, "docs/en/hosting/pi.md", "sudo apt install docker\nsystemctl enable docker\n")
    assert pc.check_docs_portable(tmp_path).ok
    write(tmp_path, "docs/it/hosting/pi.md", "cd " + "/Us" + "ers/someone/x\n")
    result = pc.check_docs_portable(tmp_path)
    assert not result.ok and result.counts["findings"] == 1


def test_clean_docs_pass(tmp_path):
    write(tmp_path, "README.md", "Run `docker compose up -d`. An apt choice.\n")
    write(tmp_path, "docs/en/a.md", "cp .env.example .env\n")
    assert pc.check_docs_portable(tmp_path).ok


def test_leak_check_without_terms_file_fails(tmp_path, monkeypatch):
    write(tmp_path, "a.txt", "hello\n")
    monkeypatch.setenv("LEAKCHECK_TERMS_FILE", str(tmp_path / "missing.txt"))
    result = pc.check_leakcheck(tmp_path)
    assert not result.ok
    assert "terms" in result.detail


def test_leak_check_finds_a_term(tmp_path, monkeypatch):
    terms = tmp_path / "terms.txt"
    terms.write_text("zzcanary\n", encoding="utf-8")
    monkeypatch.setenv("LEAKCHECK_TERMS_FILE", str(terms))
    tree = tmp_path / "tree"
    write(tree, "a.txt", "contains zzcanary here\n")
    result = pc.check_leakcheck(tree)
    assert not result.ok
    assert result.counts["findings"] == 1


def test_leak_check_clean_tree(tmp_path, monkeypatch):
    terms = tmp_path / "terms.txt"
    terms.write_text("zzcanary\n", encoding="utf-8")
    monkeypatch.setenv("LEAKCHECK_TERMS_FILE", str(terms))
    tree = tmp_path / "tree"
    write(tree, "a.txt", "nothing here\n")
    assert pc.check_leakcheck(tree).ok


def test_main_exit_code_and_report(tmp_path, capsys):
    write(tmp_path, "docs/en/a.md", "systemctl start x\n")
    code = pc.main([str(tmp_path), "--only", "c"])
    out = capsys.readouterr().out
    assert code == 1
    assert "FAIL" in out and "(c)" in out
    write(tmp_path, "docs/en/a.md", "docker compose up -d\n")
    assert pc.main([str(tmp_path), "--only", "c"]) == 0
    assert "PASS" in capsys.readouterr().out


def test_host_refs_flag_each_host_specific_marker_in_exported_files(tmp_path):
    write(tmp_path, ".env.example", "# see runbooks/security.md\n")
    write(tmp_path, "docker-compose.yml", "      - /mnt/d/offsite:/offsite\n")
    write(tmp_path, "chatservice/app.py", "# firewall: jobs/linux/sistema/x.nft\n")
    write(tmp_path, "api/main.py", "name = 'vault-api'\n")
    result = pc.check_host_references(tmp_path)
    assert not result.ok
    assert result.counts["findings"] == 4


def test_host_refs_ignore_test_files(tmp_path):
    write(tmp_path, "tools/tests/test_x.py", "x = 'runbooks/a.md /mnt/d vault-db jobs/linux'\n")
    write(tmp_path, "core/test_y.py", "x = 'runbooks/a.md'\n")
    write(tmp_path, "web/tests/a.test.mjs", "x = 'jobs/linux'\n")
    assert pc.check_host_references(tmp_path).ok


def test_host_refs_do_not_flag_the_vault_token_header_or_storage_keys(tmp_path):
    write(tmp_path, "api/main.py", 'h = request.headers.get("x-vault-token")  # header X-Vault-Token\n')
    write(tmp_path, "web/lib/a.ts", 'headers["x-vault-token"] = t; const k = "vault.tema";\n')
    write(tmp_path, "docs/en/a.md", "Send the `X-Vault-Token` header.\n")
    assert pc.check_host_references(tmp_path).ok


def test_host_refs_do_not_flag_the_prose_or_the_checker_itself(tmp_path):
    write(tmp_path, "docs/en/hosting/README.md", "Runs on a Raspberry Pi or a home server.\n")
    write(tmp_path, "README.md", "Mount a disk with `docker compose`; the amount is up to you.\n")
    checker = Path(pc.__file__).resolve()
    write(tmp_path, "tools/publish_check.py", checker.read_text(encoding="utf-8"))
    assert pc.check_host_references(tmp_path).ok


def test_host_refs_skip_dependency_folders_and_binaries(tmp_path):
    write(tmp_path, "web/node_modules/p/x.js", "// runbooks/a.md\n")
    (tmp_path / "web").mkdir(exist_ok=True)
    (tmp_path / "web" / "logo.bin").write_bytes(b"\x00runbooks/\x01")
    assert pc.check_host_references(tmp_path).ok


def test_main_runs_the_host_check_as_c2(tmp_path, capsys):
    write(tmp_path, "a.md", "see runbooks/x.md\n")
    assert pc.main([str(tmp_path), "--only", "c2"]) == 1
    assert "(c2)" in capsys.readouterr().out
