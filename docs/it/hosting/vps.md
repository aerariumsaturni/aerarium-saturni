# VPS

Un piccolo server virtuale di un fornitore di hosting (una VPS), che esegue lo stack con Docker Engine e si raggiunge solo attraverso una rete privata. Non si apre nulla a internet tranne SSH.

**Cosa è stato provato e cosa no.** Verificato sulle pagine ufficiali il 22 dicembre 2026.

- **Non provato su una VPS vera.** Per questa guida non è stato noleggiato nessun server.
- Provato il 22 dicembre 2026 in container puliti: i passi del repository apt di Docker e l'installazione dei pacchetti su Debian 13 (trixie) e Ubuntu 24.04 LTS, entrambi arm64 (Docker 29.10.2, Compose v5.8.1), lo script di installazione di Tailscale su Debian 13 (Tailscale 1.106.6), e cifratura e decifratura di un file con `gpg` su Ubuntu 24.04. Il demone Docker non è stato avviato in quei container.
- Tutto il resto, compresi il firewall, le impostazioni SSH e un primo avvio sulla macchina di un fornitore, viene dalle pagine ufficiali citate sotto e dalle altre guide. Non è stato eseguito.
- Lo stack in sé è stato eseguito su un Mac e su un Raspberry Pi: vedi la [guida per Raspberry Pi](raspberry-pi.md) e la [guida per il computer di casa](home-computer.md).

## Requisiti

- Una VPS con Debian 13 o 12 a 64 bit, oppure Ubuntu 24.04 LTS o 22.04 LTS (le versioni sulle pagine di Docker il 22 dicembre 2026). Su quelle pagine compaiono sia `amd64` sia `arm64`.
- RAM: 2 GB o più è la scelta sicura. Metabase da solo richiede più di 1 GB: con un piano da 1 GB usa l'overlay degli [host piccoli](../getting-started.md#host-piccoli-senza-metabase). L'opzione della CLI di Claude richiede circa 4 GB. Disco: 20 GB bastano per anni di dati; ci vivono anche i backup.
- Una coppia di chiavi SSH sul tuo computer, e un fornitore che ti lasci entrare con quella.
- Non serve un dominio. Costo: il prezzo mensile del fornitore per quel piano; chiedilo a loro.
- Un account Tailscale (piano gratuito) se segui i passi per l'accesso remoto. Mettere dati bancari su una macchina che non è tua è una scelta di fiducia: leggi prima le condizioni del fornitore, e cifra i backup.

## Installare Docker

1. Entra con l'utente che ti dà il fornitore, poi crea il tuo utente, copiagli la chiave SSH e smetti di lavorare come root. Sostituisci `jane` con il tuo nome e l'indirizzo con quello del tuo server:

   ```bash
   ssh root@203.0.113.10
   adduser jane
   usermod -aG sudo jane
   cp -r ~/.ssh ~jane/.ssh
   chown -R jane:jane ~jane/.ssh
   exit
   ```

   Alcuni fornitori ti danno già un utente normale con `sudo`: allora salta questo passo. `203.0.113.10` è un indirizzo di documentazione, non un server vero.

   **Verifica:**

   ```bash
   ssh jane@203.0.113.10
   sudo whoami
   ```

   ```text
   root
   ```

2. Installa Docker Engine dal repository apt di Docker. Su Debian sono i comandi della pagina Debian di Docker (verificata il 22 dicembre 2026). Su Ubuntu sostituisci `debian` con `ubuntu` nei due URL (`.../linux/ubuntu/gpg` e `.../linux/ubuntu`); sono gli stessi passi della pagina Ubuntu di Docker. Il formato del file del repository cambia nel tempo: se un comando fallisce, rileggi la pagina di Docker.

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

   **Verifica:**

   ```bash
   sudo docker compose version
   sudo docker run --rm hello-world
   ```

   ```text
   Docker Compose version v5.x.x
   ...
   Hello from Docker!
   ```

3. Fai usare Docker al tuo utente. Il gruppo `docker` dà a quell'utente il potere di root sulla macchina: non aggiungere nessun altro. Poi avvia Docker all'accensione:

   ```bash
   sudo usermod -aG docker "$USER"
   sudo systemctl enable docker.service containerd.service
   ```

   Esci e rientra.

   **Verifica:**

   ```bash
   docker run --rm hello-world
   systemctl is-enabled docker.service
   ```

   ```text
   Hello from Docker!
   enabled
   ```

4. Chiudi la macchina a tutto tranne SSH. La pagina di Docker avverte che le porte pubblicate da un container aggirano le regole di `ufw` e `firewalld`. Questo stack pubblica solo su `127.0.0.1`, quindi non apre nulla, ma controllalo tu stesso nella sezione successiva. Permetti prima SSH, altrimenti ti chiudi fuori. `ufw` c'è su Ubuntu; su Debian si installa con `sudo apt install -y ufw`:

   ```bash
   sudo ufw allow OpenSSH
   sudo ufw enable
   sudo ufw status
   ```

   ```text
   Status: active
   ```

   L'elenco mostra SSH permesso. Il fornitore può avere anche un firewall nel suo pannello: usalo come secondo livello. Questo passo non è stato eseguito.

## Clonare e configurare

```bash
git clone https://github.com/aerariumsaturni/aerarium-saturni.git
cd aerarium-saturni
mkdir -p secrets backups config data/alpian/inbox data/report-fallback data/import
cp .env.example .env
chmod 600 .env
python3 -c "import secrets; print(secrets.token_urlsafe(24))"
```

Apri `.env` in un editor (`nano .env`) e imposta `POSTGRES_PASSWORD` con il valore appena stampato, e `APP_LANGUAGE` e `APP_TIMEZONE` con i tuoi. Con un piano da 1 GB aggiungi anche `COMPOSE_FILE=docker-compose.yml:compose.no-metabase.yml`. Non aggiungere righe a `.env` con `echo >>`: senza un a capo finale il testo si attacca all'ultima riga.

**Verifica:**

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

## Avviare

```bash
docker compose up -d --build
```

La prima build richiede diversi minuti. Con un piano da 1 GB l'immagine `web` può finire la memoria mentre si costruisce. Su un Raspberry Pi da 1 GB l'immagine si costruisce altrove: vedi [Avviare nella guida per Raspberry Pi](raspberry-pi.md#avviare). Su una VPS non è stato provato.

**Verifica:**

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

Ogni porta pubblicata inizia con `127.0.0.1:`. Se una mostra `0.0.0.0` o `::`, fermati e correggila prima di tutto il resto. I tre avvisi, e cosa fare dopo, sono in [iniziare](../getting-started.md#eseguire-doctor).

## Accesso remoto senza esposizione pubblica

La dashboard è su `127.0.0.1:3001` del server, che non è raggiungibile da fuori. Due modi privati per entrare, usane uno alla volta:

**Primo modo: la pagina delle impostazioni.** La sezione «Accesso remoto» attiva per te una connessione Tailscale: la accendi, apri il link di accesso che mostra e copi l'indirizzo. I passi sono in [iniziare](../getting-started.md#accesso-da-remoto). Per raggiungere la pagina la prima volta, fai un tunnel dal tuo computer (lascialo in esecuzione), poi apri `http://127.0.0.1:3001` nel browser:

```bash
ssh -L 3001:127.0.0.1:3001 jane@203.0.113.10
```

**Verifica:** la dashboard si apre nel browser. Il tunnel non è stato provato su una VPS.

**Secondo modo: Tailscale sul server.** I comandi sono nella [guida per Raspberry Pi](raspberry-pi.md#accesso-remoto-senza-esposizione-pubblica): script di installazione, `sudo tailscale up`, MagicDNS e HTTPS nella console di amministrazione (i nomi delle macchine finiscono in un registro pubblico dei certificati, quindi scegli un nome del server che non dica nulla), poi `sudo tailscale serve --bg http://127.0.0.1:3001` e `tailscale serve status`, che deve mostrare `(tailnet only)`. Non usare mai `tailscale funnel`. Imposta `APP_BASE_URL` in `.env` sull'indirizzo `https` e lancia `docker compose up -d`.

Quando funziona, puoi chiudere a internet anche SSH e raggiungerlo solo via Tailscale. È un cambiamento più grande e non è stato provato.

Un reverse proxy con TLS e un login davanti a `web` è l'altro modo che la [base di sicurezza](README.md) ammette. Questa guida non lo copre: la pagina delle impostazioni richiede che arrivino gli header originali `Host` e `X-Forwarded-Proto` (vedi la [panoramica dell'hosting](README.md#la-pagina-delle-impostazioni)), e il resto della dashboard non ha una password propria.

## Backup e ripristino

Lo scheduler scrive ogni giorno un backup del database in `backups/` e prova un ripristino. Quella cartella sta sullo stesso server, quindi ti protegge da un aggiornamento sbagliato ma non dalla perdita del server. Scaricala sul tuo computer via SSH (macOS e Linux):

```bash
rsync -av jane@203.0.113.10:aerarium-saturni/backups/ ./vps-backups/
```

Cifra ogni dump con la tua chiave pubblica prima che vada dove non controlli. Per questa guida `gpg` è stato eseguito in un container Ubuntu 24.04 pulito:

```bash
gpg --import my-public-key.asc
gpg --encrypt --recipient jane@example.com fintech-20261221-070000.dump
```

**Verifica:** compare un file `.dump.gpg`, e `gpg --decrypt` con la tua chiave privata (tenuta sul tuo computer, mai sul server) riporta il dump. Copia anche `config/` e `secrets/`, cifrati: non sono nel dump. Compose può anche cifrare e copiare da sé: vedi `BACKUP_GPG_RECIPIENT` in `.env.example`. Lo snapshot del fornitore è una seconda copia, non un sostituto. Passi del ripristino: [iniziare](../getting-started.md#backup-e-ripristino).

## Aggiornamenti

```bash
cd aerarium-saturni
git pull
docker compose up -d --build
docker compose run --rm cli migrate
docker compose run --rm cli doctor
```

**Verifica:** `doctor` finisce con `0 failed`. Ogni tanto installa gli aggiornamenti di sicurezza del sistema con `sudo apt update && sudo apt upgrade -y`. [Aggiornare](../upgrading.md) spiega cosa cambia fra una versione e l'altra.

## Risoluzione dei problemi

- **Chiuso fuori dopo `ufw enable`.** SSH non era stato permesso prima. Entra con la console web del fornitore ed esegui `sudo ufw allow OpenSSH`.
- **`docker compose ps` mostra una porta su `0.0.0.0`.** Qualcuno ha cambiato il file Compose o un override. Rimetti `127.0.0.1:` davanti alla porta e lancia `docker compose up -d`.
- **La build di `web` viene uccisa.** Il server ha finito la memoria. Aggiungi swap, costruisci su un'altra macchina o scegli un piano più grande.
- **`doctor` fallisce con `scheduler.heartbeat` subito dopo l'avvio.** Aspetta un minuto e rilancialo.
- **Un job non è partito.** Il server era spento o Docker fermo. Un job perso gira una volta al ritorno. Vedi la pianificazione con `docker compose run --rm scheduler --list`.
- **Altro.** Leggi la riga `fix:` sotto il controllo di `doctor` fallito, poi `docker compose logs <servizio>`. Togli i segreti prima di incollare i log in una segnalazione.
