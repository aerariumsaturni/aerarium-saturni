"""IBKR descriptor: the Flex error codes map to fixes (texts live in connectors/ibkr/locales)."""

from __future__ import annotations

import pytest

from core import i18n
from connectors.ibkr.provider import PROVIDER


@pytest.mark.parametrize("error,key", [
    ("ERROR connectors.ibkr: Fetch IBKR fallito: [1012] Token has expired", "token_expired"),
    ("Flex error 1015: invalid token", "token_invalid"),
    ("[1014] Query is invalid", "query_invalid"),
])
def test_flex_codes_map_to_fixes(error, key):
    fix = PROVIDER.diagnose(error)
    assert fix.title_key == f"ibkr.fix.{key}.title" and fix.steps_key == f"ibkr.fix.{key}.steps"


@pytest.mark.parametrize("lang", ["en", "it"])
def test_token_expired_steps_name_the_portal_path_and_the_env_key(lang):
    steps = i18n.t("ibkr.fix.token_expired.steps", lang, rerun_command="RERUN")
    for needle in ("IBKR_FLEX_TOKEN", "Flex", "RERUN"):
        assert needle in steps
    assert "{rerun_command}" not in steps


def test_unrelated_errors_have_no_fix():
    assert PROVIDER.diagnose("ERROR connection reset by peer") is None
    assert PROVIDER.diagnose("") is None
