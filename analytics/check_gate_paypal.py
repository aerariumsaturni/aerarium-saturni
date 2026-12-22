"""CANCELLO DI RICONCILIAZIONE DEL SALDO PAYPAL: i movimenti spiegano il saldo?

PERCHÉ ESISTE. L'abbinamento PayPal↔banca (analytics/paypal_abbinamento.py) è statistico: un
acquisto con carta maturato per errore come spesa «dal saldo» sarebbe una spesa DOPPIA, e
nessun lettore se ne accorgerebbe. Il saldo PayPal invece lo dichiara PayPal: è un dato
indipendente. Gli acquisti pagati con carta non toccano il saldo, quindi
deve valere, per ogni valuta, al giorno d dell'ultimo saldo:

    scarto_solo_saldo(d) = saldo_EB(d) - (apertura + Σ righe `saldo` con data <= d)
    scarto(d)            = scarto_solo_saldo(d) - Σ S
        con S = il sottoinsieme delle righe `in_attesa` con d0 < data <= d che meglio spiega lo
        scarto (le righe in attesa non sono ancora decise: ognuna può aver toccato il saldo
        oppure no). PASS se |scarto(d)| <= soglia.

Rifinitura successiva: prima
le righe in attesa entravano TUTTE, e un acquisto con carta in attesa (2-7 giorni) faceva fallire
il cancello più volte al mese. Ora si giudica se ESISTE un'ipotesi coerente; il numero di righe
ipotizzate «dal saldo» si stampa sempre. Ricerca esaustiva limitata a MAX_IN_ATTESA righe
(2^16 combinazioni); oltre, FAIL esplicito. Le righe in attesa datate <= d0 non entrano nella
ricerca: compaiono sia nell'apertura sia nei movimenti e si elidono.

APERTURA. d0 = primo saldo registrato del sottoconto (giorno del deploy). Si registra UNA volta
in `paypal_apertura` (valuta, d0, saldo_d0, importo, calcolata_il) e si stampa sempre: assorbe
il saldo precedente al primo movimento visibile e lo scarto storico non spiegato
(dichiarata, non nascosta). Lo storico prima di d0 NON è riconciliato: errori di classificazione
sulle righe datate <= d0 (incluse quelle in attesa al deploy) finiscono nell'apertura e il
cancello non li vede. `d0` e `saldo_d0` sono congelati, ma
l'apertura usata nel calcolo è `saldo_d0 - Σ righe saldo <= d0` con gli stati CORRENTI (scelta
fissata): una riga in attesa a d0 decisa dopo non lascia uno scarto permanente.

ESITO: FAIL (exit 1) se nessun sottoinsieme porta |scarto| entro max(1 unità, 0,5% del saldo)
(ASSUNZIONE da calibrare nei primi 30 giorni), se le righe in attesa da
ipotizzare sono troppe, o se restano righe `in_attesa` segnalate `ambigua` oltre la finestra di
maturazione. Per valuta, nessuna conversione.

    python -m analytics.check_gate_paypal [--oggi AAAA-MM-GG]
"""

from __future__ import annotations

import argparse
import os
import sys
from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional

from analytics.paypal_abbinamento import (
    MATURAZIONE_GIORNI,
    SEGNALAZIONE_AMBIGUA,
    parametri_da_env,
)
from core import clock, jobs

DIALECT_POSTGRES = "postgres"
DIALECT_SQLITE = "sqlite"
DIALECT_MAIN = DIALECT_POSTGRES

ISTITUTO = "PayPal"
SOGLIA_ASSOLUTA = 1.0       # 1 unità della valuta
SOGLIA_RELATIVA = 0.005     # 0,5% del saldo
N_TARDIVE = 5               # ultime gemelle tardive stampate
MAX_IN_ATTESA = 16          # righe in attesa ipotizzabili (2^16 combinazioni)


def _ph(dialect: str) -> str:
    return "%s" if dialect == DIALECT_POSTGRES else "?"


def _d(x: Any) -> date:
    return x if isinstance(x, date) and not isinstance(x, datetime) else date.fromisoformat(str(x)[:10])


def _sottoconti(cur) -> dict[str, list[int]]:
    cur.execute("SELECT id, currency FROM accounts WHERE institution = 'PayPal' "
                "AND source = 'enablebanking' ORDER BY id")
    out: dict[str, list[int]] = {}
    for acc_id, valuta in cur.fetchall():
        out.setdefault((valuta or "").upper(), []).append(int(acc_id))
    return out


def _valuta_una(conn, dialect: str, valuta: str, acc_id: int, oggi: date,
                maturazione_giorni: int) -> Optional[dict]:
    ph = _ph(dialect)
    cur = conn.cursor()
    cur.execute(f"SELECT as_of_date, balance FROM balances WHERE account_id = {ph} "
                "ORDER BY as_of_date", (acc_id,))
    saldi = [(_d(d), float(b)) for d, b in cur.fetchall()]
    saldi = [s for s in saldi if s[0] <= oggi]
    if not saldi:
        return None
    cur.execute(f"SELECT date, amount, stato, segnalazione, raw_ref, segnalazione_tx_id "
                f"FROM paypal_movimenti WHERE account_id = {ph}", (acc_id,))
    movs = [(_d(d), float(a), s, seg, ref, tx) for d, a, s, seg, ref, tx in cur.fetchall()]

    def movimenti_saldo(fino: date) -> float:
        return sum(a for d, a, s, *_ in movs if d <= fino and s == "saldo")

    cur.execute(f"SELECT d0, saldo_d0, importo FROM paypal_apertura WHERE valuta = {ph}",
                (valuta,))
    reg = cur.fetchone()
    if reg is None:
        d0, saldo_d0 = saldi[0]
        importo = saldo_d0 - movimenti_saldo(d0)
        cur.execute("INSERT INTO paypal_apertura (valuta, d0, saldo_d0, importo, calcolata_il) "
                    f"VALUES ({ph}, {ph}, {ph}, {ph}, {ph})",
                    (valuta, d0.isoformat(), saldo_d0, importo,
                     datetime.now(timezone.utc).replace(microsecond=0).isoformat()))
        conn.commit()
        appena_calcolata = True
    else:
        d0, saldo_d0, importo = _d(reg[0]), float(reg[1]), float(reg[2])
        appena_calcolata = False

    apertura = saldo_d0 - movimenti_saldo(d0)
    giorno, saldo = saldi[-1]
    scarto_solo_saldo = saldo - (apertura + movimenti_saldo(giorno))
    soglia = max(SOGLIA_ASSOLUTA, SOGLIA_RELATIVA * abs(saldo))
    in_attesa = [m[1] for m in movs if m[2] == "in_attesa" and d0 < m[0] <= giorno]
    troppe = len(in_attesa) > MAX_IN_ATTESA
    if troppe:
        scarto, n_ipotizzate = scarto_solo_saldo, 0
    else:
        scarto, n_ipotizzate = miglior_ipotesi(scarto_solo_saldo, in_attesa)
    limite = oggi - timedelta(days=maturazione_giorni)
    ambigue = [m for m in movs if m[2] == "in_attesa" and m[3] == SEGNALAZIONE_AMBIGUA
               and m[0] <= limite]
    tardive = sorted((m for m in movs if m[3] == "gemella_tardiva"), key=lambda m: m[0])
    per_stato = {"carta": 0, "saldo": 0, "in_attesa": 0}
    for m in movs:
        per_stato[m[2]] = per_stato.get(m[2], 0) + 1
    return {
        "valuta": valuta, "d0": d0, "saldo_d0": saldo_d0,
        "apertura": apertura, "apertura_registrata": importo,
        "apertura_appena_calcolata": appena_calcolata,
        "giorno": giorno, "saldo": saldo, "scarto": scarto,
        "scarto_solo_saldo": scarto_solo_saldo, "soglia": soglia,
        "n_in_attesa_considerate": len(in_attesa), "n_ipotizzate_saldo": n_ipotizzate,
        "troppe_in_attesa": troppe,
        "per_stato": per_stato, "ambigue_scadute": len(ambigue),
        "gemelle_tardive": [(m[4], m[5]) for m in tardive[-N_TARDIVE:]],
        "ok": (not troppe) and abs(scarto) <= soglia and not ambigue,
    }


def miglior_ipotesi(scarto: float, importi: list[float]) -> tuple[float, int]:
    """(scarto residuo minimo, numero di righe ipotizzate «dal saldo»).

    Ricerca esaustiva sui sottoinsiemi di `importi` (al centesimo): il residuo è
    `scarto - Σ sottoinsieme`; a parità di residuo vince il sottoinsieme più piccolo.
    """
    obiettivo = round(scarto * 100)
    somme: dict[int, int] = {0: 0}          # somma in centesimi -> minimo numero di righe
    for a in importi:
        c = round(a * 100)
        for somma, n in list(somme.items()):
            nuova = somma + c
            if nuova not in somme or somme[nuova] > n + 1:
                somme[nuova] = n + 1
    somma, n = min(somme.items(), key=lambda kv: (abs(obiettivo - kv[0]), kv[1]))
    return (obiettivo - somma) / 100, n


def evaluate(conn, dialect: str = DIALECT_POSTGRES, *, oggi: Optional[date] = None,
             maturazione_giorni: Optional[int] = None) -> list[dict]:
    """Un esito per valuta dei sottoconti PayPal con almeno un saldo."""
    oggi = oggi or clock.today()
    if maturazione_giorni is None:   # stessa maturazione del passo (env PAYPAL_MATURAZIONE_GIORNI)
        maturazione_giorni = parametri_da_env().get("maturazione_giorni", MATURAZIONE_GIORNI)
    esiti = []
    for valuta, conti in sorted(_sottoconti(conn.cursor()).items()):
        if len(conti) > 1:
            esiti.append({"valuta": valuta, "ok": False, "errore":
                          f"{len(conti)} sottoconti PayPal in {valuta}: caso non previsto "
                          "(il cancello assume un solo conto PayPal)"})
            continue
        e = _valuta_una(conn, dialect, valuta, conti[0], oggi, maturazione_giorni)
        if e is not None:
            esiti.append(e)
    return esiti


def format_report(e: dict) -> str:
    if "errore" in e:
        return f"[PayPal {e['valuta']}] FAIL: {e['errore']}"
    v = e["valuta"]
    righe = [
        f"[PayPal {v}] {'PASS' if e['ok'] else 'FAIL'}  saldo al {e['giorno']}: "
        f"{e['saldo']:.2f} {v}",
        f"  apertura ({e['d0']}, saldo {e['saldo_d0']:.2f}): {e['apertura']:.2f} {v} "
        f"(registrata {e['apertura_registrata']:.2f}"
        f"{', calcolata ora' if e['apertura_appena_calcolata'] else ''}) — storico prima di "
        f"{e['d0']} NON riconciliato",
        f"  scarto: {e['scarto']:+.2f} {v} (soglia {e['soglia']:.2f}; solo righe saldo "
        f"{e['scarto_solo_saldo']:+.2f}) — righe in attesa ipotizzate «dal saldo»: "
        f"{e['n_ipotizzate_saldo']} su {e['n_in_attesa_considerate']}",
        "  righe: " + ", ".join(f"{k}={n}" for k, n in sorted(e["per_stato"].items())),
    ]
    if e["troppe_in_attesa"]:
        righe.append(f"  ⚠ troppe righe in attesa ({e['n_in_attesa_considerate']} > "
                     f"{MAX_IN_ATTESA}): nessuna ipotesi provata. L'ingest gira? Le banche sono "
                     "aggiornate? (la guardia di maturazione trattiene le righe)")
    if e["ambigue_scadute"]:
        righe.append(f"  ⚠ {e['ambigue_scadute']} righe in attesa AMBIGUE oltre la finestra: "
                     "decidere con `python -m connectors.enablebanking.paypal marca`")
    if e["gemelle_tardive"]:
        righe.append("  gemelle tardive (righe saldo con una gemella bancaria arrivata dopo): "
                     + ", ".join(f"{ref}->tx {tx}" for ref, tx in e["gemelle_tardive"]))
    return "\n".join(righe)


def _connect_postgres():
    try:
        from dotenv import load_dotenv

        load_dotenv()
    except ImportError:
        pass
    import psycopg

    user = os.environ["POSTGRES_USER"]
    password = os.environ["POSTGRES_PASSWORD"]
    dbname = os.environ["POSTGRES_DB"]
    host = os.environ.get("POSTGRES_HOST", "localhost")
    port = os.environ.get("POSTGRES_PORT", "5432")
    return psycopg.connect(f"postgresql://{user}:{password}@{host}:{port}/{dbname}")


def main(argv: Optional[list[str]] = None) -> int:
    """Cancello PayPal; ogni esecuzione e' registrata in `job_runs` (job `gate-paypal`)."""
    return jobs.recorded("gate-paypal", lambda: _main(argv))


def _main(argv: Optional[list[str]] = None) -> int:
    p = argparse.ArgumentParser(prog="python -m analytics.check_gate_paypal",
                                description="Riconciliazione del saldo PayPal.")
    p.add_argument("--oggi", type=date.fromisoformat, default=None)
    args = p.parse_args(argv)
    conn = _connect_postgres()
    esiti = evaluate(conn, DIALECT_MAIN, oggi=args.oggi)
    if not esiti:
        print("Cancello PayPal: nessun conto PayPal con saldi (niente da riconciliare).")
        return 0
    for e in esiti:
        print(format_report(e))
    return 0 if all(e["ok"] for e in esiti) else 1


if __name__ == "__main__":
    sys.exit(main())
