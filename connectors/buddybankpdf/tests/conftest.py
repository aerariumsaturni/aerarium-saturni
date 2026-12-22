"""Fixture SINTETICHE per i test del backfill Buddybank PDF «LISTA MOVIMENTI».

NB: NESSUN dato reale. Le righe qui sotto sono INVENTATE ma
replicano fedelmente il layout del PDF:
- preambolo pagina 1: timestamp export, blocco indirizzo (NON regex-abile: dato
  personale -> scartato perché fuori da ogni record), LISTA MOVIMENTI, Filiale…,
  Data da…;
- riga `Saldo iniziale` PRIMA dell'header colonne (come nel PDF);
- record con importo sulla BASELINE della riga di apertura (caso normale con le
  coordinate);
- record a cavallo pagina: footer `Pagina N di M` + disclaimer + header colonne
  IN MEZZO alle righe di descrizione;
- record chiuso da una riga col SOLO importo (variante accettata);
- record post-cutoff (2026) da escludere by design;
- riga `Saldo finale` che chiude il checksum AL CENTESIMO.

Il DB sqlite in-memory replica uno scenario tipico: UN conto Buddy Bank con
transazioni EB (min = cutoff), un conto Revolut più vecchio che NON deve influire,
una transazione non-EB vecchia sul conto Buddy che il cutoff DEVE ignorare.
"""

from __future__ import annotations

import sqlite3
from decimal import Decimal
from pathlib import Path

import pytest

from connectors.buddybankpdf.extract import Line

SCHEMA_SQLITE = Path(__file__).resolve().parent / "schema_sqlite.sql"

# sqlite3 non gestisce nativamente Decimal: adapter Decimal->str (solo per i test).
sqlite3.register_adapter(Decimal, str)


def L(text: str, amount: str | None = None) -> Line:
    """Scorciatoia per costruire una riga logica (testo, importo-colonna)."""
    return Line(text=text, amount=amount)


DISCLAIMER = ('"Il presente documento non costituisce in alcun modo '
              'rendicontazione ufficiale dei movimenti di conto corrente"')

# Statement sintetico COERENTE: 120,00 + 65,00 - 31,95 + 1.250,00 - 48,70 = 1.354,35
STATEMENT_LINES = [
    # --- preambolo pagina 1 ---
    L("22 agosto 2026 08.15.07"),                     # timestamp export (boilerplate)
    L("EXAMPLE JANE"),                                  # blocco indirizzo SINTETICO:
    L("VIA DEGLI ESEMPI 1"),                            # nessuna regex (dato personale),
    L("00100 ROMA RM"),                                # scartato perché fuori record
    L("LISTA MOVIMENTI"),
    L("Filiale 12345 Numero conto 0000000000000 Divisa EUR"),
    L("Data da 03.02.2019 Data a 22.08.2026 Saldo Al 22.08.2026 8.888,88"),
    L("03.02.2019 Saldo iniziale", "120,00"),            # saldo PRIMA dell'header colonne
    L("Data contabile Data valuta Importo"),
    # --- R1: importo sulla baseline dell'apertura (caso normale per coordinate) ---
    L("03.02.2019 03.02.2019 7100-40021-3312-05", "65,00"),
    L("ACCREDITI VARI"),
    L("BR Prot. 1000012345 SAMPLE WELCOME BONUS"),
    # --- R2: record A CAVALLO PAGINA (footer+disclaimer+header in mezzo) ---
    L("21.06.2019 19.06.2019 7100-40022-5560-11", "-31,95"),
    L("PAGAMENTO Contactless del 19/06/2019"),
    L("Pagina 1 di 2"),                                # footer in mezzo al record
    L(DISCLAIMER),
    L("Data contabile Data valuta Importo"),           # header pagina 2 in mezzo
    L("CARTA *0001 DI EUR 31,95"),
    L("EXAMPLE GROCER"),
    # --- R3: apertura SENZA importo, chiusa da riga col SOLO importo ---
    L("14.11.2019 13.11.2019 7100-40023-8841-02"),
    L("BONIFICO A VOSTRO FAVORE"),
    L("BONIFICO SEPA DA JANE EXAMPLE"),
    L("", "1.250,00"),
    # --- R4: post-cutoff (2026), escluso by design dal backfill ---
    L("22.08.2026 20.08.2026 7100-40024-1207-09", "-48,70"),
    L("PAGAMENTO E-Commerce del 20/08/2026"),
    L("CARTA *0001 DI EUR 48,70"),
    L("PAYPAL *example.shop"),
    # --- chiusura ---
    L("22.08.2026 Saldo finale", "1.354,35"),
    L("Pagina 2 di 2"),
    L(DISCLAIMER),
]


@pytest.fixture()
def statement_lines() -> list[Line]:
    return list(STATEMENT_LINES)


# --- DB sqlite in-memory con lo scenario conti/transazioni --------------------------

_ACCOUNTS = [
    # (source, name, type, currency, institution)
    ("enablebanking", "hash-buddy-eur", "bank", "EUR", "Buddy Bank"),  # id 1
    ("enablebanking", "hash-rev-eur", "bank", "EUR", "Revolut"),       # id 2
]

_TRANSACTIONS = [
    # (account_id, date, amount, currency, raw_ref)
    (1, "2026-05-06", "-14.00", "EUR", "eb:bb-0001"),   # min EB Buddy -> cutoff
    (1, "2026-05-20", "30.00", "EUR", "eb:bb-0002"),
    (2, "2026-02-11", "-6.50", "EUR", "eb:rev-0001"),   # Revolut più vecchio: ignorato
    (1, "2018-03-01", "-1.50", "EUR", "manual:old-1"),  # non-EB: il cutoff la IGNORA
]


@pytest.fixture()
def conn():
    c = sqlite3.connect(":memory:")
    c.executescript(SCHEMA_SQLITE.read_text(encoding="utf-8"))
    for acc in _ACCOUNTS:
        c.execute(
            "INSERT INTO accounts (source, name, type, currency, institution) "
            "VALUES (?, ?, ?, ?, ?)", acc)
    for tx in _TRANSACTIONS:
        c.execute(
            "INSERT INTO transactions (account_id, date, amount, currency, raw_ref, base_currency) "
            "VALUES (?, ?, ?, ?, ?, 'EUR')", tx)
    c.commit()
    yield c
    c.close()
