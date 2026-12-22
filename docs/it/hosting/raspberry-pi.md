# Raspberry Pi

Un Raspberry Pi in casa, sempre acceso, che esegue lo stack con Docker Engine e mostra la dashboard sul telefono attraverso una rete privata. Circa un'ora di lavoro, in gran parte per aspettare i download.

**Cosa è stato provato e cosa no.** Verificato sulle pagine ufficiali il 22 dicembre 2026.

- Provato: un Raspberry Pi 4 Model B con 1 GB di RAM, Raspberry Pi OS Lite a 64 bit, Docker Engine dal repository apt di Docker, l'overlay `compose.no-metabase.yml`, Tailscale sull'host. Le immagini `web`, `api` e del worker sono state costruite su un Mac con Apple silicon e caricate sul Pi, perché compilare Next.js con 1 GB di RAM è un rischio noto (vedi [Avvio](#avviare)).
- Provato il 22 dicembre 2026 in un container Debian 13 (trixie) arm64 pulito: i passi del repository apt di Docker e lo script di installazione di Tailscale. I pacchetti si sono installati (Docker 29.10.2, Compose v5.8.1, Tailscale 1.106.6). Il demone Docker non è stato avviato lì, quindi `hello-world` non è stato eseguito.
- Non provato: un Pi 5, un Pi 4 con 2, 4 o 8 GB, Ubuntu Server, un sistema a 32 bit, l'accesso remoto della pagina delle impostazioni su un Pi, i comandi dei backup cifrati su un Pi.

## Requisiti

- Un Raspberry Pi 4 o più recente con un sistema a 64 bit. È stato provato solo il 4B.
- RAM: con 1 GB lo stack gira **senza Metabase** e senza l'opzione della CLI di Claude. Metabase da solo ha usato circa 1,2 GiB in una misura su arm64, quindi con 2 GB o meno tieni attivo l'overlay `compose.no-metabase.yml`. L'opzione della CLI di Claude richiede circa 4 GB.
- Archiviazione: questa guida è stata provata con un SSD su USB 3 per sistema e database. Non è stato fatto un confronto con una scheda microSD. Come far partire un Pi 4 da USB è spiegato nelle pagine ufficiali di Raspberry Pi ("USB mass storage boot"); non è stato ricontrollato per questa guida.
- L'alimentatore USB-C ufficiale da 5,1 V / 3 A. Uno debole si vede come sotto-tensione (vedi [Problemi](#risoluzione-dei-problemi)).
- Un altro computer per scrivere l'immagine del sistema, e la rete di casa. L'Ethernet è più stabile del Wi-Fi.
- Costo: il Pi e la sua corrente. Misure di terzi per un Pi 4 indicano circa 2,7 W a riposo e 6,4 W a pieno carico; qui non sono state misurate.

## Installare Docker

1. Scrivi il sistema con Raspberry Pi Imager sull'altro computer. Sulle sue pagine (verificate il 22 dicembre 2026) i passi sono: scegli il modello di Pi, scegli **Raspberry Pi OS Lite** (nella lista prendi la voce a 64 bit), scegli la scheda o l'SSD, poi compila la pagina di personalizzazione: nome host, nome utente e password, e attiva SSH. Scegli un nome host che non dica nulla di te: se poi attivi l'HTTPS di Tailscale, il nome della macchina viene pubblicato in un registro pubblico dei certificati. Scrivi, poi metti la scheda o l'SSD nel Pi e accendilo.

2. Collegati dal tuo computer. Sostituisci l'utente con il tuo e l'indirizzo con quello del Pi: il nome host seguito da `.local` (quello scelto in Imager), oppure l'indirizzo IP che mostra il router. `203.0.113.20` è un indirizzo di documentazione, non uno vero:

   ```bash
   ssh jane@203.0.113.20
   ```

   **Verifica:**

   ```bash
   uname -m
   free -m
   ```

   ```text
   aarch64
   ```

   Il primo comando stampa `aarch64`: un sistema a 64 bit. `free -m` mostra la memoria; annota la colonna `total`.

3. Aggiorna il sistema:

   ```bash
   sudo apt update
   sudo apt full-upgrade -y
   ```

4. Aggiungi il repository apt di Docker e installa Docker Engine e il plugin Compose. Sono i comandi della pagina Debian di Docker (verificata il 22 dicembre 2026, che elenca Debian 13 e 12 su arm64). Il formato del file del repository cambia nel tempo: se un comando fallisce, rileggi quella pagina.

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

   La versione di Compose deve essere 2 o superiore.

5. Fai usare Docker al tuo utente senza `sudo`. Il gruppo `docker` dà al tuo utente lo stesso potere di root sulla macchina: aggiungi solo il tuo utente.

   ```bash
   sudo usermod -aG docker "$USER"
   ```

   Esci dalla sessione SSH e rientra, poi:

   ```bash
   docker run --rm hello-world
   ```

   Stampa `Hello from Docker!` senza `sudo`.

6. Avvia Docker all'accensione del Pi:

   ```bash
   sudo systemctl enable docker.service containerd.service
   systemctl is-enabled docker.service
   ```

   ```text
   enabled
   ```

## Clonare e configurare

```bash
git clone https://github.com/aerariumsaturni/aerarium-saturni.git
cd aerarium-saturni
mkdir -p secrets backups config data/alpian/inbox data/report-fallback data/import
cp .env.example .env
chmod 600 .env
```

Genera una password per il database, poi apri `.env` in un editor (`nano .env`):

```bash
python3 -c "import secrets; print(secrets.token_urlsafe(24))"
```

Imposta `POSTGRES_PASSWORD` con quel valore, e `APP_LANGUAGE` e `APP_TIMEZONE` con i tuoi. Su un Pi con 2 GB di RAM o meno aggiungi anche questa riga, che impedisce l'avvio di Metabase (lo spiega [iniziare](../getting-started.md#host-piccoli-senza-metabase)):

```text
COMPOSE_FILE=docker-compose.yml:compose.no-metabase.yml
```

Modifica `.env` con un editor. Non aggiungere righe con `echo >>`: se il file non finisce con un a capo, il testo nuovo si attacca all'ultima riga e rompe quella chiave (vedi [Problemi](#risoluzione-dei-problemi)).

**Verifica:**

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

La prima riga inizia con `-rw-------`: solo tu puoi leggere il file. I servizi compaiono in un ordine qualsiasi; `metabase` manca quando l'overlay è attivo.

## Avviare

Su un Pi con 4 GB o più ci si aspetta che il comando solito funzioni. Qui non è stato provato.

```bash
docker compose up -d --build
```

Con 1 GB di RAM non costruire l'immagine `web` sul Pi: costruiscila su un altro computer. Un Mac con Apple silicon costruisce immagini `arm64` in modo nativo. In un clone pulito su quel computer, con un `.env` copiato da `.env.example` (la build richiede che il file esista):

```bash
docker compose build web api scheduler
docker images --format "{{.Repository}}:{{.Tag}}" | grep aerarium
```

Il secondo comando elenca i nomi delle immagini (`aerarium-saturni-web`, `aerarium-saturni-api` e `aerarium-saturni-worker:local`). Mandale al Pi, con il tuo utente e l'indirizzo del Pi:

```bash
docker save aerarium-saturni-web aerarium-saturni-api aerarium-saturni-worker:local | ssh jane@203.0.113.20 docker load
```

Poi, sul Pi, avvia senza costruire. Non aggiungere `--build`, altrimenti Compose ricostruisce le immagini sul Pi:

```bash
docker compose up -d
```

È l'unica eccezione a «gli aggiornamenti sono `git pull` e `docker compose up -d --build`» nella [base di sicurezza](README.md): le immagini vengono dallo stesso file Compose, costruite dove c'è abbastanza memoria. È stato fatto così per una prima installazione e per un aggiornamento; non è stato ripetuto per questa guida.

**Verifica:**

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

Con Metabase la prima lista ha otto nomi. `doctor` ha gli avvisi che spiega [iniziare](../getting-started.md#eseguire-doctor); `scheduler.heartbeat` fallisce per circa un minuto dopo l'avvio, quindi aspetta e rilancialo. Poi segui [iniziare](../getting-started.md#aprire-la-pagina-delle-impostazioni) dalla pagina delle impostazioni in poi. Dal Pi stesso la dashboard è su `http://127.0.0.1:3001`.

## Accesso remoto senza esposizione pubblica

Compose pubblica ogni porta solo su `127.0.0.1` del Pi. Lascia le cose così. Due modi per raggiungere la dashboard da telefono o portatile, entrambi privati. Usane uno alla volta: non sono stati provati insieme.

**Primo modo: la pagina delle impostazioni.** La pagina ha una sezione «Accesso remoto» che attiva per te una connessione Tailscale: la accendi, apri il link di accesso che mostra e copi l'indirizzo che ti dà. I passi sono in [iniziare](../getting-started.md#accesso-da-remoto). Poiché il Pi non ha uno schermo, apri la pagina con un tunnel SSH dal tuo computer (lascia il comando in esecuzione):

```bash
ssh -L 3001:127.0.0.1:3001 jane@203.0.113.20
```

Poi apri `http://127.0.0.1:3001` nel browser del tuo computer. **Verifica:** si apre la dashboard. Questo tunnel non è stato provato su un Pi.

**Secondo modo: Tailscale sul Pi.** Installalo sull'host e fagli servire la dashboard solo alla tua rete privata. Passi dalle pagine di Tailscale (verificate il 22 dicembre 2026):

```bash
curl -fsSL https://tailscale.com/install.sh | sh
sudo tailscale up
```

`tailscale up` stampa un link: aprilo su un computer qualsiasi e approva il Pi. Poi, nella console di amministrazione di Tailscale, apri la pagina DNS, attiva MagicDNS e, sotto HTTPS Certificates, scegli Enable HTTPS. Così i nomi delle macchine della tua tailnet vengono pubblicati in un registro pubblico dei certificati. Poi pubblica la dashboard:

```bash
sudo tailscale serve --bg http://127.0.0.1:3001
tailscale serve status
```

**Verifica:** lo stato mostra un indirizzo `https://` con accanto `(tailnet only)`. Installa l'app Tailscale sul telefono, accedi con lo stesso account e apri quell'indirizzo. Non usare mai `tailscale funnel`: apre la pagina a tutta internet. Il comando `serve` è stato eseguito su un Pi con una versione precedente di questo stack; la riga esatta qui sopra non è stata rieseguita per questa guida. Imposta `APP_BASE_URL` in `.env` sull'indirizzo `https`, poi `docker compose up -d`, così la pagina delle impostazioni e l'indirizzo di ritorno delle banche lo accettano. Se salvare nella pagina delle impostazioni risponde «forbidden» su questo indirizzo, per prima cosa controlla gli header inoltrati: vedi la [panoramica dell'hosting](README.md#la-pagina-delle-impostazioni).

## Backup e ripristino

Lo scheduler scrive ogni giorno un backup del database in `backups/` e prova un ripristino. Quella cartella è sullo stesso disco dei dati, quindi non basta. Copiala su un'altra macchina, cifrata. Questo la scarica sul tuo computer via SSH (macOS e Linux; `rsync` non c'è in Windows):

```bash
rsync -av jane@203.0.113.20:aerarium-saturni/backups/ ./pi-backups/
```

Cifra un dump con la tua chiave pubblica prima che vada su un cloud o su un disco che non controlli. È un uso standard di `gpg`, verificato in un container Ubuntu pulito, non su un Pi:

```bash
gpg --import my-public-key.asc
gpg --encrypt --recipient jane@example.com fintech-20261221-070000.dump
```

**Verifica:** compare un file che finisce in `.dump.gpg`, e decifrandolo sul tuo computer con la chiave privata (`gpg --decrypt file.dump.gpg`) si riottiene il dump. Copia anche `config/` e `secrets/`, cifrati allo stesso modo: non sono nel dump. Compose può anche cifrare e copiare da sé: vedi `BACKUP_GPG_RECIPIENT` in `.env.example`. I passi del ripristino sono in [iniziare](../getting-started.md#backup-e-ripristino).

## Aggiornamenti

```bash
cd aerarium-saturni
git pull
docker compose up -d --build
docker compose run --rm cli migrate
docker compose run --rm cli doctor
```

**Verifica:** `doctor` finisce con `0 failed`. Sul Pi da 1 GB costruisci prima le immagini sul Mac come in [Avvio](#avviare), caricale e lancia `docker compose up -d` senza `--build`. [Aggiornare](../upgrading.md) spiega cosa cambia fra una versione e l'altra.

## Risoluzione dei problemi

- **Una chiave di `.env` ha un valore strano dopo che hai aggiunto righe al file.** Il file non aveva l'a capo finale, quindi `echo >> .env` ha attaccato il testo nuovo all'ultima riga. Apri il file in un editor e metti la riga su una riga propria.
- **Sotto-tensione.** I sintomi sono riavvii casuali o un SSD che sparisce. Controlla:

  ```bash
  vcgencmd get_throttled
  ```

  ```text
  throttled=0x0
  ```

  Qualsiasi altro valore vuol dire che alimentatore o cavo non danno abbastanza. Usa l'alimentatore ufficiale, e un box alimentato per un SSD esigente.
- **`docker info` dice «No memory limit support».** Visto su Raspberry Pi OS e innocuo per questo stack, che non imposta limiti di memoria.
- **La build dell'immagine web viene uccisa o il Pi si blocca.** È finita la memoria. Costruisci su un'altra macchina come in [Avvio](#avviare).
- **L'ingest notturno fallisce su `benchmark`.** I livelli degli indici arrivano da un indirizzo del sito di MSCI che non è un servizio documentato, quindi può cambiare o rifiutare la richiesta, su qualunque macchina; [le sue condizioni possono anche vietare l'uso automatico](../getting-started.md#benchmark-benchmark). Le altre fonti continuano. Se va avanti, spegni il connettore nelle Impostazioni, oppure metti `PROVIDER_BENCHMARK_ENABLED=false` in `.env` e lancia `docker compose up -d`.
- **`doctor` dice che `scheduler.heartbeat` fallisce subito dopo l'avvio.** Aspetta un minuto e rilancialo.
- **`pg_restore` dice `role "root" does not exist`.** Indica l'utente: `-U fintech`, come nei comandi di ripristino di [iniziare](../getting-started.md#backup-e-ripristino).
