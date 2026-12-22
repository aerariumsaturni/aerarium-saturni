# Configuration

This page lists the settings. For the steps from an empty folder to a running dashboard, read [getting started](getting-started.md) first.

The application is configured from **`.env`**, at the root of the repository, and from the
**settings page** for nearly everything else: connectors, alerts, schedule, AI, backup, general settings and
a status page. Docker Compose loads `.env`
for every service. Nothing else needs editing to get started. The next section says which of the
two to use; [getting started](getting-started.md#open-the-settings-page) walks through the page.

## What the page changes

The settings page (the gear in the dashboard header, see [getting started](getting-started.md#open-the-settings-page))
changes almost every setting. One page for each part:

- **Connectors**: on and off for each connector, and for each bank of Enable Banking, and their values:
  - `IBKR_FLEX_TOKEN` and `IBKR_FLEX_QUERY_ID` for Interactive Brokers;
  - `ENABLEBANKING_APP_ID`, the private key file, `ENABLEBANKING_REDIRECT_URL`, `ENABLEBANKING_TX_HISTORY_DAYS` and the days before an alert about one account;
  - `ALPIAN_UPLOAD_TOKEN` for Alpian, and the upload of its CSV statement;
  - how many days without new data make a source stale;
- **Alerts**: which alert goes to which channel (`NOTIFY_<TYPE>_ENABLED` and `NOTIFY_<TYPE>_CHANNELS`), the fields of the email and webhook channels, the checks of the monitor, and "Send a test", which sends one message through a channel and says what happened;
- **Schedule**: each job on or off and its time (`SCHEDULE_*`), `INGESTION_SKIP` and `SCHEDULER_JOB_TIMEOUT_MINUTES`;
- **AI**: the engine (`AI_LLM_PROVIDER`) and its own settings;
- **Backup**: "Back up now", the list of dumps, `BACKUP_RETENTION_DAYS` and `BACKUP_GPG_RECIPIENT` (accepted only when `.env` sets `BACKUP_GPG_PUBKEY_FILE`, a file the scheduler can read);
- **General**: `APP_NAME`, `APP_LANGUAGE`, `APP_TIMEZONE`, the display currencies, `APP_BASE_URL`, `TOPUP_OWNER_NAMES`, the PayPal matching and the password for the whole dashboard;
- **Status**: what `doctor` finds, in the page's words, the database updates waiting, the version, and the import of old Revolut (CSV) and Buddy Bank (PDF) statements.

The page writes what you change to `config/settings.json`. It never writes `.env`.

**Where a value comes from.** There are three places, in this order: the page, then `.env`, then
the default in the code. The page shows, under each value, which one is in force ("Changed on this
page", "Set during installation (.env file)", "Standard value"). A key you never touch in the page keeps coming
from `.env`. A value saved in the page wins even if you edit `.env` later.

**Undoing a change.** Under a value changed in the page, press "Undo the change made here". The
value is removed from `config/settings.json` and the `.env` value (or the default) is back. A
secret has two buttons: "Replace" and "Remove". Removing it hides the `.env` value too, until you
press the reset. Emptying a field that has no standard value, such as the address of the dashboard,
does the same: the value is gone, also the one in `.env`.

**No restart.** A change saved in the page applies by itself: jobs read it when they start, and
the scheduler and the monitor read it at every cycle. Docker Compose reads `.env` only when it
creates a container, so a change in `.env` still needs `docker compose up -d`.

**What stays in `.env`, and why.** The page cannot change what is needed before it can run, or
what is about the machine and not about your accounts:

- `POSTGRES_*` (`POSTGRES_PASSWORD`, `POSTGRES_USER`, `POSTGRES_DB`): the database password and name. The database and the services that open it read them at start.
- `COMPOSE_*`, `COMPOSE_FILE` and the build options (`WITH_CLAUDE_CLI`, `CLAUDE_CONFIG_DIR`): Compose reads them before any container exists.
- File paths and host folders (`ENABLEBANKING_PRIVATE_KEY_PATH`, `ENABLEBANKING_SESSION_FILE`, `BACKUP_GPG_PUBKEY_FILE`, `BACKUP_OFFSITE_DIR`, `MONITOR_DISK_PATH`): they depend on how the folders are mounted.

**Only in the terminal.** The page covers everything else. For `.env` there is only the list in the paragraph before. The sections below say how.

## Password and session

The first visit asks for a one-time setup code, read with `docker compose logs control`, and a
password of at least 10 characters. The password is stored as a salted hash in `config/admin.json`.
A session lasts 12 hours, then the page asks for the password again. After five wrong attempts the
next ones are slowed down, up to five minutes. By default only the settings are behind this
password: the rest of the dashboard opens as before ([hosting](hosting/README.md)).

**The password for the whole dashboard.** In General, the switch "Ask for the password to open the
dashboard" (`DASHBOARD_LOGIN_REQUIRED`, off by default) makes every page of the dashboard, and
every route behind it, ask for the same login. The page you wanted opens after you log in. If the
settings service (`control`) is not running while the switch is on, the dashboard stays closed
with a plain message instead of opening: it cannot check the session. The API listens on
`127.0.0.1:8000` of the host whatever the switch says, so whoever can open a terminal on the
machine can still read the data. The phone shortcut that uploads an Alpian statement has its own
token and is not behind this login.

If you forget the password, remove it from the terminal of the machine that runs the application:

```bash
docker compose run --rm cli reset-password
```

```text
The settings password was removed and every open session has ended. Read the new setup code with: docker compose logs control
```

Then read the new code in the log and choose a new password. This is the one operation that
stays in the terminal on purpose: whoever can open a terminal on the machine already controls it.
It deletes the password only: the values you saved stay. The text follows `APP_LANGUAGE`.

## Remote access with Tailscale

The section "Remote access" of the page puts the dashboard on your own Tailscale network. The steps
are in [getting started](getting-started.md#remote-access).

- **What runs.** The `tailscale` service, on Tailscale's official image. While remote access is off it only waits, in about 1 MB of memory, and no Tailscale process runs. It publishes no port, has no privilege over the computer and cannot read your keys. It gives your Tailscale network the dashboard (`web`) and nothing else. One limit: with Docker Desktop (Windows and macOS) the container itself, like every other one, can open the ports published on `127.0.0.1`, so the API, which asks for no password, the database and Metabase.
- **Who can open the dashboard.** The devices of your Tailscale network, and the people you share it with. They see your accounts and balances without a password, unless you switch on "Ask for the password to open the dashboard" in General: do it before you turn on remote access if you are not alone in that network. It never uses Funnel, the Tailscale function that publishes on the internet. Tailscale is told not to collect logs from this service.
- **Where things are.** What the page asks and what the service answers are in `config/remote/`. The login is in the Docker volume `tailscale`: `docker compose down -v` deletes it, with the database.
- **Auth key.** Instead of the link you can log in with a key made on the Keys page of Tailscale (it starts with `tskey-auth-`). The page never shows it again. It is used once, then deleted. If the service does not take it within a minute, `control` deletes it, and you log in with the link.
- **After about six months** Tailscale asks for a new login, and the address stops until then. The page then shows the login link again: open it from the computer that runs the application. To avoid this, choose Disable key expiry for this machine on the Machines page of Tailscale.
- **Turning off** ends the Tailscale process, so the address stops at once. "Leave the account", shown while it is off, also deletes the login from this computer.

**Check:** the page shows "Works" with the address, and this command prints the last state, never the address:

```bash
docker compose logs --tail 1 tailscale
```

```text
tailscale-1  | remote access: active
```

## The bank access limit

Banks allow about 4 accesses a day for each bank (PSD2). The page counts every access to a bank
before it is made, whoever makes it: the scheduled run, an "Update now", the automatic retry, the
checks after a renewal and a command from the terminal.

"Update now" is not offered, or says "Available again" with a time, when pressing it would not leave
room for the next scheduled run and its one retry. It is
also refused when the schedule leaves no gap of about a day between two runs: then there is no time
to wait for, and the page says to schedule one run a day. An update of a bank
whose access has expired is not offered either: it would use an access for nothing, so renew it
first. The scheduler checks again just before it runs, so two browser tabs cannot go over the limit.

## Quick setup

1. Get the code and copy the example file. This is the only command that differs per system:

   ```powershell
   Copy-Item .env.example .env
   ```

   ```bash
   cp .env.example .env
   ```

   The first is for PowerShell on Windows, the second for the macOS and Linux shells.
2. Open `.env` in any text editor and set, at least:
   - `APP_LANGUAGE`: the language of the dashboard, the settings page, alerts and reports
     (`en` or `it`; to add one, see [translations](contributing/translations.md));
   - `APP_TIMEZONE`: your IANA time zone, for example `Europe/Rome` (default `UTC`);
   - `TOPUP_OWNER_NAMES` (optional): the names on your own accounts, comma-separated, so
     transfers between them are not counted as income or spending. A bank may print a name in
     either order, so list both, for example `JANE EXAMPLE,EXAMPLE JANE`;
   - `COPERTURA_BANCARIA_PIENA_DA` (optional): the day from which your bank history is complete
     on every account you track, written `YYYY-MM-DD`. From that day a transfer between two of
     your own accounts counts as internal (both legs are in the data); before it, it stays
     income or spending, and the months before it are left out of the monthly report's averages.
     Empty (the default) means the history is complete from its first movement;
   - `DISPLAY_CCY_DEFAULT` and `DISPLAY_CCY_ALLOWED` (optional): the currency the dashboard
     opens with and the currencies in its selector. The defaults are `EUR` and `EUR,CHF`. The
     ledger stays in EUR and amounts are converted when read, with the European Central Bank
     rates, so any currency that has rates can be listed (`DISPLAY_CCY_ALLOWED=CHF,EUR,USD`);
   - `FONTI_CARTA_PAYPAL` (optional): the banks whose cards pay PayPal, comma-separated, written
     as the bank name is stored (for example `Bank One,Bank Two`). PayPal purchases are matched
     with the lines of these banks. Empty (the default) means every connected bank except PayPal
     itself;
   - the providers you use: `PROVIDER_<ID>_ENABLED=true` and their credentials (see
     [writing a provider](providers/writing-a-provider.md) for what each one needs), or switch
     them on in the settings page instead;
   - **one notification channel** (see below).
3. Keep `.env` private. It is git-ignored; never commit it, never paste it in an issue. The
   same goes for `config/`, which holds the values and the password saved from the page, and for
   `secrets/`. The [hosting safety baseline](hosting/README.md) says how to protect them on a server.
4. Start everything:

   ```bash
   docker compose up -d --build
   ```

`.env` is read when a container is created. After you edit it, run `docker compose up -d` so the services whose settings changed are recreated. The scheduler and the monitor in particular never see a change otherwise. This does not apply to a value saved in the settings page: see [what the page changes](#what-the-page-changes).

Every key is documented in `.env.example`, one line each, grouped by section. A key left empty
means "use the default". Secrets (tokens, passwords) have no default.

## Providers

A provider is a data source. Only `ecb` (exchange rates) is on by default; switch on the ones
you use, for example `PROVIDER_IBKR_ENABLED=true`. A provider that is off is never run and
never reported as broken. Optional: `PROVIDER_<ID>_FRESHNESS_DAYS` changes how many days
without new data make a source "stale".

## Alerts and channels

The **monitor** (Compose service `monitor`, started by `docker compose up -d`) checks every
enabled source every `MONITOR_INTERVAL_MINUTES` minutes. When something breaks it sends **one**
message saying what is wrong and how to fix it, and one message when it is fixed. A problem
that lasts ten days produces two messages, not ten. The monthly report lists what is still
broken.

Alert types, each switched on or off and routed to channels with two keys:

| Type | Sent when |
|---|---|
| `source_broken` | a source fails or stops delivering new data, or the disk is almost full |
| `source_recovered` | a problem is gone (after two clean checks in a row) |
| `consent_expiring` | a bank consent expires within `CONSENT_WARNING_DAYS` days, or already expired |
| `manual_upload_rejected` | a manually uploaded file was rejected |
| `monthly_report` | the monthly report is ready |
| `monthly_report_resend` | the report is sent again, marked "updated", after a late manual upload |

For each type `NOTIFY_<TYPE>_ENABLED` (true/false) and `NOTIFY_<TYPE>_CHANNELS` (a comma
separated list) apply, for example `NOTIFY_SOURCE_BROKEN_CHANNELS=email,webhook`.
`NOTIFY_MONTHLY_REPORT_MANUAL_BANNER_ENABLED` switches the "manual source not updated after
month end" banner of the report on or off. The Alerts page sets all of these. Its "Send a test"
button sends one message through a channel, whether or not an alert is routed to it, and shows
the real outcome: sent, or the kind of failure (the server refused the password, the name was not
found, and so on) without quoting the server's text or any secret.

Channels shipped:

- **`email`**: outgoing SMTP. Set `NOTIFY_EMAIL_SMTP_HOST`, `…_PORT`, `…_USER`, `…_PASSWORD`,
  `NOTIFY_EMAIL_FROM` and `NOTIFY_EMAIL_TO`. With Gmail, use a dedicated App Password.
- **`webhook`**: POSTs `{"type", "title", "text", "url"}` as JSON to `NOTIFY_WEBHOOK_URL`.
  It works with ntfy, Home Assistant and Slack-style relays. The URL usually holds a token:
  it is treated as a secret.

A channel that is down never blocks the others, and a message that reached no channel is
retried at the next check. To see what the monitor would send without sending anything:

```bash
docker compose run --rm monitor --once --dry-run
```

`APP_BASE_URL` (optional) adds a link to your dashboard in every alert. It also names the address the settings page accepts besides localhost and a Tailscale address, and with an `https` address it gives bank renewals their automatic return: see [upgrading](upgrading.md#the-address-of-the-dashboard).

## The scheduler

The `scheduler` service runs the scheduled jobs. Each schedule is a five-field cron expression
(minute, hour, day of month, month, day of week) read in `APP_TIMEZONE`. A key that is not set
keeps its default; a key set to an empty value disables the job. The Schedule page edits each job with a
time and days picker (every day, every week, every month, or the cron text), shows the next run in
words and the last run with its outcome. Changing a time from there never starts a job.

| Key | Job | Default |
|---|---|---|
| `SCHEDULE_INGEST` | Ingestion of every enabled source | `0 7 * * *` |
| `SCHEDULE_BACKUP` | Database backup with a restore test | `30 7 * * *` |
| `SCHEDULE_GATE_PAYPAL` | PayPal gate (does nothing without the PayPal step) | `45 7 * * *` |
| `SCHEDULE_GATE_CASH` | Cash gate, from 31 December of the previous year to today | `0 9 * * 1` |
| `SCHEDULE_GATE_FX` | Currency gate (CHF) | `15 9 * * 1` |
| `SCHEDULE_REPORT` | Monthly report | `0 8 1 * *` |
| `SCHEDULER_JOB_TIMEOUT_MINUTES` | A job still running after this many minutes is stopped and recorded as failed | `120` |

If the host was off at a scheduled time, the job runs once when the scheduler is back. It never
replays every missed occurrence. Two jobs never run at the same time.

A job runs when its latest scheduled time is later than its last start. So if you edit a
`SCHEDULE_*` key or `APP_TIMEZONE` in `.env` so that a scheduled time has already passed today,
that job runs at once, on the next minute. A change saved from the settings page does not: the
scheduler ignores every occurrence before the moment of the change, and the job waits for its next
one. The same as with `.env` happens when you restore an older dump, because the last start stored
in the database goes back too. For `SCHEDULE_INGEST` this is an extra bank access, and it counts against
the 4 a day below. Move a schedule to a time that is still ahead today, or accept the run.
Commands:

```bash
docker compose run --rm scheduler --list
```

`--run JOB` runs one job now, and `--dry-run` shows what would run now and runs nothing. The
jobs are `ingest`, `backup`, `gate-paypal`, `gate-cassa`, `gate-valuta` and `report`. Do not
also run these jobs from a host timer: everything would run twice.

`docker compose run --rm ingestion` takes the same lock as the scheduler and holds it for the
whole run. If a job is running it prints "another job is running" and exits with code 75, without
calling any source: run it again when the job has finished. If the lock is lost during the run
(the database restarted), it is taken again before the next step, and the run stops cleanly
before that step if another job holds it by then. If the database cannot be reached, the
ingestion runs without the lock, as it always did.

Banks allow about 4 accesses a day (PSD2). The scheduled ingest uses one. Run no more than one
manual bank ingest per day.

## AI options

The AI layer is optional. `AI_LLM_PROVIDER` selects the engine:

| Value | Needs |
|---|---|
| `none` (default) | Nothing. No AI text; the report has the numbers only. |
| `claude` | The Claude CLI, which is not in the default image: use the overlay `compose.claude-cli.yml` (build argument `WITH_CLAUDE_CLI=true`), set `CLAUDE_CONFIG_DIR` to your Claude login folder and `COMPOSE_FILE` to `docker-compose.yml:compose.claude-cli.yml` (`;` as separator on Windows). About 4 GB of RAM. |
| `anthropic-api` | `ANTHROPIC_API_KEY` (a secret). `AI_ANTHROPIC_MODEL` picks the model (default `claude-haiku-5-5`). |

The AI page offers `none` first, shows only the settings of the engine you choose, and says in one
sentence what leaves the machine. `REPORT_LLM_PROVIDER` is the older name for the same choice and is read only when
`AI_LLM_PROVIDER` is unset. `docker compose run --rm cli doctor` flags a provider that cannot work, for
example `claude` without the CLI in the image.

## Project name and migrations

Compose names its containers and volumes after the project. The Compose file sets the name
`aerarium-saturni`, so containers are `<project>-<service>-1`. To keep the database volume of an
older install, set `COMPOSE_PROJECT_NAME` in `.env` to that install's project name, for example
`COMPOSE_PROJECT_NAME=my-old-project`. [Upgrading](upgrading.md) has the whole procedure.

Schema changes are migration files in `db/migrations`. A fresh database already contains them.
After an update, apply new ones, and see what is pending without changing anything:

```bash
docker compose run --rm cli migrate
```

`--dry-run` lists what would run. `--baseline NNN` marks migrations 001 to NNN as applied
without running them, then applies the later ones; use it once, for a database that predates the runner.

## Tools for providers

Provider commands run in a container, the same on every system:

```bash
docker compose run --rm cli <provider> <module> [arguments]
```

`docker compose run --rm cli doctor` checks the whole setup and names the fix for what is wrong.

## Updating

```bash
git pull
docker compose up -d --build
docker compose run --rm cli migrate
```

For a one-off service use `docker compose run --rm --build <service>`, so the image is never
stale. [Upgrading](upgrading.md) covers older installs and rollback.
