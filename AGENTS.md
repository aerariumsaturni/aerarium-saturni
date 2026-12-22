# AGENTS.md

Instructions for an AI agent that has access to this repository and is asked to stand up a dashboard, check one, or change the code. A person can follow the same list: it mirrors [getting started](docs/en/getting-started.md), which explains each step.

## Never read or print

- `.env`: every secret. To know which keys exist, read `.env.example`. To know whether a value is set, run `doctor`: it names keys and never prints values.
- `secrets/`: the Enable Banking private key and the consent session.
- `config/`: what the settings page saved: tokens and keys in `settings.json`, the password hash in `admin.json`. To know what is set, use `doctor` or ask the user to look at the page.
- `backups/`: database dumps.
- `data/`: statements and exports.

Do not paste any of these in a commit, an issue, a log or a reply. Ask the user to edit `.env`, to place files in `secrets/` and `data/` themselves, and to type secrets in the settings page. Ask for a secret only through a private channel your tool provides, never in the chat.

Never ask for, read or store the settings page's setup code or its password. The user reads the code (`docker compose logs control`: do not run it yourself, its output holds the code) and types it, with the password, in the page. If the user forgot the password, tell them to run `docker compose run --rm cli reset-password` themselves.

## Stand up a dashboard

Every command is `docker compose …`: it is the same on Windows, macOS and Linux. Run each step, compare the output with the expected one, and stop at the first mismatch.

1. Check the prerequisites. Run `docker compose version`. Expect version 2 or higher.
2. Clone and create the mounted folders (Docker would create them owned by root on Linux). Run `git status --short`. Expect no output. On PowerShell: `New-Item -ItemType Directory -Force secrets, backups, config, data/alpian/inbox, data/report-fallback, data/import`. On macOS and Linux: `mkdir -p secrets backups config data/alpian/inbox data/report-fallback data/import`.
3. Create `.env`. On PowerShell: `Copy-Item .env.example .env`. On macOS and Linux: `cp .env.example .env`. Ask the user to set `POSTGRES_PASSWORD`, `APP_LANGUAGE` and `APP_TIMEZONE`. Run `docker compose config --services`. Expect the eight service names `postgres`, `metabase`, `api`, `web`, `scheduler`, `monitor`, `control`, `tailscale` in any order (seven, without `metabase`, on a small host: see step 4). A warning about unset variables means `.env` is missing.
4. Start. Run `docker compose up -d --build`. Then run `docker compose ps --services --filter status=running`. Expect eight services: `postgres`, `metabase`, `api`, `web`, `scheduler`, `monitor`, `control`, `tailscale`. On a host with 1 GB of RAM Metabase (over 1 GB) cannot run: first set `COMPOSE_FILE=docker-compose.yml:compose.no-metabase.yml` in `.env` (separator `;` on Windows, or `COMPOSE_PATH_SEPARATOR`), and expect seven services without `metabase`; `config --services` in step 3 then prints seven names too. Nothing alerts for it: `doctor` and the monitor do not use Metabase. Start it on request with `docker compose --profile metabase up -d metabase`. Check with `docker compose -p aerarium-check -f docker-compose.yml -f compose.no-metabase.yml config --services`.
5. Migrate. Run `docker compose run --rm cli migrate`. Expect `The database is up to date.` An older database fails with a message naming `--baseline NNN`: see [upgrading](docs/en/upgrading.md).
6. Verify. Run `docker compose run --rm cli doctor`. Read every `[FAIL]` and `[WARN]` line and its `fix:` line, fix what it names, run it again. Expect `0 failed`. `scheduler.heartbeat` fails until the scheduler has ticked once, about a minute after `up -d`: wait and run it again.
7. Settings page. Run `docker compose run --rm cli doctor` and look at `control.reachable` (PASS: the `control` service answers) and `control.password` (WARN: no password yet). Tell the user to open `http://127.0.0.1:3001`, press the gear in the header, read the setup code with `docker compose logs control` (the line starts with `SETTINGS PAGE`) and choose a password. You do not see, ask for or keep either. Expect `[PASS] control.password` afterwards. If `control.reachable` is WARN, run `docker compose up -d control` and read the logs with the user. Everything else works without the page. The Status page shows the same checks as `doctor` in plain words, lists the database updates waiting and has an "Update the database" button; it also imports old Revolut (CSV) and Buddy Bank (PDF) statements, which the user sends from the page (agents never read those files).
8. Providers. Prefer the page: the user turns each connector on in Connectors and types its secrets there (Flex token, Enable Banking application id and key file, upload token). A change from the page applies without a restart. Never ask for a secret in the chat. The terminal way is the alternative: set `PROVIDER_<ID>_ENABLED=true` and the keys in `.env` (the user types secrets); the scheduler and the monitor read `.env` only when their container is created, so after every `.env` edit run `docker compose up -d`. In both cases run `doctor` afterwards: it shows a `provider.<id>.settings` PASS line. A value saved in the page wins over `.env`. For `enablebanking` the page does the consent: the user presses Connect, chooses the bank, approves it in the bank app and, with an `https` `APP_BASE_URL`, returns to the page by itself. The address `<APP_BASE_URL>/settings/connectors/callback` must be registered as a redirect URL in the Enable Banking Control Panel; the page shows the exact line. Without it the return address is `https://localhost:8443/callback`, and the user pastes the address of the page where the browser stopped. The terminal alternative is in [getting started](docs/en/getting-started.md#banks-through-enable-banking-enablebanking): `docker compose run --rm cli enablebanking consenso rinnova …`, then `… consenso completa …`, then `… consenso stato`. The user opens the authorization address, approves it in the bank app and runs `completa` themselves: never ask for, paste or store the address, the code or a token in the chat. Likewise the user generates tokens (IBKR Flex token, `ALPIAN_UPLOAD_TOKEN`, `claude setup-token`) and enters them in the page or in `.env` themselves.
9. Notifications. Prefer the page: the user opens Alerts, fills in one channel (email or webhook), saves and presses "Send a test", which reports the real outcome without a secret. The user types the secrets, never in the chat. The terminal way is `.env`, one channel: email or webhook. Run `docker compose run --rm monitor --once --dry-run`, then `doctor`. Expect `[PASS] notify.source_broken`.
10. Schedule. Prefer the page: Schedule has a time and days picker for each job; changing a time never starts a job. The terminal way is `.env`. Run `docker compose run --rm scheduler --list`. Expect one row per job (`ingest`, `backup`, `gate-paypal`, `gate-cassa`, `gate-valuta`, `report`) and a `Next run` time.
11. AI (optional). The AI page chooses the engine and shows only its settings. The default is `AI_LLM_PROVIDER=none`. `anthropic-api` needs `ANTHROPIC_API_KEY`. `claude` needs the overlay `compose.claude-cli.yml`, `CLAUDE_CONFIG_DIR` and `COMPOSE_FILE=docker-compose.yml:compose.claude-cli.yml` (separator `;` on Windows), about 4 GB of RAM, and a rebuild. `doctor` must print `[PASS] ai.provider`.
12. Remote access (optional). The user does it in the page: "Remote access", "Turn on", log in to their own Tailscale account with the link, then "Use this address". Never ask for the login link, an auth key or the address in the chat, and do not read `config/remote/`. Check with `docker compose logs --tail 1 tailscale`: expect `remote access: off` before and `remote access: active` after (`login`, `approval` and `https` mean the page is waiting for the user, and says for what). If the page says the service is not running, run `docker compose up -d tailscale`. Do not publish a port on a public interface: the page has a password, and the rest of the dashboard has none unless the user switches on "Ask for the password to open the dashboard" in General, so everyone in that Tailscale network can open it. For other ways: point the user to [hosting](docs/en/hosting/README.md): the guides for a [Raspberry Pi](docs/en/hosting/raspberry-pi.md), a [home computer](docs/en/hosting/home-computer.md) and a [VPS](docs/en/hosting/vps.md) each say what was tried and what was not.
13. Backups. The page can start one (Backup, "Back up now"). From the terminal run `docker compose run --rm --build backup`. Expect a last line starting `=== Backup: OK`. Restore steps are in [getting started](docs/en/getting-started.md#backups-and-restore).

Finish by running `doctor` once more and telling the user the address: `http://127.0.0.1:3001`. The settings page is behind the gear in its header.

## Rules for commands

- After `git pull`: create `config/` if it is missing (step 2), run `docker compose up -d --build`, then `docker compose run --rm cli migrate`: it applies migrations `016`, which the settings page needs, and `017`, for the realized gains on the Investments page (the scheduled jobs work without both). Expect eight services, seven on a small host without Metabase. For a one-off service: `docker compose run --rm --build <service>`. The image must never be stale. Containers from an older `.env` start unchanged.
- Moving an older install: `docker compose down` on the old stack first, disable host timers (they would run every job twice), copy `.env`, `secrets/`, `data/`, `backups/` and `config/` from the old folder (bank key and consent session, unread statements, backups, the settings and password saved from the page; an old install may have no `config/`: then create it with `mkdir -p config` or, on PowerShell, `New-Item -ItemType Directory -Force config`; check with `find secrets data backups config -type f` or, on PowerShell, `Get-ChildItem -Recurse -File secrets, data, backups, config | Resolve-Path -Relative`, which print names only), set `COMPOSE_PROJECT_NAME`, then `docker compose up -d postgres`, `docker compose run --rm --build cli migrate --baseline NNN`, `docker compose run --rm cli migrate`, `docker compose up -d --build`. See [upgrading](docs/en/upgrading.md). Never `docker compose down -v`: it deletes the database volume.
- PSD2: banks allow about 4 accesses a day. The scheduled ingest uses one. Run no more than one manual run per day that includes `enablebanking`, or any other bank provider, and that includes `link fetch`. A run that skips the bank providers (for example `-e INGESTION_SKIP=…` with every bank step listed) is not limited. Renewing a consent (`rinnova`, `completa`) also calls the bank. The page's "Update now" and its renewals count against the same limit. "Update now" is refused when it would leave no room for the scheduled run; a renewal never is.
- To run one source only, use the command each failed alert prints, or `docker compose run --rm -e INGESTION_SKIP=<other steps> ingestion`.

## How to verify

`docker compose run --rm cli doctor` is the check. It prints one `[PASS]`, `[WARN]` or `[FAIL]` line per check, with the fix under it, and exits with 1 if anything fails. It never prints a secret value. The checks are `config.required`, `config.file`, `config.values`, `db.reachable`, `db.migrations`, `providers.enabled`, `provider.<id>.settings`, `notify.source_broken`, `scheduler.heartbeat`, `monitor.heartbeat`, `control.reachable`, `control.password` and `ai.provider`.

## See the dashboard with invented data

To show the web interface without a database, an `.env` or an account, run `docker compose -p aerarium-demo -f compose.demo.yml up -d --build`. Expect `docker compose -p aerarium-demo -f compose.demo.yml ps --format "{{.Service}} {{.Status}}"` to list `demo-api` healthy and `web` up, and the page on `http://127.0.0.1:3002`. Remove it with `docker compose -p aerarium-demo -f compose.demo.yml down --rmi local`. Always give the `-p aerarium-demo`: without it a `COMPOSE_PROJECT_NAME` in `.env` would make the demo share a project with a real install.

## Run the tests

You need Python 3.13 in a virtual environment (see [CONTRIBUTING.md](CONTRIBUTING.md)):

```bash
python -m pytest -q
```

Tests that need PostgreSQL skip themselves when no database is configured. The web tests run from `web/` with `npm test`.

## Add a provider

Follow [writing a provider](docs/en/providers/writing-a-provider.md). A provider is a package under `connectors/<id>/` with a `provider.py` descriptor; it never touches core files. Texts go in `en` and `it`, settings are registered and listed in `.env.example`, and the docs exist in `docs/en` and `docs/it`.

## Contribute

- Leak check. Run `python -m tools.leakcheck .` before every commit, and install the hook once with `python -m tools.install_hooks`. Never bypass the hook. No personal data, no secrets, not even in tests: use invented values.
- DCO. Every commit carries a sign-off: `git commit -s`. The line `Signed-off-by: Name <email>` must match the author. A pull request check fails without it.
- Docs. `docs/en` is the source and `docs/it` a full mirror, section for section, with the same shell blocks. `core/tests/test_docs.py` enforces it.
- Commands in user-facing text are `docker compose …` only. Show PowerShell and POSIX variants where they differ.
- Read [CONTRIBUTING.md](CONTRIBUTING.md) and the [checklist](docs/en/contributing/checklist.md).
