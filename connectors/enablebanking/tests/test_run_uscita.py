"""run.py non chiama gli uid «in uscita» di un consenso sostituito."""

from __future__ import annotations

import datetime as dt
import json

from connectors.enablebanking import run


def test_load_session_uids_salta_gli_uid_in_uscita(tmp_path, monkeypatch):
    p = tmp_path / "eb_session.json"
    p.write_text(json.dumps({
        "account_uids": ["vecchio", "nuovo"],
        "banche": {"Revolut": {"account_uids": ["nuovo"], "valid_until": "2027-03-21T08:34:59Z",
                               "in_uscita": {"account_uids": ["vecchio"],
                                             "valid_until": "2099-01-01T00:00:00Z"}}},
    }))
    monkeypatch.setattr(run, "STATE_FILE", str(p))
    assert run._load_session_uids() == ["nuovo"]
