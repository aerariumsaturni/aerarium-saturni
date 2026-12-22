"""Refusals of the settings pages: a code, its HTTP status and what the text needs."""

from __future__ import annotations

from typing import Any

STATUS = {
    "unknown_connector": 404, "account_changed": 409,
    "connector_off": 409, "not_set_up": 409, "not_updatable": 409, "over_quota": 409, "no_room": 409,
    "database_unavailable": 503, "database_update_needed": 503,
    # connecting a bank (`denied` … `service` are the codes of `consent.ConsentError`)
    "bad_country": 422, "need_full_address": 422, "bank_unknown": 422,
    "denied": 409, "expired_state": 409, "redirect_not_allowed": 409, "no_accounts": 409, "wrong_bank": 409,
    "credentials": 409,
    "service": 502, "no_answer": 502, "not_recorded": 503, "session_file": 503,
    # uploads
    "not_csv": 415, "file_too_large": 413, "not_a_statement": 422, "import_failed": 500,
    "not_a_key": 422, "key_not_saved": 500,
    "wrong_file_type": 415, "no_import_folder": 503, "unknown_job": 404, "bad_job": 422,
    # the page's own jobs
    "job_running": 409, "needs_baseline": 409, "migration_failed": 500,
    # remote access
    "remote_not_running": 409, "bad_machine_name": 422, "bad_auth_key": 422, "remote_not_saved": 500,
    # the child process
    "busy": 503, "timeout": 504, "internal": 500,
}


class ApiError(Exception):
    """`code` names the text `control.error.<code>`. `params` fill the text; `extra` are more
    fields of the answer. None of them may hold what a bank, a file or the user wrote."""

    def __init__(self, code: str, params: dict[str, Any] | None = None, **extra: Any):
        super().__init__(code)
        self.code, self.status = code, STATUS[code]
        self.params, self.extra = params or {}, extra
