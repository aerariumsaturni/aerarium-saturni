# Scrivere un provider

Un **provider** è una fonte di dati: un broker, un aggregatore bancario, un'importazione CSV
o PDF, un flusso di dati di mercato. Ognuno vive nel proprio pacchetto sotto
`connectors/<id>/` e si descrive con un file `provider.py`. Il resto del sistema (ingestione
notturna, monitor, report mensile, impostazioni) legge quella descrizione: **aggiungere un
provider non tocca mai i file del core**.

## Il contratto

`connectors/<id>/provider.py` espone un solo oggetto, `PROVIDER`:

```python
from core.providers import Provider
from core.settings import Setting

PROVIDER = Provider(
    id="example_bank",                      # nome del pacchetto, minuscolo
    name_key="example_bank.name",           # chiave i18n del nome visualizzato
    kind="automatic",                       # "automatic" (scaricato) o "manual" (caricato)
    ingest_module="connectors.example_bank.run",  # None = fuori dall'ingestione notturna
    ingest_order=35,                        # posizione nell'ingestione (più basso = prima)
    settings=(                              # ogni impostazione che il pacchetto legge
        Setting("EXAMPLE_BANK_API_KEY", "str", None, secret=True, group="provider:example_bank"),
    ),
    default_enabled=False,                  # l'utente lo accende nel .env
    freshness_days=4,                       # giorni senza dati nuovi prima di "non aggiornato"; None = nessun controllo
    data_sources=("example_bank",),         # valori di accounts.source che contengono i suoi dati
    diagnose=diagnose,                      # testo d'errore -> rimedio noto (sotto)
    extra_checks=extra_checks,              # controlli propri del provider (sotto)
    cli_modules=("consent",),               # moduli che `docker compose run --rm cli` può lanciare
)
```

| Campo | Significato |
|---|---|
| `id` | Identificativo unico, di solito il nome del pacchetto. Due id uguali fermano il registro con un errore. |
| `name_key` | Chiave i18n del nome mostrato in avvisi, report e pagina impostazioni. |
| `kind` | Le fonti `automatic` si scaricano a orario; le `manual` le carica l'utente e, se mancano a fine mese, il report mostra un avviso. |
| `ingest_module` | Modulo eseguito come `python -m <modulo>` dall'ingestione notturna. `None` per gli strumenti una tantum. |
| `ingest_order` | Ordine nell'ingestione notturna. Oggi: `ecb` 10, `ibkr` 20, `enablebanking` 30, `alpiancsv` 40, passi della pipeline 50–60, `benchmark` 70. |
| `settings` | Ogni chiave di configurazione letta dal pacchetto, registrata con `core.settings`. I segreti hanno `secret=True` e **nessun valore predefinito**. |
| `default_enabled` | Se il provider gira senza che l'utente lo accenda. Lasciarlo `False` salvo che serva a ogni installazione. |
| `freshness_days` | Giorni di calendario senza dati nuovi oltre i quali il monitor segnala la fonte come non aggiornata. Scegliere un valore che assorba fine settimana e festivi: a Natale e a Pasqua i dati di mercato possono avere 6 giorni prima che arrivi il valore successivo. `None` salta il controllo (sempre per le fonti manuali). |
| `data_sources` | Valori di `accounts.source` la cui data più recente (saldo, movimento o scaricamento) misura la freschezza. |
| `diagnose` | `diagnose(testo_errore) -> Fix | None`: trasforma un errore noto nei passi per risolverlo. |
| `extra_checks` | `extra_checks(ctx) -> list[Incident]`: controlli che solo questo provider sa fare (per esempio un consenso che scade). |
| `cli_modules` | Moduli di `connectors/<id>/` che l'utente può lanciare con `docker compose run --rm cli <id> <modulo> [argomenti…]`. Ognuno ha un `main(argv)` che restituisce un exit code. Ciò che non è elencato viene rifiutato. |
| `setup_help_key` | Chiave i18n dei passi per ottenere i valori che servono al provider (chiavi, token). La pagina delle impostazioni li mostra finché manca un valore obbligatorio. |
| `terms_key` | Chiave i18n di ciò che l'utente deve sapere prima di accendere il provider, per esempio che le condizioni della fonte possono vietare l'uso automatico. La pagina delle impostazioni lo mostra finché il provider è spento. |
| `idle` | `idle() -> bool`: vero quando l'utente ha spento tutto ciò che il provider aggiornerebbe, per esempio ogni banca. Il monitor allora non si aspetta dati nuovi. |

### Impostazioni che il registro aggiunge da sé

- `PROVIDER_<ID>_ENABLED` (true/false, predefinito `default_enabled`).
- `PROVIDER_<ID>_FRESHNESS_DAYS` (quando `freshness_days` è impostato), così l'utente può regolarlo.

Ogni chiave, le tue e queste, deve comparire in `.env.example` con un commento di una riga in
inglese; altrimenti `core/tests/test_providers.py` fallisce.

## Testi e traduzioni

I testi per l'utente passano da `core.i18n.t()`. I cataloghi vanno in
`connectors/<id>/locales/<lingua>.json`; il registro li carica. Ogni chiave inizia con il tuo id:

```json
{
  "example_bank.name": "Example Bank",
  "example_bank.fix.key_expired.title": "Example Bank: la chiave API è scaduta",
  "example_bank.fix.key_expired.steps": "1. Crea una nuova chiave nel portale sviluppatori della banca.\n2. Imposta EXAMPLE_BANK_API_KEY nel .env.\n3. Esegui: {command}"
}
```

`en.json` è il riferimento e deve essere completo; anche `it.json` deve esserlo. Le altre
lingue possono essere parziali: le chiavi mancanti ricadono sull'inglese. Una traduzione usa
gli stessi nomi `{param}` dell'inglese. Vedi `docs/it/contributing/translations.md`.

## `diagnose`: da un errore a un rimedio

L'ingestione notturna conserva l'ultima riga d'errore di ogni provider (già ripulita dai dati
sensibili). Il monitor la passa a `diagnose`; restituisci un `Fix` quando la riconosci:

```python
from core.providers import Fix

def diagnose(error: str) -> Fix | None:
    if "KEY_EXPIRED" in error:
        return Fix(title_key="example_bank.fix.key_expired.title",
                   steps_key="example_bank.fix.key_expired.steps",
                   params={})
    return None
```

Il monitor compone titolo e passi del rimedio e nei testi riempie `{provider}` (il nome
mostrato) e `{rerun_command}` (il comando esatto che lancia solo questo provider
nell'ingestione), così un passo può finire con `Rilancia solo questa fonte: {rerun_command}`.
I parametri messi in `Fix.params` hanno la precedenza su questi due.

Nella pagina delle impostazioni l'utente preme pulsanti invece di scrivere comandi: dai quindi a
ogni rimedio noto un secondo testo, con il suffisso `.page` al posto di `.steps`
(`example_bank.fix.key_expired.page`), per esempio "Premi Gestisci e sostituisci la chiave, poi
premi Aggiorna ora". Se manca, lì un rimedio che nomina `.env` o un comando diventa un testo generico.

Quando `diagnose` restituisce `None`, il monitor mostra un rimedio generico "riesegui solo
questo provider". Un'esecuzione registrata come `partial` (il provider ha saltato alcuni
conti; la riga d'errore dice quanti e perché) è segnalata come un guasto e la sua riga passa
anch'essa da `diagnose`.

## `extra_checks`: incidenti propri del provider

```python
from core.i18n import t
from core.providers import CheckContext, Incident
from core.redact import redact

def extra_checks(ctx: CheckContext) -> list[Incident]:
    # ctx.conn: connessione al database (sola lettura), ctx.now: datetime con fuso, ctx.lang: lingua
    return [Incident(key="limit:example_bank:daily", title=t("example_bank.limit.title", ctx.lang),
                     detail=redact("..."), fix_steps=t("example_bank.limit.steps", ctx.lang))]
```

I testi di un incidente sono già tradotti e passati da `core.redact.redact()`. Mai chiamate
di rete qui: i controlli devono costare poco. Dai all'incidente `alert_type="consent_expiring"`
(o un altro tipo registrato) per instradarlo diversamente da `source_broken`; un tipo non
registrato viene inviato come `source_broken` e registrato nel log. Mai identificativi di
conto, IBAN o nomi in un incidente: indica l'istituto e un conteggio.

**Le chiavi nominano il provider.** Una chiave è `<prefisso>:<id_provider>:<soggetto>`, per
esempio `consent:enablebanking:<istituto>`. Il monitor apre un incidente per chiave e avvisa
solo quando si apre o si chiude. Un controllo che solleva un'eccezione viene registrato nel log
e saltato, senza fermare gli altri. Poiché un incidente non segnalato conta come risolto, il
monitor tiene aperto, per quel ciclo, ogni incidente aperto la cui chiave nomina il provider
in errore (né chiuso né riannunciato) e lascia stare quelli degli altri provider. Una chiave
che non nomina il tuo provider si chiude quindi con un falso "ripristinato" ogni volta che il
tuo controllo fallisce. Un test sui provider registrati (`core/tests/test_providers.py`)
rifiuta queste chiavi. Le chiavi `<prefisso>:<id_provider>` senza soggetto (`ingest:`,
`stale:`, `upload-rejected:`) appartengono ai controlli del core.

## Regole di piattaforma (macOS, Linux, Windows)

- I comandi mostrati all'utente (passi dei rimedi, documentazione) sono solo `docker compose …`.
  Gli strumenti da terminale passano dal servizio `cli`:
  `docker compose run --rm cli <provider> <comando>`. Mai script dell'host, gestori di servizi, `cp`,
  `chmod` o percorsi come la cartella personale.
- Il codice Python usa `pathlib`, `shutil`, `zoneinfo`; ogni file di testo si apre con
  `encoding="utf-8"`; nessun `subprocess` verso strumenti del sistema operativo.
  `core/tests/test_portability.py` controlla ogni `provider.py`.
- Nessun dato personale in codice, test o cataloghi: solo nomi, identificativi e importi inventati.
- I testi d'errore che arrivano a database, log o avvisi passano da `core.redact.redact()`.

## Test da copiare

- Un test del descrittore: `registry()` trova il tuo provider, il suo nome esiste in `en` e `it`.
- `core/tests/test_providers.py` e `core/tests/test_i18n.py::test_catalog_parity` coprono già
  impostazioni, `.env.example` e parità dei cataloghi appena il pacchetto è in `connectors/`.
- Un test per ogni regola di `diagnose` (testo d'errore in ingresso, chiavi attese in uscita) e
  per ogni caso di `extra_checks`, con dati inventati.

## Lista di controllo

1. `connectors/<id>/provider.py` con `PROVIDER`.
2. `connectors/<id>/locales/en.json` e `it.json`.
3. Impostazioni in `.env.example` (le tue, `PROVIDER_<ID>_ENABLED`, `PROVIDER_<ID>_FRESHNESS_DAYS`).
4. Test verdi in un ambiente di sviluppo: `python -m pytest connectors/<id> core`
   (le immagini escludono i test, quindi si eseguono da una copia del repository).
