# Writing a provider

A **provider** is a data source: a broker, a bank aggregator, a CSV or PDF import, a
market-data feed. Each one lives in its own package under `connectors/<id>/` and describes
itself with a `provider.py` file. The rest of the system (nightly ingest, monitor, monthly
report, settings) reads that description: **adding a provider never touches core files**.

## The contract

`connectors/<id>/provider.py` exposes one object, `PROVIDER`:

```python
from core.providers import Provider
from core.settings import Setting

PROVIDER = Provider(
    id="example_bank",                      # package name, lowercase
    name_key="example_bank.name",           # i18n key of the display name
    kind="automatic",                       # "automatic" (fetched) or "manual" (uploaded)
    ingest_module="connectors.example_bank.run",  # None = not part of the nightly ingest
    ingest_order=35,                        # position in the nightly ingest (lower runs first)
    settings=(                              # every setting the package reads
        Setting("EXAMPLE_BANK_API_KEY", "str", None, secret=True, group="provider:example_bank"),
    ),
    default_enabled=False,                  # users switch it on in .env
    freshness_days=4,                       # days without new data before "stale"; None = no check
    data_sources=("example_bank",),         # accounts.source values that hold its data
    diagnose=diagnose,                      # error text -> known fix (see below)
    extra_checks=extra_checks,              # provider-specific checks (see below)
    cli_modules=("consent",),               # modules `docker compose run --rm cli` may run
)
```

| Field | Meaning |
|---|---|
| `id` | Unique id, usually the package name. Duplicate ids stop the registry with an error. |
| `name_key` | i18n key of the name shown in alerts, the report and the settings page. |
| `kind` | `automatic` sources are fetched on a schedule; `manual` ones are uploaded by the user and get a month-end banner in the report when missing. |
| `ingest_module` | Module run as `python -m <module>` by the nightly ingest. `None` for one-off tools. |
| `ingest_order` | Order in the nightly ingest. Today: `ecb` 10, `ibkr` 20, `enablebanking` 30, `alpiancsv` 40, pipeline steps 50–60, `benchmark` 70. |
| `settings` | Every configuration key the package reads, registered with `core.settings`. Secrets have `secret=True` and **no default**. |
| `default_enabled` | Whether the provider runs without the user switching it on. Keep it `False` unless every installation needs it. |
| `freshness_days` | Maximum calendar days without new data before the monitor reports the source as stale. Pick a value that absorbs weekends and holidays: at Christmas and Easter, market data can be 6 days old before the next value arrives. `None` skips the check (always for manual sources). |
| `data_sources` | `accounts.source` values whose newest balance, transaction or fetch date measures freshness. |
| `diagnose` | `diagnose(error_text) -> Fix | None`: turns a known error into fix steps. |
| `extra_checks` | `extra_checks(ctx) -> list[Incident]`: checks only this provider knows how to run (for example a consent that expires). |
| `cli_modules` | Modules of `connectors/<id>/` that users may run with `docker compose run --rm cli <id> <module> [args…]`. Each needs a `main(argv)` returning an exit code. Anything not listed is refused. |
| `setup_help_key` | i18n key of the steps to get the values the provider needs (keys, tokens). The settings page shows them while a required value is missing. |
| `terms_key` | i18n key of what the user must know before turning the provider on, for example that the terms of the source may forbid automated use. The settings page shows it while the provider is off. |
| `idle` | `idle() -> bool`: true when the user switched off everything the provider would update, for example every bank. The monitor then expects no new data. |

### Settings the registry adds for you

- `PROVIDER_<ID>_ENABLED` (true/false, default `default_enabled`).
- `PROVIDER_<ID>_FRESHNESS_DAYS` (when `freshness_days` is set), so users can tune it.

Every key, yours and these, must appear in `.env.example` with a one-line English comment;
`core/tests/test_providers.py` fails otherwise.

## Texts and translations

User-facing text goes through `core.i18n.t()`. Put your catalogs in
`connectors/<id>/locales/<lang>.json`; the registry loads them. Prefix every key with your id:

```json
{
  "example_bank.name": "Example Bank",
  "example_bank.fix.key_expired.title": "Example Bank: the API key has expired",
  "example_bank.fix.key_expired.steps": "1. Create a new key in the bank's developer portal.\n2. Set EXAMPLE_BANK_API_KEY in .env.\n3. Run: {command}"
}
```

`en.json` is the reference and must be complete; `it.json` must be complete too. Other
languages may be partial: missing keys fall back to English. A translation must use the same
`{param}` names as English. See `docs/en/contributing/translations.md`.

## `diagnose`: from an error to a fix

The nightly ingest keeps the last error line of each provider (already redacted). The monitor
passes it to `diagnose`; return a `Fix` when you recognise it:

```python
from core.providers import Fix

def diagnose(error: str) -> Fix | None:
    if "KEY_EXPIRED" in error:
        return Fix(title_key="example_bank.fix.key_expired.title",
                   steps_key="example_bank.fix.key_expired.steps",
                   params={})
    return None
```

The monitor renders the fix's title and steps and fills `{provider}` (the display name) and
`{rerun_command}` (the exact command that runs only this provider through the ingestion) in
the texts, so a step can end with `Run only this source again: {rerun_command}`. Params you
put in `Fix.params` win over those two.

On the settings page the user presses buttons instead of typing commands, so give each known fix a
second text with the suffix `.page` in place of `.steps` (`example_bank.fix.key_expired.page`),
such as "Press Manage and replace the key, then press Update now". Without it, a fix that names
`.env` or a command is replaced by a generic text there.

When `diagnose` returns `None`, the monitor shows a generic "re-run only this provider" fix.
A provider run recorded as `partial` (it skipped some of its accounts; the error line says how
many and why) is reported like a failure, and its error line also goes through `diagnose`.

## `extra_checks`: provider-specific incidents

```python
from core.i18n import t
from core.providers import CheckContext, Incident
from core.redact import redact

def extra_checks(ctx: CheckContext) -> list[Incident]:
    # ctx.conn: database connection (read only), ctx.now: aware datetime, ctx.lang: language
    return [Incident(key="limit:example_bank:daily", title=t("example_bank.limit.title", ctx.lang),
                     detail=redact("..."), fix_steps=t("example_bank.limit.steps", ctx.lang))]
```

Incident texts are already translated and passed through `core.redact.redact()`. Never read
the network here: checks must be cheap. Give an incident `alert_type="consent_expiring"` (or
another registered type) to route it differently from `source_broken`; an unregistered type
is sent as `source_broken` and logged. Never put account ids, IBANs or names in an incident:
name the institution and give a count.

**Keys name the provider.** A key is `<prefix>:<provider_id>:<subject>`, for example
`consent:enablebanking:<institution>`. The monitor opens one incident per key and alerts only
when it opens or closes. A check that raises is logged and skipped; it does not stop the
others. Because an incident that is not reported counts as fixed, the monitor keeps every open
incident whose key names the crashed provider open for that cycle (neither closed nor
re-announced), and leaves the other providers' incidents alone. So a key that does not name
your provider closes with a false "recovered" message whenever your check fails. A test over
the registered providers (`core/tests/test_providers.py`) rejects such keys. The keys
`<prefix>:<provider_id>` without a subject (`ingest:`, `stale:`, `upload-rejected:`) belong to
the core checks.

## Platform rules (macOS, Linux, Windows)

- Commands shown to users (fix steps, docs) are `docker compose …` only. Tools that need a
  terminal run through the `cli` service: `docker compose run --rm cli <provider> <command>`.
  Never host scripts, service managers, `cp`, `chmod`, or paths such as a home folder.
- Python code uses `pathlib`, `shutil`, `zoneinfo`; every text file is opened with
  `encoding="utf-8"`; no `subprocess` calls to OS tools. `core/tests/test_portability.py`
  scans every `provider.py`.
- No personal data in code, tests or catalogs: invented names, IDs and amounts only.
- Error texts that reach the database, logs or alerts go through `core.redact.redact()`.

## Tests to copy

- A descriptor test: `registry()` finds your provider, its name exists in `en` and `it`.
- `core/tests/test_providers.py` and `core/tests/test_i18n.py::test_catalog_parity` already
  cover settings, `.env.example` and catalog parity once your package is in `connectors/`.
- One test per `diagnose` rule (error text in, expected keys out) and per `extra_checks`
  case, with invented data.

## Checklist

1. `connectors/<id>/provider.py` with `PROVIDER`.
2. `connectors/<id>/locales/en.json` and `it.json`.
3. Settings in `.env.example` (yours, `PROVIDER_<ID>_ENABLED`, `PROVIDER_<ID>_FRESHNESS_DAYS`).
4. Tests green in a development environment: `python -m pytest connectors/<id> core`
   (images leave tests out, so tests run from a checkout of the repository).
