# Configurazione

Questa pagina elenca le impostazioni. Per i passi da una cartella vuota a una dashboard attiva, leggi prima [per iniziare](getting-started.md).

L'applicazione si configura da **`.env`**, nella radice del repository, e dalla **pagina delle
impostazioni** per quasi tutto il resto: connettori, avvisi, orari, AI, backup, impostazioni generali e
una pagina di stato. Docker Compose carica `.env` per
ogni servizio. Per iniziare non serve modificare altro. La sezione seguente dice quale dei due
usare; [per iniziare](getting-started.md#aprire-la-pagina-delle-impostazioni) guida nella pagina.

## Cosa cambia la pagina

La pagina delle impostazioni (l'ingranaggio nell'intestazione della dashboard, vedi [per iniziare](getting-started.md#aprire-la-pagina-delle-impostazioni))
cambia quasi ogni impostazione. Una pagina per ogni parte:

- **Connettori**: acceso e spento di ogni connettore, e di ogni banca di Enable Banking, e i loro valori:
  - `IBKR_FLEX_TOKEN` e `IBKR_FLEX_QUERY_ID` per Interactive Brokers;
  - `ENABLEBANKING_APP_ID`, il file della chiave privata, `ENABLEBANKING_REDIRECT_URL`, `ENABLEBANKING_TX_HISTORY_DAYS` e i giorni prima di un avviso su un conto;
  - `ALPIAN_UPLOAD_TOKEN` per Alpian, e il caricamento del suo estratto CSV;
  - quanti giorni senza dati nuovi rendono una fonte "ferma";
- **Avvisi**: quale avviso va a quale canale (`NOTIFY_<TIPO>_ENABLED` e `NOTIFY_<TIPO>_CHANNELS`), i campi dei canali email e webhook, i controlli del monitor, e "Invia una prova", che manda un messaggio su un canale e dice cosa è successo;
- **Orari**: ogni job acceso o spento e il suo orario (`SCHEDULE_*`), `INGESTION_SKIP` e `SCHEDULER_JOB_TIMEOUT_MINUTES`;
- **AI**: il motore (`AI_LLM_PROVIDER`) e le sue impostazioni;
- **Backup**: "Fai un backup adesso", l'elenco dei dump, `BACKUP_RETENTION_DAYS` e `BACKUP_GPG_RECIPIENT` (accettato solo se `.env` imposta `BACKUP_GPG_PUBKEY_FILE`, un file che lo scheduler può leggere);
- **Generali**: `APP_NAME`, `APP_LANGUAGE`, `APP_TIMEZONE`, le valute mostrate, `APP_BASE_URL`, `TOPUP_OWNER_NAMES`, l'abbinamento PayPal e la password per tutta la dashboard;
- **Stato**: cosa trova `doctor`, con le parole della pagina, gli aggiornamenti del database in attesa, la versione, e l'importazione dei vecchi estratti Revolut (CSV) e Buddy Bank (PDF).

La pagina scrive ciò che cambi in `config/settings.json`. Non scrive mai `.env`.

**Da dove viene un valore.** I posti sono tre, in quest'ordine: la pagina, poi `.env`, poi il
valore predefinito nel codice. La pagina mostra, sotto ogni valore, quale è in vigore
("Modificato in questa pagina", "Impostato durante l'installazione (file .env)", "Valore
predefinito"). Una chiave che non tocchi nella pagina continua a venire da `.env`. Un valore
salvato nella pagina vince anche se poi modifichi `.env`.

**Annullare una modifica.** Sotto un valore cambiato nella pagina premi "Annulla la modifica fatta
qui". Il valore viene tolto da `config/settings.json` e tornano il valore di `.env` (o il
predefinito). Un segreto ha due pulsanti: "Sostituisci" e "Rimuovi". Rimuoverlo nasconde anche il
valore di `.env`, finché non premi l'annullamento. Svuotare un campo che non ha un valore predefinito,
come l'indirizzo della dashboard, fa lo stesso: il valore non c'è più, nemmeno quello di `.env`.

**Nessun riavvio.** Una modifica salvata nella pagina si applica da sola: i job la leggono quando
partono, lo scheduler e il monitor a ogni ciclo. Docker Compose legge `.env` solo quando crea un
container, quindi una modifica a `.env` richiede ancora `docker compose up -d`.

**Cosa resta in `.env`, e perché.** La pagina non può cambiare ciò che serve prima che giri, né
ciò che riguarda la macchina e non i tuoi conti:

- `POSTGRES_*` (`POSTGRES_PASSWORD`, `POSTGRES_USER`, `POSTGRES_DB`): password e nome del database. Il database e i servizi che lo aprono li leggono all'avvio.
- `COMPOSE_*`, `COMPOSE_FILE` e le opzioni di build (`WITH_CLAUDE_CLI`, `CLAUDE_CONFIG_DIR`): Compose le legge prima che esista un container.
- Percorsi di file e cartelle dell'host (`ENABLEBANKING_PRIVATE_KEY_PATH`, `ENABLEBANKING_SESSION_FILE`, `BACKUP_GPG_PUBKEY_FILE`, `BACKUP_OFFSITE_DIR`, `MONITOR_DISK_PATH`): dipendono da come sono montate le cartelle.

**Solo da terminale.** La pagina copre tutto il resto. Per `.env` c'è solo l'elenco del paragrafo precedente. Le sezioni seguenti dicono come.

## Password e sessione

La prima visita chiede un codice monouso, che si legge con `docker compose logs control`, e una
password di almeno 10 caratteri. La password è salvata come hash con sale in `config/admin.json`.
Una sessione dura 12 ore, poi la pagina chiede di nuovo la password. Dopo cinque tentativi
sbagliati i successivi vengono rallentati, fino a cinque minuti. In partenza solo le impostazioni stanno
dietro questa password: il resto della dashboard si apre come prima ([hosting](hosting/README.md)).

**La password per tutta la dashboard.** In Generali, l'interruttore "Chiedi la password per aprire la
dashboard" (`DASHBOARD_LOGIN_REQUIRED`, spento in partenza) fa chiedere lo stesso accesso a ogni pagina
della dashboard, e a ogni percorso dietro di essa. Dopo l'accesso si apre la pagina che volevi. Se il
servizio delle impostazioni (`control`) non gira mentre l'interruttore è acceso, la dashboard resta chiusa
con un messaggio chiaro invece di aprirsi: non può controllare la sessione. L'API ascolta su
`127.0.0.1:8000` dell'host qualunque sia l'interruttore, quindi chi può aprire un terminale sulla
macchina può ancora leggere i dati. Il comando rapido del telefono che carica un estratto Alpian ha un
suo token e non sta dietro questo accesso.

Se dimentichi la password, toglila dal terminale della macchina dove gira l'applicazione:

```bash
docker compose run --rm cli reset-password
```

```text
The settings password was removed and every open session has ended. Read the new setup code with: docker compose logs control
```

Poi leggi il nuovo codice nel log e scegli una nuova password. È l'unica operazione che resta nel
terminale di proposito: chi può aprire un terminale sulla macchina la controlla già. Cancella solo
la password: i valori che hai salvato restano. Il testo segue `APP_LANGUAGE`.

## Accesso da remoto con Tailscale

La sezione "Accesso remoto" della pagina mette la dashboard sulla tua rete Tailscale. I passi
sono in [per iniziare](getting-started.md#accesso-da-remoto).

- **Che cosa gira.** Il servizio `tailscale`, sull'immagine ufficiale di Tailscale. Con l'accesso da remoto spento aspetta soltanto, in circa 1 MB di memoria, e nessun processo di Tailscale è in funzione. Non pubblica porte, non ha privilegi sul computer e non può leggere le tue chiavi. Alla tua rete Tailscale dà la dashboard (`web`) e nient'altro. Un limite: con Docker Desktop (Windows e macOS) il container stesso, come ogni altro, può aprire le porte pubblicate su `127.0.0.1`, quindi l'API, che non chiede una password, il database e Metabase.
- **Chi può aprire la dashboard.** I dispositivi della tua rete Tailscale e le persone con cui la condividi. Vedono i tuoi conti e saldi senza password, a meno che tu accenda "Chiedi la password per aprire la dashboard" in Generali: fallo prima di accendere l'accesso da remoto, se in quella rete non ci sei solo tu. Non usa mai Funnel, la funzione di Tailscale che pubblica su internet. A Tailscale viene detto di non raccogliere i log di questo servizio.
- **Dove stanno le cose.** Ciò che la pagina chiede e ciò che il servizio risponde sono in `config/remote/`. L'accesso all'account è nel volume Docker `tailscale`: `docker compose down -v` lo cancella, insieme al database.
- **Chiave di accesso.** Al posto del link puoi accedere con una chiave creata nella pagina Keys di Tailscale (comincia con `tskey-auth-`). La pagina non la mostra mai più. Viene usata una volta, poi cancellata. Se il servizio non la prende entro un minuto, `control` la cancella e accedi con il link.
- **Dopo circa sei mesi** Tailscale chiede un nuovo accesso, e fino ad allora l'indirizzo si ferma. La pagina mostra di nuovo il link: aprilo dal computer su cui gira l'applicazione. Per evitarlo scegli Disable key expiry per questa macchina nella pagina Machines di Tailscale.
- **Spegnere** termina il processo di Tailscale, quindi l'indirizzo si ferma subito. "Esci dall'account", visibile quando è spento, cancella anche l'accesso da questo computer.

**Verifica:** la pagina mostra "Funziona" con l'indirizzo, e questo comando stampa l'ultimo stato, mai l'indirizzo:

```bash
docker compose logs --tail 1 tailscale
```

```text
tailscale-1  | remote access: active
```

## Il limite di accessi alla banca

Le banche consentono circa 4 accessi al giorno per ciascuna banca (PSD2). La pagina conta ogni
accesso a una banca prima che avvenga, chiunque lo faccia: la corsa pianificata, un "Aggiorna ora",
il nuovo tentativo automatico, i controlli dopo un rinnovo e un comando dal terminale.

"Aggiorna ora" non viene offerto, o dice "Di nuovo disponibile" con un orario, quando premerlo non
lascerebbe posto alla prossima corsa pianificata e al suo unico nuovo tentativo. Viene rifiutato
anche quando la pianificazione stessa non lascia un intervallo di circa un giorno tra due corse:
allora non c'è un orario da aspettare e la pagina dice di pianificare una corsa al giorno. Non viene
offerto nemmeno l'aggiornamento di una banca il cui accesso è scaduto: userebbe un accesso per
niente, quindi prima rinnovalo. Lo scheduler ricontrolla subito prima di partire, quindi due schede
del browser non possono superare il limite.

## Configurazione rapida

1. Scarica il codice e copia il file di esempio. È l'unico comando che cambia da un sistema
   all'altro:

   ```powershell
   Copy-Item .env.example .env
   ```

   ```bash
   cp .env.example .env
   ```

   Il primo è per PowerShell su Windows, il secondo per le shell di macOS e Linux.
2. Apri `.env` con un editor di testo qualsiasi e imposta almeno:
   - `APP_LANGUAGE`: la lingua della dashboard, della pagina delle impostazioni, di avvisi e
     report (`en` o `it`; per aggiungerne una vedi [traduzioni](contributing/translations.md));
   - `APP_TIMEZONE`: il tuo fuso orario IANA, per esempio `Europe/Rome` (predefinito `UTC`);
   - `TOPUP_OWNER_NAMES` (facoltativo): i nomi intestati ai tuoi conti, separati da virgole,
     così i giroconti tra i tuoi conti non contano come entrate o spese. La banca può stampare
     un nome in entrambi gli ordini, quindi indicali tutti e due, per esempio
     `JANE EXAMPLE,EXAMPLE JANE`;
   - `COPERTURA_BANCARIA_PIENA_DA` (facoltativo): il giorno da cui lo storico bancario è completo
     su tutti i conti che segui, scritto `AAAA-MM-GG`. Da quel giorno un bonifico fra due tuoi
     conti conta come movimento interno (entrambe le gambe sono nei dati); prima resta entrata o
     spesa, e i mesi precedenti restano fuori dalle medie del riepilogo mensile. Vuoto (il
     predefinito) significa che lo storico è completo dal primo movimento;
   - `DISPLAY_CCY_DEFAULT` e `DISPLAY_CCY_ALLOWED` (facoltativi): la valuta con cui si apre la
     dashboard e quelle del selettore. I predefiniti sono `EUR` e `EUR,CHF`. Il registro resta in
     EUR e gli importi sono convertiti alla lettura con i cambi della Banca centrale europea,
     quindi si può elencare qualunque valuta con i cambi (`DISPLAY_CCY_ALLOWED=CHF,EUR,USD`);
   - `FONTI_CARTA_PAYPAL` (facoltativo): le banche le cui carte pagano PayPal, separate da
     virgole, scritte come il nome della banca è salvato (per esempio `Bank One,Bank Two`). Gli
     acquisti PayPal sono abbinati alle righe di queste banche. Vuoto (il predefinito) significa
     ogni banca collegata tranne PayPal stesso;
   - i provider che usi: `PROVIDER_<ID>_ENABLED=true` e le loro credenziali (vedi
     [scrivere un provider](providers/writing-a-provider.md) per cosa serve a ciascuno), oppure
     accendili nella pagina delle impostazioni;
   - **un canale di notifica** (vedi sotto).
3. Tieni `.env` privato. È ignorato da git: non versionarlo mai e non incollarlo in una
   segnalazione. Lo stesso vale per `config/`, che contiene i valori e la password salvati dalla
   pagina, e per `secrets/`. La [base di sicurezza dell'hosting](hosting/README.md) spiega come
   proteggerli su un server.
4. Avvia tutto:

   ```bash
   docker compose up -d --build
   ```

`.env` viene letto quando un container viene creato. Dopo averlo modificato, esegui `docker compose up -d` così i servizi le cui impostazioni sono cambiate vengono ricreati. Lo scheduler e il monitor, in particolare, non vedono mai una modifica altrimenti. Non vale per un valore salvato nella pagina delle impostazioni: vedi [cosa cambia la pagina](#cosa-cambia-la-pagina).

Ogni chiave è documentata in `.env.example`, una riga ciascuna, raggruppata per sezione. Una
chiave lasciata vuota significa «usa il valore predefinito». I segreti (token, password) non
hanno valore predefinito.

## Provider

Un provider è una fonte di dati. Solo `ecb` (tassi di cambio) è acceso di default; accendi
quelli che usi, per esempio `PROVIDER_IBKR_ENABLED=true`. Un provider spento non viene mai
eseguito e non viene mai segnalato come guasto. Facoltativo: `PROVIDER_<ID>_FRESHNESS_DAYS`
cambia quanti giorni senza dati nuovi rendono una fonte «non aggiornata».

## Avvisi e canali

Il **monitor** (servizio Compose `monitor`, avviato da `docker compose up -d`) controlla ogni
fonte attiva ogni `MONITOR_INTERVAL_MINUTES` minuti. Quando qualcosa si rompe manda **un**
messaggio che dice cosa non va e come ripararlo, e un messaggio quando è risolto. Un problema
che dura dieci giorni produce due messaggi, non dieci. Il report mensile elenca ciò che è
ancora guasto.

Tipi di avviso, ciascuno acceso o spento e instradato ai canali con due chiavi:

| Tipo | Inviato quando |
|---|---|
| `source_broken` | una fonte fallisce o smette di dare dati nuovi, o il disco è quasi pieno |
| `source_recovered` | un problema è sparito (dopo due controlli puliti di fila) |
| `consent_expiring` | un consenso bancario scade entro `CONSENT_WARNING_DAYS` giorni, o è già scaduto |
| `manual_upload_rejected` | un file caricato a mano è stato rifiutato |
| `monthly_report` | il report mensile è pronto |
| `monthly_report_resend` | il report viene rimandato, marcato «aggiornato», dopo un caricamento manuale in ritardo |

Per ogni tipo valgono `NOTIFY_<TIPO>_ENABLED` (true/false) e `NOTIFY_<TIPO>_CHANNELS` (elenco
separato da virgole), per esempio `NOTIFY_SOURCE_BROKEN_CHANNELS=email,webhook`.
`NOTIFY_MONTHLY_REPORT_MANUAL_BANNER_ENABLED` accende o spegne il banner del report «fonte
manuale non aggiornata dopo la fine del mese». La pagina Avvisi imposta tutto questo. Il suo pulsante
"Invia una prova" manda un messaggio su un canale, che un avviso sia instradato o no, e mostra l'esito
reale: inviato, oppure il tipo di guasto (il server ha rifiutato la password, il nome non è stato
trovato, e così via) senza citare il testo del server né alcun segreto.

Canali inclusi:

- **`email`**: SMTP in uscita. Imposta `NOTIFY_EMAIL_SMTP_HOST`, `…_PORT`, `…_USER`,
  `…_PASSWORD`, `NOTIFY_EMAIL_FROM` e `NOTIFY_EMAIL_TO`. Con Gmail usa una App Password dedicata.
- **`webhook`**: invia con POST `{"type", "title", "text", "url"}` in JSON a
  `NOTIFY_WEBHOOK_URL`. Funziona con ntfy, Home Assistant e inoltri in stile Slack. L'URL di
  solito contiene un token: è trattato come un segreto.

Un canale non raggiungibile non blocca mai gli altri, e un messaggio che non ha raggiunto
nessun canale viene ritentato al controllo successivo. Per vedere cosa invierebbe il monitor
senza inviare nulla:

```bash
docker compose run --rm monitor --once --dry-run
```

`APP_BASE_URL` (facoltativo) aggiunge un link alla tua dashboard in ogni avviso. Indica anche l'indirizzo che la pagina delle impostazioni accetta oltre a localhost e a un indirizzo Tailscale, e con un indirizzo `https` dà ai rinnovi delle banche il ritorno automatico: vedi [aggiornare](upgrading.md#lindirizzo-della-dashboard).

## Lo scheduler

Il servizio `scheduler` esegue i job pianificati. Ogni pianificazione è un'espressione cron a
cinque campi (minuto, ora, giorno del mese, mese, giorno della settimana) letta in
`APP_TIMEZONE`. Una chiave non impostata mantiene il valore predefinito; una chiave impostata
a valore vuoto disattiva il job. La pagina Orari modifica ogni job con un selettore di ora e giorni (ogni
giorno, ogni settimana, ogni mese, o il testo cron), mostra la prossima esecuzione in parole e l'ultima
con il suo esito. Cambiare un orario da lì non avvia mai un job.

| Chiave | Job | Predefinito |
|---|---|---|
| `SCHEDULE_INGEST` | Ingestione di ogni fonte attiva | `0 7 * * *` |
| `SCHEDULE_BACKUP` | Backup del database con prova di ripristino | `30 7 * * *` |
| `SCHEDULE_GATE_PAYPAL` | Cancello PayPal (non fa nulla senza il passo PayPal) | `45 7 * * *` |
| `SCHEDULE_GATE_CASH` | Cancello della cassa, dal 31 dicembre dell'anno precedente a oggi | `0 9 * * 1` |
| `SCHEDULE_GATE_FX` | Cancello valuta (CHF) | `15 9 * * 1` |
| `SCHEDULE_REPORT` | Report mensile | `0 8 1 * *` |
| `SCHEDULER_JOB_TIMEOUT_MINUTES` | Un job ancora in corso dopo questi minuti viene fermato e registrato come fallito | `120` |

Se l'host era spento all'orario pianificato, il job gira una volta sola quando lo scheduler
torna. Non rigioca mai ogni occorrenza persa. Due job non girano mai insieme.

Un job gira quando il suo ultimo orario pianificato è successivo al suo ultimo avvio. Quindi se
modifichi in `.env` una chiave `SCHEDULE_*` o `APP_TIMEZONE` in modo che un orario pianificato sia
già passato oggi, quel job gira subito, al minuto successivo. Una modifica salvata dalla pagina
delle impostazioni no: lo scheduler ignora ogni occorrenza precedente al momento della modifica, e
il job aspetta la successiva. Come con `.env`, lo stesso succede quando ripristini un dump più
vecchio, perché anche l'ultimo avvio salvato nel database torna indietro. Per `SCHEDULE_INGEST` è un accesso alla banca in più, e conta
nei 4 al giorno qui sotto. Sposta un orario su uno ancora futuro oggi, oppure accetta l'esecuzione.
Comandi:

```bash
docker compose run --rm scheduler --list
```

`--run JOB` esegue un job subito, e `--dry-run` mostra cosa girerebbe ora senza eseguire nulla.
I job sono `ingest`, `backup`, `gate-paypal`, `gate-cassa`, `gate-valuta` e `report`. Non
eseguire gli stessi job anche da un timer dell'host: tutto girerebbe due volte.

`docker compose run --rm ingestion` prende lo stesso blocco dello scheduler e lo tiene per tutta
l'esecuzione. Se un job è in corso stampa "è in corso un altro job" ed esce con codice 75, senza
chiamare nessuna fonte: riavvialo quando il job è finito. Se il blocco si perde durante
l'esecuzione (il database si è riavviato), viene ripreso prima del passo successivo, e l'esecuzione
si ferma in modo pulito prima di quel passo se nel frattempo lo tiene un altro job. Se il database
non è raggiungibile, l'ingestione gira senza il blocco, come ha sempre fatto.

Le banche consentono circa 4 accessi al giorno (PSD2). L'ingestione pianificata ne usa uno.
Esegui al massimo un'ingestione bancaria manuale al giorno.

## Opzioni AI

Il livello AI è facoltativo. `AI_LLM_PROVIDER` sceglie il motore:

| Valore | Cosa serve |
|---|---|
| `none` (predefinito) | Niente. Nessun testo AI; il report ha solo i numeri. |
| `claude` | La CLI di Claude, che non è nell'immagine predefinita: usa l'overlay `compose.claude-cli.yml` (build argument `WITH_CLAUDE_CLI=true`), imposta `CLAUDE_CONFIG_DIR` sulla cartella del tuo login Claude e `COMPOSE_FILE` su `docker-compose.yml:compose.claude-cli.yml` (su Windows il separatore è `;`). Circa 4 GB di RAM. |
| `anthropic-api` | `ANTHROPIC_API_KEY` (un segreto). `AI_ANTHROPIC_MODEL` sceglie il modello (predefinito `claude-haiku-5-5`). |

La pagina AI offre prima `none`, mostra solo le impostazioni del motore scelto e dice in una frase cosa
esce dalla macchina. `REPORT_LLM_PROVIDER` è il vecchio nome della stessa scelta e si legge solo quando
`AI_LLM_PROVIDER` non è impostato. `docker compose run --rm cli doctor` segnala un provider che non può
funzionare, per esempio `claude` senza la CLI nell'immagine.

## Nome del progetto e migrazioni

Compose dà ai container e ai volumi il nome del progetto. Il file Compose imposta il nome
`aerarium-saturni`, quindi i container sono `<progetto>-<servizio>-1`. Per tenere il volume del
database di un'installazione precedente, imposta in `.env` `COMPOSE_PROJECT_NAME` al nome di
progetto di quell'installazione, per esempio `COMPOSE_PROJECT_NAME=my-old-project`.
[Aggiornare](upgrading.md) descrive tutta la procedura.

Le modifiche allo schema sono file di migrazione in `db/migrations`. Un database nuovo le
contiene già. Dopo un aggiornamento, applica quelle nuove, e vedi cosa è in sospeso senza
cambiare nulla:

```bash
docker compose run --rm cli migrate
```

`--dry-run` elenca cosa verrebbe eseguito. `--baseline NNN` segna le migrazioni da 001 a NNN
come applicate senza eseguirle, poi applica le successive; si usa una volta, per un database precedente al runner.

## Strumenti dei provider

I comandi dei provider girano in un container, uguali su ogni sistema:

```bash
docker compose run --rm cli <provider> <module> [arguments]
```

`docker compose run --rm cli doctor` controlla tutta la configurazione e indica la correzione per ciò che non va.

## Aggiornare

```bash
git pull
docker compose up -d --build
docker compose run --rm cli migrate
```

Per un servizio una tantum usa `docker compose run --rm --build <servizio>`, così l'immagine
non è mai vecchia. [Aggiornare](upgrading.md) copre le installazioni precedenti e il ripristino
dello stato precedente.
