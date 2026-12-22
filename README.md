<h1 align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="brand/logo/lockup-dark.svg">
    <img src="brand/logo/lockup-light.svg" width="420" alt="Aerarium Saturni">
  </picture>
</h1>

<p align="center">The treasury of your accounts, kept by you.</p>

<p align="center">
  <a href="https://github.com/aerariumsaturni/aerarium-saturni/actions/workflows/tests.yml"><img src="https://github.com/aerariumsaturni/aerarium-saturni/actions/workflows/tests.yml/badge.svg?branch=main" alt="Tests"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-AGPL--3.0--or--later-A63A2B" alt="Licence: AGPL-3.0-or-later"></a>
</p>

<p align="center">English | <a href="README.it.md">Italiano</a></p>

Aerarium Saturni is a self-hosted dashboard for your net worth across banks, brokers and manual accounts. It pulls balances and transactions from the sources you enable, stores them in a PostgreSQL database you run, and shows them in a web dashboard that listens on your own machine.

The name comes from the *aerarium Saturni*, the treasury of ancient Rome. It was kept with the state's records in the Temple of Saturn in the Forum, where eight of its columns still stand. This project does the same for your own accounts: one place, on your own machine.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="brand/screenshots/en/cash-dark.png">
  <img src="brand/screenshots/en/cash-light.png" alt="The cash page: accounts, spending by category and recent transactions, with invented data">
</picture>

## Works with

<p align="center">
  <img src="brand/providers/interactive-brokers.svg" width="160" alt="Interactive Brokers">
  <img src="brand/providers/revolut.svg" width="160" alt="Revolut">
  <img src="brand/providers/buddy-bank.svg" width="160" alt="Buddy Bank">
  <img src="brand/providers/paypal.svg" width="160" alt="PayPal">
  <img src="brand/providers/alpian.svg" width="160" alt="Alpian">
  <img src="brand/providers/ecb.svg" width="160" alt="European Central Bank">
  <img src="brand/providers/msci.svg" width="160" alt="MSCI">
</p>

Every bank and broker is off until you switch it on, so you connect only the banks and brokers you use. Enable Banking reaches [many more banks](https://enablebanking.com/open-banking-apis) than the ones shown here.

<sub>Logos are trademarks of their owners and only say which institutions the connectors read. This project is not affiliated with or endorsed by them. [Sources](brand/providers/README.md).</sub>

## Features

- Net worth and cash across all your accounts, in one currency, with ECB exchange rates.
- Spending by month and category.
- Investments: positions, performance and a comparison with a benchmark index.
- A financial-independence planner (FIRE) with a Monte Carlo simulation.
- A monthly report, sent to the channel you choose.
- A monitor that checks every source and sends one message when something breaks, and one when it is fixed. It says what is wrong and how to fix it.
- A chat page and transaction categories from a language model. Both are optional and off by default.
- A settings page, behind its own password, to switch connectors on and off, enter their keys and connect or renew a bank without editing a file.
- The dashboard, the database, the jobs and the settings page run in Docker Compose, and ports are published only on `127.0.0.1`. The one exception is the optional chat: its answers come from a small service you start on the host, [outside Docker](docs/en/getting-started.md#ai-options).
- Backups of the database, written by a job in the same Compose file.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="brand/screenshots/en/investments-dark.png">
  <img src="brand/screenshots/en/investments-light.png" alt="The investments page: value against deposits, return and comparison with a benchmark, with invented data">
</picture>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="brand/screenshots/en/spending-dark.png">
  <img src="brand/screenshots/en/spending-light.png" alt="The spending page: categories against their average, with invented data">
</picture>

The gear opens the settings, where you connect the banks and see whether everything works:

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="brand/screenshots/en/connectors-dark.png">
  <img src="brand/screenshots/en/connectors-light.png" alt="The connectors page: each bank and source with its state and what to do, with invented data">
</picture>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="brand/screenshots/en/status-dark.png">
  <img src="brand/screenshots/en/status-light.png" alt="The status page: every check of the installation in plain words, with invented data">
</picture>

The screenshots use invented data. The web interface is in English or Italian: see [languages](#languages).

## Supported providers

| Provider | What it brings | How |
|---|---|---|
| Interactive Brokers | Positions, trades, cash | Flex Query |
| Enable Banking | Any bank Enable Banking supports. Tried with Revolut, Buddy Bank and PayPal | Bank API (PSD2) |
| Alpian | Statements | CSV export |
| ECB | Exchange rates | Public reference rates |
| MSCI | Benchmark index levels (MSCI ACWI and MSCI USA) | Off by default. An undocumented address of the MSCI website. MSCI's terms may forbid automated use: [read this first](docs/en/getting-started.md#benchmark-benchmark) |

Alpian is imported from its CSV export, because Enable Banking does not support Alpian.

Two importers fill in older history: Revolut CSV and Buddybank PDF. Each provider is a package under `connectors/`. To add one, read [writing a provider](docs/en/providers/writing-a-provider.md).

## Quick start

You need Docker with Compose and Git.

1. Get the code:

   ```bash
   git clone https://github.com/aerariumsaturni/aerarium-saturni.git
   cd aerarium-saturni
   ```

2. Create the folders Compose mounts (on Linux Docker would create them owned by root) and copy the example settings. On Windows, in PowerShell:

   ```powershell
   New-Item -ItemType Directory -Force secrets, backups, config, data/alpian/inbox, data/report-fallback, data/import
   Copy-Item .env.example .env
   ```

   On macOS and Linux:

   ```bash
   mkdir -p secrets backups config data/alpian/inbox data/report-fallback data/import
   cp .env.example .env
   ```

3. Open `.env`, set your language and time zone, set `POSTGRES_PASSWORD` (use a long random value, for example from a password manager: the database does not start without it), switch on the providers you use (or do that later in the settings page) and set one notification channel. `.env` holds your secrets: keep it private and never commit it.

4. Start everything and check the setup:

   ```bash
   docker compose up -d --build
   docker compose run --rm cli doctor
   ```

   `doctor` ends with a line such as `0 failed, 3 warnings, 12 checks`. The warnings are the provider, the notification channel and the settings password you have not set yet. If `scheduler.heartbeat` fails in the first minute, wait and run `doctor` again.

The dashboard is then on `http://127.0.0.1:3001`. The gear in its header opens the settings page: read the setup code with `docker compose logs control`, choose a password, then switch on your connectors and connect your banks there. [Getting started](docs/en/getting-started.md) is the full path: each step has a check with its expected output, and it covers the providers, notifications, the schedule, the optional AI engine, remote access and backups. [Configuration](docs/en/configuration.md) explains every setting. [Upgrading](docs/en/upgrading.md) moves an older install. If you use an AI agent with access to this repository, point it to [AGENTS.md](AGENTS.md).

### Try it with invented data first

To see the dashboard without a database, an `.env` or any account, one command starts the web interface against a mock API with invented figures. It is a project of its own and touches nothing of an install:

```bash
docker compose -p aerarium-demo -f compose.demo.yml up -d --build
```

It is on `http://127.0.0.1:3002`. Remove it with `docker compose -p aerarium-demo -f compose.demo.yml down --rmi local`. The settings page does not work in the demo.

## Documentation

- English: [docs/en](docs/en/configuration.md)
- Italiano: [docs/it](docs/it/configuration.md)

Start with [getting started](docs/en/getting-started.md), then [configuration](docs/en/configuration.md), [writing a provider](docs/en/providers/writing-a-provider.md) and the [hosting overview](docs/en/hosting/README.md). To run it on a machine of its own: [Raspberry Pi](docs/en/hosting/raspberry-pi.md), [home computer](docs/en/hosting/home-computer.md) (macOS, Windows, Linux) or [VPS](docs/en/hosting/vps.md).

## Languages

The dashboard, the settings, the alerts, the monthly report and the docs exist in English and Italian. Choose the language in Settings, General, or with `APP_LANGUAGE`. Other languages are welcome as contributions: see [translations](docs/en/contributing/translations.md).



## Contributing

Pull requests and issues are welcome. Read [CONTRIBUTING.md](CONTRIBUTING.md): it covers the setup on macOS, Linux and Windows, the tests, the sign-off every commit needs and the checklist. Participation is under the [code of conduct](CODE_OF_CONDUCT.md).

## Security

You hand this software the keys to your accounts, so keep it off the public internet. Report vulnerabilities privately, as described in [SECURITY.md](SECURITY.md). Never post credentials, statements or `.env` content in an issue.

## License

[GNU Affero General Public License v3.0](LICENSE).

SPDX-License-Identifier: AGPL-3.0-or-later

Copyright © Aerarium Saturni contributors

Created and maintained by [@just-alfa](https://github.com/just-alfa).
