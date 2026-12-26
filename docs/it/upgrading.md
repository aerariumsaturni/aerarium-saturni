# Aggiornare

Due casi: aggiornare un'installazione che già usa questa versione, e portare avanti un'installazione precedente (anteriore al runner delle migrazioni e al servizio scheduler).

## Aggiornare un'installazione attuale

Se la tua installazione è anteriore alla pagina delle impostazioni, non ha ancora la cartella `config/`. Compose la monta e git non la contiene. Creala una volta, prima dell'aggiornamento, così su Linux non la crea Docker con proprietario root. Su Windows, in PowerShell:

```powershell
New-Item -ItemType Directory -Force config
```

Su macOS e Linux:

```bash
mkdir -p config
```

Poi aggiorna:

```bash
git pull
docker compose up -d --build
docker compose run --rm cli migrate
docker compose run --rm cli doctor
```

`up -d --build` ricostruisce l'immagine del worker, quindi scheduler, monitor e servizi una tantum non eseguono mai codice vecchio. Per un servizio una tantum aggiungi anche `--build`: `docker compose run --rm --build <servizio>`. `migrate` applica le nuove migrazioni e stampa `The database is up to date.` quando non resta nulla. Le ultime due aggiungono solo tabelle e non cambiano nessuna riga esistente. Finché non sono applicate i job pianificati continuano a funzionare:

- `016` (`Applied 016-control.sql`): una tabella per i job che la pagina delle impostazioni chiede allo scheduler e una che conta gli accessi alle banche. Senza, **Aggiorna ora** e il collegamento di una banca rispondono che il database va aggiornato.
- `017` (`Applied 017-realized-pnl.sql`): i guadagni realizzati indicati da IBKR e gli anni letti finora. Senza, la sezione "Guadagni realizzati" di Investimenti dice che non è disponibile. Dopo, la sezione si riempie al prossimo aggiornamento notturno; gli anni precedenti seguono, fino a tre per notte. Se la pagina dice che la Flex Query non invia il risultato realizzato, spunta il campo come in [per iniziare](getting-started.md#interactive-brokers-ibkr).

**Verifica:** `doctor` finisce con `0 failed`. Il controllo del battito dello scheduler fallisce finché lo scheduler non ha battuto una volta, circa un minuto dopo `up -d`: aspetta e riesegui `doctor`.

### Impostazioni con un significato nuovo

Quattro impostazioni hanno un significato più ampio o un predefinito diverso da prima. Apri `.env` (o Generali nella pagina delle impostazioni, che mostra i valori in uso) e confrontalo con l'elenco. Una chiave che hai impostato mantiene il suo valore: quasi tutte le righe ti riguardano solo se la chiave manca o è vuota.

| Impostazione | Cosa è cambiato | Ti riguarda? |
|---|---|---|
| `APP_LANGUAGE`, `APP_TIMEZONE` | Ora valgono anche per la dashboard: la lingua, le date e quale giorno è oggi. Prima valevano per avvisi, report e orari. | Sì, se la dashboard si apre in una lingua che non vuoi o le date non tornano. I predefiniti sono `en` e `UTC`. |
| `COPERTURA_BANCARIA_PIENA_DA` | Il giorno da cui lo storico bancario è completo ora è un'impostazione. Prima era un giorno fisso nel codice. Vuoto significa completo dal primo movimento. | Sì, se alcuni conti cominciano dopo altri: i bonifici fra i tuoi conti prima di quel giorno ora contano come interni, e le medie del report mensile comprendono quei mesi. Imposta il giorno, scritto `AAAA-MM-GG`. |
| `DISPLAY_CCY_DEFAULT`, `DISPLAY_CCY_ALLOWED` | I predefiniti ora sono `EUR` e `EUR,CHF`. Prima CHF veniva per primo. | Sì, se nessuna delle due è impostata e vuoi un'altra valuta per prima. Per CHF: `DISPLAY_CCY_DEFAULT=CHF` e `DISPLAY_CCY_ALLOWED=CHF,EUR`. Un browser in cui hai già scelto una valuta la mantiene. |
| `FONTI_CARTA_PAYPAL` | Vuoto ora significa ogni banca collegata tranne PayPal. Prima era un elenco fisso di banche. | Solo se hai collegato PayPal e i suoi acquisti vanno abbinati alle carte di alcune banche e non di altre: elenca quelle banche. |

Dopo una modifica a `.env` esegui `docker compose up -d`. Una modifica nella pagina delle impostazioni non richiede riavvii.

**Verifica:** apri la dashboard. La lingua, la data nell'intestazione e la prima valuta del selettore sono quelle che ti aspetti.

## Cosa cambia la pagina delle impostazioni in un aggiornamento

- **Il benchmark ha una nuova fonte.** Il sito di MSCI ora rifiuta le richieste, quindi il confronto usa le quote di due ETF indicizzati (MSCI ACWI e S&P 500). Se avevi il benchmark acceso, resta acceso: il grafico mostra solo il tuo portafoglio finché la prossima ingestione notturna non carica le nuove serie. Leggi prima [le condizioni della nuova fonte](getting-started.md#benchmark-benchmark).
- **Le tue categorie restano.** Le regole predefinite sui negozi ora sono meno e più generali. Quelle già nel tuo database restano attive, quindi nessun movimento perde la sua categoria, e non c'è niente da lanciare: la prossima ingestione notturna aggiunge le regole nuove. Una regola nuova può dare una categoria a un movimento che non l'aveva, o che l'aveva dal modello linguistico; ciò che hai corretto a mano non cambia mai. Per vedere prima quanti sono: `docker compose run --rm --build --entrypoint python ingestion -m analytics.regole_categorie --dry-run`.
- **Niente di ciò che esegui oggi cambia.** I container creati da un vecchio `.env` partono invariati, e un'installazione che non apre mai la pagina continua a funzionare solo da `.env`. Nessun file in `config/`, nessuna migrazione `016` e nessun servizio `control` sono, ciascuno, un problema per i job pianificati.
- **Due servizi in più.** `up -d` ora avvia otto servizi invece di sei: `control` e `tailscale` si aggiungono a `postgres`, `metabase`, `api`, `web`, `scheduler` e `monitor`. Su un host piccolo senza Metabase avvia sette servizi. Nessuno dei due ha una porta pubblicata, e `control` lo raggiunge solo `web`. `tailscale` aspetta soltanto, finché non accendi l'[accesso da remoto](getting-started.md#accesso-da-remoto) dalla pagina. Se usi già Tailscale sul computer stesso, per lui non cambia nulla.
- **Una cartella in più da curare.** `config/` contiene i valori e la password salvati dalla pagina. Copiala, tienila nei backup e non farne mai il commit, come `.env` e `secrets/`.
- **Apri la pagina** come in [per iniziare](getting-started.md#aprire-la-pagina-delle-impostazioni): la prima visita richiede il codice di `docker compose logs control`.
- **La pagina ora copre avvisi, orari, AI, backup, impostazioni generali e stato**, non solo i connettori. I valori che tieni in `.env` contano ancora: un valore salvato nella pagina vince solo per le chiavi che cambi lì.
- **Aggiornamenti del database dalla pagina.** Stato elenca le migrazioni in attesa e ha un pulsante "Aggiorna il database". Fa ciò che fa `docker compose run --rm cli migrate`, con lo stesso blocco dei job: rifiuta mentre un job è in corso, e funziona su un database che non ha ancora `016`. Un database che non ha mai registrato le sue migrazioni richiede ancora `--baseline`, dal terminale.
- **Una cartella per gli estratti.** La pagina conserva in `data/import` i vecchi estratti Revolut e Buddy Bank che le mandi, e lo scheduler ora la monta in sola lettura per importarli. Creala prima di `up -d` se manca (`mkdir -p data/import`, oppure `New-Item -ItemType Directory -Force data/import` in PowerShell).
- **La password per tutta la dashboard è spenta** finché non la accendi in Generali.

### L'indirizzo della dashboard

Imposta `APP_BASE_URL` in `.env` all'indirizzo che scrivi nel browser per aprire la dashboard, poi esegui `docker compose up -d`. Con un indirizzo `https` (per esempio quello che ti dà Tailscale) la pagina può concludere da sola il collegamento o il rinnovo di una banca: la banca rimanda il browser a `<APP_BASE_URL>/settings/connectors/callback`. È l'indirizzo da aggiungere, identico, ai redirect URL della tua applicazione nel Control Panel di Enable Banking. La pagina mostra la riga da copiare quando colleghi una banca.

Senza un `APP_BASE_URL` `https` non si perde nulla: l'indirizzo di ritorno resta `https://localhost:8443/callback`, e dopo che approvi una banca incolli l'indirizzo della pagina su cui il browser si è fermato. La pagina delle impostazioni risponde inoltre solo su localhost, su un indirizzo Tailscale e sull'host indicato in `APP_BASE_URL`: da qualunque altro indirizzo rifiuta di lavorare.

**Verifica:**

```bash
docker compose run --rm cli doctor
```

Le righe `control.reachable` e `control.password` sono PASS quando il servizio è attivo e hai scelto una password. Un WARN su `control.password` significa solo che la pagina non ha ancora una password.

## Da un'installazione precedente

Segui i passi in ordine. I primi due ti proteggono dalle due cose che vanno storte: porte occupate e ogni job eseguito due volte.

1. **Fai prima un backup.** Con il vecchio checkout ancora al suo posto, fai un dump del database con il mezzo che usavi (per esempio il vecchio job di backup) e copialo fuori dalla macchina.
2. **Ferma il vecchio stack prima di avviare il nuovo.** Entrambi usano le stesse porte (`127.0.0.1:3001`, `8000`, `3000` e `5432`), quindi il nuovo stack non parte finché il vecchio gira. Nel vecchio checkout:

   ```bash
   docker compose down
   ```

   `down` conserva il volume del database. Non aggiungere mai `-v`: cancella il volume, e con lui i tuoi dati.
3. **Disattiva ogni timer dell'host che eseguiva i job.** Il servizio scheduler ora esegue ingestione, backup, cancelli e report. Un timer dell'host lasciato attivo fa girare tutto due volte: due ingestioni (e accessi bancari, vedi sotto), due backup, due report. Cercali in ogni posto in cui la vecchia installazione poteva averli messi:
   - systemd su Linux: le unità `.timer` che avviano i job. Elenca i timer attivi, poi ferma e disattiva ognuno che appartiene a questo progetto;
   - cron su Linux e macOS: le voci del tuo crontab che chiamano i job. Rimuovile;
   - launchd su macOS: i launch agent che avviano i job. Scaricali ed eliminali;
   - Utilità di pianificazione (Task Scheduler) su Windows: le attività che avviano i job. Disattivale.
4. **Scarica il nuovo codice**, accanto al vecchio checkout o sopra. Se è accanto, copia nella nuova cartella quello che git non contiene: `.env` e le cartelle `secrets/`, `data/`, `backups/` e, se esiste, `config/`. Sostituisci `old-checkout` con il nome della tua vecchia cartella. Su Windows, in PowerShell:

   ```powershell
   Copy-Item -Recurse -Force -Path ..\old-checkout\.env, ..\old-checkout\secrets, ..\old-checkout\data, ..\old-checkout\backups -Destination .
   ```

   Su macOS e Linux:

   ```bash
   cp -R ../old-checkout/.env ../old-checkout/secrets ../old-checkout/data ../old-checkout/backups .
   ```

   Su Linux i container scrivono alcuni di questi file come root. Se `cp` risponde "Permission denied", esegui lo stesso comando, e quello per `config/` qui sotto, con i diritti di amministratore e con `cp -a` al posto di `cp -R`, che conserva i permessi.

   Un'installazione anteriore alla pagina delle impostazioni non ha `config/`. Se la tua ce l'ha, copiala e, in ogni caso, assicurati che la nuova cartella ne abbia una. Su Windows, in PowerShell:

   ```powershell
   New-Item -ItemType Directory -Force config
   if (Test-Path ..\old-checkout\config) { Copy-Item -Recurse -Force ..\old-checkout\config\* config }
   ```

   Su macOS e Linux:

   ```bash
   mkdir -p config
   if [ -d ../old-checkout/config ]; then cp -R ../old-checkout/config/. config/; fi
   ```

   Ognuno conta:
   - `.env` contiene le impostazioni e i segreti;
   - `secrets/` contiene la chiave privata di Enable Banking e la sessione del consenso. Senza, ogni consenso bancario va rinnovato a mano, e ogni rinnovo chiama la banca;
   - `data/` contiene gli estratti in attesa di essere importati (per esempio in `data/alpian/inbox`) e gli export. Non sono nel database finché un'ingestione non li legge, quindi un file mancante è un dato perso;
   - `backups/` contiene i dump del database, cioè i tuoi punti di ripristino, compreso il dump del passo 1 se l'hai scritto lì;
   - `config/` contiene ciò che hai salvato dalla pagina delle impostazioni: `settings.json` (valori e segreti), `admin.json` (l'hash della password) e `api/`. Senza, scegli di nuovo la password e reimposti i connettori.

   Non farne mai il commit, non aprirli in una chat e non incollarli da nessuna parte. Poi confronta `.env` con il nuovo `.env.example` e aggiungi le chiavi nuove. Togli ogni riga `COMPOSE_FILE` che punta a file Compose non presenti in questo repository, perché Compose si ferma con un errore su un file mancante. Controlla le chiavi AI: `AI_LLM_PROVIDER` (o il vecchio `REPORT_LLM_PROVIDER`), `ANTHROPIC_API_KEY` e, per la CLI di Claude, l'overlay descritto in [per iniziare](getting-started.md#opzioni-ai).

   **Verifica:** elenca i nomi dei file copiati. Stampa solo i nomi, mai i contenuti. Su Windows, in PowerShell:

   ```powershell
   Get-ChildItem -Recurse -File secrets, data, backups, config | Resolve-Path -Relative
   ```

   Su macOS e Linux:

   ```bash
   find secrets data backups config -type f
   ```

   L'output ha una riga per file, per esempio `secrets/eb_session.json` e `secrets/enablebanking_private.pem` se usavi Enable Banking, i tuoi file di dump in `backups/`, e `config/settings.json` e `config/admin.json` se usavi la pagina delle impostazioni. Una cartella vuota nella vecchia installazione non stampa nulla. Se manca un file su cui conti, copialo prima di andare avanti.
5. **Tieni il database.** Compose dà ai volumi il nome del progetto. La vecchia installazione usava un nome di progetto suo (per default il nome della cartella), e il nuovo file Compose imposta il nome del progetto a `aerarium-saturni`, quindi il nuovo stack partirebbe con un database vuoto. Imposta in `.env` il vecchio nome:

   ```text
   COMPOSE_PROJECT_NAME=my-old-project
   ```

   Usa il nome del tuo vecchio progetto. Per trovarlo esegui `docker volume ls` e cerca il volume che finisce con `_pgdata`: la parte prima di quel suffisso è il nome. L'impostazione ha la precedenza sul nome nel file Compose.
6. **Avvia solo il database:**

   ```bash
   docker compose up -d postgres
   ```

   I nomi dei container diventano `<progetto>-<servizio>-1` (per esempio `my-old-project-postgres-1`). Tutto ciò che si riferisce a un container per nome, come un tuo script, ha bisogno del nuovo nome.
7. **Di' al runner delle migrazioni cosa ha già il database.** Un database precedente non ha traccia delle sue migrazioni. `NNN` è il numero del file di migrazione più alto in `db/migrations` che hai applicato a mano a questo database. Eseguilo una volta; `--build` garantisce un'immagine aggiornata:

   ```bash
   docker compose run --rm --build cli migrate --baseline NNN
   ```

   Sostituisci `NNN` con il numero. Aggiungi prima `--dry-run` per vedere cosa verrebbe registrato e cosa verrebbe eseguito. Il comando segna le migrazioni da 001 a NNN come applicate senza eseguirle, poi applica le successive. Se hai un dubbio, usa il numero più basso. Un numero troppo alto salta migrazioni di cui il database ha bisogno, `migrate` dice comunque che è aggiornato, e ripetere il baseline non ripara: ripristina il backup e ricomincia questo passo. Poi conferma che non resti nulla in sospeso:

   ```bash
   docker compose run --rm cli migrate
   ```

   **Verifica:** l'output finisce con `The database is up to date.`
8. **Avvia tutto ed esegui doctor.**

   ```bash
   docker compose up -d --build
   ```

   ```bash
   docker compose run --rm cli doctor
   ```

   **Verifica:** `0 failed`. Il battito dello scheduler fallisce finché lo scheduler non ha battuto una volta, circa un minuto dopo `up -d`.

   Su un host con 1 GB di RAM Metabase (oltre 1 GB) non può girare: prima di questo passo aggiungi `COMPOSE_FILE=docker-compose.yml:compose.no-metabase.yml` a `.env` (separatore `;` su Windows, oppure imposta `COMPOSE_PATH_SEPARATOR`). `up -d` avvia allora sette servizi, senza `metabase` (otto con), e `doctor` non cambia. Se il vecchio stack usava Metabase non va perso: il database `metabase` resta in PostgreSQL. Vedi [host piccoli](getting-started.md#host-piccoli-senza-metabase).

La PSD2 limita l'accesso alle banche a circa 4 al giorno. L'ingestione pianificata ne usa uno. Esegui al massimo un'ingestione bancaria manuale al giorno, e non lanciarne una a mano il giorno del passaggio, a meno che tu sia sicuro che nessun vecchio timer scatti.

## Ripristino dello stato precedente

Se la nuova versione non fa per te, torna indietro. Il volume conserva i dati finché non lo cancelli, ma ciò che è stato scritto dopo il dump del passo 1 va perso se devi ripristinare quel dump.

Una versione anteriore alla pagina delle impostazioni ignora `config/`. Copia prima in `.env` ciò che hai cambiato nella pagina: una banca o un connettore spento solo nella pagina verrebbe chiamato di nuovo alla prossima ingestione.

1. Ferma il nuovo stack: `docker compose down` (senza `-v`).
2. Riprendi la vecchia versione nel vecchio checkout e avviala come facevi prima.
3. Riattiva i timer dell'host che hai disattivato al passo 3, e solo allora. Il vecchio stack e lo scheduler non devono eseguire i job insieme.
4. Se una migrazione della nuova versione ha cambiato lo schema, ripristina nel vecchio stack il dump fatto al passo 1. Le nuove migrazioni sono additive, ma solo un ripristino dà uno stato che il vecchio codice sa leggere. I comandi di ripristino sono in [per iniziare](getting-started.md#backup-e-ripristino).

Alcune migrazioni hanno uno script in `db/migrations/rollback`. Usalo solo se conosci la migrazione che stai annullando: il ripristino da dump è la via sicura.
