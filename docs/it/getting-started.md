# Per iniziare

Questa pagina ti porta da zero a una dashboard che gira sulla tua macchina. Ogni passo finisce con una **Verifica:** un comando e l'output che devi vedere. Se una verifica non coincide, correggi quel passo prima di andare avanti. Un agente AI con accesso al repository può seguire la stessa pagina: [AGENTS.md](../../AGENTS.md) è la sua lista di controllo.

Calcola circa mezz'ora. Gran parte se ne va negli account dei provider, non nel software.

## Prerequisiti

Servono due programmi, su Windows, macOS o Linux:

- Docker con Compose v2 o successivo (Docker Desktop, oppure Docker Engine con il plugin Compose);
- Git.

Sull'host non si installa altro: Python, PostgreSQL e la dashboard girano tutti in container.

**Verifica:**

```bash
docker compose version
```

```text
Docker Compose version v2.x.x
```

Il numero di versione può cambiare; deve essere 2 o superiore. Controlla anche Git con `git --version`.

## Clonare

```bash
git clone https://github.com/aerariumsaturni/aerarium-saturni.git
cd aerarium-saturni
```

Crea le cartelle che Compose monta. Se una cartella manca, Docker la crea all'avvio dello stack e su Linux appartiene a root, quindi non puoi mettere un estratto in `data/alpian/inbox` senza privilegi di amministratore. Su Windows, in PowerShell:

```powershell
New-Item -ItemType Directory -Force secrets, backups, config, data/alpian/inbox, data/report-fallback, data/import
```

Su macOS e Linux:

```bash
mkdir -p secrets backups config data/alpian/inbox data/report-fallback data/import
```

**Verifica:**

```bash
git status --short
```

Il comando non stampa nulla: il codice è clonato e le cartelle sono ignorate da git.

## Scrivere .env

Tutte le impostazioni stanno in un solo file, `.env`. Copia l'esempio. Su Windows, in PowerShell:

```powershell
Copy-Item .env.example .env
```

Su macOS e Linux:

```bash
cp .env.example .env
```

Apri `.env` con un editor di testo e imposta le chiavi minime:

| Chiave | Cosa mettere |
|---|---|
| `POSTGRES_PASSWORD` | Un valore lungo e casuale, per esempio dal tuo gestore di password. Senza, il database non parte, e il valore vale solo per un database creato con esso. |
| `APP_LANGUAGE` | `en` o `it`: la lingua della dashboard, della pagina delle impostazioni, degli avvisi e del report mensile. |
| `APP_TIMEZONE` | Il tuo fuso orario IANA, per esempio `Europe/Rome`. La pianificazione gira in questo fuso. |
| `TOPUP_OWNER_NAMES` | Facoltativo. I nomi intestati ai tuoi conti, in entrambi gli ordini, per esempio `JANE EXAMPLE,EXAMPLE JANE`. |

`.env` contiene i tuoi segreti. Tienilo privato e non farne mai il commit. La [configurazione](configuration.md) spiega tutte le altre chiavi.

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

Gli otto nomi compaiono in un ordine qualsiasi. I servizi una tantum (`cli`, `ingestion`, `report`, `backup`) non sono elencati: li esegui quando servono. Se avvisa che alcune variabili non sono impostate, `.env` manca o non è in questa cartella. Un errore indica il file o la riga sbagliata.

## Avviare lo stack

```bash
docker compose up -d --build
```

La prima volta costruisce l'immagine del worker e scarica le immagini del database e di Metabase, quindi servono alcuni minuti. Usa lo stesso comando dopo ogni `git pull`, così l'immagine non è mai vecchia. Per un servizio una tantum aggiungi `--build` anche lì: `docker compose run --rm --build <servizio> …`.

**Verifica:**

```bash
docker compose ps --services --filter status=running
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

In un ordine qualsiasi. Metabase e l'API impiegano fino a un minuto per risultare sani; `docker compose ps` mostra `healthy` nella colonna dello stato quando lo sono. La dashboard risponde poi su `http://127.0.0.1:3001`.

## Host piccoli: senza Metabase

Metabase è l'unico servizio pesante: usa oltre 1 GB di RAM, quindi non può girare su una macchina da 1 GB (un Raspberry Pi o un VPS piccolo). La dashboard sulla porta 3001, l'API, lo scheduler e il monitor non ne hanno bisogno. Aggiungi l'overlay `compose.no-metabase.yml`, che mette `metabase` dietro un profilo Compose, così `docker compose up -d` non lo avvia. Impostalo in `.env` prima del primo `up`, così vale per ogni comando `docker compose`, `run` compreso:

```text
COMPOSE_FILE=docker-compose.yml:compose.no-metabase.yml
```

Il separatore è `:` su macOS e Linux e `;` su Windows. Su qualsiasi sistema puoi fissare il separatore con `COMPOSE_PATH_SEPARATOR` (per esempio `COMPOSE_PATH_SEPARATOR=;`), impostato accanto a `COMPOSE_FILE`. Se usi anche l'overlay della CLI di Claude, elenca entrambi i file. Con l'overlay nessun avviso e nessun errore nasce dal fatto che Metabase è spento: `doctor`, il monitor e la dashboard non lo chiamano mai, e il database `metabase` resta in PostgreSQL, dove il backup continua a salvarlo. Se Metabase girava già, fermalo una volta con `docker compose stop metabase`. Per avviarlo quando vuoi esplorare i dati, e per fermarlo di nuovo:

```bash
docker compose --profile metabase up -d metabase
docker compose stop metabase
```

Su un host così l'elenco dei servizi atteso è di sette servizi, senza `metabase`: `postgres`, `api`, `web`, `scheduler`, `monitor`, `control` e `tailscale`. Sono le verifiche dei passi precedenti, meno la riga `metabase`.

**Verifica:**

```bash
docker compose ps --services --filter status=running
```

```text
postgres
api
web
scheduler
monitor
control
tailscale
```

In un ordine qualsiasi. `docker compose config --services` stampa gli stessi sette nomi.

## Applicare le migrazioni

Un database nuovo nasce da `db/schema.sql` e non ha nulla in sospeso. Esegui comunque il comando di migrazione: è la verifica che lo schema sia aggiornato, e lo stesso comando applica le nuove migrazioni dopo un aggiornamento.

**Verifica:**

```bash
docker compose run --rm cli migrate
```

```text
The database is up to date.
```

Per vedere cosa verrebbe eseguito senza cambiare nulla, aggiungi `--dry-run`. Un database di un'installazione precedente richiede una volta `--baseline NNN`: vedi [aggiornare](upgrading.md). Il testo dell'output segue `APP_LANGUAGE`. Dopo un aggiornamento puoi anche aprire Stato nella pagina delle impostazioni: elenca gli aggiornamenti in attesa e ha un pulsante "Aggiorna il database", che li applica quando nessun job è in corso.

## Eseguire doctor

`doctor` controlla la configurazione e stampa una riga per controllo, con la correzione sotto quando qualcosa non va. Eseguilo dopo `up -d`.

**Verifica:**

```bash
docker compose run --rm cli doctor
```

```text
[PASS] config.required: The required settings are set.
[PASS] config.file: There is no settings file, or it can be read.
[PASS] config.values: Every setting that has a value is written correctly.
[PASS] db.reachable: The database answers.
[PASS] db.migrations: No migration is pending.
[WARN] providers.enabled: Only ecb (exchange rates) is enabled, so no account data will arrive.
       fix: Turn on a source you use on the settings page, or set PROVIDER_<ID>_ENABLED=true in .env (see docs/en/providers).
[WARN] notify.source_broken: Broken-source alerts cannot be delivered: none of its channels (email) is configured.
       fix: Configure a channel and list it in NOTIFY_SOURCE_BROKEN_CHANNELS (email needs NOTIFY_EMAIL_SMTP_HOST, NOTIFY_EMAIL_FROM and NOTIFY_EMAIL_TO; webhook needs NOTIFY_WEBHOOK_URL).
[PASS] scheduler.heartbeat: The scheduler is running.
[PASS] monitor.heartbeat: The monitor is running.
[PASS] control.reachable: The settings service answers.
[WARN] control.password: The settings page has no password yet.
       fix: Read the setup code with: docker compose logs control, then open Settings in the dashboard and choose a password.
[PASS] ai.provider: The AI provider (none) is consistent.
0 failed, 3 warnings, 12 checks.
```

I tre avvisi sono previsti a questo punto: non hai ancora acceso un provider né un canale di notifica, e non hai scelto la password della pagina delle impostazioni. I controlli sono:

- `config.required`: `POSTGRES_PASSWORD`, `APP_LANGUAGE` e `APP_TIMEZONE` sono validi;
- `config.file`: `config/settings.json`, dove la pagina delle impostazioni terrà i suoi valori, non c'è oppure si può leggere;
- `config.values`: ogni impostazione che ha un valore supera il suo controllo; la riga nomina le impostazioni, mai i loro valori;
- `db.reachable` e `db.migrations`: il database risponde e nulla è in sospeso;
- `providers.enabled` e una riga `provider.<id>.settings` per ogni provider attivo che richiede chiavi;
- `notify.source_broken`: gli avvisi di fonte guasta hanno un canale configurato;
- `scheduler.heartbeat`: lo scheduler ha battuto negli ultimi tre minuti;
- `monitor.heartbeat`: il monitor ha girato di recente;
- `control.reachable` e `control.password`: il servizio delle impostazioni risponde e ha una password;
- `ai.provider`: il provider AI scelto può funzionare.

`scheduler.heartbeat` fallisce finché lo scheduler non ha battuto una volta, circa un minuto dopo `up -d`. Se vedi quell'errore subito dopo l'avvio, aspetta un minuto e riesegui `doctor`. `doctor` esce con 1 se un controllo fallisce e non stampa mai un segreto. La sezione Stato della pagina delle impostazioni mostra gli stessi controlli in parole semplici, con cosa fare sotto ognuno che non va bene.

## Aprire la pagina delle impostazioni

La pagina delle impostazioni è dove accendi i connettori e dai loro le chiavi, senza modificare un file. Ha una password sua. Il resto della dashboard resta aperto come prima, a meno che tu accenda "Chiedi la password per aprire la dashboard" in Generali (spento in partenza). Tieni le porte su `127.0.0.1` in ogni caso (vedi [accesso da remoto](#accesso-da-remoto)).

1. Apri `http://127.0.0.1:3001` e premi l'ingranaggio all'estremità destra dell'intestazione. La pagina parla la lingua di `APP_LANGUAGE`.
2. Alla prima visita la pagina chiede un codice monouso. Viene stampato nel log del servizio `control`, quindi solo chi ha accesso alla macchina può prendere possesso della pagina. Leggilo:

   ```bash
   docker compose logs control
   ```

   Cerca la riga che comincia con `SETTINGS PAGE` (con `APP_LANGUAGE=it` comincia con `PAGINA IMPOSTAZIONI`). Il codice è in fondo alla riga: 8 lettere e cifre. Maiuscole o minuscole, con o senza trattino, non importa. Se le righe sono più di una, usa l'ultima. La pagina lo chiama "codice di attivazione".
3. Inserisci il codice, scegli una password di almeno 10 caratteri e premi "Imposta la password ed entra". Sei dentro. La sessione dura 12 ore.

Scrivi tu il codice e la password nella pagina. Non incollarli mai nella chat con un assistente.

**Verifica:**

```bash
docker compose run --rm cli doctor
```

```text
[PASS] control.password: The settings page has a password.
```

Il testo della riga segue `APP_LANGUAGE`. La pagina ha una sezione per ogni parte dell'applicazione: Connettori, Avvisi, Orari, Accesso remoto, AI, Backup, Generali e Stato. Se dice che il servizio delle impostazioni non risponde, esegui `docker compose up -d control`, poi leggi `docker compose logs control`. Una password dimenticata si azzera dal terminale: vedi [configurazione](configuration.md#password-e-sessione).

## Accendere i provider

Un provider è una fonte di dati. Accendi solo quelli che usi. La pagina delle impostazioni è la via principale: "Connettori" elenca ogni fonte con il suo stato a parole ("Funziona", "Spento", "Da configurare", "L'accesso finisce tra 3 giorni") e solo i pulsanti che hanno senso ora. Ogni provider qui sotto dà prima i passi della pagina. La via del terminale viene dopo, più breve, per chi preferisce modificare `.env`. Portano allo stesso stato e puoi mescolarle provider per provider.

Una modifica fatta nella pagina si applica da sola, senza riavvio. Dopo aver modificato `.env` esegui `docker compose up -d`: lo scheduler e il monitor leggono `.env` solo quando il loro container viene creato, quindi senza, un provider che hai acceso lì non arriva mai all'ingestione pianificata. Un valore salvato nella pagina vince sulla stessa chiave in `.env` ([la configurazione](configuration.md#cosa-cambia-la-pagina) spiega come annullarlo). I segreti vanno nella pagina o in `.env`, scritti da te: mai in una chat.

Le banche consentono circa 4 accessi al giorno (PSD2). L'ingestione pianificata ne usa uno. **Esegui al massimo un'ingestione bancaria manuale al giorno.** La pagina tiene il conto per te: rifiuta "Aggiorna ora" quando userebbe l'accesso che serve alla corsa pianificata. Ogni comando del terminale qui sotto che raggiunge una banca lo dice.

### ecb

Tassi di cambio della Banca centrale europea. È acceso di default e non chiede nulla.

**Verifica:**

```bash
docker compose run --rm --build -e INGESTION_SKIP=alpiancsv,benchmark,categorie,enablebanking,ibkr,paypal ingestion
```

```text
ecb            : OK
```

La riga è nel riepilogo in fondo al log, che oggi è in italiano.

### Interactive Brokers (`ibkr`)

Ti servono un token Flex e una query Flex dal Client Portal (Performance & Reports, Flex Queries). Crea una Activity Flex Query in formato **XML** con queste sezioni: Open Positions (`OpenPosition`), Trades (`Trade`), Cash Report (`CashReportCurrency`), Cash Transactions (`CashTransaction`), Corporate Actions (`CorporateAction`) e il riepilogo del patrimonio per data di rendiconto in valuta base (`EquitySummaryByReportDateInBase`). Il parser legge quegli elementi e ignora il resto. Annota l'ID della query, poi genera il token in Flex Web Service Configuration (scegli la scadenza più lunga e nessuna restrizione di IP).

Per la sezione "Guadagni realizzati" della pagina Investimenti, spunta il campo "Realized P/L" (`fifoPnlRealized`) in Trades e in Corporate Actions. Spunta anche "Transaction ID" in entrambe, e "Open/Close Indicator" in Trades: senza quest'ultimo, una vendita con risultato esattamente zero non compare nell'elenco. Lascia il periodo su "Year to Date". L'aggiornamento notturno legge quel periodo, poi chiede da solo a IBKR gli anni precedenti del conto, fino a tre per notte, finché non ne manca nessuno. Un anno che IBKR rifiuta tre volte viene richiesto una volta al mese: può essere prima dell'apertura del conto. La pagina dice quali anni mancano e quale sezione o campo aggiungere alla query.

**Dalla pagina delle impostazioni:**

1. In Connettori trova la riga "Interactive Brokers". Dice "Spento". Premi "Accendi", poi "Gestisci".
2. Inserisci il "Token Flex" e il "Numero della query Flex" e salva. La pagina non mostra più un segreto: mostra "Impostato" e gli ultimi due caratteri.
3. Premi "Aggiorna ora". La pagina dice "Aggiornamento finito." e la riga mostra l'ora dell'ultimo aggiornamento.

**Verifica:** la riga dice "Funziona". Poi:

```bash
docker compose run --rm cli doctor
```

```text
[PASS] provider.ibkr.settings: ibkr: its required settings are set.
```

**Dal terminale**, imposta in `.env`:

```text
PROVIDER_IBKR_ENABLED=true
IBKR_FLEX_TOKEN=<il tuo token>
IBKR_FLEX_QUERY_ID=<il tuo query id>
```

Poi esegui `docker compose up -d` e `doctor` come sopra. Per scaricare solo da IBKR, senza chiamare una banca:

```bash
docker compose run --rm --build -e INGESTION_SKIP=alpiancsv,benchmark,categorie,ecb,enablebanking,paypal ingestion
```

Il riepilogo in fondo al log ha la riga `ibkr           : OK`. Oggi le righe di log del job di ingestione sono in italiano.

### Banche con Enable Banking (`enablebanking`)

Un solo provider copre ogni banca supportata da Enable Banking. È stato provato con Revolut, Buddy Bank e PayPal. Enable Banking è il servizio che legge i tuoi conti dopo che approvi ogni banca nella sua app. Richiede un'applicazione tua, che crei una volta sola: una sola applicazione serve per tutte le tue banche. Ti servono:

1. Un account Enable Banking e un'applicazione registrata nel suo Control Panel in ambiente Production. Il Control Panel può generare la coppia di chiavi. Conserva il file della **chiave privata** (`.pem`); il certificato pubblico resta nel Control Panel.
2. L'ID dell'applicazione.
3. Un **redirect URL** registrato in quell'applicazione. È l'indirizzo a cui il browser torna dopo che approvi una banca e deve coincidere esattamente. La pagina mostra la riga esatta da registrare. È `<APP_BASE_URL>/settings/connectors/callback` quando `APP_BASE_URL` è un indirizzo `https`, e allora la pagina conclude da sola il collegamento. Senza, è `https://localhost:8443/callback`, che apre una pagina che non si carica: ne copi l'indirizzo e lo incolli nella pagina.

**Dalla pagina delle impostazioni:**

1. In Connettori premi "Collega" sulla riga "Enable Banking (banche UE)". La prima volta la pagina chiede prima la tua applicazione. Incolla nel Control Panel, nel campo "Redirect URLs", l'indirizzo di ritorno che mostra, inserisci l'id dell'applicazione e scegli il file della chiave privata, poi premi "Salva e continua".
2. Scegli il paese e la banca dall'elenco di Enable Banking (scrivi una parte del nome), poi premi "Apri" seguito dal nome della banca. Approva l'accesso nell'app della banca. Il link vale circa 14 minuti: se scade, premi "Prepara un nuovo link".
3. Torna alla pagina. Con il ritorno automatico verifica da sola con la banca e dice quanti conti sono collegati e fino a quando. Con l'indirizzo incollato, copia tutto l'indirizzo della pagina su cui il browser si è fermato, incollalo e premi "Concludi". La verifica con la banca può richiedere qualche minuto: tieni aperta la pagina.

Se Enable Banking non conosce ancora l'indirizzo di ritorno, la pagina dice "Prima, registra l'indirizzo di ritorno", mostra la riga e offre "Controlla di nuovo".

**Verifica:** la riga della banca dice "Funziona" e mostra "accesso fino al" una data. Poi:

```bash
docker compose run --rm cli enablebanking consenso stato
```

```text
Consensi Enable Banking (oggi 2026-12-21, soglia 21 giorni):
```

Segue una riga per banca, con la data di scadenza. Il testo segue `APP_LANGUAGE`.

**Rinnovare.** Un consenso dura 90 giorni (PayPal 180). La riga di ogni banca ha una barra che si riempie dal giorno dell'approvazione a quello in cui l'accesso finisce, e un pulsante "Rinnova" che puoi premere in qualsiasi momento. Vicino alla fine la riga dice "L'accesso finisce tra N giorni"; il monitor ti avvisa anche `CONSENT_WARNING_DAYS` giorni prima. Rinnova segue gli stessi passi 2 e 3, solo per quella banca: le altre banche tengono i loro conti. Un rinnovo chiama anche la banca: i controlli che fa dopo contano come accessi.

**Chiudere un conto in banca.** Rinnova e approva i conti che tieni: la nuova approvazione sostituisce subito la vecchia. Dall'aggiornamento del giorno dopo la riga elenca i conti che non comprende più, con il loro ultimo saldo, che conta ancora nel patrimonio. Premi "L'ho chiuso": da quel giorno il saldo è zero e lo storico resta. Se hai solo dimenticato di selezionarne uno, rinnova di nuovo selezionando tutti i conti.

**Aggiorna ora** chiede dati nuovi a una banca. Le banche consentono circa 4 accessi al giorno e la pagina ne tiene uno per la corsa pianificata, quindi il pulsante può dire "Di nuovo disponibile" con un orario. La [configurazione](configuration.md#il-limite-di-accessi-alla-banca) spiega perché.

**Dal terminale** l'id dell'applicazione va in `.env`, la chiave privata in `secrets/enablebanking_private.pem` (il percorso predefinito) e il redirect URL `https://localhost:8443/callback` si registra nel Control Panel (per usare un altro indirizzo, imposta `ENABLEBANKING_REDIRECT_URL`):

```text
PROVIDER_ENABLEBANKING_ENABLED=true
ENABLEBANKING_APP_ID=<il tuo application id>
```

Esegui `docker compose up -d`, poi avvia il consenso per una banca:

```bash
docker compose run --rm cli enablebanking consenso rinnova --banca "Revolut" --paese IT
```

Il comando stampa un indirizzo. Aprilo, approva l'accesso nell'app della banca e copia l'indirizzo su cui arriva il browser (la pagina non si carica; conta l'indirizzo). Concludi con quello:

```bash
docker compose run --rm cli enablebanking consenso completa --banca "Revolut" --paese IT "<url-or-code>"
```

Il nome della banca deve essere quello che Enable Banking elenca per essa, e `--paese` è il codice paese di quella voce (predefinito `IT`). Il confronto ignora le maiuscole ed è per il resto esatto. È stato provato con `Revolut` e `Buddy Bank`, entrambe elencate sotto `IT`. Per PayPal e ogni altra banca, prendi nome e paese esatti dall'elenco delle banche supportate nel Control Panel di Enable Banking: il codice non li fissa. Un nome sbagliato ferma il comando con `Enable Banking non elenca questa banca per questo paese`. Il nome viene salvato con i conti e mostrato nella dashboard. La stessa banca in un secondo paese resta separata, come `Nome (CC)`. Ripeti per ogni banca e rinnova con gli stessi due comandi. La verifica `consenso stato` qui sopra vale anche qui, e il comando esce con 1 quando un consenso scade entro 21 giorni.

`consenso rinnova`, `consenso completa` e `link fetch` chiamano tutti la banca. `docker compose run --rm cli enablebanking link fetch` è un accesso bancario a tutti gli effetti: conta come l'accesso manuale del giorno. `consenso completa`, `consenso pulisci` e `link fetch` scrivono ogni accesso nel database prima di chiamare la banca, quindi serve il database attivo con le migrazioni applicate. Altrimenti si fermano e non chiamano nessuno.

Per smettere di aggiornare una banca tenendo la sua storia, premi "Gestisci", poi "Spegni" sulla sua riga (la pagina chiede conferma e dice che lo storico resta). In `.env` è `ENABLEBANKING_BANKS_OFF` (minuscolo, `-` al posto degli spazi: `revolut,buddy-bank`), poi `docker compose up -d`.

### Alpian da CSV (`alpiancsv`)

Enable Banking non supporta Alpian, quindi importi la sua esportazione CSV. Nell'app Alpian esporta l'estratto conto in CSV.

**Dalla pagina delle impostazioni:**

1. In Connettori trova "Alpian (caricamento estratto CSV)" e premi "Accendi". Un caricamento viene rifiutato finché è spento.
2. Premi "Carica CSV", scegli il file (al massimo 512 KB) e premi "Carica".
3. La pagina dice quanti movimenti sono nuovi ("9 movimenti nuovi.") e la data dell'ultimo. Un file che non è un estratto Alpian viene rifiutato e non si salva nulla. Caricare due volte lo stesso file, o due estratti che si sovrappongono, non duplica le transazioni.

**Verifica:** la riga dice "ultimo estratto caricato" con una data. Poi:

```bash
docker compose run --rm cli doctor
```

```text
[PASS] providers.enabled: Providers enabled besides ecb: ...
```

L'elenco dopo i due punti comprende `alpiancsv`.

Per inviare gli estratti dal telefono, premi "Gestisci" e imposta il "Token per il caricamento" a un valore lungo e casuale. L'endpoint è `POST /api/alpian/estratto` dell'API, con il token nell'header `X-Vault-Token` e il file CSV come corpo della richiesta. Ascolta su `127.0.0.1:8000`, quindi un telefono lo raggiunge solo tramite la VPN o il proxy descritti nell'[hosting](hosting/README.md). Senza token, l'invio dal telefono è spento.

**Dal terminale**, metti il file in `data/alpian/inbox` e imposta in `.env`:

```text
PROVIDER_ALPIANCSV_ENABLED=true
```

Il passo `alpiancsv` dell'ingestione importa ogni `*.csv` in quella cartella e lo sposta in `data/alpian/importati`. Un file che non sembra un estratto Alpian resta nell'inbox e il job fallisce in modo evidente. Per l'endpoint del telefono imposta `ALPIAN_UPLOAD_TOKEN` in `.env` (per esempio `python3 -c "import secrets; print(secrets.token_urlsafe(32))"` su una macchina con Python) ed esegui `docker compose up -d`.

**Verifica:**

```bash
docker compose run --rm --build -e INGESTION_SKIP=benchmark,categorie,ecb,enablebanking,ibkr,paypal ingestion
```

```text
alpiancsv      : OK
```

La riga è nel riepilogo in fondo al log. Con l'inbox vuota il passo non fa nulla e risulta comunque OK.

### Benchmark (`benchmark`)

Quote giornaliere di due ETF indicizzati, per il confronto con un benchmark: SPYY segue l'MSCI ACWI (mondo), SPYL l'S&P 500. Entrambi reinvestono i dividendi, quindi la quota si muove come l'indice con i dividendi, meno i costi del fondo. SPYL parte dal 31 ottobre 2023. Le quote sono in dollari e si convertono con i cambi della BCE. Non richiede chiavi ed è spento per impostazione predefinita.

**Prima di accenderlo:** il connettore scarica, una volta al giorno per ogni fondo, il file con le quote che State Street offre nelle pagine dei fondi. Le condizioni del sito consentono l'uso personale e vietano di cedere i dati ad altri. Se il tuo uso rientra lo devi verificare tu in [quelle condizioni](https://www.ssga.com/de/en_gb/footer/terms-and-conditions). Il file può anche cambiare o sparire. Senza questo connettore tutto il resto funziona, solo senza il confronto con un indice.

Per accenderlo, imposta:

```text
PROVIDER_BENCHMARK_ENABLED=true
```

**Verifica:**

```bash
docker compose run --rm --build -e INGESTION_SKIP=alpiancsv,categorie,ecb,enablebanking,ibkr,paypal ingestion
```

```text
benchmark      : OK
```

### Storia più vecchia (`revolutcsv`, `buddybankpdf`)

Due importatori facoltativi recuperano la storia precedente alla finestra di Enable Banking: `revolutcsv` da un estratto consolidato di Revolut (CSV) e `buddybankpdf` da un PDF di Buddy Bank («LISTA MOVIMENTI»). Sono strumenti una tantum, eseguiti a mano, e non fanno parte dell'ingestione pianificata. Riempiono solo il periodo prima della prima data di Enable Banking di un conto che esiste già, quindi esegui prima almeno una volta l'ingestione di Enable Banking. Sono idempotenti: rieseguirne uno non aggiunge righe.

Il modo facile è la pagina delle impostazioni: Stato, "Estratti più vecchi". Scegli il file, premi Carica, e lo scheduler lo importa quando nessun altro job è in corso; la pagina dice quanti movimenti sono nuovi, che non c'è niente di nuovo, o che prima va collegata la banca. I movimenti già salvati non si aggiungono due volte, e il file viene eliminato dopo due settimane. Segue il modo da terminale. Metti il file in `data/import` sull'host. Il servizio `cli` monta quella cartella in sola lettura come `data/import`. Esegui prima una prova a secco: stampa i conteggi e non scrive nulla.

**Verifica:**

```bash
docker compose run --rm cli revolutcsv run data/import/statement.csv --dry-run
```

Sostituisci `statement.csv` con il tuo file. Una prova a secco con un file valido esce con 0 e stampa, per ogni sezione, quante righe può importare: il numero prima di `importabili`. Il finale `righe nuove totali` è sempre 0 in una prova a secco, perché non viene scritto nulla. `SALTATA (no-account)` significa che la dashboard non ha ancora un conto per quella sezione: esegui prima il provider Enable Banking. Quando tutte le sezioni sono saltate, il comando esce con 6. Invece un file mancante o un formato sbagliato esce con un codice diverso da zero e ne spiega il motivo. La stessa forma vale per il PDF di Buddy Bank:

```bash
docker compose run --rm cli buddybankpdf run data/import/statement.pdf --dry-run
```

Quando i conteggi tornano, esegui lo stesso comando senza `--dry-run`. Poi esegui una volta il passo ECB, così le righe non in EUR ricevono gli importi convertiti. `revolutcsv gapfill` riempie i buchi tra l'estratto consolidato ed Enable Banking da un CSV per periodo, con lo stesso `--dry-run`.

## Notifiche

Il monitor controlla ogni fonte e manda un messaggio quando qualcosa si rompe e uno quando è risolto. Scegli un canale per questo e per il report mensile. Nella pagina delle impostazioni apri Avvisi: spunta i canali a cui va ogni avviso, compila i campi del canale, salva e premi "Invia una prova". La prova dice cosa è successo davvero: inviato, oppure il tipo di guasto, mai una password. Il modo da terminale è l'alternativa: impostali in `.env`. Per l'email imposta `NOTIFY_EMAIL_SMTP_HOST`, `NOTIFY_EMAIL_SMTP_PORT`, `NOTIFY_EMAIL_SMTP_USER`, `NOTIFY_EMAIL_SMTP_PASSWORD`, `NOTIFY_EMAIL_FROM` e `NOTIFY_EMAIL_TO` (con Gmail, una App Password dedicata). Per un webhook (ntfy, Home Assistant, inoltri in stile Slack) imposta `NOTIFY_WEBHOOK_URL` e metti `webhook` nelle chiavi `NOTIFY_<TIPO>_CHANNELS`. L'URL spesso contiene un token: trattalo come un segreto. La [configurazione](configuration.md) elenca i tipi di avviso.

Ricrea i servizi che leggono `.env`, così prendono i nuovi valori:

```bash
docker compose up -d
```

**Verifica:**

```bash
docker compose run --rm monitor --once --dry-run
```

Il monitor stampa gli avvisi che invierebbe e non ne invia nessuno. Poi esegui `doctor`:

```bash
docker compose run --rm cli doctor
```

```text
[PASS] notify.source_broken: Broken-source alerts go to: email.
```

## La pianificazione

Il servizio `scheduler` esegue ingestione, backup, i due cancelli, il cancello valuta e il report mensile agli orari di `.env` (`SCHEDULE_*`, cron a cinque campi in `APP_TIMEZONE`; vuoto disattiva un job). Sull'host non serve altro: niente cron, niente Utilità di pianificazione. Imposta gli orari nella pagina Orari: scegli ora e giorni per ogni job, oppure spegnilo. Cambiare un orario non avvia mai un job; il nuovo orario vale da adesso. Il modo da terminale è `.env`: dopo aver cambiato una chiave `SCHEDULE_*`, esegui `docker compose up -d` così lo scheduler viene ricreato con il nuovo valore.

**Verifica:**

```bash
docker compose run --rm scheduler --list
```

```text
Job          Schedule         Next run          Last run          Status
ingest       0 7 * * *        2026-12-22 07:00  never             -
backup       30 7 * * *       2026-12-22 07:30  never             -
gate-paypal  45 7 * * *       2026-12-22 07:45  never             -
gate-cassa   0 9 * * 1        2026-12-28 09:00  never             -
gate-valuta  15 9 * * 1       2026-12-28 09:15  never             -
report       0 8 1 * *        2027-01-01 08:00  never             -
Times are in Europe/Rome.
```

Le date e il fuso sono i tuoi. Per eseguire un job subito usa `docker compose run --rm scheduler --run backup`; `--dry-run` stampa cosa girerebbe ora e non esegue nulla. Se l'host era spento a un orario pianificato, il job gira una volta sola quando torna; lo scheduler non rigioca ogni occorrenza persa. Un job ancora in corso dopo `SCHEDULER_JOB_TIMEOUT_MINUTES` (predefinito 120) viene fermato e registrato come fallito.

## Opzioni AI

Il livello AI (categorie delle transazioni, pagina chat, un commento nel report mensile) è facoltativo e spento di default. La pagina AI delle impostazioni sceglie il motore, mostra solo le sue impostazioni e dice cosa esce dalla macchina. Il modo da terminale è `.env`. `AI_LLM_PROVIDER` sceglie il motore; `REPORT_LLM_PROVIDER` è il nome precedente e vale solo quando `AI_LLM_PROVIDER` non è impostato.

- **`none`** (predefinito): nessuna AI. Il report ha solo i numeri. Non c'è nulla da configurare.
- **`claude`**: la CLI di Claude, eseguita nell'immagine del worker con il tuo login Claude. La CLI **non** è nell'immagine predefinita, quindi aggiungi l'overlay `compose.claude-cli.yml`, che costruisce l'immagine con il build argument `WITH_CLAUDE_CLI=true` e monta in sola lettura la cartella del tuo login. Calcola circa 4 GB di RAM o più sull'host. Prima accedi con il programma `claude` sull'host, poi imposta in `.env`:

  ```text
  AI_LLM_PROVIDER=claude
  CLAUDE_CONFIG_DIR=<percorso assoluto della tua cartella .claude>
  COMPOSE_FILE=docker-compose.yml:compose.claude-cli.yml
  ```

  Un host macOS tiene il login di Claude nel Keychain, non nella cartella `.claude`, quindi lì la cartella montata non contiene credenziali. Vale anche per un server dove non puoi accedere in modo interattivo. In quei casi esegui `claude setup-token` su una macchina dove hai effettuato l'accesso e metti il token in `.env` come `CLAUDE_CODE_OAUTH_TOKEN` (un segreto; il token scade dopo un anno). Arriva a ogni servizio tramite `env_file`, quindi è l'opzione senza interfaccia.

  `COMPOSE_FILE` fa usare l'overlay a ogni comando `docker compose`. Senza, il prossimo semplice `docker compose up -d --build` ricostruisce lo stesso tag di immagine senza la CLI. Su Windows il separatore in `COMPOSE_FILE` è `;`. Poi ricostruisci:

  ```bash
  docker compose up -d --build
  ```

- **`anthropic-api`**: l'API di Anthropic, a consumo, senza CLI e senza overlay. Imposta `AI_LLM_PROVIDER=anthropic-api` e `ANTHROPIC_API_KEY=<la tua chiave>` (un segreto). `AI_ANTHROPIC_MODEL` sceglie il modello; il predefinito è `claude-haiku-5-5`, sufficiente per testi brevi.

Le risposte della pagina chat arrivano da un piccolo servizio che gira sull'host, fuori da Docker (`python -m chatservice`, avviato dal repository con il suo ambiente Python). Prima di ogni domanda legge la scelta della pagina AI da `config/settings.json`, poi `.env`: scegliere "Nessuno" lo ferma alla domanda successiva, senza riavvio. Se il file c'è ma l'utente che esegue il servizio non può leggerlo, il servizio rifiuta la domanda invece di tornare a `.env`. Su Linux il file appartiene all'utente del container `control` e solo quell'utente può leggerlo, quindi esegui il servizio con un utente che può.

**Verifica:**

```bash
docker compose run --rm cli doctor
```

```text
[PASS] ai.provider: The AI provider (claude) is consistent.
```

Il nome del provider nella riga è quello che hai scelto. Con `claude` e senza overlay, `doctor` stampa `[FAIL] ai.provider: The AI provider is misconfigured: AI_LLM_PROVIDER=claude but the claude program is not in this image.`

`doctor` controlla solo che il programma `claude` sia nell'immagine, non che il login funzioni. Per provare il login, chiedi una risposta breve dall'interno dell'immagine:

```bash
docker compose run --rm --entrypoint claude scheduler -p "Reply with the word OK"
```

Il comando stampa una risposta breve. Un errore di login qui significa che la cartella montata o `CLAUDE_CODE_OAUTH_TOKEN` non vanno.

## Accesso da remoto

La dashboard, l'API, Metabase e il database ascoltano tutti solo su `127.0.0.1`. Per raggiungere la dashboard dal telefono o da un altro computer usa Tailscale dalla pagina delle impostazioni. Tailscale è una rete privata tra i tuoi dispositivi: niente finisce su internet pubblico. Ti servono un account [Tailscale](https://tailscale.com) e la sua app su ogni dispositivo che vuoi usare.

1. Apri la pagina delle impostazioni, scegli "Accesso remoto" e premi "Accendi". Puoi cambiare il nome di questo computer: diventa la prima parte dell'indirizzo e compare nel registro pubblico dei certificati, quindi non usare il tuo nome.
2. Premi "Accedi a Tailscale" e accedi con il tuo account. Apri tu il link: chi lo apre per primo decide in quale account entra questo computer.
3. Se la pagina dice che manca un passaggio nel tuo account, apri da lì la pagina DNS di Tailscale, attiva MagicDNS e, sotto HTTPS Certificates, scegli Enable HTTPS.
4. La pagina mostra l'indirizzo: comincia con `https://` e il nome che hai scelto. Aprilo sul telefono, con l'app Tailscale collegata. La prima volta può volerci fino a un minuto.
5. Premi "Usa questo indirizzo" per averlo negli avvisi e per tornare automaticamente nella pagina dopo aver approvato una banca. La pagina mostra la riga da registrare in Enable Banking.

Chiunque sia nella tua rete Tailscale può aprire la dashboard. La password della pagina delle impostazioni protegge solo le impostazioni, a meno che tu accenda "Chiedi la password per aprire la dashboard" in Generali. "Spegni" lo ferma subito su tutti i dispositivi. Se la pagina dice che il servizio non è in funzione, avvialo con `docker compose up -d tailscale`. Altri dettagli in [configurazione](configuration.md#accesso-da-remoto-con-tailscale).

Se Tailscale è già installato sul computer stesso puoi tenere quello: aperta da lì, la pagina dice "Gestito fuori dall'applicazione" e non cambia nulla. Le alternative sono un'altra VPN (per esempio WireGuard) o un reverse proxy che chiude il TLS e chiede l'autenticazione. Non pubblicare una porta su un'interfaccia pubblica. La [panoramica dell'hosting](hosting/README.md) ha la base di sicurezza che ogni installazione deve rispettare, compreso ciò che servono allo scheduler e a `.env` su un server.

**Verifica:**

```bash
docker compose ps --format "{{.Service}} {{.Ports}}"
```

```text
postgres 127.0.0.1:5432->5432/tcp
metabase 127.0.0.1:3000->3000/tcp
api 127.0.0.1:8000->8000/tcp
web 127.0.0.1:3001->3000/tcp
scheduler
monitor
control
tailscale
```

Ogni porta pubblicata nell'output inizia con `127.0.0.1:`. Senza Metabase (vedi [host piccoli](#host-piccoli-senza-metabase)) la riga `metabase` manca. Lo scheduler, il monitor, il servizio delle impostazioni (`control`) e quello dell'accesso da remoto (`tailscale`) non ne pubblicano nessuna: a `control` si arriva solo tramite `web`.

## Backup e ripristino

Lo scheduler esegue il job di backup ogni giorno: un `pg_dump` dei database `fintech` e `metabase` in `backups/`, una retention di `BACKUP_RETENTION_DAYS` giorni (predefinito 14) e una prova di ripristino in un database di prova che confronta ogni tabella. Un backup che resta sullo stesso disco non basta: copia `backups/` altrove, e cifralo quando lascia la macchina (`BACKUP_GPG_RECIPIENT`, `BACKUP_GPG_PUBKEY_FILE` e `BACKUP_OFFSITE_DIR` attivano la cifratura e una copia off-site).

Il dump contiene solo i database. `config/` (i valori e la password salvati dalla pagina delle impostazioni) e `secrets/` (chiave e consensi delle banche) non ci sono: copiali insieme ai backup, cifrati quando lasciano la macchina, e non farne mai il commit.

La pagina delle impostazioni ha una sezione Backup: "Fai un backup adesso" ne avvia uno (aspetta se un altro job è in corso), l'elenco mostra i dump e se la prova di ripristino dell'ultimo è passata, e lì si impostano retention e cifratura. Il ripristino resta una procedura da terminale, qui sotto, perché sostituisce il database. Eseguine uno subito dal terminale:

**Verifica:**

```bash
docker compose run --rm --build backup
```

```text
=== Backup: OK — dump + retention + restore test passed ===
```

L'ultima riga del log contiene quel testo dopo un prefisso `[timestamp]` (oggi in italiano). In `backups/` ci sono un file `fintech-<timestamp>.dump` e uno `metabase-<timestamp>.dump`.

Per ripristinare, rimetti il dump nel database in esecuzione. Sostituisci il nome del file con il tuo (e `fintech` con il tuo `POSTGRES_USER` e `POSTGRES_DB` se li hai cambiati). Prima ferma ciò che scrive:

```bash
docker compose stop scheduler monitor api
docker compose cp backups/fintech-20261221-070000.dump postgres:/tmp/restore.dump
docker compose exec postgres pg_restore -U fintech -d fintech --clean --if-exists --no-owner /tmp/restore.dump
docker compose up -d
```

I dump cifrati (`.dump.gpg`) richiedono prima la tua chiave privata per essere decifrati, sulla tua macchina.

**Verifica:**

```bash
docker compose run --rm cli migrate
```

```text
The database is up to date.
```

Poi esegui ancora `docker compose run --rm cli doctor` e apri la dashboard.

## Quando un passo fallisce

- Leggi la riga `fix:` sotto un controllo di `doctor` fallito. Indica la chiave o il comando.
- Un servizio che non parte: `docker compose logs <servizio>`.
- I segreti non vanno mai in una segnalazione. Toglili dai log prima di incollarli.
- Dopo `git pull`, sempre `docker compose up -d --build`. Per portare avanti un'installazione precedente leggi [aggiornare](upgrading.md).
