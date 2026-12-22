"""Connettore livelli benchmark (endpoint MSCI «End of day index data»).

Popola `benchmark_prices(symbol, date, close, currency, source)` con i livelli
giornalieri di due INDICI MSCI net return già in EUR (892400 = MSCI ACWI,
984000 = MSCI USA) per il pannello «portafoglio vs benchmark». Nessuna
conversione BCE: la fonte dà già EUR.

Rischio ToS: l'endpoint NON e' documentato e i ToS di MSCI (§2(d)(viii)) potrebbero
non consentirne l'uso automatico. The connector is off by default, and the settings page, the
README and the guides say it where it is turned on. Una richiesta al giorno per indice,
storico scaricato una volta sola.

Stesso pattern degli altri connettori: fetch -> normalize -> db, con DIALECT
postgres|sqlite per testare idempotenza e incrementale senza Docker.
"""
