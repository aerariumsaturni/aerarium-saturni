# Hosting

The application runs anywhere Docker Compose runs: a Raspberry Pi, a home server (Linux, macOS
or Windows), a VPS or a cloud virtual machine. The Compose file is the same everywhere; what
differs is how you install Docker, reach the dashboard and keep backups. That part lives in one
guide per hosting option.

## Guides

Each guide says at its top what was tried and what was not.

- [Raspberry Pi](raspberry-pi.md): a Pi at home that stays on. Tried on a Pi 4 with 1 GB of RAM.
- [Home computer](home-computer.md): macOS, Windows or Linux. Tried on macOS; Windows was not tried.
- [VPS](vps.md): a small virtual server. Not tried on a real one.

They are written from [`_template.md`](_template.md).

## Safety baseline

Every guide must meet all of these. A guide that cannot is not merged.

1. **`.env` is never committed and readable only by you.** It holds every secret. On Linux and
   macOS: `chmod 600 .env`. On Windows keep it in your user profile folder.
2. **No dashboard port on a public interface without TLS and authentication.** Compose binds
   every published port to `127.0.0.1`; keep it that way. Reach the dashboard through a VPN
   (for example Tailscale or WireGuard) or through a reverse proxy that terminates TLS and asks
   for authentication. The monitor, `cli`, `control` and `tailscale` publish no port at all.
3. **Backups are encrypted when they leave the machine.** A backup that stays on the same disk
   as the data is not a backup: copy it elsewhere, encrypted.
4. **Updates are `git pull` and `docker compose up -d --build`.** Nothing else, on every host. A host too small to build an image may load images built elsewhere from the same Compose file; its guide then says how, and why.
5. **The scheduler is the only thing that runs jobs.** The `scheduler` service runs ingestion,
   backup and the report from the Compose file, so a host needs no cron entry, systemd timer,
   launchd agent or Task Scheduler task. A leftover timer makes every job run twice. Keep the
   host awake at the scheduled times, or accept that a missed job runs once when it is back.

## The settings page

The settings page has a password, but the rest of the dashboard (the pages, the API and Metabase) does not. That is why the baseline above holds in full: the ports stay on `127.0.0.1`, and the password is not a reason to open one.

- **`control`, the service behind the page, has no published port.** Only `web` reaches it, over the Compose network. Do not add a `ports:` entry to it, and do not put a proxy in front of it.
- **A reverse proxy in front of `web` must pass the original `Host` header and set `X-Forwarded-Proto`** (`https` when the browser used TLS). The page refuses a write when the `Origin` of the browser does not match the host it was opened on, or when the protocol is missing: an `https` page seen as `http` fails with a "forbidden" error. The page also accepts only localhost, a Tailscale address and the host named in `APP_BASE_URL`: set that key for any other name.
- **`config/` holds secrets.** It has the tokens and keys saved from the page and the password hash. Treat it like `.env` and `secrets/`: keep it private, never commit it, copy it off the machine only encrypted.
- Read the setup code with `docker compose logs control`, from the machine itself. The code is for one use: it works until a password is chosen. Do not share it and do not paste it in a chat, and choose the password soon after the first start, before the dashboard is reachable by anyone else.

## Small hosts

Metabase needs over 1 GB of RAM and cannot run on a 1 GB machine. Everything else fits. On such a host add the overlay `compose.no-metabase.yml` to `COMPOSE_FILE` in `.env` (separator `:` on macOS and Linux, `;` on Windows, or `COMPOSE_PATH_SEPARATOR`): `docker compose up -d` then starts seven services (`postgres`, `api`, `web`, `scheduler`, `monitor`, `control`, `tailscale`) and Metabase only on request. [Getting started](../getting-started.md#small-hosts-without-metabase) has the steps and the check. The Claude CLI option needs about 4 GB of RAM, so it does not fit such a host either.

## Adding a hosting option

1. Copy [`_template.md`](_template.md) to `docs/en/hosting/<option>.md` and fill in every
   section, in order, without renaming the headings.
2. Run the whole procedure on a clean machine of that kind. Write what you actually did.
3. Check the guide against the five points above.
4. Add the Italian page `docs/it/hosting/<option>.md` (see
   [translations](../contributing/translations.md)), then add the guide to the list above.
5. `core/tests/test_docs.py` checks that the guide has the template's sections and an Italian
   mirror.
