"""Connettore benchmark: quote giornaliere di due ETF che seguono un indice.

Popola `benchmark_prices(symbol, date, close, currency, source)` con le quote (NAV) di due ETF
SPDR ad accumulazione, in USD: SPYY (MSCI ACWI, mercato globale) e SPYL (S&P 500), per il
pannello «portafoglio vs benchmark». La conversione in EUR avviene in lettura, coi tassi BCE.

Prima leggeva i livelli degli indici da un indirizzo del sito di MSCI, che da dicembre 2026
rifiuta le richieste. Le righe vecchie restano in tabella (source `msci`), nessuno le legge.

The website's terms allow personal use only: the connector is off by default, and the settings
page, the README and the guides say it where it is turned on. Un file al giorno per fondo.

Stesso pattern degli altri connettori: fetch -> normalize -> db, con DIALECT
postgres|sqlite per testare idempotenza e incrementale senza Docker.
"""
