# Getting started

This page takes you from nothing to a dashboard that runs on your own machine. Every step ends with a **Check:** a command and the output you should see. If a check does not match, fix that step before you go on. An AI agent with access to the repository can follow the same page: [AGENTS.md](../../AGENTS.md) is its checklist.

Plan for about half an hour. Most of it goes to the provider accounts, not to the software.

## Prerequisites

You need two programs, on Windows, macOS or Linux:

- Docker with Compose v2 or later (Docker Desktop, or Docker Engine with the Compose plugin);
- Git.

Nothing else is installed on the host: Python, PostgreSQL and the dashboard all run in containers.

**Check:**

```bash
docker compose version
```

```text
Docker Compose version v2.x.x
```

The version number may differ; it must be 2 or higher. Check Git too with `git --version`.

## Clone

```bash
git clone https://github.com/aerariumsaturni/aerarium-saturni.git
cd aerarium-saturni
```

Create the folders Compose mounts. If a folder is missing, Docker creates it when the stack starts, and on Linux it belongs to root, so you cannot drop a statement into `data/alpian/inbox` without administrator rights. On Windows, in PowerShell:

```powershell
New-Item -ItemType Directory -Force secrets, backups, config, data/alpian/inbox, data/report-fallback, data/import
```

On macOS and Linux:

```bash
mkdir -p secrets backups config data/alpian/inbox data/report-fallback data/import
```

**Check:**

```bash
git status --short
```

The command prints nothing: the code is cloned, and the folders are git-ignored.

## Write .env

All settings live in one file, `.env`. Copy the example. On Windows, in PowerShell:

```powershell
Copy-Item .env.example .env
```

On macOS and Linux:

```bash
cp .env.example .env
```

Open `.env` in a text editor and set the minimal keys:

| Key | What to put |
|---|---|
| `POSTGRES_PASSWORD` | A long random value, for example from a password manager. The database does not start without it, and the value only applies to a database created with it. |
| `APP_LANGUAGE` | `en` or `it`: the language of the dashboard, the settings page, alerts and the monthly report. |
| `APP_TIMEZONE` | Your IANA time zone, for example `Europe/Rome`. The schedule runs in this zone. |
| `TOPUP_OWNER_NAMES` | Optional. The names on your own accounts, both orders, for example `JANE EXAMPLE,EXAMPLE JANE`. |

`.env` holds your secrets. Keep it private and never commit it. [Configuration](configuration.md) explains every other key.

**Check:**

```bash
docker compose config --services
```

```text
postgres
metabase
api
web
scheduler
monitor
control
tailscale
```

The eight names appear in any order. The one-off services (`cli`, `ingestion`, `report`, `backup`) are not listed: you run them on demand. If it warns that variables are not set, `.env` is missing or is not in this folder. An error names the file or line that is wrong.

## Start the stack

```bash
docker compose up -d --build
```

The first run builds the worker image and downloads the database and Metabase images, so it takes a few minutes. Use the same command after every `git pull`, so the image is never stale. For a one-off service, add `--build` too: `docker compose run --rm --build <service> …`.

**Check:**

```bash
docker compose ps --services --filter status=running
```

```text
postgres
metabase
api
web
scheduler
monitor
control
tailscale
```

Any order. Metabase and the API take up to a minute to report healthy; `docker compose ps` shows `healthy` in the status column when they are. The dashboard is then on `http://127.0.0.1:3001`.

## Small hosts: without Metabase

Metabase is the only heavy service: it uses over 1 GB of RAM, so it cannot run on a machine with 1 GB (a small Raspberry Pi or VPS). The dashboard on port 3001, the API, the scheduler and the monitor do not need it. Add the overlay `compose.no-metabase.yml`, which puts `metabase` behind a Compose profile, so `docker compose up -d` does not start it. Set it in `.env` before the first `up`, so it applies to every `docker compose` command, `run` included:

```text
COMPOSE_FILE=docker-compose.yml:compose.no-metabase.yml
```

The separator is `:` on macOS and Linux and `;` on Windows. On any system you can fix the separator with `COMPOSE_PATH_SEPARATOR` (for example `COMPOSE_PATH_SEPARATOR=;`), set next to `COMPOSE_FILE`. If you also use the Claude CLI overlay, list both files. With the overlay in place nothing alerts or fails because Metabase is off: `doctor`, the monitor and the dashboard never call it, and the `metabase` database stays in PostgreSQL, where the backup still dumps it. If Metabase was already running, stop it once with `docker compose stop metabase`. To start it when you want to explore the data, and to stop it again:

```bash
docker compose --profile metabase up -d metabase
docker compose stop metabase
```

On such a host the expected service list is seven services, without `metabase`: `postgres`, `api`, `web`, `scheduler`, `monitor`, `control` and `tailscale`. This is what the checks of the steps above show, minus the `metabase` line.

**Check:**

```bash
docker compose ps --services --filter status=running
```

```text
postgres
api
web
scheduler
monitor
control
tailscale
```

Any order. `docker compose config --services` prints the same seven names.

## Apply migrations

A new database is created from `db/schema.sql` and has nothing pending. Run the migration command anyway: it is the check that the schema is current, and the same command applies new migrations after an update.

**Check:**

```bash
docker compose run --rm cli migrate
```

```text
The database is up to date.
```

To see what would run without changing anything, add `--dry-run`. A database from an older install needs `--baseline NNN` once: see [upgrading](upgrading.md). After an update you can also open Status in the settings page: it lists the updates waiting and has an "Update the database" button, which applies them when no job is running.

## Run doctor

`doctor` checks the setup and prints one line per check, with the fix underneath when something is wrong. Run it after `up -d`.

**Check:**

```bash
docker compose run --rm cli doctor
```

```text
[PASS] config.required: The required settings are set.
[PASS] config.file: There is no settings file, or it can be read.
[PASS] config.values: Every setting that has a value is written correctly.
[PASS] db.reachable: The database answers.
[PASS] db.migrations: No migration is pending.
[WARN] providers.enabled: Only ecb (exchange rates) is enabled, so no account data will arrive.
       fix: Turn on a source you use on the settings page, or set PROVIDER_<ID>_ENABLED=true in .env (see docs/en/providers).
[WARN] notify.source_broken: Broken-source alerts cannot be delivered: none of its channels (email) is configured.
       fix: Configure a channel and list it in NOTIFY_SOURCE_BROKEN_CHANNELS (email needs NOTIFY_EMAIL_SMTP_HOST, NOTIFY_EMAIL_FROM and NOTIFY_EMAIL_TO; webhook needs NOTIFY_WEBHOOK_URL).
[PASS] scheduler.heartbeat: The scheduler is running.
[PASS] monitor.heartbeat: The monitor is running.
[PASS] control.reachable: The settings service answers.
[WARN] control.password: The settings page has no password yet.
       fix: Read the setup code with: docker compose logs control, then open Settings in the dashboard and choose a password.
[PASS] ai.provider: The AI provider (none) is consistent.
0 failed, 3 warnings, 12 checks.
```

The three warnings are expected at this point: you have not switched on a provider or a notification channel, or chosen the password of the settings page, yet. The checks are:

- `config.required`: `POSTGRES_PASSWORD`, `APP_LANGUAGE` and `APP_TIMEZONE` are valid;
- `config.file`: `config/settings.json`, where the settings page will keep its values, is absent or readable;
- `config.values`: every setting that has a value passes its own check; the line names the settings, never their values;
- `db.reachable` and `db.migrations`: the database answers and nothing is pending;
- `providers.enabled` and one `provider.<id>.settings` line for each enabled provider that needs keys;
- `notify.source_broken`: broken-source alerts have a configured channel;
- `scheduler.heartbeat`: the scheduler has ticked in the last three minutes;
- `monitor.heartbeat`: the monitor has run recently;
- `control.reachable` and `control.password`: the settings service answers and has a password;
- `ai.provider`: the chosen AI provider can work.

`scheduler.heartbeat` fails until the scheduler has ticked once, about a minute after `up -d`. If you see that failure right after starting, wait a minute and run `doctor` again. `doctor` exits with 1 when any check fails and never prints a secret. The Status page of the settings page shows the same checks in plain words, with what to do under each one that is not fine.

## Open the settings page

The settings page is where you switch on connectors and give them their keys, without editing a file. It has its own password. The rest of the dashboard stays open as before, unless you switch on "Ask for the password to open the dashboard" in General (off by default). Keep the ports on `127.0.0.1` either way (see [remote access](#remote-access)).

1. Open `http://127.0.0.1:3001` and press the gear at the right end of the header. The page speaks the language set in `APP_LANGUAGE`.
2. On the first visit the page asks for a one-time setup code. It is printed in the log of the `control` service, so only someone with access to the machine can claim the page. Read it:

   ```bash
   docker compose logs control
   ```

   Find the line that starts with `SETTINGS PAGE` (with `APP_LANGUAGE=it` it starts with `PAGINA IMPOSTAZIONI`). The code is at the end of it: 8 letters and digits. Capitals or not, with or without a dash, it does not matter. If there are several such lines, use the last one.
3. Enter the code, choose a password of at least 10 characters and press "Set password and log in". You are in. The session lasts 12 hours.

Type the code and the password in the page yourself. Never paste them in a chat with an assistant.

**Check:**

```bash
docker compose run --rm cli doctor
```

```text
[PASS] control.password: The settings page has a password.
```

The page has a section for each part of the application: Connectors, Alerts, Schedule, Remote access, AI, Backup, General and Status. If it says the settings service does not answer, run `docker compose up -d control`, then read `docker compose logs control`. A forgotten password is reset from the terminal: see [configuration](configuration.md#password-and-session).

## Turn on providers

A provider is a data source. Switch on only the ones you use. The settings page is the main way: "Connectors" lists every source with its state in words ("Works", "Off", "Not set up yet", "Access ends in 3 days") and only the buttons that make sense now. Each provider below gives the page steps first. The terminal way comes after them, shorter, for people who prefer to edit `.env`. Both lead to the same state, and you can mix them provider by provider.

A change made in the page applies by itself, with no restart. After you edit `.env`, run `docker compose up -d`: the scheduler and the monitor read `.env` only when their container is created, so without it a provider you switched on there never reaches the scheduled ingest. A value saved in the page wins over the same key in `.env` ([configuration](configuration.md#what-the-page-changes) says how to undo it). Secrets go in the page or in `.env`, typed by you: never in a chat.

Banks allow about 4 accesses per day (PSD2). The scheduled ingest uses one. **Run no more than one manual bank ingest per day.** The page keeps count for you: it refuses "Update now" when it would use the access the scheduled run needs. Every terminal command below that reaches a bank says so.

### ecb

Exchange rates from the European Central Bank. It is on by default and needs nothing from you.

**Check:**

```bash
docker compose run --rm --build -e INGESTION_SKIP=alpiancsv,benchmark,categorie,enablebanking,ibkr,paypal ingestion
```

```text
ecb            : OK
```

The line is in the summary at the end of the log, which is in Italian today.

### Interactive Brokers (`ibkr`)

You need a Flex token and a Flex query from the Client Portal (Performance & Reports, Flex Queries). Create an Activity Flex Query in **XML** format with these sections: Open Positions (`OpenPosition`), Trades (`Trade`), Cash Report (`CashReportCurrency`), Cash Transactions (`CashTransaction`), Corporate Actions (`CorporateAction`) and the equity summary by report date in base currency (`EquitySummaryByReportDateInBase`). The parser reads those elements and ignores the rest. Note the query ID, then generate the token under Flex Web Service Configuration (choose the longest expiry and no IP restriction).

For the section "Realized gains" of the Investments page, tick the field "Realized P/L" (`fifoPnlRealized`) in Trades and in Corporate Actions. Tick "Transaction ID" in both too, and "Open/Close Indicator" in Trades: without that one, a sale with a result of exactly zero is not listed. Leave the period on "Year to Date". The nightly update reads that period, then asks IBKR by itself for the earlier years of the account, up to three a night, until none is missing. A year IBKR refuses three times is asked for once a month: it may be before the account was opened. The page says which years are missing, and which section or field to add to the query.

**From the settings page:**

1. In Connectors, find the row "Interactive Brokers". It says "Off". Press "Turn on", then "Manage".
2. Enter the "Flex token" and the "Flex query number" and save. The page never shows a secret again: it shows "Set" and the last two characters.
3. Press "Update now". The page says "Update finished." and the row shows the time of the last update.

**Check:** the row says "Works". Then:

```bash
docker compose run --rm cli doctor
```

```text
[PASS] provider.ibkr.settings: ibkr: its required settings are set.
```

**In the terminal**, set in `.env`:

```text
PROVIDER_IBKR_ENABLED=true
IBKR_FLEX_TOKEN=<your token>
IBKR_FLEX_QUERY_ID=<your query id>
```

Then run `docker compose up -d` and `doctor` as above. To fetch from IBKR only, without calling a bank:

```bash
docker compose run --rm --build -e INGESTION_SKIP=alpiancsv,benchmark,categorie,ecb,enablebanking,paypal ingestion
```

The summary at the end of the log has the line `ibkr           : OK`. Today the log lines of the ingestion job are in Italian.

### Banks through Enable Banking (`enablebanking`)

One provider covers any bank Enable Banking supports. It has been tried with Revolut, Buddy Bank and PayPal. Enable Banking is the service that reads your accounts after you approve each bank in its app. It needs an application of your own, which you create once: one application serves all your banks. You need:

1. An Enable Banking account, and an application registered in its Control Panel in the Production environment. The Control Panel can generate the key pair. Keep the **private key** file (`.pem`); the public certificate stays in the Control Panel.
2. The application ID.
3. A **redirect URL** registered in that application. It is the address your browser is sent back to after you approve a bank, and it must match exactly. The page shows the exact line to register. It is `<APP_BASE_URL>/settings/connectors/callback` when `APP_BASE_URL` is an `https` address, and then the page finishes the connection by itself. Without one it is `https://localhost:8443/callback`, which opens a page that does not load: you copy its address and paste it in the page.

**From the settings page:**

1. In Connectors, press "Connect" on the row "Enable Banking (EU banks)". The first time, the page asks for your application first. Paste the redirect address it shows in the Control Panel, in the field "Redirect URLs", enter the application id and choose the private key file, then press "Save and continue".
2. Choose the country and the bank from the list Enable Banking keeps (type part of the name), then press "Open" followed by the bank's name. Approve the access in the bank's app. The link is valid for about 14 minutes: if it expires, press "Prepare a new link".
3. Return to the page. With the automatic return it checks with the bank by itself and says how many accounts are connected and until when. With the pasted address, copy the whole address of the page where the browser stopped, paste it and press "Finish". Checking with the bank can take a few minutes: keep the page open.

If Enable Banking does not know the return address yet, the page says "First, register the return address", shows the line and offers "Check again".

**Check:** the bank's row says "Works" and shows "access until" a date. Then:

```bash
docker compose run --rm cli enablebanking consenso stato
```

```text
Enable Banking consents (today 2026-12-21, threshold 21 days):
```

One line per bank follows, with its expiry date. The text follows `APP_LANGUAGE`.

**Renewing.** A consent lasts 90 days (PayPal 180). Each bank's row has a bar that fills from the day you approved to the day the access ends, and a "Renew" button you can press at any time. Close to the end the row says "Access ends in N days"; the monitor also warns you `CONSENT_WARNING_DAYS` days before. Renew follows the same steps 2 and 3, for that bank only: the other banks keep their accounts. A renewal also calls the bank: the checks it makes afterwards count as accesses.

**Closing an account at the bank.** Renew, and approve the accounts you keep: the new approval replaces the old one at once. From the next day's update on, the row lists the accounts it no longer covers, with their last balance, which still counts in your net worth. Press "I closed it": the balance becomes zero from that day and the history stays. If you only forgot to select one, renew again with every account selected.

**Update now** asks one bank for new data. Banks allow about 4 accesses a day and the page keeps one for the scheduled run, so the button can say "Available again" with a time. [Configuration](configuration.md#the-bank-access-limit) explains why.

**In the terminal** the application id goes in `.env`, the private key in `secrets/enablebanking_private.pem` (the default path), and the redirect URL `https://localhost:8443/callback` is registered in the Control Panel (to use another address, set `ENABLEBANKING_REDIRECT_URL`):

```text
PROVIDER_ENABLEBANKING_ENABLED=true
ENABLEBANKING_APP_ID=<your application id>
```

Run `docker compose up -d`, then start the consent for one bank:

```bash
docker compose run --rm cli enablebanking consenso rinnova --banca "Revolut" --paese IT
```

The command prints an address. Open it, approve the access in your bank's app, and copy the address your browser lands on (the page does not load; the address is what matters). Finish with it:

```bash
docker compose run --rm cli enablebanking consenso completa --banca "Revolut" --paese IT "<url-or-code>"
```

The bank name must be the name Enable Banking lists for it, and `--paese` is the country code of that listing (default `IT`). Matching ignores case and is otherwise exact. It was tried with `Revolut` and `Buddy Bank`, both listed under `IT`. For PayPal and any other bank, take the exact name and country from the list of supported banks in the Enable Banking Control Panel: the code does not fix them. A wrong name stops the command with `Enable Banking does not list this bank for this country`. The name is saved with the accounts and shown in the dashboard. The same bank in a second country is kept apart, as `Name (CC)`. Repeat for each bank, and renew with the same two commands. The `consenso stato` check above works here too, and the command exits with 1 when a consent expires within 21 days.

`consenso rinnova`, `consenso completa` and `link fetch` all call the bank. `docker compose run --rm cli enablebanking link fetch` is a bank access in full: it counts as the day's manual access. `consenso completa`, `consenso pulisci` and `link fetch` write each access to the database before calling the bank, so they need the database running and its migrations applied. Without that they stop and call nobody.

To stop updating one bank and keep its history, press "Manage", then "Turn off" on its row (the page asks you to confirm and says the history stays). In `.env` the same is `ENABLEBANKING_BANKS_OFF` (lowercase, `-` for spaces: `revolut,buddy-bank`), then `docker compose up -d`.

### Alpian by CSV (`alpiancsv`)

Enable Banking does not support Alpian, so you import its CSV export. In the Alpian app, export the account statement as CSV.

**From the settings page:**

1. In Connectors, find "Alpian (CSV statement upload)" and press "Turn on". An upload is refused while it is off.
2. Press "Upload CSV", choose the file (at most 512 KB) and press "Upload".
3. The page says how many movements are new ("9 new movements.") and the date of the last one. A file that is not an Alpian statement is refused and nothing is stored. Uploading the same file twice, or two statements that overlap, does not duplicate transactions.

**Check:** the row says "last statement uploaded" with a date. Then:

```bash
docker compose run --rm cli doctor
```

```text
[PASS] providers.enabled: Providers enabled besides ecb: ...
```

The list after the colon includes `alpiancsv`.

To send statements from a phone, press "Manage" and set the "Upload token" to a long random value. The endpoint is `POST /api/alpian/estratto` on the API, with the token in the `X-Vault-Token` header and the CSV file as the request body. It listens on `127.0.0.1:8000`, so a phone reaches it only through the VPN or proxy from [hosting](hosting/README.md). Without a token, sending from the phone is off.

**In the terminal**, drop the file in `data/alpian/inbox` and set in `.env`:

```text
PROVIDER_ALPIANCSV_ENABLED=true
```

The `alpiancsv` step of the ingest imports every `*.csv` in that folder and moves it to `data/alpian/importati`. A file that does not look like an Alpian statement stays in the inbox, and the job fails loudly. For the phone endpoint, set `ALPIAN_UPLOAD_TOKEN` in `.env` (for example `python3 -c "import secrets; print(secrets.token_urlsafe(32))"` on a machine that has Python) and run `docker compose up -d`.

**Check:**

```bash
docker compose run --rm --build -e INGESTION_SKIP=benchmark,categorie,ecb,enablebanking,ibkr,paypal ingestion
```

```text
alpiancsv      : OK
```

The line is in the summary at the end of the log. With an empty inbox the step does nothing and still reports OK.

### Benchmark (`benchmark`)

Daily unit values of two index ETFs, for the comparison with a benchmark: SPYY follows the MSCI ACWI (world), SPYL the S&P 500. Both reinvest dividends, so their value moves like the index with dividends, minus the fund's costs. SPYL starts on 31 October 2023. The values are in dollars and are converted with the ECB rates. It needs no key and is off by default.

**Before you turn it on:** the connector downloads, once a day for each fund, the file with the unit values that State Street offers on its fund pages. The website's terms allow personal use and forbid passing the data on. Whether your use fits is for you to check with [those terms](https://www.ssga.com/de/en_gb/footer/terms-and-conditions). The file can also change or stop being offered. Without this connector everything else works, only without the comparison with an index.

To turn it on, set:

```text
PROVIDER_BENCHMARK_ENABLED=true
```

**Check:**

```bash
docker compose run --rm --build -e INGESTION_SKIP=alpiancsv,categorie,ecb,enablebanking,ibkr,paypal ingestion
```

```text
benchmark      : OK
```

### Older history (`revolutcsv`, `buddybankpdf`)

Two optional importers backfill history from before the Enable Banking window: `revolutcsv` from a Revolut consolidated statement (CSV) and `buddybankpdf` from a Buddy Bank PDF ("LISTA MOVIMENTI"). They are one-off tools run by hand, not part of the scheduled ingest. They fill in only the period before the first Enable Banking date of an account that already exists, so run the Enable Banking ingest at least once first. They are idempotent: running one again adds no rows.

The easy way is the settings page: Status, "Older statements". Choose the file, press Upload, and the scheduler imports it when no other job is running; the page says how many movements are new, that there is nothing new, or that the bank must be connected first. Movements already stored are not added twice, and the file is deleted after two weeks. The terminal way follows. Put the file in `data/import` on the host. The `cli` service mounts that folder read-only at `data/import`. Run a dry run first: it prints the counts and writes nothing.

**Check:**

```bash
docker compose run --rm cli revolutcsv run data/import/statement.csv --dry-run
```

Replace `statement.csv` with your file. A dry run with a valid file exits with 0 and prints, for each section, how many rows it can import: the number before `importabili`. The final `righe nuove totali` is always 0 in a dry run, because nothing is written. `SALTATA (no-account)` means the dashboard has no account for that section yet: run the Enable Banking provider first. When every section is skipped, the command exits with 6. By contrast, a missing file or a wrong format exits with a non-zero code and says why. The same shape works for the Buddy Bank PDF:

```bash
docker compose run --rm cli buddybankpdf run data/import/statement.pdf --dry-run
```

When the counts look right, run the same command without `--dry-run`. Afterwards run the ECB step once, so non-EUR rows get their converted amounts. `revolutcsv gapfill` fills the gaps between the consolidated statement and Enable Banking from a per-period CSV, with the same `--dry-run`.

## Notifications

The monitor checks every source and sends one message when something breaks and one when it is fixed. Choose a channel for it and for the monthly report. In the settings page open Alerts: tick the channels each alert goes to, fill in the fields of the channel, save, and press "Send a test". The test says what really happened: sent, or the kind of failure, never a password. The terminal way is the alternative: set them in `.env`. For email, set `NOTIFY_EMAIL_SMTP_HOST`, `NOTIFY_EMAIL_SMTP_PORT`, `NOTIFY_EMAIL_SMTP_USER`, `NOTIFY_EMAIL_SMTP_PASSWORD`, `NOTIFY_EMAIL_FROM` and `NOTIFY_EMAIL_TO` (with Gmail, a dedicated App Password). For a webhook (ntfy, Home Assistant, Slack-style relays), set `NOTIFY_WEBHOOK_URL` and put `webhook` in the `NOTIFY_<TYPE>_CHANNELS` keys. The URL often holds a token: treat it as a secret. [Configuration](configuration.md) lists the alert types.

Recreate the services that read `.env`, so they pick up the new values:

```bash
docker compose up -d
```

**Check:**

```bash
docker compose run --rm monitor --once --dry-run
```

The monitor prints the alerts it would send and sends none. Then run `doctor`:

```bash
docker compose run --rm cli doctor
```

```text
[PASS] notify.source_broken: Broken-source alerts go to: email.
```

## The schedule

The `scheduler` service runs ingestion, backup, the two gates, the currency gate and the monthly report at the times in `.env` (`SCHEDULE_*`, five-field cron in `APP_TIMEZONE`; empty disables a job). Nothing else is needed on the host: no cron, no Task Scheduler. Set the times in the Schedule page: choose a time and days for each job, or switch it off. Changing a time never starts a job; the new time counts from now. The terminal way is `.env`: after you change a `SCHEDULE_*` key, run `docker compose up -d` so the scheduler is recreated with it.

**Check:**

```bash
docker compose run --rm scheduler --list
```

```text
Job          Schedule         Next run          Last run          Status
ingest       0 7 * * *        2026-12-22 07:00  never             -
backup       30 7 * * *       2026-12-22 07:30  never             -
gate-paypal  45 7 * * *       2026-12-22 07:45  never             -
gate-cassa   0 9 * * 1        2026-12-28 09:00  never             -
gate-valuta  15 9 * * 1       2026-12-28 09:15  never             -
report       0 8 1 * *        2027-01-01 08:00  never             -
Times are in Europe/Rome.
```

The dates and the zone are yours. To run one job now, use `docker compose run --rm scheduler --run backup`; `--dry-run` prints what would run now and runs nothing. If the host was off at a scheduled time, the job runs once when it is back; the scheduler never replays every missed occurrence. A job still running after `SCHEDULER_JOB_TIMEOUT_MINUTES` (default 120) is stopped and recorded as failed.

## AI options

The AI layer (transaction categories, the chat page, a comment in the monthly report) is optional and off by default. The AI page of the settings page chooses the engine, shows only its settings and says what leaves the machine. The terminal way is `.env`. `AI_LLM_PROVIDER` picks the engine; `REPORT_LLM_PROVIDER` is the older name and counts only when `AI_LLM_PROVIDER` is unset.

- **`none`** (default): no AI. The report has the numbers only. Nothing to set up.
- **`claude`**: the Claude CLI, run inside the worker image with your Claude login. The CLI is **not** in the default image, so you add the overlay `compose.claude-cli.yml`, which builds the image with the build argument `WITH_CLAUDE_CLI=true` and mounts your login folder read-only. Plan for about 4 GB of RAM or more on the host. Log in with the `claude` program on the host first, then set in `.env`:

  ```text
  AI_LLM_PROVIDER=claude
  CLAUDE_CONFIG_DIR=<absolute path of your .claude folder>
  COMPOSE_FILE=docker-compose.yml:compose.claude-cli.yml
  ```

  A macOS host keeps its Claude login in the Keychain, not in the `.claude` folder, so the mounted folder holds no credentials there. The same goes for a server where you cannot log in interactively. For those, run `claude setup-token` on a machine where you are logged in and put the token in `.env` as `CLAUDE_CODE_OAUTH_TOKEN` (a secret; the token expires after a year). It reaches every service through `env_file`, so it is the headless option.

  `COMPOSE_FILE` makes every `docker compose` command use the overlay. Without it, the next plain `docker compose up -d --build` rebuilds the same image tag without the CLI. On Windows the separator in `COMPOSE_FILE` is `;`. Then rebuild:

  ```bash
  docker compose up -d --build
  ```

- **`anthropic-api`**: the Anthropic API, billed per use, no CLI and no overlay. Set `AI_LLM_PROVIDER=anthropic-api` and `ANTHROPIC_API_KEY=<your key>` (a secret). `AI_ANTHROPIC_MODEL` picks the model; the default is `claude-haiku-5-5`, which is enough for short texts.

The answers of the chat page come from a small service that runs on the host, outside Docker (`python -m chatservice`, started from the repository with its own Python environment). It reads the AI page's choice from `config/settings.json` before each question, then `.env`: choosing "None" stops it at the next question, with no restart. If the file is there but the user that runs the service cannot read it, the service refuses the question instead of falling back to `.env`. On Linux the file belongs to the user of the `control` container and only that user can read it, so run the service as a user that can.

**Check:**

```bash
docker compose run --rm cli doctor
```

```text
[PASS] ai.provider: The AI provider (claude) is consistent.
```

The provider name in the line is the one you chose. With `claude` and no overlay, `doctor` prints `[FAIL] ai.provider: The AI provider is misconfigured: AI_LLM_PROVIDER=claude but the claude program is not in this image.`

`doctor` only checks that the `claude` program is in the image, not that the login works. To test the login, ask for one short reply from inside the image:

```bash
docker compose run --rm --entrypoint claude scheduler -p "Reply with the word OK"
```

The command prints a short reply. A login error here means the mounted folder or `CLAUDE_CODE_OAUTH_TOKEN` is wrong.

## Remote access

The dashboard, the API, Metabase and the database all listen on `127.0.0.1` only. To reach the dashboard from your phone or another computer, use Tailscale from the settings page. Tailscale is a private network between your own devices: nothing is put on the public internet. You need a [Tailscale](https://tailscale.com) account, and its app on each device you want to use.

1. Open the settings page, choose "Remote access" and press "Turn on". You can change the name of this computer: it becomes the first part of the address, and the public register of certificates shows it, so do not use your own name.
2. Press "Log in to Tailscale" and log in with your account. Open the link yourself: whoever opens it first decides which account this computer joins.
3. If the page says one step is missing in your account, open the DNS page of Tailscale from there, turn on MagicDNS and, under HTTPS Certificates, choose Enable HTTPS.
4. The page shows the address: it starts with `https://` and the name you chose. Open it on your phone, with the Tailscale app connected. The first time it can take up to a minute.
5. Press "Use this address" to have it in the alerts, and to return to the page by yourself after you approve a bank. The page shows the line to register at Enable Banking.

Everyone in your Tailscale network can open the dashboard. The password of the settings page protects the settings only, unless you switch on "Ask for the password to open the dashboard" in General. "Turn off" stops it on every device at once. If the page says the service is not running, start it with `docker compose up -d tailscale`. More in [configuration](configuration.md#remote-access-with-tailscale).

If Tailscale is already installed on the computer itself, you can keep that one: opened through it, the page says "Managed outside the application" and changes nothing. Other ways are another VPN (WireGuard, for example) or a reverse proxy that terminates TLS and asks for authentication. Do not publish a port on a public interface. The [hosting overview](hosting/README.md) has the safety baseline every setup must meet, including what the scheduler and `.env` need on a server.

**Check:**

```bash
docker compose ps --format "{{.Service}} {{.Ports}}"
```

```text
postgres 127.0.0.1:5432->5432/tcp
metabase 127.0.0.1:3000->3000/tcp
api 127.0.0.1:8000->8000/tcp
web 127.0.0.1:3001->3000/tcp
scheduler
monitor
control
tailscale
```

Every published port in the output starts with `127.0.0.1:`. Without Metabase (see [small hosts](#small-hosts-without-metabase)) the `metabase` line is absent. The scheduler, the monitor, the settings service (`control`) and the remote access service (`tailscale`) publish none: `control` is reached only through `web`.

## Backups and restore

The scheduler runs the backup job every day: a `pg_dump` of the `fintech` and `metabase` databases into `backups/`, retention of `BACKUP_RETENTION_DAYS` days (default 14) and a restore test into a scratch database that compares every table. A backup that stays on the same disk is not enough: copy `backups/` elsewhere, and encrypt it when it leaves the machine (`BACKUP_GPG_RECIPIENT`, `BACKUP_GPG_PUBKEY_FILE` and `BACKUP_OFFSITE_DIR` switch on encryption and an off-site copy).

The dump holds the databases only. `config/` (the values and the password saved from the settings page) and `secrets/` (bank key and consents) are not in it: copy them with your backups, encrypted when they leave the machine, and never commit them.

The settings page has a Backup section: "Back up now" starts one (it waits while another job runs), the list shows the dumps and whether the last restore test passed, and the retention and encryption are set there. Restoring stays a procedure for the terminal, below, because it replaces the database. Run one now from the terminal:

**Check:**

```bash
docker compose run --rm --build backup
```

```text
=== Backup: OK — dump + retention + restore test passed ===
```

The last line of the log contains that text after a `[timestamp]` prefix (Italian today). A `fintech-<timestamp>.dump` and a `metabase-<timestamp>.dump` file are in `backups/`.

To restore, put the dump back into the running database. Replace the file name with yours (and `fintech` with your `POSTGRES_USER` and `POSTGRES_DB` if you changed them). Stop what writes first:

```bash
docker compose stop scheduler monitor api
docker compose cp backups/fintech-20261221-070000.dump postgres:/tmp/restore.dump
docker compose exec postgres pg_restore -U fintech -d fintech --clean --if-exists --no-owner /tmp/restore.dump
docker compose up -d
```

Encrypted dumps (`.dump.gpg`) need your private key to decrypt first, on your own machine.

**Check:**

```bash
docker compose run --rm cli migrate
```

```text
The database is up to date.
```

Then run `docker compose run --rm cli doctor` once more, and open the dashboard.

## When a step fails

- Read the `fix:` line under a failed `doctor` check. It names the key or the command.
- A service that does not start: `docker compose logs <service>`.
- Secrets never go in an issue. Strip them from logs before you paste.
- After `git pull`, always `docker compose up -d --build`. To move an older install over, read [upgrading](upgrading.md).
