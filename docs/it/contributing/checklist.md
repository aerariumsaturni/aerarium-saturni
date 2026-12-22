# Lista di controllo per i contributi

Prima di aprire una pull request, ogni riga vale per la tua modifica. I revisori usano la stessa
lista.

## Piattaforme

- [ ] Funziona su **macOS, Linux e Windows**. Installazione e uso quotidiano richiedono Docker
      e nient'altro.
- [ ] Nessun percorso o comando specifico di un sistema operativo in codice, documenti o testi
      degli avvisi. I comandi per l'utente sono `docker compose …`; gli strumenti dei provider
      girano come `docker compose run --rm cli <provider> <module>`.
- [ ] Il codice Python usa `pathlib`, `shutil`, `zoneinfo`, `tempfile`; apre i file di testo con
      `encoding="utf-8"`; non chiama strumenti del sistema operativo con `subprocess`.
      `core/tests/test_portability.py` lo verifica sul codice nuovo.

## Testi e documenti

- [ ] Ogni testo per l'utente passa da `core.i18n.t()`. I cataloghi `en` e `it` sono entrambi
      completi ([traduzioni](translations.md)).
- [ ] I documenti stanno in `docs/en/` e sono rispecchiati in `docs/it/`, sezione per sezione.
- [ ] Codice, identificatori, commenti e documenti nuovi si scrivono prima in inglese. Molto del
      codice esistente ha ancora commenti e nomi in italiano; tradurre i commenti di un file è
      benvenuto.

## Impostazioni e segreti

- [ ] Ogni impostazione che il codice legge è registrata con `core.settings.register` e
      documentata in `.env.example`, una riga ciascuna. Un segreto non ha valore predefinito.
- [ ] Nessun segreto e nessun dato personale da nessuna parte: niente chiavi o token, nomi
      reali, numeri di conto, IBAN, nomi di host, datori di lavoro o percorsi della home,
      nemmeno nei test o nei dati di prova. Usa valori inventati.
- [ ] I testi d'errore che arrivano a database, log o notifiche passano da
      `core.redact.redact()`.

## Provider e hosting

- [ ] Una nuova fonte di dati segue il contratto dei provider
      ([scrivere un provider](../providers/writing-a-provider.md)): descrittore, impostazioni,
      testi in `en` e `it`, `diagnose` per i suoi errori noti, test.
- [ ] Una nuova opzione di hosting è una guida scritta dal
      [modello](../hosting/_template.md), eseguita su una macchina pulita, che rispetta la
      [base di sicurezza](../hosting/README.md).

## Prima di fare push

- [ ] L'intera suite di test passa (`python -m pytest`).
- [ ] Docker Compose non pubblica ancora nulla fuori da `127.0.0.1`.
