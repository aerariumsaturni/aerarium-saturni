# Raspberry Pi

A Raspberry Pi at home that stays on, runs the stack under Docker Engine and shows the dashboard on your phone through a private network. About an hour of work, most of it waiting for downloads.

**What was tried, and what was not.** Checked against the official pages on 2026-12-22.

- Tried: a Raspberry Pi 4 Model B with 1 GB of RAM, Raspberry Pi OS Lite 64-bit, Docker Engine from Docker's apt repository, the `compose.no-metabase.yml` overlay, Tailscale on the host. The `web`, `api` and worker images were built on an Apple silicon Mac and loaded onto the Pi, because building Next.js in 1 GB of RAM is a known risk (see [Start](#start)).
- Tried on 2026-12-22 in a clean Debian 13 (trixie) arm64 container: the Docker apt repository steps and the Tailscale install script. The packages installed (Docker 29.10.2, Compose v5.8.1, Tailscale 1.106.6). The Docker daemon was not started there, so `hello-world` was not run in it.
- Not tried: a Pi 5, a Pi 4 with 2, 4 or 8 GB, Ubuntu Server, a 32-bit system, the settings page's remote access on a Pi, the encrypted backup commands on a Pi.

## Requirements

- A Raspberry Pi 4 or newer with a 64-bit system. Only the 4B was tried.
- RAM: 1 GB runs the stack **without Metabase** and without the Claude CLI option. Metabase alone used about 1.2 GiB when measured on arm64, so with 2 GB or less keep the `compose.no-metabase.yml` overlay on. The Claude CLI option needs about 4 GB.
- Storage: this guide was tried with an SSD on USB 3 for the system and the database. A microSD card was not compared with it. How to boot a Pi 4 from USB is on the official Raspberry Pi pages ("USB mass storage boot"); it was not re-checked for this guide.
- The official 5.1 V / 3 A USB-C power supply. A weak one shows up as under-voltage (see [Troubleshooting](#troubleshooting)).
- Another computer to write the system image, and your home network. Ethernet is steadier than Wi-Fi.
- Cost: the Pi and its power. Third-party measurements for a Pi 4 are about 2.7 W idle and 6.4 W at full load; they were not measured here.

## Install Docker

1. Write the system with Raspberry Pi Imager on your other computer. On its pages (checked 2026-12-22) the steps are: choose your Pi model, choose **Raspberry Pi OS Lite** (pick the 64-bit entry in the list), choose the card or SSD, then fill in the customisation page: hostname, user name and password, and enable SSH. Choose a hostname that says nothing about you: if you later switch on Tailscale HTTPS, the machine name is published in a public certificate log. Write, then put the card or SSD in the Pi and power it on.

2. Connect from your computer. Replace the user with yours and the address with the Pi's: its hostname followed by `.local` (the one you chose in Imager), or the IP address your router shows. `203.0.113.20` is a documentation address, not a real one:

   ```bash
   ssh jane@203.0.113.20
   ```

   **Check:**

   ```bash
   uname -m
   free -m
   ```

   ```text
   aarch64
   ```

   The first command prints `aarch64`: a 64-bit system. `free -m` shows the memory; note the `total` column.

3. Update the system:

   ```bash
   sudo apt update
   sudo apt full-upgrade -y
   ```

4. Add Docker's apt repository and install Docker Engine and the Compose plugin. These are the commands of Docker's Debian page (checked 2026-12-22, which lists Debian 13 and 12 on arm64). The format of the repository file changes over time: if a command fails, read that page again.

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

   The Compose version must be 2 or higher.

5. Let your user run Docker without `sudo`. The `docker` group gives your user the same power over the machine as root: add only your own user.

   ```bash
   sudo usermod -aG docker "$USER"
   ```

   Log out of the SSH session and in again, then:

   ```bash
   docker run --rm hello-world
   ```

   It prints `Hello from Docker!` without `sudo`.

6. Start Docker when the Pi boots:

   ```bash
   sudo systemctl enable docker.service containerd.service
   systemctl is-enabled docker.service
   ```

   ```text
   enabled
   ```

## Clone and configure

```bash
git clone https://github.com/aerariumsaturni/aerarium-saturni.git
cd aerarium-saturni
mkdir -p secrets backups config data/alpian/inbox data/report-fallback data/import
cp .env.example .env
chmod 600 .env
```

Make a database password, then open `.env` in an editor (`nano .env`):

```bash
python3 -c "import secrets; print(secrets.token_urlsafe(24))"
```

Set `POSTGRES_PASSWORD` to that value, and `APP_LANGUAGE` and `APP_TIMEZONE` to yours. On a Pi with 2 GB of RAM or less, also set this line, which keeps Metabase from starting ([getting started](../getting-started.md#small-hosts-without-metabase) explains it):

```text
COMPOSE_FILE=docker-compose.yml:compose.no-metabase.yml
```

Edit `.env` in an editor. Do not append to it with `echo >>`: if the file does not end with a newline, the new text sticks to the last line and breaks that key (see [Troubleshooting](#troubleshooting)).

**Check:**

```bash
ls -l .env
docker compose config --services
```

```text
-rw------- 1 jane jane 9000 Dec 22 10:00 .env
postgres
api
web
scheduler
monitor
control
tailscale
```

The first line starts with `-rw-------`: only you can read the file. The services appear in any order; `metabase` is missing when the overlay is on.

## Start

On a Pi with 4 GB or more, the usual command is expected to work. It has not been tried here.

```bash
docker compose up -d --build
```

With 1 GB of RAM, do not build the `web` image on the Pi: build it on another computer. An Apple silicon Mac builds `arm64` images natively. In a clean clone on that computer, with a `.env` copied from `.env.example` (the build needs the file to exist):

```bash
docker compose build web api scheduler
docker images --format "{{.Repository}}:{{.Tag}}" | grep aerarium
```

The second command lists the image names (`aerarium-saturni-web`, `aerarium-saturni-api` and `aerarium-saturni-worker:local`). Send them to the Pi, with your user and the Pi's address:

```bash
docker save aerarium-saturni-web aerarium-saturni-api aerarium-saturni-worker:local | ssh jane@203.0.113.20 docker load
```

Then, on the Pi, start without building. Do not add `--build`, or Compose builds the images again on the Pi:

```bash
docker compose up -d
```

This is the one exception to "updates are `git pull` and `docker compose up -d --build`" in the [safety baseline](README.md): the images come from the same Compose file, built somewhere with enough memory. It was run this way for a first install and for an update; it was not repeated for this guide.

**Check:**

```bash
docker compose ps --services --filter status=running
docker compose run --rm cli migrate
docker compose run --rm cli doctor
```

```text
postgres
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

The first list has eight names with Metabase. `doctor` has the warnings that [getting started](../getting-started.md#run-doctor) explains; `scheduler.heartbeat` fails for about a minute after the start, so wait and run it again. Then follow [getting started](../getting-started.md#open-the-settings-page) from the settings page on. From the Pi itself the dashboard is on `http://127.0.0.1:3001`.

## Remote access without public exposure

Compose publishes every port on `127.0.0.1` of the Pi only. Keep it that way. Two ways to reach the dashboard from your phone or laptop, both private. Use one of them at a time: they were not tried together.

**First way: the settings page.** The page has a "Remote access" section that turns on a Tailscale connection for you: you switch it on, open the login link it shows and copy the address it gives you. [Getting started](../getting-started.md#remote-access) has the steps. Because the Pi has no screen, open the page through an SSH tunnel from your computer (leave the command running):

```bash
ssh -L 3001:127.0.0.1:3001 jane@203.0.113.20
```

Then open `http://127.0.0.1:3001` in your computer's browser. **Check:** the dashboard opens. This tunnel was not tried on a Pi.

**Second way: Tailscale on the Pi.** Install it on the host and let it serve the dashboard to your private network only. Steps from Tailscale's pages (checked 2026-12-22):

```bash
curl -fsSL https://tailscale.com/install.sh | sh
sudo tailscale up
```

`tailscale up` prints a link: open it on any computer and approve the Pi. Then, in the Tailscale admin console, open the DNS page, switch on MagicDNS, and under HTTPS Certificates choose Enable HTTPS. The machine names of your tailnet are published in a public certificate log when you do. Then publish the dashboard:

```bash
sudo tailscale serve --bg http://127.0.0.1:3001
tailscale serve status
```

**Check:** the status shows an `https://` address with `(tailnet only)` next to it. Install the Tailscale app on your phone, sign in with the same account and open that address. Never use `tailscale funnel`: it opens the page to the whole internet. The `serve` command was run on a Pi with an older version of this stack; the exact line above was not re-run for this guide. Set `APP_BASE_URL` in `.env` to the `https` address, then `docker compose up -d`, so the settings page and the bank return address accept it. If saving in the settings page says "forbidden" over this address, the forwarded headers are the first thing to check: see the [hosting overview](README.md#the-settings-page).

## Backups and restore

The scheduler writes a backup of the database to `backups/` every day and tests a restore. That folder is on the same disk as the data, so it is not enough. Copy it to another machine, encrypted. This pulls it to your computer over SSH (macOS and Linux; `rsync` is not in Windows):

```bash
rsync -av jane@203.0.113.20:aerarium-saturni/backups/ ./pi-backups/
```

Encrypt a dump with your own public key before it goes to a cloud drive or a disk you do not control. This is a standard `gpg` use and was checked in a clean Ubuntu container, not on a Pi:

```bash
gpg --import my-public-key.asc
gpg --encrypt --recipient jane@example.com fintech-20261221-070000.dump
```

**Check:** a file ending in `.dump.gpg` appears, and decrypting it on your computer with your private key (`gpg --decrypt file.dump.gpg`) gives back the dump. Copy `config/` and `secrets/` too, encrypted in the same way: they are not in the dump. Compose can also encrypt and copy by itself: see `BACKUP_GPG_RECIPIENT` in `.env.example`. The restore steps are in [getting started](../getting-started.md#backups-and-restore).

## Updates

```bash
cd aerarium-saturni
git pull
docker compose up -d --build
docker compose run --rm cli migrate
docker compose run --rm cli doctor
```

**Check:** `doctor` ends with `0 failed`. On the 1 GB Pi, build the images on the Mac first as in [Start](#start), load them, and run `docker compose up -d` without `--build`. [Upgrading](../upgrading.md) has what changes between versions.

## Troubleshooting

- **A key in `.env` has a strange value after you appended to the file.** The file had no final newline, so `echo >> .env` glued the new text to the last line. Open the file in an editor and put the line on its own row.
- **Under-voltage.** Symptoms are random resets or an SSD that disappears. Check:

  ```bash
  vcgencmd get_throttled
  ```

  ```text
  throttled=0x0
  ```

  Anything else means the power supply or the cable cannot deliver enough. Use the official supply, and a powered enclosure for a hungry SSD.
- **`docker info` says "No memory limit support".** Seen on Raspberry Pi OS and harmless for this stack, which sets no memory limits.
- **The web image build is killed or the Pi freezes.** It ran out of memory. Build on another machine as in [Start](#start).
- **The nightly ingest fails on `benchmark`.** The index levels come from an address of the MSCI website that is not a documented service, so it can change or refuse the request, on any machine; [its terms may also forbid automated use](../getting-started.md#benchmark-benchmark). The other sources keep running. If it goes on, turn the connector off in Settings, or set `PROVIDER_BENCHMARK_ENABLED=false` in `.env` and run `docker compose up -d`.
- **`doctor` says `scheduler.heartbeat` fails right after the start.** Wait a minute and run it again.
- **`pg_restore` says `role "root" does not exist`.** Give the user: `-U fintech`, as in the restore commands of [getting started](../getting-started.md#backups-and-restore).
