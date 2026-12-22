<h1 align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="brand/logo/lockup-dark.svg">
    <img src="brand/logo/lockup-light.svg" width="420" alt="Aerarium Saturni">
  </picture>
</h1>

<p align="center">Il tesoro dei tuoi conti, custodito da te.</p>

<p align="center">
  <a href="https://github.com/aerariumsaturni/aerarium-saturni/actions/workflows/tests.yml"><img src="https://github.com/aerariumsaturni/aerarium-saturni/actions/workflows/tests.yml/badge.svg?branch=main" alt="Test"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-AGPL--3.0--or--later-A63A2B" alt="Licenza: AGPL-3.0-or-later"></a>
</p>

<p align="center"><a href="README.md">English</a> | Italiano</p>

Aerarium Saturni è una dashboard self-hosted per il tuo patrimonio netto su banche, broker e conti manuali. Raccoglie saldi e movimenti dalle fonti che attivi, li salva in un database PostgreSQL che gestisci tu e li mostra in una dashboard web che ascolta sulla tua macchina.

Il nome viene dall'*aerarium Saturni*, il tesoro dell'antica Roma. Era custodito insieme ai registri dello Stato nel Tempio di Saturno, nel Foro, di cui restano in piedi otto colonne. Questo progetto fa lo stesso con i tuoi conti: un solo posto, sul tuo computer.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="brand/screenshots/it/cash-dark.png">
  <img src="brand/screenshots/it/cash-light.png" alt="La pagina della cassa: conti, spese per categoria e ultimi movimenti, con dati inventati">
</picture>

## Funziona con

<p align="center">
  <img src="brand/providers/interactive-brokers.svg" width="160" alt="Interactive Brokers">
  <img src="brand/providers/revolut.svg" width="160" alt="Revolut">
  <img src="brand/providers/buddy-bank.svg" width="160" alt="Buddy Bank">
  <img src="brand/providers/paypal.svg" width="160" alt="PayPal">
  <img src="brand/providers/alpian.svg" width="160" alt="Alpian">
  <img src="brand/providers/ecb.svg" width="160" alt="European Central Bank">
  <img src="brand/providers/msci.svg" width="160" alt="MSCI">
</p>

Ogni banca e ogni broker è spento finché non lo accendi, quindi colleghi solo le banche e i broker che usi. Enable Banking raggiunge [molte altre banche](https://enablebanking.com/open-banking-apis) oltre a quelle mostrate qui.

<sub>I loghi sono marchi dei rispettivi proprietari e indicano solo quali istituti leggono i connettori. Questo progetto non è affiliato a loro né approvato da loro. [Fonti](brand/providers/README.md).</sub>

## Funzionalità

- Patrimonio netto e liquidità su tutti i conti, in un'unica valuta, con i cambi della BCE.
- Spese per mese e per categoria.
- Investimenti: posizioni, rendimento e confronto con un indice di benchmark.
- Un pianificatore per l'indipendenza finanziaria (FIRE) con simulazione Monte Carlo.
- Un riepilogo mensile, inviato sul canale che scegli.
- Un monitor che controlla ogni fonte e manda un messaggio quando qualcosa si rompe e uno quando è risolto. Dice cosa non va e come sistemarlo.
- Una pagina di chat e le categorie delle transazioni da un modello linguistico. Entrambe sono opzionali e spente di default.
- Una pagina delle impostazioni, con una password sua, per accendere e spegnere i connettori, inserire le loro chiavi e collegare o rinnovare una banca senza modificare un file.
- La dashboard, il database, i job e la pagina delle impostazioni girano in Docker Compose, e le porte sono pubblicate solo su `127.0.0.1`. L'unica eccezione è la chat, facoltativa: le risposte arrivano da un piccolo servizio che avvii sull'host, [fuori da Docker](docs/it/getting-started.md#opzioni-ai).
- Backup del database, scritti da un job nello stesso file Compose.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="brand/screenshots/it/investments-dark.png">
  <img src="brand/screenshots/it/investments-light.png" alt="La pagina degli investimenti: valore e versamenti, rendimento e confronto con un indice, con dati inventati">
</picture>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="brand/screenshots/it/spending-dark.png">
  <img src="brand/screenshots/it/spending-light.png" alt="La pagina delle spese: categorie rispetto alla loro media, con dati inventati">
</picture>

L'ingranaggio apre le impostazioni, dove colleghi le banche e vedi se tutto funziona:

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="brand/screenshots/it/connectors-dark.png">
  <img src="brand/screenshots/it/connectors-light.png" alt="La pagina dei connettori: ogni banca e fonte con il suo stato e cosa fare, con dati inventati">
</picture>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="brand/screenshots/it/status-dark.png">
  <img src="brand/screenshots/it/status-light.png" alt="La pagina di stato: ogni controllo dell'installazione in parole semplici, con dati inventati">
</picture>

Gli screenshot usano dati inventati. L'interfaccia web è in inglese o in italiano: vedi [lingue](#lingue).

## Provider supportati

| Provider | Cosa porta | Come |
|---|---|---|
| Interactive Brokers | Posizioni, operazioni, liquidità | Flex Query |
| Enable Banking | Ogni banca supportata da Enable Banking. Provato con Revolut, Buddy Bank e PayPal | API bancaria (PSD2) |
| Alpian | Estratti conto | Esportazione CSV |
| BCE | Tassi di cambio | Tassi di riferimento pubblici |
| MSCI | Livelli dell'indice di benchmark (MSCI ACWI e MSCI USA) | Spento per impostazione predefinita. Un indirizzo non documentato del sito di MSCI. Le condizioni di MSCI possono vietare l'uso automatico: [leggi prima qui](docs/it/getting-started.md#benchmark-benchmark) |

Alpian si importa dalla sua esportazione CSV, perché Enable Banking non supporta Alpian.

Due importatori recuperano la storia più vecchia: Revolut CSV e Buddybank PDF. Ogni provider è un pacchetto in `connectors/`. Per aggiungerne uno leggi [come scrivere un provider](docs/it/providers/writing-a-provider.md).

## Avvio rapido

Ti servono Docker con Compose e Git.

1. Scarica il codice:

   ```bash
   git clone https://github.com/aerariumsaturni/aerarium-saturni.git
   cd aerarium-saturni
   ```

2. Crea le cartelle che Compose monta (su Linux Docker le creerebbe intestate a root) e copia le impostazioni di esempio. Su Windows, in PowerShell:

   ```powershell
   New-Item -ItemType Directory -Force secrets, backups, config, data/alpian/inbox, data/report-fallback, data/import
   Copy-Item .env.example .env
   ```

   Su macOS e Linux:

   ```bash
   mkdir -p secrets backups config data/alpian/inbox data/report-fallback data/import
   cp .env.example .env
   ```

3. Apri `.env`, imposta lingua e fuso orario, imposta `POSTGRES_PASSWORD` (usa un valore lungo e casuale, per esempio dal tuo gestore di password: senza, il database non parte), attiva i provider che usi (o fallo dopo nella pagina delle impostazioni) e scegli un canale di notifica. `.env` contiene i tuoi segreti: tienilo privato e non farne mai il commit.

4. Avvia tutto e controlla la configurazione:

   ```bash
   docker compose up -d --build
   docker compose run --rm cli doctor
   ```

   `doctor` finisce con una riga come `0 failed, 3 warnings, 12 checks`. Gli avvisi sono il provider, il canale di notifica e la password delle impostazioni che non hai ancora impostato. Se `scheduler.heartbeat` fallisce nel primo minuto, aspetta e rilancia `doctor`.

La dashboard risponde su `http://127.0.0.1:3001`. L'ingranaggio nella sua intestazione apre la pagina delle impostazioni: leggi il codice di configurazione con `docker compose logs control`, scegli una password, poi accendi lì i tuoi connettori e collega le tue banche. [Per iniziare](docs/it/getting-started.md) è il percorso completo: ogni passo ha una verifica con l'output atteso e copre provider, notifiche, pianificazione, motore AI facoltativo, accesso da remoto e backup. La [configurazione](docs/it/configuration.md) spiega ogni impostazione. [Aggiornare](docs/it/upgrading.md) porta avanti un'installazione precedente. Se usi un agente AI con accesso a questo repository, indicagli [AGENTS.md](AGENTS.md).

### Provala prima con dati inventati

Per vedere la dashboard senza database, senza `.env` e senza nessun conto, un comando avvia l'interfaccia web contro una API finta con cifre inventate. È un progetto a sé e non tocca nulla di un'installazione:

```bash
docker compose -p aerarium-demo -f compose.demo.yml up -d --build
```

Risponde su `http://127.0.0.1:3002`. Si toglie con `docker compose -p aerarium-demo -f compose.demo.yml down --rmi local`. La pagina delle impostazioni nella demo non funziona.

## Documentazione

- English: [docs/en](docs/en/configuration.md)
- Italiano: [docs/it](docs/it/configuration.md)

Parti da [per iniziare](docs/it/getting-started.md), poi la [configurazione](docs/it/configuration.md), [come scrivere un provider](docs/it/providers/writing-a-provider.md) e la [panoramica dell'hosting](docs/it/hosting/README.md). Per farlo girare su una macchina dedicata: [Raspberry Pi](docs/it/hosting/raspberry-pi.md), [computer di casa](docs/it/hosting/home-computer.md) (macOS, Windows, Linux) o [VPS](docs/it/hosting/vps.md).

## Lingue

La dashboard, le impostazioni, gli avvisi, il riepilogo mensile e la documentazione esistono in inglese e in italiano. La lingua si sceglie in Impostazioni, Generali, o con `APP_LANGUAGE`. Le altre lingue sono benvenute come contributi: vedi le [traduzioni](docs/it/contributing/translations.md).

## Contribuire

Pull request e issue sono benvenute. Leggi [CONTRIBUTING.md](CONTRIBUTING.md) (in inglese): spiega la configurazione su macOS, Linux e Windows, i test, la firma richiesta a ogni commit e la checklist. La partecipazione segue il [codice di condotta](CODE_OF_CONDUCT.md).

## Sicurezza

Dai a questo software le chiavi dei tuoi conti: tienilo lontano da internet pubblico. Segnala le vulnerabilità in privato, come descritto in [SECURITY.md](SECURITY.md). Non pubblicare mai credenziali, estratti conto o contenuto di `.env` in una issue.

## Licenza

[GNU Affero General Public License v3.0](LICENSE).

SPDX-License-Identifier: AGPL-3.0-or-later

Copyright © Aerarium Saturni contributors

Creato e mantenuto da [@just-alfa](https://github.com/just-alfa).
