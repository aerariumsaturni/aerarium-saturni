# Contributing

Thank you for helping. This page takes you from nothing to a first pull request, on macOS, Linux and Windows. Every step ends with a **Check**: a command and what it prints. If a check does not match, fix that step before you go on. The full checklist lives in the docs, in two languages:

- English: [docs/en/contributing/checklist.md](docs/en/contributing/checklist.md)
- Italiano: [docs/it/contributing/checklist.md](docs/it/contributing/checklist.md)

Everyone taking part follows the [code of conduct](CODE_OF_CONDUCT.md). Report vulnerabilities as described in [SECURITY.md](SECURITY.md), not in an issue.

If you use an AI agent with access to the repository, point it to [AGENTS.md](AGENTS.md): it has the setup checklist, the files an agent must never read, how to verify with `docker compose run --rm cli doctor`, the tests, the leak check and the sign-off rules.

## The checklist in short

- Works on macOS, Linux and Windows; no OS-specific paths or commands (user-facing commands are `docker compose ...`).
- Texts go through i18n, with `en` and `it` complete.
- Docs are in `docs/en/` and mirrored in `docs/it/`.
- Every setting is registered and listed in `.env.example`.
- No secrets and no personal data, even in tests. `.env`, `secrets/` and `config/` (what the settings page saves) are never committed.
- A new provider follows the provider contract.
- User-facing commands run through `docker compose`, with the PowerShell and POSIX variants where they differ. Docs with steps end each step with a check and its expected output, as in [getting started](docs/en/getting-started.md).
- A new hosting option is a guide written from the template that meets the safety baseline.
- New code, its comments and its docs are in English. Much of the existing code has Italian comments and names: it began in Italian and is being translated a bit at a time. Follow the names of the file you are in, and translate its comments if you like: a pull request that does only that, one file at a time and with no change to the code, is welcome.

## What you need

| Tool | Version | For |
|---|---|---|
| Git | any recent | the code |
| Python | 3.13 | the Python tests (GitHub Actions runs 3.13) |
| Node | 22 | the web tests (GitHub Actions runs 22) |
| Docker with Compose | Compose 2 or higher | only to run the whole stack, the demo, or the Postgres tests |

On Windows, install Git from [git-scm.com](https://git-scm.com/download/win) and Python from [python.org](https://www.python.org/downloads/windows/), which installs the `py` launcher. Everything below works in PowerShell.

**Check:**

```bash
git --version
python3 --version
node --version
```

On Windows, in PowerShell:

```powershell
git --version
py -3.13 --version
node --version
```

```text
Python 3.13.x
v22.x.x
```

Python prints `3.13.x` and Node a version starting with `v22`. A newer Python or Node may work. CI does not test it, so if you hit a problem, try 3.13 and 22 before you report it.

## Set up

1. On GitHub, press **Fork** on the repository page. Then clone your fork and add the original as `upstream`, so you can update later. Replace `YOUR-USERNAME`:

   ```bash
   git clone https://github.com/YOUR-USERNAME/aerarium-saturni.git
   cd aerarium-saturni
   git remote add upstream https://github.com/aerariumsaturni/aerarium-saturni.git
   ```

   If you only want to read and run the code, clone the original and skip the fork:

   ```bash
   git clone https://github.com/aerariumsaturni/aerarium-saturni.git
   cd aerarium-saturni
   ```

   **Check:**

   ```bash
   git remote -v
   ```

   ```text
   origin    https://github.com/YOUR-USERNAME/aerarium-saturni.git (fetch)
   origin    https://github.com/YOUR-USERNAME/aerarium-saturni.git (push)
   upstream  https://github.com/aerariumsaturni/aerarium-saturni.git (fetch)
   upstream  https://github.com/aerariumsaturni/aerarium-saturni.git (push)
   ```

2. Create a virtual environment and install the Python packages. On macOS and Linux:

   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   pip install -r requirements-dev.txt
   ```

   On Windows, in PowerShell:

   ```powershell
   py -3.13 -m venv .venv
   .venv\Scripts\Activate.ps1
   pip install -r requirements-dev.txt
   ```

   If PowerShell says that running scripts is disabled, allow them for your user once, as the Python documentation says, then activate again:

   ```powershell
   Set-ExecutionPolicy -ExecutionPolicy RemoteSigned -Scope CurrentUser
   ```

   **Check:**

   ```bash
   python -c "import fastapi, psycopg, pytest; print('ok')"
   ```

   ```text
   ok
   ```

3. Install the web packages, in every system:

   ```bash
   cd web
   npm ci
   cd ..
   ```

   **Check:** `npm ci` ends without an error and `web/node_modules` exists.

4. Install the git hook that scans your staged files for personal data before every commit. It works in macOS, Linux and Windows (Git for Windows) and needs `python3`, `python` or `py` on the path:

   ```bash
   python -m tools.install_hooks
   ```

   ```text
   git hooks installed: core.hooksPath = tools/hooks
   ```

## Run the tests

From the repository root, with the virtual environment active:

```bash
python -m pytest -q
```

```text
... passed, ... skipped in ...s
```

The last line says `passed` with a large number, no `failed`, and a few dozen `skipped`: the tests that need PostgreSQL skip themselves when no database is configured. GitHub Actions runs the same on Ubuntu and Windows for every pull request, plus one job that runs the PostgreSQL tests. The macOS run is started by hand, because GitHub often has no macOS runner free.

The web tests:

```bash
cd web
npm test
cd ..
```

```text
ℹ fail 0
```

The summary also lists `pass`, `cancelled` and `skipped`: `fail` must be 0.

To change one thing and run only its tests, name the folder: `python -m pytest -q report`.

### The PostgreSQL tests (optional)

Run them if you touch migrations, the schema or the settings service. They need a throwaway PostgreSQL server. With Docker running, start one on a port that is free on your machine (here `55432`), then point the tests at it. On macOS and Linux:

```bash
docker run -d --rm --name aerarium-test-pg -e POSTGRES_PASSWORD=test -p 127.0.0.1:55432:5432 postgres:16-alpine
export PG_TEST_ADMIN_DSN=postgresql://postgres:test@127.0.0.1:55432/postgres
python -m pytest -q core/tests/test_migrate.py core/tests/test_jobs.py core/tests/test_schema_monitor.py
```

On Windows, in PowerShell:

```powershell
docker run -d --rm --name aerarium-test-pg -e POSTGRES_PASSWORD=test -p 127.0.0.1:55432:5432 postgres:16-alpine
$env:PG_TEST_ADMIN_DSN = "postgresql://postgres:test@127.0.0.1:55432/postgres"
python -m pytest -q core/tests/test_migrate.py core/tests/test_jobs.py core/tests/test_schema_monitor.py
```

**Check:** the last line says `passed` and no test is skipped for a missing database. Then remove the server (it has no volume, so nothing is left):

```bash
docker stop aerarium-test-pg
```

## See the dashboard with invented data

One command shows the web interface against a mock API that makes up its figures. It uses no database, reads no `.env` and touches nothing of yours. It needs Docker:

```bash
docker compose -p aerarium-demo -f compose.demo.yml up -d --build
```

**Check:**

```bash
docker compose -p aerarium-demo -f compose.demo.yml ps --format "{{.Service}} {{.Status}}"
```

```text
demo-api Up 12 seconds (healthy)
web Up 7 seconds
```

Open `http://127.0.0.1:3002`. If the port is taken, set `DEMO_PORT` first (`DEMO_PORT=3010` before the command on macOS and Linux, `$env:DEMO_PORT = "3010"` in PowerShell). The settings page and the chat need the real services and do not work in the demo. The mock lives in `web/tests/mock/api-mock.mjs`; to change what the demo shows, edit it there. Remove the demo and its image:

```bash
docker compose -p aerarium-demo -f compose.demo.yml down --rmi local
```

To work on the web interface without Docker, run the mock and `npm run dev` yourself: see the header of `web/tests/mock/api-mock.mjs`.

## Run the whole stack

When you need the real services (the database, the API, the scheduler, the settings page), follow the [quick start](README.md#quick-start) or [getting started](docs/en/getting-started.md).

If another stack already runs on your machine (an install of your own, or another project), give the development copy a project name of its own and other ports, so the two cannot meet. Put these two lines in `.env`:

```text
COMPOSE_PROJECT_NAME=aerarium-dev
COMPOSE_FILE=docker-compose.yml:docker-compose.override.yml
```

(`;` instead of `:` on Windows.) And this in `docker-compose.override.yml`, which git ignores. Change the numbers to free ports. `!override` replaces a port list instead of adding to it. The `image:` lines keep this copy from re-tagging the worker image of the other stack, which has the same name, one for each service that uses the worker image:

```yaml
services:
  postgres:
    ports: !override ["127.0.0.1:55445:5432"]
  metabase:
    ports: !override ["127.0.0.1:13000:3000"]
  api:
    ports: !override ["127.0.0.1:18000:8000"]
  web:
    ports: !override ["127.0.0.1:13001:3000"]
  scheduler:
    image: aerarium-dev-worker:local
  control:
    image: aerarium-dev-worker:local
  ingestion:
    image: aerarium-dev-worker:local
  cli:
    image: aerarium-dev-worker:local
  report:
    image: aerarium-dev-worker:local
  monitor:
    image: aerarium-dev-worker:local
  backup:
    image: aerarium-dev-worker:local
```

**Check:**

```bash
docker compose config --services
docker compose ps --format "{{.Service}} {{.Ports}}"
```

The first command lists the services without a warning, and after `docker compose up -d --build` the second shows your ports, all starting with `127.0.0.1:`. The dashboard is then on `http://127.0.0.1:13001`. The quick start was run this way for this page. The Compose documentation on [merging files](https://docs.docker.com/reference/compose-file/merge/) explains `!override`.

## Your first pull request

1. Update your copy and make a branch for the change. Use a short name that says what it does:

   ```bash
   git fetch upstream
   git switch -c fix-typo-in-hosting-guide upstream/main
   ```

2. Make the change. Keep it to one thing. Then run what the checklist asks, from the repository root:

   ```bash
   python -m pytest -q
   python -m tools.leakcheck .
   ```

   **Check:** `pytest` shows no `failed`, and `leakcheck` exits with 0. Without the maintainer's private terms file it prints one warning line, `terms file not found, personal terms not checked`: that is expected. If it names a file and a line, replace the value with an invented one (`example.com`, a made-up name). The hook runs the same scan on what you commit.

3. Commit with a sign-off. `-s` adds the line `Signed-off-by: Your Name <you@example.com>` that the [Developer Certificate of Origin](https://developercertificate.org/) needs, taken from your Git `user.name` and `user.email`. You can use a GitHub no-reply address as your Git email, so your own address stays private:

   ```bash
   git add -A
   git commit -s -m "docs: fix a typo in the hosting guide"
   ```

   **Check:**

   ```bash
   git log -1 --format=%B
   ```

   ```text
   docs: fix a typo in the hosting guide

   Signed-off-by: Your Name <you@example.com>
   ```

   A pull request check fails if any commit lacks a sign-off that matches its author. To fix commits already made, run `git rebase --signoff upstream/main` and push again with `git push --force-with-lease`.

4. Push the branch to your fork:

   ```bash
   git push -u origin fix-typo-in-hosting-guide
   ```

5. On GitHub, open your fork. A banner offers **Compare & pull request**; press it, check that the base is the original repository's `main`, fill in the template (it repeats the checklist) and press **Create pull request**. With the GitHub CLI, `gh pr create` does the same from the terminal.

   **Check:** the pull request page shows the checks running: the tests on Ubuntu, macOS and Windows, the PostgreSQL tests, the sign-off check and the leak gate. A maintainer reads it when they are green. If one is red, open its log, fix the cause and push again: the pull request updates by itself.

Keep a pull request to one change. By submitting it you license your work under the project's license, [AGPL-3.0](LICENSE), as the certificate says.

## Where to start

Issues labelled [`good first issue`](https://github.com/aerariumsaturni/aerarium-saturni/labels/good%20first%20issue) are the small ones. Comment on one before you start, so two people do not do the same work. Good places for a first change:

- a typo, or a step in a doc that does not work as written: tell us the step and what you saw (the docs are in two languages: change both);
- a missing or awkward text in `en` or `it`: see [translations](docs/en/contributing/translations.md);
- the Italian comments of a file, translated into English without touching the code;
- a test for a case that has none.

A bigger idea is easier to accept after an issue where you describe it.

## Adding a provider

A provider is a package under `connectors/<id>/` described by a `provider.py` file. Adding one never touches core files. Follow [writing a provider](docs/en/providers/writing-a-provider.md): descriptor, settings, texts in `en` and `it`, `diagnose` for known errors, and tests.

## Adding a language

Languages are discovered from catalog files (`locales/<lang>.json`), and docs live in `docs/<lang>/`. A new language needs no code change. Read [translations](docs/en/contributing/translations.md). English is the source, Italian is complete, and any other language may be partial.

## Adding a hosting guide

Copy [`docs/en/hosting/_template.md`](docs/en/hosting/_template.md), fill in every section, and run the whole procedure on a clean machine. Say at the top what you tried and what you did not. The guide has to meet the [safety baseline](docs/en/hosting/README.md). Add the Italian page too. The steps are in the [hosting overview](docs/en/hosting/README.md).

## The leak check

The project must never contain personal data: IBANs, personal email addresses, home directory paths, private hosts or personal names. `tools/leakcheck.py` scans for them and runs in CI on every push and pull request.

```bash
python -m tools.leakcheck .
```

Without a terms file the check still finds IBANs, emails, home paths and private hosts, and prints a warning that personal terms were not checked. That is enough for contributors. The maintainer keeps a private list of personal terms, one per line, outside the repository, and runs `python -m tools.leakcheck --strict .`, which fails when that list is missing. The scan skips `.git`, `node_modules`, `.venv` and the test caches.

Use invented values in tests and docs: `example.com` addresses, documented example IBANs, made-up names.
