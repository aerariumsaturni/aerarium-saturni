# Upgrading

Two cases: updating an install that already runs this version, and moving an older install (one that predates the migration runner and the scheduler service) to it.

## Update a current install

If your install predates the settings page, it has no `config/` folder yet. Compose mounts it, and git does not hold it. Create it once, before the update, so that on Linux it does not get created by Docker and owned by root. On Windows, in PowerShell:

```powershell
New-Item -ItemType Directory -Force config
```

On macOS and Linux:

```bash
mkdir -p config
```

Then update:

```bash
git pull
docker compose up -d --build
docker compose run --rm cli migrate
docker compose run --rm cli doctor
```

`up -d --build` rebuilds the worker image, so the scheduler, monitor and one-off services never run old code. For a one-off service, add `--build` as well: `docker compose run --rm --build <service>`. `migrate` applies any new migration and prints `The database is up to date.` when there is nothing left. The latest two only add tables and change no existing row. Until they are applied the scheduled jobs keep working:

- `016` (`Applied 016-control.sql`): one table for the jobs the settings page asks the scheduler to run and one that counts bank accesses. Without it, **Update now** and connecting a bank answer that the database needs an update.
- `017` (`Applied 017-realized-pnl.sql`): the realized gains IBKR states and the years read so far. Without it, the section "Realized gains" of Investments says it is not available. After it, the section fills at the next nightly update; the earlier years follow, up to three a night. If the page says that the Flex query does not send the realized result, tick the field as in [getting started](getting-started.md#interactive-brokers-ibkr).

**Check:** `doctor` ends with `0 failed`. The scheduler heartbeat check fails until the scheduler has ticked once, about a minute after `up -d`: wait and run `doctor` again.

### Settings that mean something new

Four settings have a wider meaning or another default than before. Open `.env` (or General in the settings page, which shows the values in use) and compare it with the list. A key you have set keeps its value: most rows concern you only if the key is missing or empty.

| Setting | What changed | Does it concern you? |
|---|---|---|
| `APP_LANGUAGE`, `APP_TIMEZONE` | They now also rule the dashboard: its language, its dates, and which day is today. Before, they ruled alerts, reports and schedules. | Yes, if the dashboard opens in a language you do not want or its dates are off. The defaults are `en` and `UTC`. |
| `COPERTURA_BANCARIA_PIENA_DA` | The day from which your bank history is complete is now a setting. Before, it was a fixed day in the code. Empty means complete from the first movement. | Yes, if some accounts start later than others: transfers between your own accounts before that day now count as internal, and the averages of the monthly report include those months. Set the day, written `YYYY-MM-DD`. |
| `DISPLAY_CCY_DEFAULT`, `DISPLAY_CCY_ALLOWED` | The defaults are now `EUR` and `EUR,CHF`. Before, CHF came first. | Yes, if neither key is set and you want another currency first. For CHF: `DISPLAY_CCY_DEFAULT=CHF` and `DISPLAY_CCY_ALLOWED=CHF,EUR`. A browser where you already chose a currency keeps it. |
| `FONTI_CARTA_PAYPAL` | Empty now means every connected bank except PayPal. Before, it was a fixed list of banks. | Only if you connected PayPal and its purchases should match the cards of some banks and not others: list those banks. |

After a change in `.env`, run `docker compose up -d`. A change in the settings page needs no restart.

**Check:** open the dashboard. The language, the date in the header and the first currency in the selector are the ones you expect.

## What the settings page changes in an update

- **The benchmark has a new source.** MSCI's website now refuses the requests, so the comparison uses the unit values of two index ETFs instead (MSCI ACWI and S&P 500). If you had the benchmark on, it stays on: the chart shows only your portfolio until the next nightly ingest loads the new series. Read [the terms of the new source](getting-started.md#benchmark-benchmark) first.
- **Your categories stay.** The built-in merchant rules are now fewer and more general. The ones already in your database stay active, so no movement loses its category, and there is nothing to run: the next nightly ingest adds the new rules. A new rule can give a category to a movement that had none, or had one from the language model; what you corrected by hand never changes. To see the count first: `docker compose run --rm --build --entrypoint python ingestion -m analytics.regole_categorie --dry-run`.
- **Nothing you run today changes.** Containers created from an older `.env` start unchanged, and an install that never opens the page keeps working from `.env` alone. No `config/` file, no migration `016` and no `control` service are each harmless to the scheduled jobs.
- **Two more services.** `up -d` now starts eight services instead of six: `control` and `tailscale` join `postgres`, `metabase`, `api`, `web`, `scheduler` and `monitor`. On a small host without Metabase it starts seven services. Neither has a published port, and only `web` reaches `control`. `tailscale` only waits until you turn on [remote access](getting-started.md#remote-access) on the page. If you already use Tailscale on the computer itself, nothing changes for it.
- **One more folder to look after.** `config/` holds the values and the password saved from the page. Copy it, back it up and never commit it, like `.env` and `secrets/`.
- **Open the page** as in [getting started](getting-started.md#open-the-settings-page): the first visit needs the setup code from `docker compose logs control`.
- **The page now covers alerts, schedule, AI, backup, general settings and status**, not only the connectors. Values you keep in `.env` still count: a value saved in the page wins only for the keys you change there.
- **Database updates from the page.** Status lists the migrations waiting and has an "Update the database" button. It does what `docker compose run --rm cli migrate` does, under the same lock as the jobs: it refuses while a job is running, and it works on a database that has no `016` yet. A database that has never recorded its migrations still needs `--baseline`, from the terminal.
- **A folder for statements.** The page stores the old Revolut and Buddy Bank statements you send it in `data/import`, which the scheduler now mounts read-only to import them. Create it before `up -d` if it is missing (`mkdir -p data/import`, or `New-Item -ItemType Directory -Force data/import` in PowerShell).
- **The password for the whole dashboard is off** until you switch it on in General.

### The address of the dashboard

Set `APP_BASE_URL` in `.env` to the address you type in the browser to open the dashboard, then run `docker compose up -d`. With an `https` address (for example the one Tailscale gives you) the page can finish a bank connection or renewal by itself: the bank sends the browser back to `<APP_BASE_URL>/settings/connectors/callback`. That is the address to add, exactly, to the redirect URLs of your application in the Enable Banking Control Panel. The page shows the line to copy when you connect a bank.

Without an `https` `APP_BASE_URL` nothing is lost: the return address stays `https://localhost:8443/callback`, and after you approve a bank you paste the address of the page where the browser stopped. The settings page also answers only on localhost, on a Tailscale address and on the host named in `APP_BASE_URL`: from any other address it refuses to work.

**Check:**

```bash
docker compose run --rm cli doctor
```

The `control.reachable` and `control.password` lines are PASS once the service is up and you have chosen a password. A WARN on `control.password` only means the page has no password yet.

## From an older install

Do these steps in order. The first two protect you from the two things that go wrong: ports in use, and every job running twice.

1. **Back up first.** With the old checkout still in place, take a dump of the database by whatever means you used (for example the old backup job) and copy it somewhere off the machine.
2. **Stop the old stack before you start the new one.** Both use the same ports (`127.0.0.1:3001`, `8000`, `3000` and `5432`), so the new stack cannot start while the old one runs. In the old checkout:

   ```bash
   docker compose down
   ```

   `down` keeps the database volume. Never add `-v`: it deletes the volume, and your data with it.
3. **Disable every host timer that ran the jobs.** The scheduler service now runs ingestion, backup, the gates and the report. A host timer left in place makes everything run twice: two ingests (and bank accesses, see below), two backups, two reports. Look for them in each place your old setup could have used:
   - systemd on Linux: the `.timer` units that start the jobs. List the active timers, then stop and disable each one that belongs to this project;
   - cron on Linux and macOS: the entries in your crontab that call the jobs. Remove them;
   - launchd on macOS: the launch agents that start the jobs. Unload and delete them;
   - Task Scheduler on Windows: the tasks that start the jobs. Disable them.
4. **Get the new code**, next to the old checkout or over it. If it is next to it, copy what git does not hold from the old folder into the new one: `.env` and the folders `secrets/`, `data/`, `backups/` and, if it exists, `config/`. Replace `old-checkout` with the name of your old folder. On Windows, in PowerShell:

   ```powershell
   Copy-Item -Recurse -Force -Path ..\old-checkout\.env, ..\old-checkout\secrets, ..\old-checkout\data, ..\old-checkout\backups -Destination .
   ```

   On macOS and Linux:

   ```bash
   cp -R ../old-checkout/.env ../old-checkout/secrets ../old-checkout/data ../old-checkout/backups .
   ```

   On Linux the containers write some of these files as root. If `cp` answers "Permission denied", run the same command, and the one for `config/` below, with administrator rights and with `cp -a` instead of `cp -R`, which keeps the permissions.

   An install from before the settings page has no `config/`. If yours has one, copy it too, and make sure the new folder has one either way. On Windows, in PowerShell:

   ```powershell
   New-Item -ItemType Directory -Force config
   if (Test-Path ..\old-checkout\config) { Copy-Item -Recurse -Force ..\old-checkout\config\* config }
   ```

   On macOS and Linux:

   ```bash
   mkdir -p config
   if [ -d ../old-checkout/config ]; then cp -R ../old-checkout/config/. config/; fi
   ```

   Each one matters:
   - `.env` holds your settings and secrets;
   - `secrets/` holds the Enable Banking private key and the consent session. Without them every bank consent has to be renewed by hand, and each renewal calls the bank;
   - `data/` holds statements that are waiting to be imported (for example in `data/alpian/inbox`) and exports. They are not in the database until an ingest reads them, so a missing file is lost data;
   - `backups/` holds your database dumps, which are your restore points, including the dump from step 1 if you wrote it there;
   - `config/` holds what you saved from the settings page: `settings.json` (values and secrets), `admin.json` (the password hash) and `api/`. Without it you choose the password again and set the connectors again.

   Never commit these, never open them in a chat and never paste them anywhere. Then compare `.env` with the new `.env.example` and add the keys that are new. Remove any `COMPOSE_FILE` line that points to Compose files that are not in this repository, because Compose stops with an error on a missing file. Check the AI keys: `AI_LLM_PROVIDER` (or the older `REPORT_LLM_PROVIDER`), `ANTHROPIC_API_KEY` and, for the Claude CLI, the overlay described in [getting started](getting-started.md#ai-options).

   **Check:** list the copied file names. This prints names only, never contents. On Windows, in PowerShell:

   ```powershell
   Get-ChildItem -Recurse -File secrets, data, backups, config | Resolve-Path -Relative
   ```

   On macOS and Linux:

   ```bash
   find secrets data backups config -type f
   ```

   The output has one line per file, for example `secrets/eb_session.json` and `secrets/enablebanking_private.pem` if you used Enable Banking, your dump files under `backups/`, and `config/settings.json` and `config/admin.json` if you used the settings page. A folder that was empty in the old install prints nothing. If a file you rely on is missing from the list, copy it before you go on.
5. **Keep the database.** Compose names a volume after the project. The old install used a project name of its own (by default the name of its folder), and the new Compose file sets the project name to `aerarium-saturni`, so the new stack would otherwise start with an empty database. Set the old name in `.env`:

   ```text
   COMPOSE_PROJECT_NAME=my-old-project
   ```

   Use your old project name. To find it, run `docker volume ls` and look for the volume that ends in `_pgdata`: the part before that suffix is the name. The setting beats the name in the Compose file.
6. **Start only the database:**

   ```bash
   docker compose up -d postgres
   ```

   Container names change to `<project>-<service>-1` (for example `my-old-project-postgres-1`). Anything that refers to a container by name, such as a script of yours, needs the new name.
7. **Tell the migration runner what the database already has.** An older database has no record of its migrations. `NNN` is the number of the highest migration file in `db/migrations` that you applied by hand to this database. Run it once; `--build` makes sure the image is current:

   ```bash
   docker compose run --rm --build cli migrate --baseline NNN
   ```

   Replace `NNN` with the number. Add `--dry-run` first to see what would be recorded and what would run. The command marks migrations 001 to NNN as applied without running them, then applies the later ones. If you are unsure, use the lower number. A number that is too high skips migrations the database needs, `migrate` still says it is up to date, and running the baseline again does not repair it: restore the backup and start this step over. Then confirm that nothing is pending:

   ```bash
   docker compose run --rm cli migrate
   ```

   **Check:** the output ends with `The database is up to date.`
8. **Start everything and run doctor.**

   ```bash
   docker compose up -d --build
   ```

   ```bash
   docker compose run --rm cli doctor
   ```

   **Check:** `0 failed`. The scheduler heartbeat fails until the scheduler has ticked once, about a minute after `up -d`.

   On a host with 1 GB of RAM, Metabase (over 1 GB) cannot run: before this step add `COMPOSE_FILE=docker-compose.yml:compose.no-metabase.yml` to `.env` (separator `;` on Windows, or set `COMPOSE_PATH_SEPARATOR`). `up -d` then starts seven services, without `metabase` (eight with it), and `doctor` is unchanged. If the old stack ran Metabase, it is not lost: the `metabase` database stays in PostgreSQL. See [small hosts](getting-started.md#small-hosts-without-metabase).

PSD2 limits bank access to about 4 a day. The scheduled ingest uses one. Run no more than one manual bank ingest per day, and do not run an ingest by hand on the day you move, unless you are sure no old timer fires.

## Rollback

If the new version does not work for you, go back. The volume keeps the data as long as you did not delete it, but anything written after the dump you took in step 1 is lost if you have to restore that dump.

A version from before the settings page ignores `config/`. Copy what you changed on the page to `.env` first: a bank or a connector turned off only on the page would be called again at the next ingest.

1. Stop the new stack: `docker compose down` (without `-v`).
2. Check out the old version in the old checkout and start it the way you did before.
3. Re-enable the host timers you disabled in step 3, and only then. The old stack and the scheduler must not both run jobs.
4. If a migration of the new version changed the schema, restore the dump you took in step 1 into the old stack. The new migrations are additive, but only a restore gives a state the old code is known to read. The restore commands are in [getting started](getting-started.md#backups-and-restore).

Some migrations ship a script in `db/migrations/rollback`. Use one only when you know the migration you are undoing: a restore is the safe way.
