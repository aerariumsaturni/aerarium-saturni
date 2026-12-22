"""The rows of the connectors page: their state in words, on and off, update now.

A state is worked out from what is true now, not copied from the monitor's incidents: an incident
stays open until the next nightly run or monitor cycle, after its cause may be gone. The same
conditions that open one are read from their source:

- `ingest:<provider>`: the newest run of the provider, runs asked from the page included;
- `consent:enablebanking:<bank>`, `stale:…`: the session file, the last fetch of the accounts;
- `upload-rejected:<provider>`: the newest statement.

An incident of another kind counts while the monitor has seen it since the last run that worked.

A bank is a row of its own, but a run of Enable Banking is recorded as one. A run made for one
bank is recognised by the access it recorded. When a run covered several banks and the data does
not tell whose accounts failed, each row says so instead of blaming one.

Texts are the page's own: the monitor's name terminal commands. Error texts are never passed on,
only the codes `_technical` recognises.
"""

from __future__ import annotations

import contextlib
import logging
import os
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterator
from zoneinfo import ZoneInfo

from connectors.enablebanking import banks, closed, consenso
from connectors.enablebanking.uscita import parse_data
from control import language, settings_api
from control.errors import ApiError
from core import overrides, providers, settings
from core.i18n import format_date, t
from core.jobs import parse_reasons
from core.providers import Provider
from core.redact import redact
from core.state import _aware, _date, _ph, open_incidents, table_exists
from monitor.checks import PARTIAL_INGEST_JOB, data_date
from scheduler import bank_quota, requests

log = logging.getLogger("control")

BANKS = "enablebanking"
ALPIAN = "alpiancsv"
PREFIX = "bank:"
KEY_FILE = "ENABLEBANKING_PRIVATE_KEY_PATH"
SKIP = "INGESTION_SKIP"
# Files of `brand/providers`, without `.svg`. A bank that is not here shows its name.
LOGOS = {"ibkr": "interactive-brokers", ALPIAN: "alpian", "benchmark": "msci"}
BANK_LOGOS = {"revolut": "revolut", "buddy-bank": "buddy-bank", "paypal": "paypal"}
RUNS_READ = 60          # newest runs looked at: weeks of daily ones, or many updates by hand
# Reasons that pass by themselves: the bank's own trouble, its daily limit, our database.
_TEMPORARY = re.compile(r"HTTP (429|5\d\d)\b.*|(HTTP \d{3} )?ASPSP_(ERROR|TIMEOUT|RATE_LIMIT_EXCEEDED)"
                        r"|no answer|access not recorded")
_REFUSED = re.compile(r"HTTP 40[13]\b")
_CODES = re.compile(r"HTTP \d{3}\b(?: [A-Z]+_[A-Z_]+)?(?: x\d+)?|\bASPSP_[A-Z_]+|\[\d{3,5}\]|\bno answer(?: x\d+)?"
                    r"|\b[A-Z][A-Za-z]*(?:Error|Exception)\b")
_SKIPPED = re.compile(r"skipped=(\d+) total=\d+")


def now() -> datetime:
    return datetime.now(timezone.utc)


def connect() -> Any:
    """A connection for one request: short waits, so that a page never hangs on the database."""
    import psycopg

    from core.db import pg_conninfo
    return psycopg.connect(**pg_conninfo(), connect_timeout=5, options="-c statement_timeout=10000")


@contextlib.contextmanager
def database() -> Iterator[Any]:
    try:
        conn = connect()
    except Exception as exc:  # noqa: BLE001 - its text names the host and the user
        log.warning("database unavailable (%s)", type(exc).__name__)
        raise ApiError("database_unavailable") from None
    try:
        yield conn
    finally:
        conn.close()


def has_requests(conn: Any) -> bool:
    """Migration 016 is applied."""
    return table_exists(conn, "job_requests") and table_exists(conn, "bank_accesses")


def need_requests(conn: Any) -> None:
    if not has_requests(conn):
        raise ApiError("database_update_needed")


# ------------------------------------------------------------------------- what is configured

def _value(key: str) -> Any:
    """A setting, or its default when the value in `.env` is not valid: the page must open."""
    try:
        return settings.get(key)
    except ValueError:
        definition = settings.definition(key)
        return settings._convert(definition, definition.default) if definition.default else None


def _skipped() -> list[str]:
    return [name.strip() for name in os.environ.get(SKIP, "").split(",") if name.strip()]


def is_on(provider: Provider) -> bool:
    return bool(_value(provider.enabled_setting)) and provider.id not in _skipped()


def missing(provider: Provider, lang: str) -> list[dict[str, Any]]:
    """The required values that are not there. `upload`: a file, sent to its own endpoint."""
    wanted = [s for s in provider.settings
              if s.default is None and s.required and not os.environ.get(s.key, "").strip()]
    if provider.id == BANKS and not Path(_value(KEY_FILE)).is_file():
        wanted.append(settings.definition(KEY_FILE))
    found = []
    for setting in wanted:
        label, help_text = settings_api.label_and_help(setting, lang)
        found.append({"key": setting.key, "label": label, "help": help_text,
                      "secret": setting.secret, "upload": setting.key == KEY_FILE})
    return found


def need_keys(provider_id: str) -> None:
    lacking = missing(providers.get_provider(provider_id), language())
    if lacking:
        raise ApiError("not_set_up", missing=lacking)


def need_on(provider_id: str) -> None:
    if not is_on(providers.get_provider(provider_id)):
        raise ApiError("connector_off")


def country_of(bank: str) -> str:
    """The country a connected bank was connected with, "" if unknown."""
    try:
        return banks.country_of(read_session(), bank) or ""
    except (OSError, ValueError):
        return ""


def check_database() -> None:
    """The database is there and can record a bank access."""
    with database() as conn:
        need_requests(conn)


def read_session() -> dict:
    """The bank consents, from the file every run reads. Raises `OSError` or `ValueError`."""
    state = consenso.carica(consenso.STATE_FILE)
    if not isinstance(state, dict):
        raise ValueError("not a session file")
    return state


def bank_slugs(state: dict) -> dict[str | None, str]:
    """The rows of the page: bank name -> slug; None for the accounts tied to no bank."""
    rows: dict[str | None, str] = dict(banks.slugs(state))
    if banks.unassigned(state):
        rows[None] = banks.UNASSIGNED
    return rows


def _listed() -> list[Provider]:
    """What the page shows: `ecb` is always on; a provider without an ingest step is a tool."""
    found = [p for p in providers.registry().values() if p.ingest_module and p.id != "ecb"]
    return sorted(found, key=lambda p: (p.ingest_order, p.id))


# ---------------------------------------------------------------------------- what happened

@dataclass(frozen=True)
class Run:
    status: str
    error: str
    exit_code: int | None
    started: datetime
    finished: datetime
    banks: frozenset[str] | None = None       # slugs, when it was for some banks only

    def covers(self, slug: str) -> bool:
        return self.banks is None or slug in self.banks

    @property
    def day(self) -> date:
        """The day the connector writes in `accounts.ultimo_fetch`: the container's own."""
        return self.started.astimezone().date()

    @property
    def reasons(self) -> dict[str, int]:
        return parse_reasons(self.error)

    @property
    def skipped(self) -> int:
        found = _SKIPPED.search(self.error)
        return int(found[1]) if found else sum(self.reasons.values())

    @property
    def temporary(self) -> bool:
        return bool(self.reasons) and all(_TEMPORARY.fullmatch(r) for r in self.reasons)

    @property
    def refused(self) -> bool:
        """The bank refused access, and nothing else went wrong."""
        return bool(self.reasons) and all(_REFUSED.match(r) for r in self.reasons)


def _runs(conn: Any, provider_id: str) -> list[Run]:
    """The newest runs of a provider, newest first."""
    if not (table_exists(conn, "job_runs") and table_exists(conn, "provider_runs")):
        return []
    ph = _ph(conn)
    rows = conn.execute(
        "SELECT p.status, p.error, p.exit_code, j.job, j.started_at, j.finished_at "
        "FROM provider_runs p JOIN job_runs j ON j.id = p.job_run_id "
        f"WHERE p.provider_id = {ph} AND p.status IN ('ok', 'failed', 'partial') "
        f"ORDER BY p.id DESC LIMIT {RUNS_READ}", (provider_id,)).fetchall()
    accesses: list[tuple[str, datetime]] = []
    asked: list[tuple[str, datetime, datetime | None]] = []
    partial = [_aware(row[4]) for row in rows if row[3] == PARTIAL_INGEST_JOB]
    if provider_id == BANKS and partial and has_requests(conn):
        since = min(partial) - timedelta(minutes=5)
        since = since.isoformat() if ph == "?" else since
        accesses = [(bank, _aware(at)) for bank, at in conn.execute(
            f"SELECT bank, at FROM bank_accesses WHERE kind = 'manual' AND at >= {ph}",
            (since,)).fetchall()]
        # a run that stopped before its first call recorded no access: the request names the bank
        asked = [(requests._decode(p).get("bank"), _aware(a), _aware(b)) for p, a, b in conn.execute(
            "SELECT params, started_at, finished_at FROM job_requests WHERE job = 'ingest-bank' "
            f"AND started_at >= {ph}", (since,)).fetchall()]
    found = []
    for status, error, exit_code, job, started, finished in rows:
        started = _aware(started)
        finished = _aware(finished) or started
        own = None
        if job == PARTIAL_INGEST_JOB:
            own = ({bank for bank, at in accesses if started <= at <= finished}
                   or {bank for bank, a, b in asked if a <= started and (b is None or b >= finished)})
        found.append(Run(status, error or "", exit_code, started, finished,
                         frozenset(own) if own else None))
    return found


def _technical(run: Run) -> str:
    """The codes in a stored error, and nothing else of it."""
    codes = _CODES.findall(run.error)
    skipped = _SKIPPED.search(run.error)
    parts = ([skipped[0]] if skipped else []) + codes
    if run.status == "failed" and run.exit_code is not None:
        parts.append(f"exit {run.exit_code}")
    return redact(", ".join(dict.fromkeys(parts))) or run.status


# --------------------------------------------------------------------------------- the rows

@dataclass(frozen=True)
class Account:
    """A stored bank account. `parent`: what the bank calls one account may be stored as one per
    currency, under the names `<parent>:<currency>`."""
    id: int
    parent: str
    fetched: date | None


@dataclass
class State:
    """What a row says. `renew`: a new approval is what helps; `update`: whether a run can."""
    state: str = "works"
    summary: str = ""
    detail: str | None = None
    fix_steps: str | None = None
    technical: str | None = None
    renew: bool = False
    update: bool = True


@dataclass
class Page:
    """The data of one answer, read once."""
    conn: Any
    now: datetime
    lang: str
    zone: ZoneInfo = field(init=False)

    def __post_init__(self) -> None:
        self.zone = ZoneInfo(_value("APP_TIMEZONE"))
        self.incidents = open_incidents(self.conn)
        self.seen = {}
        if self.incidents:
            self.seen = {key: _aware(at) for key, at in self.conn.execute(
                "SELECT key, last_seen_at FROM incidents WHERE closed_at IS NULL").fetchall()}
        self.can_ask = has_requests(self.conn)
        self.open: list[tuple[int, str, dict]] = []
        if self.can_ask:
            self.open = [(i, job, requests._decode(p) or {}) for i, job, p in self.conn.execute(
                "SELECT id, job, params FROM job_requests WHERE status IN ('queued', 'running') "
                "ORDER BY id").fetchall()]

    # -- words
    def say(self, key: str, **params: Any) -> str:
        return t(f"control.connector.{key}", self.lang, **params)

    def count(self, key: str, n: int, **params: Any) -> str:
        return self.say(f"{key}_one" if n == 1 else key, count=n, **params)

    def day(self, when: datetime | date) -> str:
        if isinstance(when, datetime):
            when = when.astimezone(self.zone).date()
        return format_date(when, self.lang)

    def time(self, when: datetime) -> str:
        return f"{self.day(when)} {when.astimezone(self.zone):%H:%M}"

    def attention(self, key: str, **params: Any) -> State:
        """The three texts of `control.connector.<key>`."""
        return State("attention", self.say(f"{key}.summary", **params),
                     self.say(f"{key}.detail", **params), self.say(f"{key}.fix", **params))

    def count_attention(self, key: str, n: int) -> State:
        """`attention`, with a summary that counts."""
        return State("attention", self.count(f"{key}.summary", n), self.say(f"{key}.detail"),
                     self.say(f"{key}.fix"))

    def works(self, detail: str | None = None, technical: str | None = None) -> State:
        return State("works", self.say("works.summary"), detail, None, technical)

    # -- shared pieces
    def today(self) -> date:
        return self.now.astimezone(self.zone).date()

    def waiting(self, provider_id: str) -> str:
        """No run yet: when the first one comes."""
        when = bank_quota.next_ingest(self.conn, self.now, provider_id)
        return self.say("waiting.scheduled", when=self.time(when)) if when else self.say("waiting.never")

    def other_incident(self, prefix: str, known: tuple[str, ...], subject: str | None,
                       worked: datetime | None) -> State | None:
        """An open incident of a kind this module does not work out by itself. The page has no
        text for it: the monitor's is shown, unless it names a terminal command."""
        for incident in self.incidents:
            kind, _, rest = incident["key"].partition(":")
            owner, _, about = rest.partition(":")
            if owner != prefix or not about or kind in known or (subject and about != subject):
                continue
            if worked and self.seen[incident["key"]] < worked:
                continue
            fix = incident["fix_steps"] or ""
            return State("attention", incident["title"], incident["detail"],
                         self.say("other.fix") if "docker" in fix or not fix else fix)
        return None

    def request_of(self, covers: Callable[[str, dict], bool]) -> int | None:
        return next((i for i, job, params in self.open if covers(job, params)), None)


def _row(row_id: str, provider: Provider, state: State, actions: list[str], **values: Any) -> dict:
    row = {"id": row_id, "provider": provider.id, "bank": None, "country": None, "name": "",
           "logo": LOGOS.get(provider.id), "kind": provider.kind, "state": state.state,
           "summary": state.summary, "detail": state.detail, "fix_steps": state.fix_steps,
           "technical": state.technical, "last_update": None, "consent_from": None, "consent_until": None,
           "left_out": [],
           "accounts": None, "actions": actions, "missing": [], "update_available_at": None,
           "request_id": None}
    return {**row, **values}


def _iso(value: datetime | date | None) -> str | None:
    if isinstance(value, datetime):
        value = value.astimezone(timezone.utc)
    return value.isoformat() if value else None


def _off_state(page: Page, provider: Provider) -> State:
    terms = t(provider.terms_key, page.lang) if provider.terms_key else None
    return State("off", page.say("off.summary"), page.say("off.detail"), terms)


def _setup_state(page: Page, provider: Provider, lacking: list[dict]) -> State:
    names = ", ".join(item["label"] for item in lacking)
    steps = (t(provider.setup_help_key, page.lang) if provider.setup_help_key
             else page.say("setup.fix"))
    return State("setup", page.say("setup.summary"), page.say("setup.detail", names=names), steps,
                 update=False)


# -- a source that is not a bank

def _page_fix(page: Page, provider: Provider, error: str) -> tuple[str, str] | None:
    """Title and steps for an error the provider knows. Its catalog keeps the page's steps next
    to the monitor's, as `<fix>.page` beside `<fix>.steps`."""
    fix = provider.diagnose(redact(error) or "") if error else None
    if fix is None:
        return None
    title = t(fix.title_key, page.lang, **fix.params)
    key = fix.steps_key.removesuffix(".steps") + ".page"
    steps = t(key, page.lang, **fix.params)
    if steps == key:
        steps = t(fix.steps_key, page.lang, **fix.params)
        if "docker" in steps or ".env" in steps or "{" in steps:
            steps = page.say("failed.fix")
    return title, steps


def _automatic_state(page: Page, provider: Provider, runs: list[Run], latest: date | None) -> State:
    run = runs[0] if runs else None
    limit = provider.freshness_days and _value(provider.freshness_setting)
    age = (page.today() - latest).days if latest else None
    stale = limit is not None and (age is None or age > limit)
    detail = technical = None
    if run and run.status != "ok":
        technical = _technical(run)
        if run.temporary:
            detail = page.count("skipped", run.skipped)
        else:
            known = _page_fix(page, provider, run.error)
            state = (page.count_attention("partial", run.skipped) if run.status == "partial"
                     else page.attention("failed", when=page.time(run.started)))
            if known:
                state.summary, state.fix_steps = known
            state.technical = technical
            return state
    if stale and (run or latest):       # with neither, it was only just switched on
        state = (page.attention("no_data") if latest is None else
                 page.attention("stale", days=age, date=page.day(latest)))
        state.technical = technical
        return state
    worked = next((r.finished for r in runs if r.status == "ok"), None)
    other = page.other_incident(provider.id, (), None, worked)
    if other:
        return other
    if run is None and latest is None:
        detail = page.waiting(provider.id)
    return page.works(detail, technical)


def _manual_state(page: Page, provider: Provider, runs: list[Run], uploads: list[tuple],
                  latest: date | None) -> State:
    if uploads and uploads[0][1] == "rejected":
        return page.attention("rejected")
    if runs and runs[0].status != "ok":
        state = page.attention("inbox")
        state.technical = _technical(runs[0])
        return state
    if not uploads and latest is None:
        return State("setup", page.say("no_statement.summary"), page.say("no_statement.detail"))
    moved = next((row[2] for row in uploads if row[1] == "accepted" and row[2]), latest)
    return page.works(page.say("statement.detail", date=page.day(_date(moved))) if moved else None)


def _uploads(conn: Any, provider_id: str) -> list[tuple]:
    if not table_exists(conn, "manual_uploads"):
        return []
    return conn.execute(
        f"SELECT received_at, status, last_movement FROM manual_uploads WHERE provider_id = {_ph(conn)} "
        "ORDER BY received_at DESC, id DESC LIMIT 50", (provider_id,)).fetchall()


def _accounts(conn: Any, provider: Provider) -> int | None:
    if not provider.data_sources or not table_exists(conn, "accounts"):
        return None
    marks = ", ".join(_ph(conn) for _ in provider.data_sources)
    return conn.execute(f"SELECT COUNT(*) FROM accounts WHERE source IN ({marks})",
                        tuple(provider.data_sources)).fetchone()[0] or None


def _source_row(page: Page, provider: Provider) -> dict:
    lacking = missing(provider, page.lang)
    runs = _runs(page.conn, provider.id)
    latest = data_date(page.conn, provider)
    manual = provider.kind == "manual"
    uploads = _uploads(page.conn, provider.id) if manual else []
    moments = [r.finished for r in runs if r.status != "failed"] if not manual else [
        _aware(row[0]) for row in uploads if row[1] == "accepted"]
    if not is_on(provider):
        state, actions = _off_state(page, provider), ["turn_on", "manage"]
    elif lacking:
        state, actions = _setup_state(page, provider, lacking), ["manage", "turn_off"]
    elif manual:
        state = _manual_state(page, provider, runs, uploads, latest)
        actions = ["upload", "manage", "turn_off"]
    else:
        state = _automatic_state(page, provider, runs, latest)
        actions = ["update", "manage", "turn_off"]
    return _row(provider.id, provider, state, actions, name=t(provider.name_key, page.lang),
                accounts=_accounts(page.conn, provider), missing=lacking,
                last_update=_iso(moments[0] if moments else latest),
                request_id=page.request_of(lambda job, params: job == "ingest-all"
                                           or params.get("provider") == provider.id))


# -- the banks

class BankPage:
    """What the rows of the banks share."""

    def __init__(self, page: Page, provider: Provider, state: dict):
        self.page, self.provider, self.session = page, provider, state
        self.rows = bank_slugs(state)
        self.off = banks.switched_off(state)
        self.on = is_on(provider)
        self.active = [slug for name, slug in self.rows.items() if name not in self.off]
        self.missing = missing(provider, page.lang)
        self.runs = _runs(page.conn, provider.id)
        self.consents = {c.banca: c for c in consenso.consensi(state)}
        self.plan = bank_quota.schedule(page.conn, page.now)
        self.stored: dict[str, list[Account]] = {}
        if table_exists(page.conn, "accounts"):
            for id_, account, institution, day in page.conn.execute(
                    "SELECT id, name, institution, ultimo_fetch FROM accounts "
                    "WHERE source = 'enablebanking' ORDER BY id").fetchall():
                self.stored.setdefault(institution or "", []).append(
                    Account(id_, account.partition(":")[0], day and _date(day)))
        self._outside: dict[str, list[Account]] = {}

    def days_of(self, name: str | None) -> list[date]:
        """The last fetch of each account of a bank. Accounts tied to no bank carry the name an
        older version guessed: only those that belong to no connected bank are theirs."""
        if name is not None:
            outside = self.outside(name)
            return [a.fetched for a in self.accounts_of(name) if a.fetched and a not in outside]
        own = {banks.display_name(n) for n in self.rows if n is not None}
        return [a.fetched for inst, accounts in self.stored.items() if inst not in own
                for a in accounts if a.fetched]

    def accounts_of(self, name: str) -> list[Account]:
        return self.stored.get(banks.display_name(name), [])

    def expected(self, name: str) -> int:
        """How many accounts the consent of a bank covers."""
        return len(self.session["banche"][name].get("account_uids") or [])

    def outside(self, name: str) -> list[Account]:
        """The stored accounts the consent in force does not cover: closed, or not approved again.
        Known once a run has read as many accounts as the consent covers; empty until then. The
        day is all that is stored of a fetch, so runs count from the day after the approval: on
        the same day an account read under the old consent looks like one read under the new. One
        that no run followed (closed here, or older than the date of the fetch) counts only while
        its last balance is not 0."""
        if name not in self._outside:
            self._outside[name] = self._find_outside(name)
        return self._outside[name]

    def _find_outside(self, name: str) -> list[Account]:
        given, slug, stored = self.updated(name), self.rows[name], self.accounts_of(name)
        if given is None or not self.expected(name):
            return []
        if None in self.rows and None not in self.off:
            return []               # an account tied to no bank may carry this bank's name
        for run in self.runs:
            if run.status == "failed" or not run.covers(slug) \
                    or run.day <= given.astimezone().date():
                continue
            read = {a.parent for a in stored if a.fetched and a.fetched >= run.day}
            if len(read) >= self.expected(name):
                break
        else:
            return []
        rest = [a for a in stored if a.parent not in read]
        balances = closed.last_balances(self.page.conn, [a.id for a in rest if not a.fetched])
        return [a for a in rest if a.fetched or balances.get(a.id, (0,))[0]]

    def left_accounts(self, name: str) -> list[dict]:
        """`outside`, with what helps the user recognise them. Never the bank's identifiers."""
        outside = self.outside(name)
        balances = closed.last_balances(self.page.conn, [a.id for a in outside])
        found = []
        for account in outside:
            amount, currency, day = balances.get(account.id, (None, None, None))
            found.append({"id": account.id, "currency": currency, "balance": amount, "date": day})
        return found

    def updated(self, name: str | None) -> datetime | None:
        """When the consent of a bank was last given."""
        record = self.session["banche"][name] if name is not None else {}
        return parse_data(record.get("aggiornato"))

    def only(self, run: Run, slug: str) -> bool:
        """Whether the run read this bank alone, so that whatever went wrong is this bank's. The
        switches say it only for a run after their last change: one before it may have read banks
        or old accounts that are off now."""
        if run.banks == {slug}:
            return True
        changed = overrides.changed_at(banks.BANKS_OFF)
        return self.active == [slug] and (changed is None or changed <= run.started)

    def left_out(self, run: Run, name: str | None) -> int | None:
        """How many accounts of the bank the run skipped; None if the data does not tell."""
        slug = self.rows[name]
        if self.only(run, slug):
            return run.skipped
        if name is None:            # by elimination, when every other bank got all its accounts
            others = [self.left_out(run, n) for n, s in self.rows.items() if n is not None and s in self.active]
            return run.skipped if others and all(n == 0 for n in others) else None
        days = self.days_of(name)
        earlier = any(r.day == run.day and r is not run and r.status != "failed" and r.covers(slug)
                      for r in self.runs if r.started < run.started)
        if earlier or not days or len(days) < self.expected(name):
            return None             # fetched today, but by which run? or never stored at all
        return sum(day < run.day for day in days)

    # -- the state of one bank

    def state(self, name: str | None) -> State:
        page, slug = self.page, self.rows[name]
        if not self.on or name in self.off:
            return _off_state(page, self.provider)
        if self.missing:
            return _setup_state(page, self.provider, self.missing)
        expiry = self._consent(name)
        if expiry and not expiry.update:
            return expiry
        run = next((r for r in self.runs if r.covers(slug)), None)
        given = self.updated(name)
        days = self.days_of(name)
        limit = _value("PROVIDER_ENABLEBANKING_ACCOUNT_STALE_DAYS")
        old = [day for day in days if (page.today() - day).days > limit]
        if given and (run is None or given > run.started):
            # Approved after the last run began (it had already read the old accounts): what that run says, and how old the data is, belong to
            # the consent before. Not for ever, or a scheduler that stopped would go unnoticed.
            if not old or page.now - given <= timedelta(days=limit):
                text = page.say("connected.detail", date=page.day(given))
                if expiry:
                    return expiry
                return page.works(text if run or days else page.waiting(self.provider.id))
            run = None
        note = technical = None
        if run and run.status != "ok":
            technical = _technical(run)
            problem = self._problem(run, name)
            if isinstance(problem, State):
                problem.technical = technical
                return problem
            note = problem
            technical = technical if note else None
        outside = self.outside(name) if name else []
        if outside and not expiry:
            state = page.count_attention("outside", len(outside))
            state.technical = technical
            return state
        if old:
            accounts = page.count("stale_accounts", len(old))
            state = page.attention("stale_bank", accounts=accounts, date=page.day(min(old)))
            state.technical = technical
            return state
        worked = next((r.finished for r in self.runs if r.status == "ok" and r.covers(slug)), None)
        other = page.other_incident(BANKS, ("consent", "stale"), name or "", worked) if name else None
        if other or expiry:
            return other or expiry
        if run is None and not days:
            note = page.waiting(self.provider.id)
        return page.works(note, technical)

    def _consent(self, name: str | None) -> State | None:
        """The approval has ended (`update` is then False) or is about to."""
        page = self.page
        consent = self._consent_of(name)
        remaining = consenso.giorni_rimanenti(consent, page.now) if consent else None
        if remaining is None:
            return None
        date_ = page.day(consent.valid_until)
        if consent.scaduto(page.now):
            state = page.attention("expired", date=date_)
            state.update = False
        elif remaining <= _value("CONSENT_WARNING_DAYS"):
            state = page.attention("expiring", date=date_)
            state.summary = (page.say("expiring.today") if remaining == 0
                             else page.count("expiring.days", remaining))
        else:
            return None
        state.renew = True
        return state

    def _consent_of(self, name: str | None) -> Any:
        if name is not None:
            return self.consents.get(name)
        # older files: consents without accounts of their own; the first to end counts
        loose = [c for c in self.consents.values() if c.banca not in self.rows and c.valid_until]
        return min(loose, key=lambda c: c.valid_until, default=None)

    def _problem(self, run: Run, name: str | None) -> State | str | None:
        """What a run that did not fully work means for this bank: a state to show, a line to add
        to "works" (a temporary error; old data is judged by the caller), or None (not this bank)."""
        page, when = self.page, self.page.time(run.started)
        count = self.left_out(run, name) if run.status == "partial" or run.temporary else None
        alone = self.only(run, self.rows[name])
        if run.status == "partial" and count == 0:
            return None
        if run.temporary:
            return (page.count("skipped", count) if count
                    else page.count("skipped_unknown", run.skipped))
        if alone and run.refused:
            state = page.attention("refused", when=when)
            state.renew = True
            return state
        if run.status == "partial":
            if count:
                state = page.count_attention("partial", count)
                state.renew = run.refused
                return state
            return page.attention("partial_unknown", when=when,
                                  accounts=page.count("accounts", run.skipped))
        return page.attention("failed" if alone else "failed_unknown", when=when)

    # -- the row

    def last_update(self, name: str | None) -> datetime | date | None:
        """The end of the last run that reached the bank; the day alone when no run is on record."""
        days = self.days_of(name)
        if not days:
            return None
        newest = max(days)
        for run in self.runs:
            if run.status != "failed" and run.covers(self.rows[name]) and run.day <= newest:
                return run.finished
        return newest

    def available_at(self, slug: str) -> datetime | None:
        """When an update may start, None if now, `NEVER` if the schedule leaves no room. The
        accounts tied to no bank are updated with every bank that is on: each must have room."""
        called = [slug] if slug != banks.UNASSIGNED else banks.active(self.session)
        return bank_quota.when_available(self.page.conn, called, self.page.now, self.plan)

    def row(self, name: str | None) -> dict:
        page, slug = self.page, self.rows[name]
        state = self.state(name)
        record = self.session["banche"][name] if name is not None else {}
        if state.state == "off":
            actions = ["turn_on"] + (["manage"] if name else [])
        elif state.state == "setup":
            actions = ["manage", "turn_off"]
        elif name is None:
            actions = ["update", "turn_off"]
            hint = page.say("unassigned.detail")
            if state.state == "attention":
                state.fix_steps = page.say("unassigned.fix")
            else:
                state.detail = f"{state.detail} {hint}" if state.detail else hint
        else:
            actions = (["renew"] if state.renew else []) + (["update"] if state.update else [])
            actions += [a for a in ("renew", "manage", "turn_off") if a not in actions]
        consent = self._consent_of(name)
        when = self.available_at(slug) if "update" in actions and page.can_ask else None
        if when == bank_quota.NEVER:            # no time to show: the row says why
            when = None
            actions.remove("update")
            state.detail = " ".join(filter(None, (state.detail, page.say("no_room"))))
        base = banks.slug(banks.display_name(record.get("aspsp") or name)) if name else ""
        return _row(
            PREFIX + slug, self.provider, state, actions,
            bank=name, country=record.get("paese"), name=name or page.say("unassigned.name"),
            logo=BANK_LOGOS.get(base), last_update=_iso(self.last_update(name)),
            consent_from=_iso(self.updated(name)) if consent else None,
            consent_until=_iso(consent.valid_until) if consent else None,
            left_out=self.left_accounts(name) if name and state.state != "off" else [],
            accounts=len(record.get("account_uids") or [] if name else banks.unassigned(self.session)),
            missing=self.missing,
            update_available_at=_iso(when),
            request_id=page.request_of(lambda job, params: job == "ingest-all" or params.get("bank") == slug
                                       or params.get("provider") == BANKS))


def _bank_rows(page: Page, provider: Provider) -> list[dict]:
    try:
        found = BankPage(page, provider, read_session())
    except (OSError, ValueError):
        on = is_on(provider)
        state = page.attention("session") if on else _off_state(page, provider)
        return [_row(provider.id, provider, state, ["manage", "turn_off"] if on else ["turn_on", "manage"],
                     name=t(provider.name_key, page.lang), missing=missing(provider, page.lang))]
    if found.rows:
        return [found.row(name) for name in found.rows]
    if not found.on:
        state, actions = _off_state(page, provider), ["turn_on", "connect", "manage"]
    else:
        actions = ["connect", "manage", "turn_off"]
        state = (_setup_state(page, provider, found.missing) if found.missing else
                 State("setup", page.say("no_bank.summary"), page.say("no_bank.detail")))
    return [_row(provider.id, provider, state, actions, name=t(provider.name_key, page.lang),
                 missing=found.missing)]


def _all_rows(conn: Any) -> list[dict]:
    page = Page(conn, now(), language())
    rows: list[dict] = []
    for provider in _listed():
        rows += _bank_rows(page, provider) if provider.id == BANKS else [_source_row(page, provider)]
    return rows


def list_connectors() -> list[dict]:
    with database() as conn:
        return _all_rows(conn)


# ------------------------------------------------------------------------------- update now

def _find(rows: list[dict], row_id: str) -> dict:
    row = next((r for r in rows if r["id"] == row_id), None)
    if row is None:
        raise ApiError("unknown_connector")
    return row


def request_update(row_id: str) -> int:
    """Ask the scheduler to update one row; returns the request, the running one if there is."""
    with database() as conn:
        row = _find(_all_rows(conn), row_id)
        if row["state"] == "off":
            raise ApiError("connector_off")
        if row["state"] == "setup" and row["missing"]:
            raise ApiError("not_set_up", missing=row["missing"])
        if row_id == PREFIX + banks.UNASSIGNED:
            job, params = "ingest-provider", {"provider": BANKS}
        elif row["bank"] is not None:
            job, params = "ingest-bank", {"bank": row_id.removeprefix(PREFIX)}
        else:
            job, params = "ingest-provider", {"provider": row_id}
        ready, when = has_requests(conn), None
        if ready:
            running = requests.find_open(conn, job, params)
            if running is not None:     # before the quota, which that run has already used
                return running
            when = bank_quota.available_at(conn, job, params, now())
        expired = row["consent_until"] and datetime.fromisoformat(row["consent_until"]) < now()
        if when == bank_quota.NEVER and not expired:
            raise ApiError("no_room")
        if "update" not in row["actions"]:
            raise ApiError("not_updatable")
        need_requests(conn)
        if when is not None:
            raise ApiError("over_quota", {"when": bank_quota.format_time(when, language())},
                           update_available_at=_iso(when))
        return requests.enqueue(conn, job, params, now=now())


def request_outcome(request_id: str) -> dict[str, Any] | None:
    """`{status, detail}`, None if there is no such request."""
    with database() as conn:
        need_requests(conn)
        if not re.fullmatch(r"[0-9]{1,18}", request_id):
            return None
        found = requests.get(conn, int(request_id))
    return found and {"status": found["status"], "detail": found["detail"]}


def close_accounts(row_id: str, accounts: list[int]) -> None:
    """The user says these accounts are closed. Only those the row lists can be."""
    with database() as conn:
        row = _find(_all_rows(conn), row_id)
        if not accounts or not set(accounts) <= {a["id"] for a in row["left_out"]}:
            raise ApiError("account_changed")
        closed.close(conn, accounts, now().astimezone(ZoneInfo(_value("APP_TIMEZONE"))).date())


# ------------------------------------------------------------------------------- on and off

def set_enabled(row_id: str, enabled: bool, confirm: Callable[[], None]) -> None:
    """Switch a row. `confirm` is called just before the file is written (`overrides.save`)."""
    bank = row_id.startswith(PREFIX)
    provider = next((p for p in _listed() if p.id == (BANKS if bank else row_id)), None)
    if provider is None:
        raise ApiError("unknown_connector")

    def changes() -> tuple[dict[str, str | None], list[str]]:
        new: dict[str, str | None] = {}
        reset: list[str] = []

        def put_list(key: str, items: list[str]) -> None:
            if items:
                new[key] = ",".join(items)
            elif (overrides.without_page(key) or "").strip():
                new[key] = None                 # "removed": hides the value of `.env`
            else:
                reset.append(key)

        was_on = is_on(provider)
        if bank:
            try:
                state = read_session()
            except (OSError, ValueError):
                raise ApiError("session_file") from None
            slugs, slug = bank_slugs(state), row_id.removeprefix(PREFIX)
            if slug not in slugs.values():
                raise ApiError("unknown_connector")
            off = banks.off_after(state, slug, not enabled)
            if enabled and not was_on:          # the others were off too: they stay so
                off += [s for s in slugs.values() if s != slug and s not in off]
            put_list(banks.BANKS_OFF, off)
        if enabled or not bank:
            new[provider.enabled_setting] = "true" if enabled else "false"
        if enabled and provider.id in _skipped():
            put_list(SKIP, [name for name in _skipped() if name != provider.id])
        return new, reset

    settings_api.store(changes, confirm)


def switch_on_connected(bank: str) -> None:
    """A bank the user has just connected is on, whatever was off before. Best effort: the
    consent is saved, and the row offers "turn on" if this fails."""
    try:
        state = read_session()
        slug = banks.slugs(state)[bank]
        if not is_on(providers.get_provider(BANKS)) or bank in banks.switched_off(state):
            set_enabled(PREFIX + slug, True, lambda: None)
    except Exception as exc:  # noqa: BLE001
        log.error("the bank just connected could not be switched on (%s)", type(exc).__name__)
