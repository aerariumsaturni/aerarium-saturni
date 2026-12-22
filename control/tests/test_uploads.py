"""Uploads from the page, and the short-lived process that handles them. Invented data."""

from __future__ import annotations

import asyncio
import os
import stat
import sys

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa

from api.tests.test_cassa import build_conn
from connectors.alpiancsv.tests.conftest import STATEMENT_1

CSV = {"Content-Type": "text/csv"}


@pytest.fixture
def alpian(page, monkeypatch):
    """The registry tables next to the bank tables the importer writes."""
    from control import worker
    page.enable("alpiancsv")
    conn = build_conn()
    conn.execute(page.sql("SELECT sql FROM sqlite_master WHERE name = 'manual_uploads'")[0][0])

    class Kept:                     # the task closes its connection; the test still reads it
        def __call__(self):
            return conn
    monkeypatch.setattr(worker, "connect", Kept())
    monkeypatch.setattr(worker, "close", lambda c: None)
    yield page, conn
    conn.close()


def movements(conn):
    return conn.execute("SELECT COUNT(*) FROM transactions t JOIN accounts a ON a.id = t.account_id "
                        "WHERE a.source = 'alpiancsv'").fetchone()[0]


def send(page, data, headers=CSV, path="/uploads/alpian"):
    return page.browser.post(path, content=data, headers=headers)


def test_alpian_statement(alpian):
    page, conn = alpian
    answer = send(page, STATEMENT_1.encode())
    assert answer.status_code == 200
    assert answer.json() == {"rows": 9, "new_rows": 9, "last_movement": "2026-10-16"}
    assert send(page, STATEMENT_1.encode()).json()["new_rows"] == 0
    assert conn.execute("SELECT status, origin, rows, new_rows FROM manual_uploads").fetchall() == [
        ("accepted", "upload", 9, 9), ("accepted", "upload", 9, 0)]


def test_upload_rejects_a_non_statement_and_writes_nothing(alpian):
    page, conn = alpian
    for data in (b"", b"Mario Rossi statement", b"a,b\n1,2\n", b"\xff\xfe\x00", b"\0"):
        answer = send(page, data)
        assert answer.status_code == 422 and answer.json()["error"] == "not_a_statement"
        assert set(answer.json()) == {"error", "message"} and "Rossi" not in answer.text
    assert movements(conn) == 0
    assert {r[0] for r in conn.execute("SELECT status FROM manual_uploads")} == {"rejected"}
    assert "Rossi" not in page.browser.caplog.text


def test_upload_limits(alpian):
    page, conn = alpian
    answer = send(page, b"x" * (512 * 1024 + 1))
    assert answer.status_code == 413 and "512 KB" in answer.json()["message"]
    assert send(page, STATEMENT_1.encode(), {"Content-Type": "text/html"}).status_code == 415
    page.enable()
    assert send(page, STATEMENT_1.encode()).json()["error"] == "connector_off"
    assert movements(conn) == 0


def test_an_import_that_breaks_is_recorded_and_undone(alpian, monkeypatch):
    page, conn = alpian
    import api.alpian_upload as module

    def broken(*a):
        raise RuntimeError("Mario Rossi")
    monkeypatch.setattr(module, "applica_regole", broken)
    answer = send(page, STATEMENT_1.encode())
    assert answer.status_code == 500 and answer.json()["error"] == "import_failed"
    assert "Rossi" not in answer.text + page.browser.caplog.text
    assert conn.execute("SELECT status, http_status FROM manual_uploads").fetchall() == [("rejected", 500)]


# ------------------------------------------------------------------------------- the key

def pem(key, password=None):
    encryption = (serialization.BestAvailableEncryption(password) if password
                  else serialization.NoEncryption())
    return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, encryption)


@pytest.fixture(scope="module")
def keys():
    return [rsa.generate_private_key(public_exponent=65537, key_size=2048) for _ in range(2)]


def test_key_upload_is_validated_and_private(page, keys):
    path = "/uploads/enablebanking-key"
    target = page.folder / "secrets" / "enablebanking_private.pem"
    first, second = (pem(k) for k in keys)
    answer = send(page, first, {}, path)
    assert answer.status_code == 200 and answer.json() == {"ok": True}
    assert target.read_bytes() == first
    public = keys[0].public_key().public_bytes(serialization.Encoding.PEM,
                                                serialization.PublicFormat.SubjectPublicKeyInfo)
    for wrong in (b"", b"hello", public, pem(ec.generate_private_key(ec.SECP256R1())),
                  pem(keys[1], b"secret"), first[:200]):
        answer = send(page, wrong, {}, path)
        assert answer.status_code == 422 and answer.json()["error"] == "not_a_key"
        assert set(answer.json()) == {"error", "message"}
        assert target.read_bytes() == first
    assert send(page, b"x" * (16 * 1024 + 1), {}, path).status_code == 413
    assert send(page, first, {}, path).status_code == 200               # the same key: no copy
    assert send(page, second, {}, path).status_code == 200
    files = sorted(p for p in target.parent.iterdir())
    assert len(files) == 2 and target.read_bytes() == second
    assert [p.read_bytes() for p in files if p != target] == [first]
    if os.name == "posix":
        assert {stat.S_IMODE(p.stat().st_mode) for p in files} == {0o600}
    assert "PRIVATE KEY" not in page.browser.caplog.text


# --------------------------------------------------------------------- the child process

@pytest.fixture
def real(tmp_path, monkeypatch, settings_folder):
    from control.child import Child
    (tmp_path / "secrets").mkdir()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("CONFIG_DIR", str(settings_folder))
    monkeypatch.delenv("ENABLEBANKING_PRIVATE_KEY_PATH", raising=False)
    return Child()


def test_a_real_child_does_the_work(real, keys, tmp_path):
    from control.uploads import store_key
    assert asyncio.run(store_key(real, pem(keys[0]))) == {"ok": True}
    assert (tmp_path / "secrets" / "enablebanking_private.pem").read_bytes() == pem(keys[0])


def test_the_heavy_modules_stay_out_of_the_service():
    import subprocess
    code = ("import sys, control.__main__, control.connectors, control.banks_api, control.uploads\n"
            "from core import overrides; overrides.load_registry()\n"
            "print([m for m in ('httpx','jwt','cryptography','api.alpian_upload','psycopg',"
            "'connectors.enablebanking.consent','connectors.enablebanking.run','numpy')"
            " if m in sys.modules])")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "[]"


def test_child_problems_become_plain_errors(real, monkeypatch, caplog):
    from control import child
    from control.errors import ApiError

    def error(code, task="store-key", timeout=20.0):
        async def go():
            return await real.run(task, {"pem": "!!"}, timeout)
        with pytest.raises(ApiError) as caught:
            asyncio.run(go())
        assert caught.value.code == code
    error("internal", task="no-such-task")
    error("timeout", timeout=0.01)
    monkeypatch.setattr(child, "COMMAND", (sys.executable, "-c", "print('Mario Rossi')"))
    error("internal")
    assert "Rossi" not in caplog.text


def test_one_child_at_a_time(real, monkeypatch):
    running, most = 0, 0

    async def slow(task, payload, timeout):
        nonlocal running, most
        running += 1
        most = max(most, running)
        await asyncio.sleep(0.01)
        running -= 1
        return {"ok": {}}
    monkeypatch.setattr(real, "spawn", slow)

    async def go():
        await asyncio.gather(*(real.run("store-key", {}, 1) for _ in range(4)))
    asyncio.run(go())
    assert most == 1
