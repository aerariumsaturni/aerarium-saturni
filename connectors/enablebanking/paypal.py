"""Passo `paypal` dell'ingest, correzione manuale e import dello storico.

    python -m connectors.enablebanking.paypal                 # passo dell'ingest (default)
    python -m connectors.enablebanking.paypal passo
    python -m connectors.enablebanking.paypal marca <raw_ref> carta|saldo [--gemella ID] [--si]
    # `saldo --gemella ID` = pagamento misto: dal saldo solo cio' che la riga bancaria non copre
    python -m connectors.enablebanking.paypal importa --details F --balances F --transactions F \
        --data-fetch AAAA-MM-GG                               # storico iniziale, 0 chiamate EB

PASSO (dopo `enablebanking` e `alpiancsv`, prima di `categorie`): rivaluta le righe
`in_attesa` dell'anticamera `paypal_movimenti` con `analytics/paypal_abbinamento.py` e
- `carta` -> resta nell'anticamera con la sua gemella bancaria (fonte di verità: la banca);
- `saldo` -> PROMOSSA in `transactions` (stesso raw_ref, formato EB), da lì è spesa o entrata
  come ogni riga bancaria (per le categorie vale la precedenza di analytics/categorie.py).
  Se e' un pagamento misto (saldo + carta) ha anche una gemella, e si promuove solo la parte
  uscita dal saldo: il resto e' gia' la riga bancaria;
- `in_attesa` -> si rivaluta al prossimo ingest (segnalata se le candidate per cambio sono più
  d'una). Le righe definitive non si toccano mai; una gemella tardiva si segnala soltanto.

MARCA: l'unico punto del progetto in cui una riga PayPal esce da `transactions` (saldo ->
carta): conferma esplicita e backup della riga nel log. carta -> saldo la promuove.

Privacy: nessun segreto, nessuna chiamata di rete. Si loggano raw_ref e conteggi, mai nomi.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Optional, Sequence

from analytics.paypal_abbinamento import (
    CARTA,
    FINESTRA_GIORNI,
    IN_ATTESA,
    METODO_MANUALE,
    SALDO,
    SEGNALAZIONE_TARDIVA,
    TESTO_GEMELLA,
    Esito,
    MovimentoPayPal,
    RigaBanca,
    abbina,
    parametri_da_env,
    quota_saldo,
)
from analytics.valuta import EUR, Convertitore
from core import clock

from .closed import closed_accounts
from .db import BASE_CURRENCY, DIALECT_POSTGRES, _placeholder, _resolve_base, write_normalized
from .normalize import (
    INSTITUTION_PAYPAL,
    ISTITUTI_ANTICAMERA,
    SOURCE,
    NormalizedData,
    TransactionRow,
    aggiungi_conto,
    normalize_conto,
)

logger = logging.getLogger("connectors.enablebanking.paypal")

# Cards linked to PayPal: the institutions whose EB accounts can hold the "PAYPAL..." twin of
# a PayPal purchase paid by card. `FONTI_CARTA_PAYPAL` lists them; empty means every
# connected bank except PayPal itself (resolved from the stored accounts, see `fonti_dai_conti`).

# Campi personali esclusi dal log del backup di `marca`.
CAMPI_PERSONALI = frozenset({"counterparty", "description"})
# Un cambio fra le valute del conto PayPal: denaro proprio, come EXCHANGE di Revolut.
CAMBIO_PAYPAL = "CURRENCY_TRANSFER"
CATEGORIA_CAMBIO = "EXCHANGE"
OMESSO_NEL_LOG = "<omesso: vedi paypal_movimenti>"


class ConfermaMancante(RuntimeError):
    """`marca saldo -> carta` cancella una riga di transactions: serve la conferma esplicita."""


def fonti_carta_paypal() -> tuple[str, ...]:
    """Institutions from env `FONTI_CARTA_PAYPAL` (comma separated); empty if not set."""
    grezzo = os.environ.get("FONTI_CARTA_PAYPAL", "")
    return tuple(f.strip() for f in grezzo.split(",") if f.strip())


def fonti_dai_conti(cur, dialect: str) -> tuple[str, ...]:
    """Every institution with a stored EB account, except the PayPal ones (the default)."""
    ph = _placeholder(dialect)
    cur.execute("SELECT DISTINCT institution FROM accounts "
                f"WHERE source = {ph} AND institution IS NOT NULL", (SOURCE,))
    return tuple(sorted(r[0] for r in cur.fetchall() if r[0] not in ISTITUTI_ANTICAMERA))


def _d(v: Any) -> Optional[date]:
    if v is None:
        return None
    return v if isinstance(v, date) and not isinstance(v, datetime) else date.fromisoformat(str(v)[:10])


def _adesso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


# --- lettura -------------------------------------------------------------------------

def _carica_movimenti(cur) -> list[MovimentoPayPal]:
    cur.execute("SELECT id, raw_ref, date, amount, currency, stato, gemella_tx_id, metodo "
                "FROM paypal_movimenti")
    return [MovimentoPayPal(id=int(r[0]), raw_ref=r[1], data=_d(r[2]), importo=float(r[3]),
                            valuta=r[4], stato=r[5],
                            gemella_tx_id=int(r[6]) if r[6] is not None else None, metodo=r[7])
            for r in cur.fetchall()]


def _in_clause(ph: str, n: int) -> str:
    return "(" + ", ".join([ph] * n) + ")"


def carica_righe_banca(cur, dialect: str, fonti: Sequence[str], da: date, a: date) -> list[RigaBanca]:
    """Righe di transactions dei conti EB delle `fonti` nel periodo [da, a] (candidate)."""
    ph = _placeholder(dialect)
    cur.execute(
        "SELECT t.id, a.institution, t.date, t.amount, t.currency, t.counterparty, t.description "
        "FROM transactions t JOIN accounts a ON a.id = t.account_id "
        f"WHERE a.source = '{SOURCE}' AND a.institution IN {_in_clause(ph, len(fonti))} "
        f"AND t.date >= {ph} AND t.date <= {ph}",
        (*fonti, da.isoformat(), a.isoformat()),
    )
    return [RigaBanca(id=int(r[0]), istituto=r[1], data=_d(r[2]), importo=float(r[3]),
                      valuta=r[4], testo=" ".join(x for x in (r[5], r[6]) if x))
            for r in cur.fetchall()]


def _freschezza_per_conto(cur, dialect: str, fonti: Sequence[str]) -> dict[int, tuple[str, date, bool]]:
    """{account_id: (istituto, freschezza, porta_gemelle)} dei conti EB delle `fonti`.

    freschezza = massimo fra `accounts.ultimo_fetch` (migr. 012), data dei saldi e data dei
    movimenti del conto; porta_gemelle = il conto ha almeno una riga «PAYPAL» in transactions.
    """
    ph = _placeholder(dialect)
    filtro = f"a.source = '{SOURCE}' AND a.institution IN {_in_clause(ph, len(fonti))}"
    conti: dict[int, list] = {}
    cur.execute(f"SELECT a.id, a.institution, a.ultimo_fetch FROM accounts a WHERE {filtro}",
                tuple(fonti))
    for acc, ist, uf in cur.fetchall():
        conti[int(acc)] = [ist, _d(uf), False]
    for q in ("SELECT b.account_id, max(b.as_of_date) FROM balances b "
              f"JOIN accounts a ON a.id = b.account_id WHERE {filtro} GROUP BY b.account_id",
              "SELECT t.account_id, max(t.date) FROM transactions t "
              f"JOIN accounts a ON a.id = t.account_id WHERE {filtro} GROUP BY t.account_id"):
        cur.execute(q, tuple(fonti))
        for acc, giorno in cur.fetchall():
            g, c = _d(giorno), conti[int(acc)]
            if g is not None and (c[1] is None or g > c[1]):
                c[1] = g
    cur.execute(
        "SELECT DISTINCT t.account_id FROM transactions t JOIN accounts a ON a.id = t.account_id "
        f"WHERE {filtro} AND upper(coalesce(t.counterparty, '') || ' ' || "
        f"coalesce(t.description, '')) LIKE {ph}", (*fonti, f"%{TESTO_GEMELLA}%"))
    for (acc,) in cur.fetchall():
        conti[int(acc)][2] = True
    # un conto chiuso non avra' mai altri movimenti: aspettarlo fermerebbe la maturazione per sempre
    chiusi = closed_accounts(cur)
    return {acc: (c[0], c[1], c[2]) for acc, c in conti.items()
            if c[1] is not None and acc not in chiusi}


def freschezza_fonti(cur, dialect: str, fonti: Sequence[str]) -> dict[str, date]:
    """Per istituto: il giorno fino a cui la banca risulta aggiornata (guardia di maturazione).

    - Se l'istituto ha conti che PORTANO gemelle PayPal (almeno una riga «PAYPAL», cioè il conto
      della carta collegata): conta il MENO aggiornato di quei conti. Così un conto carta saltato
      dall'ingest blocca la maturazione anche se un altro sottoconto della stessa banca è fresco
      (un conto carta saltato non deve passare inosservato).
    - Altrimenti: il più aggiornato dei suoi conti (regola per banca). Un sottoconto dormiente
      senza righe «PAYPAL» (per esempio una valuta non usata da anni) non blocca nulla.
    Freschezza di un conto = massimo fra `accounts.ultimo_fetch`, data dei saldi e dei movimenti
    (la data dei saldi Revolut è quella dell'ultimo movimento, non del fetch).

    """
    per_ist: dict[str, list[tuple[date, bool]]] = {}
    for ist, giorno, gemelle in _freschezza_per_conto(cur, dialect, fonti).values():
        per_ist.setdefault(ist, []).append((giorno, gemelle))
    out: dict[str, date] = {}
    for ist, conti in per_ist.items():
        carta = [g for g, gem in conti if gem]
        out[ist] = min(carta) if carta else max(g for g, _ in conti)
    return out


def _saldi(cur) -> dict[str, list[tuple[date, float]]]:
    """Per valuta, i saldi PayPal letti: (giorno, saldo) in ordine di data."""
    cur.execute("SELECT upper(b.currency), b.as_of_date, b.balance FROM balances b "
                "JOIN accounts a ON a.id = b.account_id "
                f"WHERE a.source = '{SOURCE}' AND a.institution = '{INSTITUTION_PAYPAL}' "
                "ORDER BY b.as_of_date")
    saldi: dict[str, list[tuple[date, float]]] = {}
    for val, giorno, importo in cur.fetchall():
        saldi.setdefault(val, []).append((_d(giorno), float(importo)))
    return saldi


# --- scrittura -----------------------------------------------------------------------

def _promuovi(cur, dialect: str, mov_id: int, gemella_tx_id: Optional[int] = None) -> int:
    """INSERT in transactions della riga dell'anticamera (formato EB), ritorna l'id.

    Con una gemella (pagamento misto) l'importo è solo la parte uscita dal saldo.
    Idempotente: ON CONFLICT (raw_ref) DO NOTHING, poi si rilegge l'id per raw_ref.
    """
    ph = _placeholder(dialect)
    cur.execute("SELECT account_id, date, amount, currency, counterparty, description, "
                f"bank_transaction_code, raw_ref FROM paypal_movimenti WHERE id = {ph}", (mov_id,))
    acc, d, amount, valuta, cp, desc, btc, raw_ref = cur.fetchone()
    if gemella_tx_id is not None:
        amount = quota_saldo(float(amount), _importo_gemella(cur, dialect, gemella_tx_id,
                                                             float(amount), valuta))
    if (btc or "").rsplit("/", 1)[-1] == CAMBIO_PAYPAL:
        btc = CATEGORIA_CAMBIO
    riga = TransactionRow(account_key="", date=_d(d), amount=Decimal(str(amount)), currency=valuta,
                          amount_base=Decimal(str(amount)) if valuta.upper() == EUR else None,
                          fx_rate=Decimal("1.0") if valuta.upper() == EUR else None,
                          counterparty=cp, description=desc, category=btc, raw_ref=raw_ref)
    base, fx = _resolve_base(cur, dialect, riga)
    cur.execute(
        "INSERT INTO transactions (account_id, date, amount, currency, amount_base, fx_rate, "
        "counterparty, description, category, is_recurring, raw_ref, base_currency) "
        f"VALUES ({', '.join([ph] * 12)}) ON CONFLICT (raw_ref) DO NOTHING",
        (acc, riga.date.isoformat(), riga.amount, valuta, base, fx, cp, desc, btc, False,
         raw_ref, BASE_CURRENCY),
    )
    cur.execute(f"SELECT id FROM transactions WHERE raw_ref = {ph}", (raw_ref,))
    return int(cur.fetchone()[0])


def _importo_gemella(cur, dialect: str, tx_id: int, importo: float, valuta: str) -> float:
    """L'importo della riga bancaria di un pagamento misto: stessa valuta, stesso verso, meno."""
    cur.execute("SELECT t.amount, t.currency, a.institution FROM transactions t "
                f"JOIN accounts a ON a.id = t.account_id WHERE t.id = {_placeholder(dialect)}",
                (tx_id,))
    r = cur.fetchone()
    if r is None:
        raise LookupError(f"nessuna riga in transactions con id {tx_id}")
    parte = float(r[0])
    if r[2] == INSTITUTION_PAYPAL or r[1].upper() != valuta.upper() \
            or parte * importo <= 0 or abs(parte) >= abs(importo):
        raise ValueError(f"la riga {tx_id} non può essere la parte in banca di questo movimento: "
                         "serve un altro conto, la stessa valuta e un importo più piccolo")
    return parte


def _applica(cur, dialect: str, e: Esito, adesso: str) -> str:
    """Scrive un esito; ritorna l'evento ('carta'|'saldo'|'ambigua'|'tardiva'|'')."""
    ph = _placeholder(dialect)
    if e.stato == CARTA:
        cur.execute(
            f"UPDATE paypal_movimenti SET stato = '{CARTA}', metodo = {ph}, gemella_tx_id = {ph}, "
            f"valutata_il = {ph}, segnalazione = NULL, segnalazione_tx_id = NULL "
            f"WHERE id = {ph} AND stato = '{IN_ATTESA}'",
            (e.metodo, e.gemella_tx_id, adesso, e.id))
        return CARTA
    if e.stato == SALDO and e.segnalazione == SEGNALAZIONE_TARDIVA:
        cur.execute(f"SELECT segnalazione_tx_id FROM paypal_movimenti WHERE id = {ph}", (e.id,))
        gia = cur.fetchone()[0]
        cur.execute(
            f"UPDATE paypal_movimenti SET segnalazione = {ph}, segnalazione_tx_id = {ph} "
            f"WHERE id = {ph} AND stato = '{SALDO}'",
            (SEGNALAZIONE_TARDIVA, e.segnalazione_tx_id, e.id))
        if gia != e.segnalazione_tx_id:
            logger.warning(
                "GEMELLA TARDIVA: %s è già promossa come spesa/entrata dal saldo, ma ora ha una "
                "gemella bancaria esatta (transactions.id=%s). Riga lasciata intatta; se è un "
                "acquisto con carta: python -m connectors.enablebanking.paypal marca %s carta",
                e.raw_ref, e.segnalazione_tx_id, e.raw_ref)
        return "tardiva"
    if e.stato == SALDO:
        tx_id = _promuovi(cur, dialect, e.id, e.gemella_tx_id)
        cur.execute(
            f"UPDATE paypal_movimenti SET stato = '{SALDO}', metodo = {ph}, gemella_tx_id = {ph}, "
            f"promossa_tx_id = {ph}, "
            f"valutata_il = {ph}, segnalazione = NULL, segnalazione_tx_id = NULL "
            f"WHERE id = {ph} AND stato = '{IN_ATTESA}'",
            (e.metodo, e.gemella_tx_id, tx_id, adesso, e.id))
        return SALDO
    # in_attesa: aggiorna solo la segnalazione (ambigua o nessuna)
    cur.execute(f"UPDATE paypal_movimenti SET segnalazione = {ph} "
                f"WHERE id = {ph} AND stato = '{IN_ATTESA}'", (e.segnalazione, e.id))
    if e.segnalazione:
        logger.warning("PayPal %s: %s, resta in attesa (marca a mano).", e.raw_ref,
                       f"{e.n_candidate_cambio} candidate per cambio" if e.n_candidate_cambio
                       else "forse pagato in parte dal saldo e in parte con carta")
        return "ambigua"
    return ""


def _categoria_dei_cambi(cur, dialect: str) -> None:
    """I cambi promossi prima che `_promuovi` li riconoscesse: denaro proprio, non un'entrata."""
    ph = _placeholder(dialect)
    cur.execute(f"UPDATE transactions SET category = {ph} WHERE category <> {ph} AND id IN "
                "(SELECT promossa_tx_id FROM paypal_movimenti WHERE promossa_tx_id IS NOT NULL "
                f"AND bank_transaction_code LIKE {ph})",
                (CATEGORIA_CAMBIO, CATEGORIA_CAMBIO, f"%/{CAMBIO_PAYPAL}"))


def valuta(conn, dialect: str, *, oggi: date, fonti: Optional[Sequence[str]] = None,
           **kw) -> tuple[list[MovimentoPayPal], list[Esito]]:
    """Solo lettura + abbinamento puro: (movimenti dell'anticamera, esiti). Nessuna scrittura."""
    kw = {**parametri_da_env(), **kw}          # l'argomento esplicito vince sull'env
    cur = conn.cursor()
    fonti = tuple(fonti or fonti_carta_paypal() or fonti_dai_conti(cur, dialect))
    movimenti = _carica_movimenti(cur)
    if not movimenti or not fonti:             # no bank to look at: nothing matures
        return movimenti, []
    da = min(m.data for m in movimenti)
    a = max(m.data for m in movimenti) + timedelta(
        days=int(kw.get("finestra_giorni", FINESTRA_GIORNI)))
    righe = carica_righe_banca(cur, dialect, fonti, da, a)
    fresche = freschezza_fonti(cur, dialect, fonti)
    conv = Convertitore.da_db(conn, EUR)
    esiti = abbina(movimenti, righe, oggi=oggi, fonti=fonti, freschezza=fresche,
                   saldi=_saldi(cur),
                   a_eur=lambda importo, val, d: conv.converti(importo, val, d), **kw)
    return movimenti, esiti


def passo(conn, dialect: str, *, oggi: Optional[date] = None,
          fonti: Optional[Sequence[str]] = None, **kw) -> dict[str, int]:
    """Rivaluta le righe in attesa, promuove i `saldo`; ritorna i conteggi per stato."""
    oggi = oggi or clock.today()
    _movimenti, esiti = valuta(conn, dialect, oggi=oggi, fonti=fonti, **kw)
    cur = conn.cursor()
    adesso = _adesso()
    eventi = {CARTA: 0, SALDO: 0, "ambigua": 0, "tardiva": 0}
    for e in esiti:
        ev = _applica(cur, dialect, e, adesso)
        if ev:
            eventi[ev] += 1
    _categoria_dei_cambi(cur, dialect)
    conn.commit()
    cur.execute("SELECT stato, count(*) FROM paypal_movimenti GROUP BY stato")
    per_stato = {s: int(n) for s, n in cur.fetchall()}
    return {
        CARTA: per_stato.get(CARTA, 0), SALDO: per_stato.get(SALDO, 0),
        IN_ATTESA: per_stato.get(IN_ATTESA, 0),
        "promossi": eventi[SALDO], "nuove_carta": eventi[CARTA],
        "ambigue": eventi["ambigua"], "gemelle_tardive": eventi["tardiva"],
    }


def _correggi_importo(cur, dialect: str, tx_id: int, mov_id: int,
                      gemella_tx_id: Optional[int]) -> None:
    """Porta una riga già promossa alla parte uscita dal saldo (senza gemella: all'importo
    intero); categorie e testi restano."""
    ph = _placeholder(dialect)
    cur.execute(f"SELECT amount, currency FROM paypal_movimenti WHERE id = {ph}", (mov_id,))
    intero, valuta = cur.fetchone()
    parte = None if gemella_tx_id is None else _importo_gemella(cur, dialect, gemella_tx_id,
                                                                float(intero), valuta)
    nuovo = quota_saldo(float(intero), parte)
    cur.execute(f"SELECT amount, amount_base FROM transactions WHERE id = {ph}", (tx_id,))
    vecchio, base = cur.fetchone()
    base = None if base is None else round(float(base) * nuovo / float(vecchio), 4)
    cur.execute(f"UPDATE transactions SET amount = {ph}, amount_base = {ph} WHERE id = {ph}",
                (Decimal(str(nuovo)), None if base is None else Decimal(str(base)), tx_id))
    logger.info("PayPal: transactions.id=%s da %s a %s.", tx_id, vecchio, nuovo)


def marca(conn, dialect: str, raw_ref: str, nuovo: str, *, conferma: bool,
          gemella_tx_id: Optional[int] = None) -> dict[str, Any]:
    """Correzione manuale dello stato di una riga dell'anticamera.

    saldo -> carta: cancella la riga promossa da transactions (backup nel log, conferma
    obbligatoria). carta|in_attesa -> saldo: la promuove. in_attesa -> carta: la chiude.
    -> saldo con una gemella: pagamento misto, in transactions resta solo la parte uscita dal
    saldo; vale anche per una riga già `saldo` (l'importo si corregge, conferma obbligatoria).
    Su una riga mista, `saldo` senza gemella riporta l'importo intero (stessa conferma).
    """
    if nuovo not in (CARTA, SALDO):
        raise ValueError(f"stato non ammesso: {nuovo!r} (carta|saldo)")
    ph = _placeholder(dialect)
    cur = conn.cursor()
    cur.execute(f"SELECT id, stato, promossa_tx_id, gemella_tx_id FROM paypal_movimenti WHERE raw_ref = {ph}",
                (raw_ref,))
    r = cur.fetchone()
    if r is None:
        raise LookupError(f"raw_ref non trovato nell'anticamera PayPal: {raw_ref}")
    mov_id, stato, promossa = int(r[0]), r[1], r[2]
    era_mista = stato == SALDO and r[3] is not None
    adesso = _adesso()
    esito: dict[str, Any] = {"raw_ref": raw_ref, "da": stato, "a": nuovo, "cancellata": None}
    if stato == nuovo and (nuovo == CARTA or (gemella_tx_id is None and not era_mista)):
        return esito
    if nuovo == SALDO and gemella_tx_id is not None:
        cur.execute(f"SELECT count(*) FROM paypal_movimenti WHERE gemella_tx_id = {ph} "
                    f"AND id <> {ph}", (gemella_tx_id, mov_id))
        if cur.fetchone()[0]:
            raise ValueError(f"la riga {gemella_tx_id} è già la gemella di un altro movimento")
    if nuovo == CARTA:
        if promossa is not None:
            if not conferma:
                raise ConfermaMancante(
                    f"{raw_ref} è in transactions (id {promossa}): passare a «carta» la CANCELLA. "
                    "Rilancia con --si per confermare.")
            cur.execute(f"SELECT * FROM transactions WHERE id = {ph}", (promossa,))
            colonne = [c[0] for c in cur.description]
            riga = cur.fetchone()
            backup = {k: (str(v) if v is not None else None) for k, v in zip(colonne, riga)}
            # Privacy: controparte e descrizione non vanno nel log; restano in paypal_movimenti, da
            # cui `marca ... saldo` ricrea la riga identica (le categorie sì: sono nel backup)
            per_log = {k: (OMESSO_NEL_LOG if k in CAMPI_PERSONALI and v is not None else v)
                       for k, v in backup.items()}
            logger.info("BACKUP %s", json.dumps(per_log, ensure_ascii=False, sort_keys=True))
            cur.execute(f"UPDATE paypal_movimenti SET promossa_tx_id = NULL WHERE id = {ph}",
                        (mov_id,))
            cur.execute(f"DELETE FROM transactions WHERE id = {ph}", (promossa,))
            esito["cancellata"] = backup
        cur.execute(
            f"UPDATE paypal_movimenti SET stato = '{CARTA}', metodo = '{METODO_MANUALE}', "
            f"gemella_tx_id = {ph}, valutata_il = {ph}, segnalazione = NULL, "
            f"segnalazione_tx_id = NULL WHERE id = {ph}",
            (gemella_tx_id, adesso, mov_id))
    else:
        if promossa is not None and not conferma:
            raise ConfermaMancante(
                f"{raw_ref} è in transactions (id {promossa}): il suo importo CAMBIA. "
                "Rilancia con --si per confermare.")
        tx_id = _promuovi(cur, dialect, mov_id, gemella_tx_id)
        if promossa is not None:
            _correggi_importo(cur, dialect, tx_id, mov_id, gemella_tx_id)
        cur.execute(
            f"UPDATE paypal_movimenti SET stato = '{SALDO}', metodo = '{METODO_MANUALE}', "
            f"gemella_tx_id = {ph}, promossa_tx_id = {ph}, valutata_il = {ph}, "
            f"segnalazione = NULL, segnalazione_tx_id = NULL WHERE id = {ph}",
            (gemella_tx_id, tx_id, adesso, mov_id))
        esito["promossa_tx_id"] = tx_id
    conn.commit()
    logger.info("PayPal %s: %s -> %s (manuale).", raw_ref, stato, nuovo)
    return esito


def _leggi_json(path: Path | str) -> Any:
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def importa(conn, dialect: str, details: Path | str, balances: Path | str,
            transactions: Path | str, *, data_fetch: date) -> dict[str, int]:
    """Storico iniziale da JSON già salvati: stesso percorso del fetch, 0 chiamate.

    `transactions` può essere la lista grezza o {"transactions": [...]}. I movimenti PayPal
    finiscono nell'anticamera (`in_attesa`); il passo successivo li abbina.
    """
    tx = _leggi_json(transactions)
    tx_payload = tx if isinstance(tx, dict) else {"transactions": tx}
    conto = normalize_conto(_leggi_json(details), _leggi_json(balances), tx_payload, data_fetch)
    if conto is None:
        raise ValueError("details senza identification_hash: niente da importare")
    if not any(a.institution == INSTITUTION_PAYPAL for a in conto.accounts):
        raise ValueError("il conto dei file non è un conto PayPal")
    data = NormalizedData(fetch_date=data_fetch)
    aggiungi_conto(data, conto)
    return write_normalized(conn, data, dialect=dialect)


# --- CLI ---------------------------------------------------------------------------------

def _connetti():
    from .config import load_postgres_config
    from .run import _load_dotenv
    import psycopg

    _load_dotenv()
    return psycopg.connect(load_postgres_config().dsn())


def main(argv: Optional[list[str]] = None) -> int:
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    p = argparse.ArgumentParser(prog="python -m connectors.enablebanking.paypal",
                                description="PayPal: passo dell'ingest, correzione, storico.")
    sub = p.add_subparsers(dest="cmd")
    sub.add_parser("passo", help="abbina e promuove (default)")
    m = sub.add_parser("marca", help="correzione manuale: carta|saldo")
    m.add_argument("raw_ref")
    m.add_argument("stato", choices=(CARTA, SALDO))
    m.add_argument("--gemella", type=int, default=None, help="transactions.id della riga bancaria; con `saldo`, pagamento misto")
    m.add_argument("--si", action="store_true", help="conferma la cancellazione (saldo->carta) o la correzione (misto)")
    i = sub.add_parser("importa", help="storico iniziale da JSON già salvati (0 chiamate)")
    for nome in ("details", "balances", "transactions"):
        i.add_argument(f"--{nome}", required=True)
    i.add_argument("--data-fetch", required=True, dest="data_fetch",
                   help="giorno in cui i JSON sono stati scaricati (data dei saldi)")
    args = p.parse_args(argv)

    try:
        conn = _connetti()
    except Exception as exc:  # config/connessione: fail pulito
        logger.error("Connessione a Postgres fallita: %s", exc)
        return 2
    try:
        with conn:
            if args.cmd == "marca":
                esito = marca(conn, DIALECT_POSTGRES, args.raw_ref, args.stato,
                              conferma=args.si, gemella_tx_id=args.gemella)
                print(json.dumps({k: v for k, v in esito.items() if k != "cancellata"},
                                 default=str))
                return 0
            if args.cmd == "importa":
                counts = importa(conn, DIALECT_POSTGRES, args.details, args.balances,
                                 args.transactions, data_fetch=date.fromisoformat(args.data_fetch))
                logger.info("Storico PayPal importato: %s", counts)
                return 0
            r = passo(conn, DIALECT_POSTGRES)
            logger.info(
                "PayPal: carta=%(carta)d saldo=%(saldo)d in_attesa=%(in_attesa)d "
                "(oggi: promossi=%(promossi)d, nuove carta=%(nuove_carta)d, "
                "ambigue=%(ambigue)d, gemelle tardive=%(gemelle_tardive)d)", r)
            return 0
    except (ConfermaMancante, LookupError, ValueError) as exc:
        logger.error("%s", exc)
        return 1
    except Exception as exc:  # SQL/tabella mancante (migrazione 012 non applicata?)
        logger.error("Passo PayPal fallito: %s", exc)
        return 4


if __name__ == "__main__":
    sys.exit(main())
