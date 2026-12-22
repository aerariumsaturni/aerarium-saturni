# VPS

A small virtual server from a hosting provider (a VPS), running the stack under Docker Engine and reached only through a private network. Nothing is opened to the internet except SSH.

**What was tried, and what was not.** Checked against the official pages on 2026-12-22.

- **Not tried on a real VPS.** No server was rented for this guide.
- Tried on 2026-12-22 in clean containers: Docker's apt repository steps and the package install on Debian 13 (trixie) and Ubuntu 24.04 LTS, both arm64 (Docker 29.10.2, Compose v5.8.1), the Tailscale install script on Debian 13 (Tailscale 1.106.6), and encrypting and decrypting a file with `gpg` on Ubuntu 24.04. The Docker daemon was not started in those containers.
- Everything else, including the firewall, the SSH settings and a first start on a provider's machine, comes from the official pages named below and from the other guides. It was not run.
- The stack itself was run on a Mac and on a Raspberry Pi: see the [Raspberry Pi guide](raspberry-pi.md) and the [home computer guide](home-computer.md).

## Requirements

- A VPS with 64-bit Debian 13 or 12, or Ubuntu 24.04 LTS or 22.04 LTS (the versions on Docker's pages on 2026-12-22). Both `amd64` and `arm64` appear on those pages.
- RAM: 2 GB or more is the safe choice. Metabase needs over 1 GB by itself: on a 1 GB plan use the overlay of [small hosts](../getting-started.md#small-hosts-without-metabase). The Claude CLI option needs about 4 GB. Disk: 20 GB is plenty for years of data; the backups also live on it.
- An SSH key pair on your own computer, and a provider that lets you log in with it.
- No domain is needed. Cost: your provider's monthly price for that plan; check it with them.
- A Tailscale account (free plan) if you follow the remote access steps. Bank data on a machine you do not own is a trust decision: read your provider's terms first, and encrypt backups.

## Install Docker

1. Log in as the user your provider gives you, then create your own user, copy your SSH key to it and stop working as root. Replace `jane` with your name, and the address with your server's:

   ```bash
   ssh root@203.0.113.10
   adduser jane
   usermod -aG sudo jane
   cp -r ~/.ssh ~jane/.ssh
   chown -R jane:jane ~jane/.ssh
   exit
   ```

   Some providers already give you a normal user with `sudo`: then skip this step. `203.0.113.10` is a documentation address, not a real server.

   **Check:**

   ```bash
   ssh jane@203.0.113.10
   sudo whoami
   ```

   ```text
   root
   ```

2. Install Docker Engine from Docker's apt repository. On Debian these are the commands of Docker's Debian page (checked 2026-12-22). On Ubuntu replace `debian` with `ubuntu` in the two URLs (`.../linux/ubuntu/gpg` and `.../linux/ubuntu`); they are the same steps as Docker's Ubuntu page. The format of the repository file changes over time: if a command fails, read Docker's page again.

   ```bash
   sudo apt update
   sudo apt install -y ca-certificates curl git
   sudo install -m 0755 -d /etc/apt/keyrings
   sudo curl -fsSL https://download.docker.com/linux/debian/gpg -o /etc/apt/keyrings/docker.asc
   sudo chmod a+r /etc/apt/keyrings/docker.asc
   sudo tee /etc/apt/sources.list.d/docker.sources <<EOF
   Types: deb
   URIs: https://download.docker.com/linux/debian
   Suites: $(. /etc/os-release && echo "$VERSION_CODENAME")
   Components: stable
   Architectures: $(dpkg --print-architecture)
   Signed-By: /etc/apt/keyrings/docker.asc
   EOF
   sudo apt update
   sudo apt install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
   ```

   **Check:**

   ```bash
   sudo docker compose version
   sudo docker run --rm hello-world
   ```

   ```text
   Docker Compose version v5.x.x
   ...
   Hello from Docker!
   ```

3. Let your own user run Docker. The `docker` group gives that user the power of root over the machine: add nobody else. Then start Docker at boot:

   ```bash
   sudo usermod -aG docker "$USER"
   sudo systemctl enable docker.service containerd.service
   ```

   Log out and in again.

   **Check:**

   ```bash
   docker run --rm hello-world
   systemctl is-enabled docker.service
   ```

   ```text
   Hello from Docker!
   enabled
   ```

4. Close the machine to everything but SSH. Docker's page warns that ports a container publishes bypass the rules of `ufw` and `firewalld`. This stack publishes only on `127.0.0.1`, so that does not open anything, but check it yourself in the next section. Allow SSH first, or you lock yourself out. `ufw` is on Ubuntu; on Debian install it with `sudo apt install -y ufw`:

   ```bash
   sudo ufw allow OpenSSH
   sudo ufw enable
   sudo ufw status
   ```

   ```text
   Status: active
   ```

   The list shows SSH allowed. Your provider may also have a firewall in its own panel: use it as a second layer. This step was not run.

## Clone and configure

```bash
git clone https://github.com/aerariumsaturni/aerarium-saturni.git
cd aerarium-saturni
mkdir -p secrets backups config data/alpian/inbox data/report-fallback data/import
cp .env.example .env
chmod 600 .env
python3 -c "import secrets; print(secrets.token_urlsafe(24))"
```

Open `.env` in an editor (`nano .env`) and set `POSTGRES_PASSWORD` to the value just printed, and `APP_LANGUAGE` and `APP_TIMEZONE` to yours. On a 1 GB plan also add `COMPOSE_FILE=docker-compose.yml:compose.no-metabase.yml`. Do not append to `.env` with `echo >>`: without a final newline the text sticks to the last line.

**Check:**

```bash
ls -l .env
docker compose config --services
```

```text
-rw------- 1 jane jane 9000 Dec 22 10:00 .env
postgres
metabase
api
web
scheduler
monitor
control
tailscale
```

## Start

```bash
docker compose up -d --build
```

The first build takes several minutes. On a 1 GB plan the `web` image may run out of memory while it builds. On a 1 GB Raspberry Pi the image is built elsewhere: see [Start in the Raspberry Pi guide](raspberry-pi.md#start). That was not tried on a VPS.

**Check:**

```bash
docker compose ps --services --filter status=running
docker compose ps --format "{{.Service}} {{.Ports}}"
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
postgres 127.0.0.1:5432->5432/tcp
metabase 127.0.0.1:3000->3000/tcp
api 127.0.0.1:8000->8000/tcp
web 127.0.0.1:3001->3000/tcp
scheduler
monitor
control
tailscale
The database is up to date.
...
0 failed, 3 warnings, 12 checks.
```

Every published port starts with `127.0.0.1:`. If any shows `0.0.0.0` or `::`, stop and fix it before anything else. The three warnings, and what to do next, are in [getting started](../getting-started.md#run-doctor).

## Remote access without public exposure

The dashboard is on `127.0.0.1:3001` of the server, which is not reachable from outside. Two private ways in, use one at a time:

**First way: the settings page.** Its "Remote access" section turns on a Tailscale connection for you: switch it on, open the login link it shows and copy the address. [Getting started](../getting-started.md#remote-access) has the steps. To reach the page the first time, tunnel from your computer (leave it running), then open `http://127.0.0.1:3001` in your browser:

```bash
ssh -L 3001:127.0.0.1:3001 jane@203.0.113.10
```

**Check:** the dashboard opens in your browser. Tunnelling was not tried on a VPS.

**Second way: Tailscale on the server.** The commands are in the [Raspberry Pi guide](raspberry-pi.md#remote-access-without-public-exposure): install script, `sudo tailscale up`, MagicDNS and HTTPS in the admin console (the machine names go into a public certificate log, so pick a server name that tells nothing), then `sudo tailscale serve --bg http://127.0.0.1:3001` and `tailscale serve status`, which must show `(tailnet only)`. Never use `tailscale funnel`. Set `APP_BASE_URL` in `.env` to the `https` address and run `docker compose up -d`.

Once it works, you can close SSH to the internet too, and reach SSH over Tailscale only. That is a bigger change and was not tried.

A reverse proxy with TLS and a login in front of `web` is the other way the [safety baseline](README.md) allows. This guide does not cover it: the settings page needs the original `Host` and `X-Forwarded-Proto` headers to arrive (see the [hosting overview](README.md#the-settings-page)), and the rest of the dashboard has no password of its own.

## Backups and restore

The scheduler writes a database backup to `backups/` every day and tests a restore. That folder sits on the same server, so it protects you from a bad update but not from losing the server. Pull it to your own computer, over SSH (macOS and Linux):

```bash
rsync -av jane@203.0.113.10:aerarium-saturni/backups/ ./vps-backups/
```

Encrypt each dump with your public key before it goes anywhere you do not control. `gpg` was run on a clean Ubuntu 24.04 container for this guide:

```bash
gpg --import my-public-key.asc
gpg --encrypt --recipient jane@example.com fintech-20261221-070000.dump
```

**Check:** a `.dump.gpg` file appears, and `gpg --decrypt` with your private key (kept on your own computer, never on the server) gives back the dump. Copy `config/` and `secrets/` too, encrypted: they are not in the dump. Compose can also encrypt and copy by itself: see `BACKUP_GPG_RECIPIENT` in `.env.example`. A provider's snapshot is a second copy, not a replacement. Restore steps: [getting started](../getting-started.md#backups-and-restore).

## Updates

```bash
cd aerarium-saturni
git pull
docker compose up -d --build
docker compose run --rm cli migrate
docker compose run --rm cli doctor
```

**Check:** `doctor` ends with `0 failed`. Install the system's security updates now and then with `sudo apt update && sudo apt upgrade -y`. [Upgrading](../upgrading.md) lists what changes between versions.

## Troubleshooting

- **Locked out after `ufw enable`.** SSH was not allowed first. Use your provider's web console to log in, run `sudo ufw allow OpenSSH`.
- **`docker compose ps` shows a port on `0.0.0.0`.** Someone changed the Compose file or an override. Put `127.0.0.1:` back in front of the port and run `docker compose up -d`.
- **The `web` build is killed.** The server ran out of memory. Add swap, build on another machine, or choose a bigger plan.
- **`doctor` fails with `scheduler.heartbeat` right after the start.** Wait a minute and run it again.
- **A job did not run.** The server was off or Docker was stopped. A missed job runs once when it is back. See the schedule with `docker compose run --rm scheduler --list`.
- **Anything else.** Read the `fix:` line under the failed `doctor` check, then `docker compose logs <service>`. Strip secrets before pasting logs in an issue.
