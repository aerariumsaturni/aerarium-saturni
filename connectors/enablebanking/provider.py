"""Enable Banking: any PSD2 bank (ASPSP) the user links; institutions are data, not code."""

from __future__ import annotations

import logging
import re
from zoneinfo import ZoneInfo

from core import settings
from core.i18n import format_date, t
from core.providers import CheckContext, Fix, Incident, Provider, rerun_command
from core.redact import redact
from core.settings import Setting
from core.state import _date, table_exists

log = logging.getLogger(__name__)

GROUP = "provider:enablebanking"
ACCOUNT_STALE_DAYS = "PROVIDER_ENABLEBANKING_ACCOUNT_STALE_DAYS"

_CONSENT_ERROR = re.compile(r"\b40[13]\b")


def diagnose(error: str) -> Fix | None:
    """HTTP 401/403 from the bank: the consent expired or was revoked."""
    if _CONSENT_ERROR.search(error):
        return Fix("enablebanking.fix.consent.title", "enablebanking.fix.consent.steps", {})
    return None


def _session() -> dict:
    """The consent session file, {} if there is none."""
    from connectors.enablebanking import consenso

    path = settings.get("ENABLEBANKING_SESSION_FILE")
    if not path.is_file():
        return {}
    try:
        return consenso.carica(path)
    except (OSError, ValueError):
        # Not "no consents": that would close the open consent incidents as recovered. Failing
        # makes the monitor keep this provider's incidents open until the file can be read.
        log.warning("the Enable Banking session file could not be read")
        raise


def _consent_incidents(ctx: CheckContext) -> list[Incident]:
    """`consent:enablebanking:<institution>` — a bank consent expired or expires within `CONSENT_WARNING_DAYS`."""
    from connectors.enablebanking import banks, consenso  # keeps registry discovery cheap

    session = _session()
    zone = ZoneInfo(settings.get("APP_TIMEZONE"))
    warn_days = settings.get("CONSENT_WARNING_DAYS")
    found = []
    consents = consenso.consensi(session)
    off = banks.switched_off(session, [c.banca for c in consents])
    for consent in consents:
        if consent.banca in off:      # switched off on purpose: nothing to renew
            continue
        remaining = consenso.giorni_rimanenti(consent, ctx.now)
        if remaining is None or remaining > warn_days:
            continue
        when = format_date(consent.valid_until.astimezone(zone).date(), ctx.lang)
        expired = consent.scaduto(ctx.now)
        fix = Fix("enablebanking.fix.consent_renew.title", "enablebanking.fix.consent_renew.steps",
                  {"institution": consent.banca})
        found.append(Incident(
            key=f"consent:enablebanking:{consent.banca}",
            title=t("enablebanking.title.consent_expired" if expired
                    else "enablebanking.title.consent_expiring", ctx.lang,
                    institution=consent.banca, date=when),
            detail=t("enablebanking.detail.consent_expired" if expired
                     else "enablebanking.detail.consent_expiring", ctx.lang, date=when, days=remaining),
            fix_steps=f"{t(fix.title_key, ctx.lang, **fix.params)}\n{t(fix.steps_key, ctx.lang, **fix.params)}",
            alert_type="consent_expiring"))
    return found


def _stale_account_incidents(ctx: CheckContext) -> list[Incident]:
    """`stale:enablebanking:<institution>` — accounts not fetched for more than
    `PROVIDER_ENABLEBANKING_ACCOUNT_STALE_DAYS` days (by fetch date, so weekends don't matter).
    One incident per institution with the count, never account ids or names. An account that
    was never fetched has no baseline and is left to the provider-level freshness check."""
    if not table_exists(ctx.conn, "accounts"):
        return []
    from connectors.enablebanking import banks

    limit = settings.get(ACCOUNT_STALE_DAYS)
    today = ctx.now.astimezone(ZoneInfo(settings.get("APP_TIMEZONE"))).date()
    stale: dict[str, list] = {}
    rows = ctx.conn.execute(
        "SELECT institution, ultimo_fetch FROM accounts WHERE source = 'enablebanking' "
        "AND ultimo_fetch IS NOT NULL").fetchall()
    # accounts are stored under the display name of their bank
    off = {banks.display_name(name) for name in
           banks.switched_off(_session(), sorted({r[0] for r in rows if r[0]})) if name}
    for institution, fetched in rows:
        day = _date(fetched)
        if (today - day).days > limit and institution not in off:
            stale.setdefault(institution or "", []).append(day)
    found = []
    for institution, days in sorted(stale.items()):
        name = institution or t("enablebanking.unknown_institution", ctx.lang)
        oldest = min(days)
        count = len(days)
        fix = Fix("enablebanking.fix.accounts_stale.title", "enablebanking.fix.accounts_stale.steps", {})
        params = {"institution": name, "rerun_command": rerun_command("enablebanking")}
        found.append(Incident(
            key=f"stale:enablebanking:{institution or 'unknown'}",
            title=(t("enablebanking.title.accounts_stale_one", ctx.lang, institution=name) if count == 1
                   else t("enablebanking.title.accounts_stale_many", ctx.lang, institution=name,
                          count=count)),
            detail=redact(t("enablebanking.detail.accounts_stale", ctx.lang,
                            date=format_date(oldest, ctx.lang), days=(today - oldest).days, limit=limit)),
            fix_steps=f"{t(fix.title_key, ctx.lang)}\n{t(fix.steps_key, ctx.lang, **params)}"))
    return found


def extra_checks(ctx: CheckContext) -> list[Incident]:
    return _consent_incidents(ctx) + _stale_account_incidents(ctx)


def _idle() -> bool:
    """Every connected bank is switched off."""
    from connectors.enablebanking import banks
    try:
        session = _session()
        return bool(session.get("account_uids")) and not banks.active(session)
    except (OSError, ValueError, AttributeError):
        return False          # unknown is not "off"


PROVIDER = Provider(
    id="enablebanking",
    name_key="enablebanking.name",
    kind="automatic",
    ingest_module="connectors.enablebanking.run",
    ingest_order=30,
    settings=(
        Setting("ENABLEBANKING_APP_ID", "str", None, group=GROUP),
        Setting("ENABLEBANKING_PRIVATE_KEY_PATH", "path", "secrets/enablebanking_private.pem",
                group=GROUP, env_only=True),
        Setting("ENABLEBANKING_TX_HISTORY_DAYS", "int", "89", group=GROUP, minimum=1, maximum=89),
        Setting("ENABLEBANKING_SESSION_FILE", "path", "secrets/eb_session.json", group=GROUP,
                env_only=True),
        Setting("ENABLEBANKING_REDIRECT_URL", "url", "https://localhost:8443/callback", group=GROUP),
        Setting("ENABLEBANKING_BANKS_OFF", "list", "", group=GROUP, required=False),
        Setting(ACCOUNT_STALE_DAYS, "int", "2", group=GROUP, minimum=1),
    ),
    freshness_days=4,
    data_sources=("enablebanking",),
    diagnose=diagnose,
    extra_checks=extra_checks,
    cli_modules=("consenso", "link"),
    setup_help_key="enablebanking.setup_help",
    idle=_idle,
)
