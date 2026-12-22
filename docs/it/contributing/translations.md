# Traduzioni

L'applicazione si traduce in due posti: i **cataloghi** (i testi che il programma mostra:
avvisi, report, passi di riparazione) e i **documenti** (queste pagine). L'inglese è la fonte
di entrambi. L'italiano è incluso e completo. Ogni altra lingua è un contributo e può essere
parziale.

## Cataloghi: `locales/<lang>.json`

Ogni pacchetto che mostra testo ha una cartella `locales/`: `core/locales`, `monitor/locales`,
`report/locales`, `analytics/locales` (le frasi del fact-pack mensile), `api/locales` e `connectors/<id>/locales` per ogni provider. Un file per lingua, chiamato col
suo codice (`en`, `it`, `pt-BR`). Le lingue si **scoprono dai file**: nel codice non c'è nessun
elenco di lingue.

Un catalogo è un JSON piatto: chiave → testo. I segnaposto si scrivono `{name}` e devono essere
uguali in ogni lingua.

```json
{
  "monitor.title.broken_one": "{title}",
  "monitor.title.broken_many": "{count} cose da sistemare"
}
```

Il blocco `_format` di un catalogo core dice come quella lingua scrive date e mesi, quindi una
lingua nuova non richiede modifiche al codice.

Regole:

- `en` è il riferimento ed è sempre completo. Anche `it` è completo.
- Ogni altra lingua può essere parziale: una chiave mancante ricade sull'inglese, senza errori.
- La build fallisce per una chiave che non è in `en`, per `{segnaposto}` diversi da `en` e per
  una chiave mancante in `it`.

### Aggiungere una lingua

1. Copia `core/locales/en.json` in `core/locales/<lang>.json` e traduci i valori (tieni chiavi e
   `{segnaposto}`). Fai lo stesso per le altre cartelle `locales/` che vuoi coprire.
2. Imposta `APP_LANGUAGE=<lang>` in `.env`.
3. Esegui i controlli dei cataloghi e guarda quanto è tradotto:

   ```bash
   python -m pytest core/tests/test_i18n.py -q
   ```

`core.i18n.coverage()` restituisce la quota di chiavi inglesi che ogni lingua traduce;
`core.i18n.catalog_problems()` elenca cosa va corretto.

## Documenti: `docs/<lang>/`

`docs/en/` è la fonte. `docs/it/` la rispecchia pagina per pagina, con le stesse sezioni, e i
comandi di shell si copiano invariati (i comandi non si traducono mai). Un test fallisce quando
una pagina inglese non ha la pagina italiana.

Un'altra lingua sta in `docs/<lang>/` e può tradurre solo alcune pagine. Ogni pagina inizia con
una riga che dice da quale revisione inglese è stata tradotta:

```text
translated-from: <revisione git della pagina inglese>
```

Quando la pagina inglese cambia, la traduzione risulta obsoleta confrontando quella revisione.

## La dashboard (web)

L'app web ha i suoi cataloghi, in `web/messages/`: `dashboard.<lang>.json` per la dashboard
(cassa, spese, investimenti, piano, chiedi), `<lang>.json` per le pagine delle impostazioni e
`remote.<lang>.json` per l'accesso remoto. Sono JSON piatti come gli altri, con `{segnaposto}`;
un conteggio usa due chiavi, `key_one` per uno e `key` per ogni altro numero. Un test
(`web/tests/dashboard-i18n.test.mjs`) fallisce quando le due lingue differiscono, quando il codice
chiede una chiave che non esiste, quando una chiave non è mai usata e quando nel codice resta testo
italiano.

Quale lingua parla la pagina:

1. `APP_LANGUAGE` dell'applicazione. Il servizio `api` la legge (è uno dei pochi valori che la
   pagina delle impostazioni salva anche per lui) e la dice nella risposta che il layout della
   pagina già legge (`/api/valute`). Una modifica fatta nella pagina delle impostazioni c'è al
   caricamento successivo, senza riavvio.
2. Quando l'API non risponde: la lingua che la dashboard ha usato per ultima (un cookie semplice).
3. Poi la lingua del browser, e l'inglese quando nient'altro dice altro.

Il servizio impostazioni non serve a niente di tutto questo: la dashboard parla la lingua giusta
anche quando è spento. `<html lang>` segue la lingua, e server e browser scrivono lo stesso testo.

Numeri, date e mesi seguono la lingua e il fuso orario dell'applicazione (`APP_TIMEZONE`):
`1,234.50` e `Oct 9` in inglese, `1.234,50` e `09/10` in italiano.

I nomi delle categorie sono salvati in italiano (`Spesa alimentare`): sono chiavi del database e
dell'API, e lì restano come sono. La dashboard li mostra con le chiavi `cat.<nome>`, e una ricerca
nella pagina cassa trova sia il nome italiano sia quello inglese. I nomi inglesi stanno in
`api/locales/en.json` e in `web/messages/dashboard.en.json`; un test li tiene uguali.

I testi che scrive l'API stessa (le note sotto i pannelli FIRE e Monte Carlo, le regole del tasso
di risparmio, gli errori) vengono da `api/locales/<lang>.json`, nella lingua in uso.

### Parole usate nella dashboard

La stessa parola per la stessa cosa, ovunque. L'italiano è la fonte del significato, l'inglese è
inglese finanziario semplice, con le stesse maiuscole dell'italiano (i titoli in maiuscolo restano
in maiuscolo).

| Italiano | Inglese | Vuol dire |
|---|---|---|
| cassa | cash | la sezione con i conti bancari e quanto hai speso nel mese |
| conto, conti | account, accounts | un conto bancario |
| liquidità | liquidity | il totale dei conti bancari, in una valuta |
| spese | spending | la sezione e il denaro speso (`speso`: spent) |
| spesa | expense | un acquisto |
| spese fisse, spese variabili | fixed spending, variable spending | affitto e assicurazioni contro tutto il resto |
| entrate | income | il denaro entrato |
| movimento, movimenti | transaction, transactions | una riga di un conto bancario |
| giroconto | transfer | denaro spostato fra i tuoi conti |
| controparte | counterparty | chi ti ha pagato o chi hai pagato |
| categoria | category | `Non categorizzato` è `Uncategorized` |
| media (6 mesi) | average (6-month) | la media mensile degli ultimi sei mesi |
| investimenti | investments | la sezione con il conto del broker |
| titolo, posizioni | security, positions | ciò che hai presso il broker |
| patrimonio | net worth | il conto del broker più i conti bancari |
| versato, versamenti | contributed, contributions | il denaro che hai versato |
| guadagno | gain | |
| rendimento | return | |
| ritenute | tax withheld | sui dividendi |
| piano | plan | la sezione con FIRE e Monte Carlo |
| ipotesi | assumptions | |
| traiettorie | paths | le prove della simulazione Monte Carlo |
| chiedi | ask | la chat |
| impostazioni | settings | |

Non tradurre: `NAV`, `TWR`, `XIRR`, `FIRE`, `ISIN`, `ETF`, `Monte Carlo`, `p10`, `p50`, `p90`, i
nomi di banche e broker, le chiavi di impostazione e i comandi.

## Cosa tradurre e cosa no

Traduci le frasi. Non tradurre: chiavi di impostazione (`APP_LANGUAGE`), comandi, nomi di file,
codice, nomi di prodotto. Mantieni un tono semplice e diretto, come l'inglese.
