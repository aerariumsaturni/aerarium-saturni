"""What the page asks the scheduler to do, and the statement files it hands over. Invented data."""

from __future__ import annotations

import os
import stat
import time

import pytest

from control import jobs

CSV = {"Content-Type": "text/csv"}
PDF = {"Content-Type": "application/pdf"}
STATEMENT = b"Type,Product,Started Date,Amount\nCARD_PAYMENT,Current,2026-01-02,-3.50\n"


@pytest.fixture
def folder(page, tmp_path, monkeypatch):
    place = tmp_path / "data" / "import"
    place.mkdir(parents=True)
    monkeypatch.setenv("IMPORT_DIR", str(place))
    return place


# ------------------------------------------------------------------------------ the requests

def test_the_page_queues_a_request_and_starts_nothing(page, monkeypatch):
    import subprocess

    def forbidden(*_a, **_k):
        raise AssertionError("the control service never starts a job")
    monkeypatch.setattr(subprocess, "Popen", forbidden)
    answer = page.browser.post("/jobs/backup", {})
    assert answer.status_code == 202
    assert page.requests() == [(answer.json()["request_id"], "backup", "{}", "queued")]
    # the same request again: the one already waiting
    assert page.browser.post("/jobs/backup", {}).json() == answer.json()


def test_a_notification_test_names_its_channel(page):
    answer = page.browser.post("/jobs/notify-test", {"channel": "email"})
    assert answer.status_code == 202
    assert page.requests()[0][1:3] == ("notify-test", '{"channel":"email"}')


@pytest.mark.parametrize("name, body, status, code", [
    ("ingest-all", {}, 404, "unknown_job"),                 # bank updates have their own routes
    ("rm -rf", {}, 404, "unknown_job"),
    ("backup", {"x": 1}, 422, "bad_job"),
    ("notify-test", {}, 422, "bad_job"),
    ("notify-test", {"channel": "a; b"}, 422, "bad_job"),
    ("import-statement", {"provider": "revolutcsv", "file": "../../etc/passwd"}, 422, "bad_job"),
])
def test_only_the_listed_requests_with_valid_parameters(page, name, body, status, code):
    answer = page.browser.post(f"/jobs/{name}", body)
    assert (answer.status_code, answer.json()["error"]) == (status, code)
    assert page.requests() == []


def test_without_migration_016_the_buttons_say_so(page):
    page.sql("DROP TABLE job_requests")
    answer = page.browser.post("/jobs/backup", {})
    assert answer.status_code == 503 and answer.json()["error"] == "database_update_needed"


def test_requests_need_the_session(page):
    from control.tests.conftest import Browser
    page.browser.post("/logout")
    assert page.browser.post("/jobs/backup", {}).status_code == 401


# --------------------------------------------------------------------- statement files

def stored(folder):
    return sorted(p.name for p in folder.iterdir())


@pytest.mark.parametrize("provider, headers, ext", [("revolutcsv", CSV, "csv"),
                                                    ("buddybankpdf", PDF, "pdf")])
def test_a_statement_is_stored_under_a_name_of_ours_and_its_import_is_queued(
        page, folder, provider, headers, ext):
    data = STATEMENT if ext == "csv" else b"%PDF-1.4 invented"
    answer = page.browser.post(f"/uploads/statement/{provider}", content=data, headers=headers)
    assert answer.status_code == 202, answer.text
    [name] = stored(folder)
    assert len(name) == 32 + 1 + len(ext) and name.endswith("." + ext)
    assert (folder / name).read_bytes() == data
    if os.name == "posix":
        assert stat.S_IMODE(os.stat(folder / name).st_mode) & 0o007 == 0      # nobody else reads it
    [(request_id, job, params, status)] = page.requests()
    assert (job, status) == ("import-statement", "queued")
    assert request_id == answer.json()["request_id"] and name in params


def test_the_user_chooses_no_part_of_the_name(page, folder):
    answer = page.browser.post("/uploads/statement/revolutcsv", content=STATEMENT, headers={
        **CSV, "Content-Disposition": 'attachment; filename="../../secrets/key.csv"',
        "X-Filename": "../../evil.csv"})
    assert answer.status_code == 202
    [name] = stored(folder)
    assert name not in ("key.csv", "evil.csv") and "/" not in name and ".." not in name
    assert list((folder.parent.parent / "secrets").iterdir()) == []
    assert not (folder.parent / "evil.csv").exists()


def test_a_statement_never_replaces_a_file(page, folder, monkeypatch):
    first = folder / ("a" * 32 + ".csv")
    first.write_bytes(b"the first one")
    names = iter(["a" * 32, "a" * 32, "b" * 32])
    monkeypatch.setattr(jobs.secrets, "token_hex", lambda n: next(names))
    answer = page.browser.post("/uploads/statement/revolutcsv", content=STATEMENT, headers=CSV)
    assert answer.status_code == 202
    assert first.read_bytes() == b"the first one"
    assert (folder / ("b" * 32 + ".csv")).read_bytes() == STATEMENT


@pytest.mark.skipif(os.name != "posix", reason="the service runs on Linux; Windows follows the link")
def test_a_statement_never_follows_a_link_out_of_its_folder(page, folder, tmp_path, monkeypatch):
    outside = tmp_path / "outside.csv"
    outside.write_bytes(b"not to be touched")
    (folder / ("c" * 32 + ".csv")).symlink_to(outside)              # also one that points nowhere
    (folder / ("d" * 32 + ".csv")).symlink_to(tmp_path / "nowhere")
    names = iter(["c" * 32, "d" * 32, "c" * 32, "d" * 32, "c" * 32])
    monkeypatch.setattr(jobs.secrets, "token_hex", lambda n: next(names))
    page.browser.post("/uploads/statement/revolutcsv", content=STATEMENT, headers=CSV)
    assert outside.read_bytes() == b"not to be touched"
    assert not (tmp_path / "nowhere").exists()
    assert page.requests() == []


@pytest.mark.parametrize("provider, headers, data, status, code", [
    ("revolutcsv", PDF, b"%PDF-1.4", 415, "wrong_file_type"),
    ("buddybankpdf", CSV, STATEMENT, 415, "wrong_file_type"),
    ("revolutcsv", {}, STATEMENT, 415, "wrong_file_type"),
    ("revolutcsv", CSV, b"", 415, "wrong_file_type"),
    ("revolutcsv", CSV, b"a,b\0c", 415, "wrong_file_type"),
    ("revolutcsv", CSV, b"\xff\xfe\xfa", 415, "wrong_file_type"),
    ("buddybankpdf", PDF, b"<html>not a pdf", 415, "wrong_file_type"),
    ("ecb", CSV, STATEMENT, 404, "unknown_job"),
    ("../x", CSV, STATEMENT, 404, "not_found"),
])
def test_what_is_not_a_statement_is_not_kept(page, folder, provider, headers, data, status, code):
    answer = page.browser.post(f"/uploads/statement/{provider}", content=data, headers=headers)
    assert (answer.status_code, answer.json()["error"]) == (status, code)
    assert stored(folder) == [] and page.requests() == []


def test_a_file_over_the_limit_is_refused_and_not_kept(page, folder):
    limit = jobs.STATEMENTS["revolutcsv"][2]
    answer = page.browser.post("/uploads/statement/revolutcsv", headers=CSV,
                               content=b"a,b\n" * (limit // 4 + 10))
    assert answer.status_code in (413,) and stored(folder) == []
    assert answer.json()["error"] in ("file_too_large", "too_large")
    huge = page.browser.post("/uploads/statement/revolutcsv", headers=CSV,
                             content=b"x" * (jobs.MAX_UPLOAD + 1))
    assert huge.status_code == 413 and stored(folder) == []


def test_other_routes_keep_the_small_limit(page):
    assert page.browser.post("/uploads/alpian", headers=CSV, content=b"x" * (1024 * 1024 + 1)
                             ).status_code == 413


def test_without_its_folder_it_says_what_to_create(page, tmp_path, monkeypatch):
    monkeypatch.setenv("IMPORT_DIR", str(tmp_path / "missing"))
    answer = page.browser.post("/uploads/statement/revolutcsv", content=STATEMENT, headers=CSV)
    assert answer.status_code == 503 and answer.json()["error"] == "no_import_folder"
    assert "data/import" in answer.json()["message"]


def test_a_file_without_a_request_is_not_left_behind(page, folder):
    page.sql("DROP TABLE job_requests")
    answer = page.browser.post("/uploads/statement/revolutcsv", content=STATEMENT, headers=CSV)
    assert answer.status_code == 503 and stored(folder) == []


def test_old_statements_are_removed_and_nothing_else(page, folder):
    old = folder / ("e" * 32 + ".csv")
    old.write_bytes(b"x")
    long_ago = time.time() - jobs.KEEP_SECONDS - 60
    os.utime(old, (long_ago, long_ago))
    mine = folder / "notes.txt"                   # not ours: left alone, however old
    mine.write_bytes(b"x")
    os.utime(mine, (long_ago, long_ago))
    page.browser.post("/uploads/statement/revolutcsv", content=STATEMENT, headers=CSV)
    assert not old.exists() and mine.exists() and len(stored(folder)) == 2


def test_no_text_of_the_file_reaches_the_log(page, folder, caplog):
    page.browser.post("/uploads/statement/revolutcsv", content=STATEMENT, headers=CSV)
    assert "CARD_PAYMENT" not in caplog.text and "3.50" not in caplog.text


def test_old_statements_go_at_the_start_and_every_day_after(folder, monkeypatch):
    """Nobody may ever send a second statement: the first one must not stay for that."""
    from fastapi.testclient import TestClient

    from control import app as application

    def old(letter):
        path = folder / (letter * 32 + ".pdf")
        path.write_bytes(b"x")
        long_ago = time.time() - jobs.KEEP_SECONDS - 60
        os.utime(path, (long_ago, long_ago))
        return path

    def gone(path):
        until = time.monotonic() + 5
        while path.exists() and time.monotonic() < until:
            time.sleep(0.01)
        return not path.exists()

    monkeypatch.setattr(application, "PURGE_SECONDS", 0.05)
    first = old("a")
    with TestClient(application.create_app()):
        assert gone(first)
        assert gone(old("b"))
