# Computer di casa

Un computer che hai già (macOS, Windows o Linux) che esegue lo stack con Docker. Va bene per provare il software e per l'uso quotidiano finché la macchina è accesa. I job pianificati girano solo mentre il computer è sveglio e Docker è in esecuzione.

**Cosa è stato provato e cosa no.** Verificato sulle pagine ufficiali il 22 dicembre 2026.

- Provato: macOS su un Mac con Apple silicon e Docker Desktop. L'intero percorso di [iniziare](../getting-started.md), da una copia pulita del repository, è stato eseguito lì il 22 dicembre 2026, con Docker Engine 29.5.3 e Compose v5.1.4.
- Provato il 22 dicembre 2026 in container puliti: i passi Linux (repository apt di Docker e installazione dei pacchetti) su Debian 13 e Ubuntu 24.04, entrambi arm64. I pacchetti si sono installati (Docker 29.10.2, Compose v5.8.1). Il demone non è stato avviato.
- **Non provato: Windows.** I passi per Windows vengono dalle pagine di Docker e di Microsoft e dai test del repository su Windows in GitHub Actions, non da una macchina Windows. Se li esegui e qualcosa differisce, apri una segnalazione con il passo e l'output.
- Non provato: Docker Desktop per Linux, un Mac Intel, Podman.

## Requisiti

- macOS: Docker supporta la versione corrente e le due precedenti di macOS, con almeno 4 GB di RAM. Apple silicon o Intel.
- Windows: Windows 10 22H2 (build 19045) o Windows 11 23H2 (build 22631) o successivo, per Docker Desktop con il backend WSL 2. La pagina di Docker nomina le edizioni Enterprise, Pro ed Education; se Home funzioni non è stato verificato. 8 GB di RAM, virtualizzazione hardware attiva nel BIOS o UEFI. Windows Server non è supportato da Docker Desktop.
- Linux: una distribuzione a 64 bit supportata da Docker Engine (la pagina elenca fra le altre Ubuntu e Debian).
- Disco: qualche GB per le immagini e il database. RAM: Metabase da solo richiede più di 1 GB; su una macchina con poca memoria usa l'overlay degli [host piccoli](../getting-started.md#host-piccoli-senza-metabase).
- Non servono account né dominio. Costo: la corrente di un computer che resta acceso.
- Docker Desktop ha condizioni sue: l'uso commerciale in un'azienda più grande richiede un piano a pagamento (vedi la pagina di Docker). Docker Engine su Linux no.

## Installare Docker

Scegli il tuo sistema.

### macOS

1. Scarica `Docker.dmg` per il tuo chip (Apple silicon o Intel) dalla pagina di Docker, aprilo, trascina Docker in Applicazioni, apri `Docker.app` e accetta il contratto. La pagina di Docker dice che non serve configurare altro.
2. Installa Git se `git --version` non risponde: macOS offre gli strumenti da riga di comando la prima volta che lanci `git`.

**Verifica:**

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

Il numero di versione può cambiare; deve essere 2 o superiore.

### Windows

1. Aggiorna WSL, in PowerShell. Se `wsl --version` non stampa nulla di utile, lancia `wsl --update` come amministratore e riavvia.

   ```powershell
   wsl --version
   ```

2. Scarica `Docker Desktop Installer.exe` dalla pagina di Docker ed eseguilo. Nella pagina Configuration lascia selezionato **Use WSL 2 instead of Hyper-V**. Avvia Docker Desktop e accetta le condizioni: senza non parte.
3. Installa [Git for Windows](https://git-scm.com/download/win) se `git --version` non risponde.
4. Per avviare Docker con la tua sessione: Docker Desktop, Settings, General, **Start Docker Desktop when you sign in to your computer** (spenta di default).

**Verifica**, in PowerShell:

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

Segui i passi di Docker Engine nella [guida per Raspberry Pi](raspberry-pi.md#installare-docker): sono i passi apt di Docker per Debian. Su Ubuntu sostituisci `debian` con `ubuntu` nei due URL (`.../linux/ubuntu/gpg` e `.../linux/ubuntu`); su Fedora e le altre usa la [pagina di Docker per la tua distribuzione](https://docs.docker.com/engine/install/). La variante Ubuntu è stata eseguita in un container Ubuntu 24.04 pulito.

**Verifica:**

```bash
docker compose version
docker run --rm hello-world
```

```text
Docker Compose version v5.x.x
...
Hello from Docker!
```

## Clonare e configurare

Su macOS e Linux:

```bash
git clone https://github.com/aerariumsaturni/aerarium-saturni.git
cd aerarium-saturni
mkdir -p secrets backups config data/alpian/inbox data/report-fallback data/import
cp .env.example .env
chmod 600 .env
```

Su Windows, in PowerShell:

```powershell
git clone https://github.com/aerariumsaturni/aerarium-saturni.git
cd aerarium-saturni
New-Item -ItemType Directory -Force secrets, backups, config, data/alpian/inbox, data/report-fallback, data/import
Copy-Item .env.example .env
```

Apri `.env` in un editor di testo e imposta `POSTGRES_PASSWORD` (un valore lungo e casuale da un gestore di password), `APP_LANGUAGE` e `APP_TIMEZONE`. Tieni il clone in una cartella che solo tu puoi leggere: su Windows, dentro il tuo profilo utente. `.env` contiene tutti i segreti; `chmod 600` lo limita a te su macOS e Linux. Su Windows qui non c'è un comando equivalente: a tenerlo privato è la cartella del profilo utente.

**Verifica:**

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

In un ordine qualsiasi. Se Compose avvisa di variabili non impostate, `.env` manca o sei nella cartella sbagliata.

## Avviare

```bash
docker compose up -d --build
```

La prima volta costruisce le immagini e scarica il database: qualche minuto.

**Verifica:**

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

La dashboard è su `http://127.0.0.1:3001`. [Iniziare](../getting-started.md#eseguire-doctor) spiega i tre avvisi e cosa fare dopo. `scheduler.heartbeat` fallisce per circa un minuto dopo l'avvio.

Su Windows, con Docker Desktop, il primo avvio dopo l'accesso richiede che Docker Desktop sia già in esecuzione prima che i container partano. Lo stack riparte da solo (`restart: unless-stopped`) appena lo è.

Tieni il computer sveglio agli orari pianificati, oppure accetta che un job perso giri una volta al ritorno (vedi la [base di sicurezza](README.md)). Gli orari predefiniti sono al mattino presto (vedi `SCHEDULE_*` in `.env.example`). Cerca l'opzione che impedisce la sospensione nelle impostazioni di alimentazione del sistema. Su Windows, da un PowerShell da amministratore, questo impedisce la sospensione di un computer collegato alla corrente (non provato qui):

```powershell
powercfg /change standby-timeout-ac 0
```

## Accesso remoto senza esposizione pubblica

Compose pubblica ogni porta solo su `127.0.0.1`. Lascia le cose così: non inoltrare porte sul router. Due modi privati per raggiungere la dashboard da un telefono, usane uno alla volta:

**Primo modo: la pagina delle impostazioni.** La sezione «Accesso remoto» attiva per te una connessione Tailscale: la accendi, apri il link di accesso che mostra, copi l'indirizzo. I passi sono in [iniziare](../getting-started.md#accesso-da-remoto). Apri prima la pagina delle impostazioni sul computer stesso, su `http://127.0.0.1:3001`.

**Secondo modo: Tailscale sul computer.** Installa l'app Tailscale per il tuo sistema da tailscale.com/download e accedi. Su Linux i passi sono nella [guida per Raspberry Pi](raspberry-pi.md#accesso-remoto-senza-esposizione-pubblica). Nella console di amministrazione attiva MagicDNS e HTTPS (i nomi delle tue macchine finiscono in un registro pubblico dei certificati). Poi, in un terminale sul computer:

```bash
tailscale serve --bg http://127.0.0.1:3001
tailscale serve status
```

**Verifica:** lo stato mostra un indirizzo `https://` segnato `(tailnet only)`. Aprilo sul telefono, che ha l'app Tailscale e lo stesso account. Non usare mai `tailscale funnel`: è aperto a tutta internet. Su macOS è stato provato con la versione Standalone di Tailscale da tailscale.com/download, non con quella dell'App Store, la cui riga di comando può essere ridotta (non verificato). La riga `serve` è stata eseguita su un Mac nel 2026; non è stata rieseguita per questa guida. Su Windows l'installer di Tailscale fornisce lo stesso comando `tailscale` in PowerShell; non provato.

## Backup e ripristino

Lo scheduler salva ogni giorno il database nella cartella `backups` e prova un ripristino. È lo stesso disco dei dati: copia la cartella su un altro disco o un'altra macchina, e cifrala quando esce. Su macOS e Linux:

```bash
rsync -av backups/ /path/to/another/disk/aerarium-backups/
```

Su Windows, in PowerShell:

```powershell
robocopy backups D:\aerarium-backups /E
```

Metti la destinazione su un disco che hai cifrato (FileVault su macOS, BitLocker su Windows, un volume LUKS su Linux: guarda l'aiuto del tuo sistema), oppure cifra prima ogni dump con `gpg --encrypt --recipient <la tua chiave> <file>`. Può farlo anche Compose: vedi `BACKUP_GPG_RECIPIENT` in `.env.example`. Copia allo stesso modo anche `config/` e `secrets/`: non sono nel dump. Nessuno dei comandi di copia è stato eseguito per questa guida, e cifrare un disco non è stato provato. I passi del ripristino sono in [iniziare](../getting-started.md#backup-e-ripristino).

**Verifica:** la cartella di destinazione ha i file `.dump` di oggi.

## Aggiornamenti

```bash
git pull
docker compose up -d --build
docker compose run --rm cli migrate
docker compose run --rm cli doctor
```

**Verifica:** `doctor` finisce con `0 failed`. [Aggiornare](../upgrading.md) spiega cosa cambia fra una versione e l'altra.

## Risoluzione dei problemi

- **`docker compose` dice che non si collega al demone Docker.** Docker Desktop non è in esecuzione (macOS, Windows) o il servizio è fermo (Linux: `sudo systemctl start docker`). Avvialo e rilancia il comando.
- **Una porta è già in uso** (`3001`, `8000`, `3000` o `5432`). La occupa un altro programma, o uno stack più vecchio. Fermalo: questo stack non cambia le sue porte. Su macOS e Linux `lsof -i :3001` nomina il programma; su Windows lo fa `Get-NetTCPConnection -LocalPort 3001`.
- **Dopo l'accesso la dashboard non c'è per un minuto.** Docker Desktop si sta ancora avviando. Aspetta che la sua icona dica che è in esecuzione.
- **Windows: accesso lento ai file o errori sulle cartelle montate.** Il clone è su un disco Windows e Docker lo legge attraverso WSL 2. Tieni il clone nella cartella del tuo profilo utente. Clonare dentro il sistema Linux di WSL 2 è un'altra strada; non è stata provata.
- **Di notte i job non sono partiti.** Il computer era sospeso o Docker era spento. Un job perso gira una volta al ritorno dello stack. Vedi la pianificazione con `docker compose run --rm scheduler --list`.
- **`doctor` fallisce in un modo non elencato qui.** Leggi la riga `fix:` sotto, poi `docker compose logs <servizio>`. Togli i segreti prima di incollare qualcosa in una segnalazione.
