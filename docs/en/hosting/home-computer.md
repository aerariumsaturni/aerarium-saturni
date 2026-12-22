# Home computer

A computer you already own (macOS, Windows or Linux) that runs the stack under Docker. Fine for trying the software and for daily use while the machine is on. The scheduled jobs run only while the computer is awake and Docker is running.

**What was tried, and what was not.** Checked against the official pages on 2026-12-22.

- Tried: macOS on an Apple silicon Mac with Docker Desktop. The whole [getting started](../getting-started.md) path, from a clean copy of the repository, was run there on 2026-12-22, with Docker Engine 29.5.3 and Compose v5.1.4.
- Tried on 2026-12-22 in clean containers: the Linux steps (Docker's apt repository and package install) on Debian 13 and Ubuntu 24.04, both arm64. The packages installed (Docker 29.10.2, Compose v5.8.1). The daemon was not started in them.
- **Not tried: Windows.** The Windows steps come from Docker's and Microsoft's pages and from the repository's Windows tests in GitHub Actions, not from a Windows machine. If you run them and something differs, please open an issue with the step and the output.
- Not tried: Docker Desktop for Linux, an Intel Mac, Podman.

## Requirements

- macOS: Docker supports the current and the two previous major macOS releases, with at least 4 GB of RAM. Apple silicon or Intel.
- Windows: Windows 10 22H2 (build 19045) or Windows 11 23H2 (build 22631) or later, for Docker Desktop with the WSL 2 backend. Docker's page names the Enterprise, Pro and Education editions; whether Home works was not checked. 8 GB of RAM, hardware virtualisation switched on in the BIOS or UEFI. Windows Server is not supported by Docker Desktop.
- Linux: a 64-bit distribution that Docker Engine supports (the page lists Ubuntu and Debian among others).
- Disk: a few GB for the images and the database. RAM: Metabase needs over 1 GB by itself; on a machine with little memory use the overlay of [small hosts](../getting-started.md#small-hosts-without-metabase).
- No account or domain is needed. Cost: the electricity of a computer that stays on.
- Docker Desktop has its own terms: commercial use in a larger company needs a paid plan (see Docker's page). Docker Engine on Linux does not.

## Install Docker

Pick your system.

### macOS

1. Download `Docker.dmg` for your chip (Apple silicon or Intel) from Docker's page, open it, drag Docker to Applications, open `Docker.app` and accept the agreement. Docker's page says nothing else needs configuring.
2. Install Git if `git --version` does not answer: macOS offers the command line tools the first time you run `git`.

**Check:**

```bash
docker compose version
docker run --rm hello-world
git --version
```

```text
Docker Compose version v5.x.x
...
Hello from Docker!
```

The version number may differ; it must be 2 or higher.

### Windows

1. Update WSL, in PowerShell. If `wsl --version` prints nothing useful, run `wsl --update` as administrator and restart.

   ```powershell
   wsl --version
   ```

2. Download `Docker Desktop Installer.exe` from Docker's page and run it. On the Configuration page keep **Use WSL 2 instead of Hyper-V** selected. Start Docker Desktop and accept the terms: it does not run until you do.
3. Install [Git for Windows](https://git-scm.com/download/win) if `git --version` does not answer.
4. To start Docker with your session: Docker Desktop, Settings, General, **Start Docker Desktop when you sign in to your computer** (off by default).

**Check**, in PowerShell:

```powershell
docker compose version
docker run --rm hello-world
git --version
```

```text
Docker Compose version v5.x.x
...
Hello from Docker!
```

### Linux

Follow the Docker Engine steps in the [Raspberry Pi guide](raspberry-pi.md#install-docker): they are Docker's apt steps for Debian. On Ubuntu replace `debian` by `ubuntu` in the two URLs (`.../linux/ubuntu/gpg` and `.../linux/ubuntu`); on Fedora and others use [Docker's page for your distribution](https://docs.docker.com/engine/install/). The Ubuntu variant was run in a clean Ubuntu 24.04 container.

**Check:**

```bash
docker compose version
docker run --rm hello-world
```

```text
Docker Compose version v5.x.x
...
Hello from Docker!
```

## Clone and configure

On macOS and Linux:

```bash
git clone https://github.com/aerariumsaturni/aerarium-saturni.git
cd aerarium-saturni
mkdir -p secrets backups config data/alpian/inbox data/report-fallback data/import
cp .env.example .env
chmod 600 .env
```

On Windows, in PowerShell:

```powershell
git clone https://github.com/aerariumsaturni/aerarium-saturni.git
cd aerarium-saturni
New-Item -ItemType Directory -Force secrets, backups, config, data/alpian/inbox, data/report-fallback, data/import
Copy-Item .env.example .env
```

Open `.env` in a text editor and set `POSTGRES_PASSWORD` (a long random value from a password manager), `APP_LANGUAGE` and `APP_TIMEZONE`. Keep the clone in a folder only you can read: on Windows, inside your user profile. `.env` holds every secret; `chmod 600` limits it to you on macOS and Linux. Windows has no equivalent command here: the user profile folder is what keeps it private.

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

Any order. If Compose warns about unset variables, `.env` is missing or you are in the wrong folder.

## Start

```bash
docker compose up -d --build
```

The first run builds the images and downloads the database: a few minutes.

**Check:**

```bash
docker compose ps --services --filter status=running
docker compose run --rm cli migrate
docker compose run --rm cli doctor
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
The database is up to date.
...
0 failed, 3 warnings, 12 checks.
```

The dashboard is on `http://127.0.0.1:3001`. [Getting started](../getting-started.md#run-doctor) explains the three warnings and what to do next. `scheduler.heartbeat` fails for about a minute after the start.

On Windows, with Docker Desktop, the first start after you sign in needs Docker Desktop to be up before the containers run. The stack restarts by itself (`restart: unless-stopped`) once it is.

Keep the computer awake at the scheduled times, or accept that a missed job runs once when it is back (see the [safety baseline](README.md)). The default times are early morning (see `SCHEDULE_*` in `.env.example`). Look for the "prevent sleep" option in your system's power settings. On Windows, from an administrator PowerShell, this keeps a plugged-in computer from sleeping (not tried here):

```powershell
powercfg /change standby-timeout-ac 0
```

## Remote access without public exposure

Compose publishes every port on `127.0.0.1` only. Keep it that way: do not forward a port on your router. Two private ways to reach the dashboard from a phone, use one at a time:

**First way: the settings page.** Its "Remote access" section turns on a Tailscale connection for you: switch it on, open the login link it shows, copy the address. [Getting started](../getting-started.md#remote-access) has the steps. Open the settings page on the computer itself first, at `http://127.0.0.1:3001`.

**Second way: Tailscale on the computer.** Install the Tailscale app for your system from tailscale.com/download and sign in. On Linux the steps are in the [Raspberry Pi guide](raspberry-pi.md#remote-access-without-public-exposure). In the admin console switch on MagicDNS and HTTPS (the names of your machines go into a public certificate log). Then, in a terminal on the computer:

```bash
tailscale serve --bg http://127.0.0.1:3001
tailscale serve status
```

**Check:** the status shows an `https://` address marked `(tailnet only)`. Open it on your phone, which has the Tailscale app and the same account. Never use `tailscale funnel`: it is open to the whole internet. On macOS this was tried with the Standalone build of Tailscale from tailscale.com/download, not with the App Store build, whose command line may be reduced (not checked). The `serve` line was run on a Mac in 2026; it was not re-run for this guide. On Windows, Tailscale's own installer provides the same `tailscale` command in PowerShell; this was not tried.

## Backups and restore

The scheduler backs up the database to the `backups` folder every day and tests a restore. That is the same disk as the data: copy the folder to another disk or machine, and encrypt it when it leaves. On macOS and Linux:

```bash
rsync -av backups/ /path/to/another/disk/aerarium-backups/
```

On Windows, in PowerShell:

```powershell
robocopy backups D:\aerarium-backups /E
```

Put the destination on a disk you have encrypted (FileVault on macOS, BitLocker on Windows, a LUKS volume on Linux: check your system's own help), or encrypt each dump first with `gpg --encrypt --recipient <your key> <file>`. Compose can also do it for you: see `BACKUP_GPG_RECIPIENT` in `.env.example`. Copy `config/` and `secrets/` too, in the same way: they are not in the dump. None of the copy commands were run for this guide, and encrypting a disk was not tried. The restore steps are in [getting started](../getting-started.md#backups-and-restore).

**Check:** the destination folder has the `.dump` files of today.

## Updates

```bash
git pull
docker compose up -d --build
docker compose run --rm cli migrate
docker compose run --rm cli doctor
```

**Check:** `doctor` ends with `0 failed`. [Upgrading](../upgrading.md) lists what changes between versions.

## Troubleshooting

- **`docker compose` says it cannot connect to the Docker daemon.** Docker Desktop is not running (macOS, Windows) or the service is stopped (Linux: `sudo systemctl start docker`). Start it and run the command again.
- **A port is already in use** (`3001`, `8000`, `3000` or `5432`). Another program, or an older stack, holds it. Stop that one: this stack does not change its ports. On macOS and Linux `lsof -i :3001` names the program; on Windows `Get-NetTCPConnection -LocalPort 3001` does.
- **After you sign in the dashboard is not there for a minute.** Docker Desktop is still starting. Wait for its icon to say it is running.
- **Windows: slow file access or errors on the bind-mounted folders.** The clone is on a Windows drive and Docker reads it through WSL 2. Keep the clone in your user profile folder. Cloning inside the Linux system of WSL 2 is another way; it was not tried.
- **Jobs did not run overnight.** The computer was asleep or Docker was off. A missed job runs once when the stack is back. See the schedule with `docker compose run --rm scheduler --list`.
- **`doctor` fails in a way not listed here.** Read the `fix:` line under it, then `docker compose logs <service>`. Strip secrets before you paste anything in an issue.
