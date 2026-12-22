"""The requests of the settings page that are not bank updates: backup, test notification, check,
statement import. They run under the scheduler's guard like every other job, never touch the
schedule's own state and never call a bank. Every value is invented."""

from __future__ import annotations

import os

import pytest

from core import joblock, jobs
from scheduler import bank_quota, requests
from scheduler.tests.test_requests import make, row

NAME = "0123456789abcdef0123456789abcdef"


@pytest.fixture
def import_dir(tmp_path, monkeypatch):
    folder = tmp_path / "data" / "import"
    folder.mkdir(parents=True)
    monkeypatch.setenv("IMPORT_DIR", str(folder))
    return folder


# ------------------------------------------------------------------- what can be asked

@pytest.mark.parametrize("job, params", [
    ("backup", {}), ("doctor", {}), ("notify-test", {"channel": "email"}),
    ("import-statement", {"provider": "revolutcsv", "file": f"{NAME}.csv"}),
    ("import-statement", {"provider": "buddybankpdf", "file": f"{NAME}.pdf"}),
])
def test_the_new_requests_are_in_the_fixed_list(job, params):
    assert requests.validate(job, params) == params


@pytest.mark.parametrize("job, params", [
    ("backup", {"x": 1}), ("doctor", {"x": 1}),
    ("notify-test", {}), ("notify-test", {"channel": "email; rm -rf /"}),
    ("notify-test", {"channel": "../x"}), ("notify-test", {"channel": "Email"}),
    ("import-statement", {"provider": "ecb", "file": f"{NAME}.csv"}),
    ("import-statement", {"provider": "revolutcsv", "file": f"{NAME}.pdf"}),    # not its type
    ("import-statement", {"provider": "buddybankpdf", "file": f"{NAME}.csv"}),
    ("import-statement", {"provider": "revolutcsv", "file": "../../secrets/key.csv"}),
    ("import-statement", {"provider": "revolutcsv", "file": "/etc/passwd"}),
    ("import-statement", {"provider": "revolutcsv", "file": f"sub/{NAME}.csv"}),
    ("import-statement", {"provider": "revolutcsv", "file": "statement.csv"}),    # not our name
    ("import-statement", {"provider": "revolutcsv", "file": f"{NAME}.csv\n"}),
    ("import-statement", {"provider": "revolutcsv"}),
])
def test_anything_else_is_refused(job, params):
    with pytest.raises(ValueError):
        requests.validate(job, params)


def test_the_commands_are_built_from_the_fixed_table(db, clock, spawner, import_dir):
    (import_dir / f"{NAME}.csv").write_text("x")
    (import_dir / f"{NAME[::-1]}.pdf").write_bytes(b"%PDF")
    requests.enqueue(db, "backup", {})
    requests.enqueue(db, "doctor", {})
    requests.enqueue(db, "import-statement", {"provider": "revolutcsv", "file": f"{NAME}.csv"})
    requests.enqueue(db, "import-statement", {"provider": "buddybankpdf",
                                              "file": f"{NAME[::-1]}.pdf"})
    while requests.run_next(db, spawner, clock):
        pass
    argvs = [argv for _, argv in spawner.calls]
    assert argvs[0] == ["python", "-m", "jobs.run_backup"]
    assert argvs[1] == ["python", "-m", "core.doctor"]
    assert argvs[2] == ["python", "-m", "connectors.revolutcsv.run", str(import_dir / f"{NAME}.csv")]
    assert argvs[3] == ["python", "-m", "connectors.buddybankpdf.run",
                        str(import_dir / f"{NAME[::-1]}.pdf")]


# --------------------------------------------------------------------- statement files

def test_an_import_of_a_missing_file_is_refused_without_a_spawn(db, clock, spawner, import_dir):
    request_id = requests.enqueue(db, "import-statement",
                                  {"provider": "revolutcsv", "file": f"{NAME}.csv"})
    requests.run_next(db, spawner, clock)
    assert spawner.calls == [] and row(db, request_id)[1] == "refused"
    assert row(db, request_id)[4]


def test_an_import_never_follows_a_link_out_of_its_folder(db, clock, spawner, import_dir, tmp_path):
    outside = tmp_path / "secret.csv"
    outside.write_text("x")
    (import_dir / f"{NAME}.csv").symlink_to(outside)
    request_id = requests.enqueue(db, "import-statement",
                                  {"provider": "revolutcsv", "file": f"{NAME}.csv"})
    requests.run_next(db, spawner, clock)
    assert spawner.calls == [] and row(db, request_id)[1] == "refused"


@pytest.mark.parametrize("code, status", [(0, "ok"), (1, "failed"), (2, "failed"), (3, "failed")])
def test_an_import_reports_its_outcome(db, clock, spawner, import_dir, code, status):
    (import_dir / f"{NAME}.csv").write_text("x")
    request_id = requests.enqueue(db, "import-statement",
                                  {"provider": "revolutcsv", "file": f"{NAME}.csv"})
    spawner.codes["import-statement"] = code
    requests.run_next(db, spawner, clock)
    assert row(db, request_id)[1] == status


def _import(db, clock, spawner, import_dir, code, rows=None):
    """Run one import whose command ends with `code` after reporting `rows` new rows."""
    (import_dir / f"{NAME}.csv").write_text("x")
    request_id = requests.enqueue(db, "import-statement",
                                  {"provider": "revolutcsv", "file": f"{NAME}.csv"})
    spawner.codes["import-statement"] = code
    paths = []

    def report(_name):
        paths.append(spawner.env[jobs.NEW_ROWS_VAR])
        if rows is not None:
            with open(paths[0], "w", encoding="utf-8") as handle:
                handle.write(str(rows))
    spawner.during = report
    requests.run_next(db, spawner, clock)
    assert not os.path.exists(paths[0])                 # nothing is left behind
    done = requests.get(db, request_id)
    return done["status"], done["detail"]


def test_an_import_says_how_many_movements_are_new(db, clock, spawner, import_dir):
    status, detail = _import(db, clock, spawner, import_dir, 0, rows=12)
    assert status == "ok" and "12 " in detail


def test_one_new_movement_is_not_written_in_the_plural(db, clock, spawner, import_dir):
    assert "1 new movement was" in _import(db, clock, spawner, import_dir, 0, rows=1)[1]


def test_an_import_that_brought_nothing_says_so(db, clock, spawner, import_dir):
    status, detail = _import(db, clock, spawner, import_dir, 0, rows=0)
    assert status == "ok" and detail.startswith("Nothing new")


def test_an_import_without_its_bank_asks_to_connect_it(db, clock, spawner, import_dir):
    status, detail = _import(db, clock, spawner, import_dir, jobs.REFUSED_EXIT)
    assert status == "refused" and "Connect the bank first" in detail


def test_an_import_that_reports_no_number_still_ends_well(db, clock, spawner, import_dir):
    assert _import(db, clock, spawner, import_dir, 0) == ("ok", None)


# ------------------------------------------------------- guard, schedule and the banks

@pytest.mark.parametrize("job, params", [("backup", {}), ("doctor", {}),
                                         ("notify-test", {"channel": "email"})])
def test_a_request_waits_while_a_job_runs(db, clock, spawner, only, job, params, monkeypatch):
    """The job lock is not bypassed: the poll takes it before it runs anything."""
    only()
    monkeypatch.setattr("scheduler.requests.send_test", lambda *_: ("ok", "sent", ""),
                        raising=False)
    request_id = requests.enqueue(db, job, params)
    db.execute("INSERT INTO scheduler_state VALUES ('ingest', ?, NULL, 'running')",
               (clock.now.isoformat(),))
    sched = make(db, clock, spawner)
    assert sched.poll_requests() is False
    assert spawner.calls == [] and row(db, request_id)[1] == "queued"


@pytest.mark.parametrize("job, params", [("backup", {}), ("doctor", {})])
def test_they_neither_count_as_nor_cancel_a_scheduled_run(db, clock, spawner, job, params):
    requests.enqueue(db, job, params)
    requests.run_next(db, spawner, clock)
    assert db.execute("SELECT COUNT(*) FROM scheduler_state").fetchone()[0] == 0


def test_they_never_ask_the_bank_quota(db, clock, spawner, monkeypatch, import_dir):
    def forbidden(*_a, **_k):
        raise AssertionError("a request that calls no bank must not use the bank quota")
    monkeypatch.setattr(bank_quota, "refusal", forbidden)
    (import_dir / f"{NAME}.csv").write_text("x")
    for job, params in (("backup", {}), ("doctor", {}),
                        ("import-statement", {"provider": "revolutcsv", "file": f"{NAME}.csv"})):
        requests.enqueue(db, job, params)
    while requests.run_next(db, spawner, clock):
        pass
    assert len(spawner.calls) == 3


def test_they_run_asked_from_the_page(db, clock, spawner):
    requests.enqueue(db, "backup", {})
    requests.run_next(db, spawner, clock)
    assert spawner.env == {joblock.REQUESTED_VAR: "1"}


# --------------------------------------------------------------- the test notification

def test_a_notification_test_is_sent_in_the_scheduler_and_reports_what_happened(
        db, clock, spawner, monkeypatch):
    sent = []
    monkeypatch.setattr("scheduler.requests.send_test",
                        lambda channel: sent.append(channel) or ("failed", "No answer.", "OSError"),
                        raising=False)
    request_id = requests.enqueue(db, "notify-test", {"channel": "email"})
    requests.run_next(db, spawner, clock)
    assert sent == ["email"] and spawner.calls == []        # in this process, no command
    done = requests.get(db, request_id)
    assert done["status"] == "failed" and done["detail"] == "No answer.\nOSError"


def test_a_notification_test_for_an_unknown_channel_is_refused(db, clock, spawner):
    request_id = requests.enqueue(db, "notify-test", {"channel": "carrier_pigeon"})
    requests.run_next(db, spawner, clock)
    assert row(db, request_id)[1] == "refused"
