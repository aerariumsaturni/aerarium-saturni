"""Data-layer di `GET /api/cassa` e `GET /api/spese` (UI v3).

Letture SOLO dei conti bancari (stesso perimetro di `get_liquidity`: le fonti di
`bank_movements.BANK_SOURCES`, IBKR escluso), classificazione con `analytics/bank_movements.py`,
conversione SOLO con `analytics/valuta.py` (base di riga, `valore_riga`),
aggregazioni pure in `analytics/spese.py`.

Parita' con `/api/liquidity` (provata dai test): per un mese pieno, inflow/outflow e
le spese per categoria TECNICA coincidono con il cash flow e le categorie di
`get_liquidity` sullo stesso periodo; saldi e totale coincidono sempre (sono lo
snapshot corrente, indipendente dal mese, come in `get_liquidity`).
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any, Optional

from analytics.bank_movements import (
    B_SPENDING,
    MANUAL_SOURCES,
    classify_bank_movement,
    sql_fonti_bancarie,
)
from analytics.categorie import (
    categoria_valida,
    colonne_categoria,
    sql_categoria_effettiva,
    sql_fonte_categoria,
)
from analytics.regole_categorie import (
    MovimentoSconosciuto,
    SenzaControparte,
    correggi_categoria,
)
from analytics.spese import (
    MESI_MEDIA,
    STALE_GIORNI,
    STALE_GIORNI_MANUALE,
    Movimento,
    categoria_spesa,
    conto_vecchio,
    corrisponde,
    curva_cumulata,
    curva_media,
    delta_pct,
    etichette_conti,
    freschezza,
    giorni_nel_mese,
    media_variabili,
    medie_categorie,
    mese_di,
    mesi_coperti,
    per_categoria,
    serie_saldi,
    sposta_mese,
    tipo_spesa,
    totali_mese,
    valida_mese,
)
from analytics.valuta import EUR, Convertitore
from api.language import UserError, category_names, text
from api.queries import _BANK_SQL_A, _f, _meta_valuta, _to_date
from connectors.enablebanking.closed import closed_accounts
from core import clock

GIORNI_STORICO = 90
_Q_MAX = 100


class CategoriaSconosciuta(LookupError):
    """La categoria richiesta non compare in nessuna spesa dello storico (-> 404)."""


def risolvi_mese(month: Optional[str], oggi: date) -> str:
    """Mese richiesto validato; omesso = mese corrente. Futuro = ValueError."""
    ym = mese_di(oggi) if month in (None, "") else month
    try:
        valida_mese(ym)
    except ValueError as exc:
        raise UserError(text("error.month_invalid", month=ym)) from exc
    if ym > mese_di(oggi):
        raise UserError(text("error.future_month", month=ym))
    return ym


def _limiti(ym: str, oggi: date) -> tuple[date, date, Optional[int]]:
    """(primo giorno, ultimo giorno mostrato, giorno corrente se il mese e' in corso)."""
    y, m = valida_mese(ym)
    primo = date(y, m, 1)
    fine = date(y, m, giorni_nel_mese(ym))
    if ym == mese_di(oggi):
        return primo, oggi, oggi.day
    return primo, fine, None


def _sql_movimenti(conn: Any) -> str:
    """SELECT dei movimenti bancari con la categoria EFFETTIVA e la sua fonte:
    la precedenza la decide SOLO analytics/categorie.py, qui nessuna scelta."""
    colonne = colonne_categoria(conn)
    return (
        "SELECT t.id, t.account_id, t.date, t.amount, t.currency, t.amount_base, "
        "       t.base_currency, t.counterparty, t.description, t.category, "
        f"      {sql_categoria_effettiva(colonne, 't')}, {sql_fonte_categoria(colonne, 't')} "
        "FROM transactions t JOIN accounts a ON a.id = t.account_id "
        f"WHERE {_BANK_SQL_A} "
    )


def _voce_movimento(tx_id: Any, d: date, acc_id: int, amt: float, valuta: str,
                    amt_val: Optional[float], cp: Optional[str], desc: Optional[str],
                    cat: Optional[str], categoria: str, fonte_cat: Optional[str], bucket: str,
                    tipo: Optional[str], etichette: dict[int, str],
                    banca: dict[int, Optional[str]]) -> dict[str, Any]:
    """Un movimento nel formato JSON di CASSA/SPESE (e della risposta di correzione)."""
    return {
        "id": int(tx_id),
        "date": d.isoformat(),
        "account_id": acc_id,
        "account": etichette.get(acc_id),
        "bank": banca.get(acc_id),
        "amount": amt,
        "currency": valuta,
        "amount_value": amt_val,       # in `currency` della risposta; None = non convertibile
        "counterparty": cp,
        "description": desc,
        "category": categoria,         # categoria effettiva o «Non categorizzato»
        "category_source": fonte_cat,  # manuale|regola|ai|None (chi l'ha decisa)
        "category_tech": cat,
        "bucket": bucket,              # spending|income|cash_deposit|internal|invested
        "tipo": tipo,                  # fissa|variabile (solo bucket spending)
    }


def _carica(conn: Any, ccy: str, ym: str, oggi: date) -> dict[str, Any]:
    """Legge conti, saldi e movimenti bancari utili al mese `ym` e li converte."""
    conv = Convertitore.da_db(conn, ccy)
    conv_eur = Convertitore.da_db(conn, EUR)   # segno sul registro EUR, come get_liquidity
    cur = conn.cursor()

    cur.execute(
        f"SELECT id, institution, currency, source FROM accounts WHERE {sql_fonti_bancarie(None)}")
    righe_conti = cur.fetchall()
    conti = [(int(r[0]), r[1], r[2]) for r in righe_conti]
    manuali = {int(r[0]) for r in righe_conti if r[3] in MANUAL_SOURCES}
    etichette = etichette_conti(conti)
    banca = {c[0]: c[1] for c in conti}

    cur.execute(
        "SELECT b.account_id, b.currency, b.balance, b.balance_base, b.base_currency, "
        "       b.as_of_date "
        "FROM balances b JOIN accounts a ON a.id = b.account_id "
        f"WHERE {_BANK_SQL_A}"
    )
    saldi: dict[int, tuple[date, str, float, Optional[float], str]] = {}
    saldi_prec: dict[int, tuple[date, str, float, Optional[float], str]] = {}   # il penultimo
    for acc_id, valuta, saldo, base, valuta_base, as_of in cur.fetchall():
        d = _to_date(as_of)
        prec = saldi.get(int(acc_id))
        if prec is None or d > prec[0]:
            saldi[int(acc_id)] = (d, valuta, float(saldo), _f(base), valuta_base)
            if prec is not None:
                saldi_prec[int(acc_id)] = prec
        elif int(acc_id) not in saldi_prec or d > saldi_prec[int(acc_id)][0]:
            saldi_prec[int(acc_id)] = (d, valuta, float(saldo), _f(base), valuta_base)

    # finestra: 6 mesi pieni prima di ym (medie) e 90 giorni di storico saldi; fino a
    # oggi (la ricostruzione dei saldi all'indietro usa anche i movimenti successivi)
    primo, fine, _g = _limiti(ym, oggi)
    da = min(date.fromisoformat(sposta_mese(ym, -MESI_MEDIA) + "-01"),
             fine - timedelta(days=GIORNI_STORICO))
    cur.execute(
        _sql_movimenti(conn)
        + f"AND t.date >= '{da.isoformat()}' ORDER BY t.date DESC, t.id DESC"
    )
    movs: list[Movimento] = []
    elenco: list[dict[str, Any]] = []       # movimenti del mese, tutti i bucket
    nativi: dict[int, list[tuple[date, float]]] = {}
    fx_incomplete: set[str] = set()
    data_rif: Optional[date] = None
    ultimo_mov: dict[int, date] = {}
    for (tx_id, acc_id, raw_d, amount, valuta, base, valuta_base, cp, desc, cat,
         cat_eff, fonte_cat) in cur.fetchall():
        d = _to_date(raw_d)
        acc_id = int(acc_id)
        amt = float(amount)
        nativi.setdefault(acc_id, []).append((d, amt))
        if acc_id not in ultimo_mov or d > ultimo_mov[acc_id]:
            ultimo_mov[acc_id] = d
        b = _f(base)
        amt_eur = conv_eur.valore_riga(amt, valuta, b, valuta_base, d) if b is not None else None
        amt_val = conv.valore_riga(amt, valuta, b, valuta_base, d) if b is not None else None
        bucket = classify_bank_movement(amt, cat, cp, desc, d)
        categoria = categoria_spesa(cat_eff)
        tipo = tipo_spesa(categoria, cp, desc) if bucket == B_SPENDING else None
        in_mese = primo <= d <= fine
        if amt_eur is None or amt_val is None:
            if in_mese:
                fx_incomplete.add(valuta)
        else:
            if in_mese:
                data_rif = d if data_rif is None else max(data_rif, d)
            movs.append(Movimento(
                data=d, importo=amt_val, bucket=bucket, categoria=categoria,
                categoria_tecnica=cat or "(non categorizzato)", tipo=tipo,
            ))
        if in_mese:
            elenco.append(_voce_movimento(
                tx_id, d, acc_id, amt, valuta, amt_val, cp, desc, cat, categoria, fonte_cat,
                bucket, tipo, etichette, banca))
    return {
        "conv": conv, "conti": conti, "manuali": manuali, "etichette": etichette, "banca": banca,
        "saldi": saldi, "saldi_prec": saldi_prec, "chiusi": closed_accounts(conn), "movs": movs, "elenco": elenco, "nativi": nativi,
        "ultimo_mov": ultimo_mov, "fx_incomplete": fx_incomplete, "data_rif": data_rif,
    }


def _righe_categorie(movs: list[Movimento], ym: str) -> tuple[list[dict[str, Any]], list[str]]:
    """Spese del mese per categoria (unione con le categorie della media), con delta."""
    mese = per_categoria(movs, ym)
    medie, usati = medie_categorie(movs, ym)
    fisse_cat: dict[str, float] = {}
    for m in movs:
        if m.mese == ym and m.spesa and m.tipo == "fissa":
            fisse_cat[m.categoria] = fisse_cat.get(m.categoria, 0.0) + m.spesa
    righe = []
    for cat in set(mese) | set(medie):
        amount = mese.get(cat, 0.0)
        avg = medie.get(cat) if usati else None
        righe.append({
            "category": cat,
            "amount": amount,
            "amount_fisse": fisse_cat.get(cat, 0.0),
            "avg": avg,
            "delta_pct": delta_pct(amount, avg),
            "sopra_media": avg is not None and amount > avg,
        })
    righe.sort(key=lambda r: (-r["amount"], -(r["avg"] or 0.0), r["category"]))
    return righe, usati


def get_cassa(conn: Any, ccy: str, month: Optional[str] = None, q: Optional[str] = None,
              oggi: Optional[date] = None) -> dict[str, Any]:
    """Home CASSA del mese: conti, readout, categorie, curve, movimenti (ricerca `q`)."""
    oggi = oggi or clock.today()
    ym = risolvi_mese(month, oggi)
    if q is not None and len(q) > _Q_MAX:
        raise UserError(text("error.search_too_long", max=_Q_MAX))
    dati = _carica(conn, ccy, ym, oggi)
    conv: Convertitore = dati["conv"]
    movs: list[Movimento] = dati["movs"]
    primo, fine, giorno = _limiti(ym, oggi)
    fx_incomplete: set[str] = dati["fx_incomplete"]
    data_rif = dati["data_rif"]

    # --- conti: snapshot corrente (come get_liquidity), freschezza per conto -----------
    accounts = []
    totale = 0.0
    for acc_id, banca, _valuta_conto in dati["conti"]:
        s = dati["saldi"].get(acc_id)
        if s is None:
            continue
        as_of, valuta, saldo, base, valuta_base = s
        val = conv.valore_riga(saldo, valuta, base, valuta_base, as_of) if base is not None else None
        if val is None:
            fx_incomplete.add(valuta)
        else:
            totale += val
            data_rif = as_of if data_rif is None else max(data_rif, as_of)
        ultima = freschezza([as_of, dati["ultimo_mov"].get(acc_id)])
        # fonte manuale (estratto scaricato a mano): «vecchio» solo oltre 35 giorni;
        # fonti automatiche: oltre 48 h
        manuale = acc_id in dati["manuali"]
        soglia = STALE_GIORNI_MANUALE if manuale else STALE_GIORNI
        accounts.append({
            "id": acc_id,
            "name": dati["etichette"][acc_id],
            "bank": banca,
            "currency": valuta,
            "balance": saldo,                 # nativo, in `currency` del conto
            "balance_value": val,             # nella valuta della risposta; None = non convertibile
            "balance_date": as_of.isoformat(),
            "updated": ultima.isoformat() if ultima else None,
            "manual": manuale,                # fonte manuale (MANUAL_SOURCES): niente 48 h
            "stale": conto_vecchio(ultima, oggi, soglia),
        })
    accounts.sort(key=lambda a: -(a["balance_value"] or 0.0))

    # --- storico liquidita' 90 giorni (ricostruito dai movimenti, nativo -> ccy) --------
    giorni = [fine - timedelta(days=k) for k in range(GIORNI_STORICO - 1, -1, -1)]
    storico = {d: 0.0 for d in giorni}
    storico_ok = {d: True for d in giorni}
    for acc in accounts:
        as_of, valuta, saldo, _b, _vb = dati["saldi"][acc["id"]]
        serie = serie_saldi(saldo, as_of, dati["nativi"].get(acc["id"], []), giorni)
        if acc["id"] in dati["chiusi"]:
            # Lo 0 di chiusura non ha un movimento: prima di quel giorno vale il saldo precedente.
            prima = dati["saldi_prec"].get(acc["id"])
            vecchia = (serie_saldi(prima[2], prima[0], dati["nativi"].get(acc["id"], []), giorni)
                       if prima else [0.0] * len(giorni))
            serie = [v if d < as_of else 0.0 for d, v in zip(giorni, vecchia)]
        acc["history"] = [round(v, 2) for v in serie]     # nativo, giorno per giorno
        for d, v in zip(giorni, serie):
            x = conv.converti(v, valuta, d)
            if x is None:
                storico_ok[d] = False
            else:
                storico[d] += x
    # un conto chiuso conta nello storico, ma non e' piu' un conto da mostrare
    accounts = [a for a in accounts if a["id"] not in dati["chiusi"]]
    liquidita_90g = [{"date": d.isoformat(), "value": storico[d] if storico_ok[d] else None}
                     for d in giorni]

    # --- readout del mese ------------------------------------------------------------
    tot = totali_mese(movs, ym)
    _medie, usati = medie_categorie(movs, ym)
    avg_var = media_variabili(movs, usati)
    n_giorni = giorni_nel_mese(ym)
    progresso = (giorno / n_giorni) if giorno is not None else 1.0
    c_mese = curva_cumulata(movs, ym, giorno)
    c_media = curva_media(movs, usati, n_giorni)
    giorno_rif = giorno or n_giorni
    categorie, _u = _righe_categorie(movs, ym)
    tecniche = per_categoria(movs, ym, tecnica=True)

    movimenti = [m for m in dati["elenco"]
                 if corrisponde(q, (m["description"], m["counterparty"],
                                    *category_names(m["category"])),
                                (m["amount"], m["amount_value"]))]

    return {
        "month": ym,
        "has_accounts": bool(dati["conti"]),     # False = no bank was ever connected
        "partial": giorno is not None,
        "day": giorno_rif,
        "days_in_month": n_giorni,
        "month_progress": progresso,
        "accounts": accounts,
        "total": totale,
        "n_accounts": len(accounts),
        "liquidity_90d": liquidita_90g,
        "spent": {"fisse": tot["fisse"], "variabili": tot["variabili"], "totale": tot["totale"]},
        "income": tot["entrate"],
        "variabili_vs_avg": {
            "amount": tot["variabili"],
            "avg": avg_var,
            "pct": (tot["variabili"] / avg_var) if avg_var else None,
            "avg_to_day": c_media[giorno_rif - 1] if c_media else None,
            "month_progress": progresso,
            "avg_months": usati,
        },
        "categories": categorie,
        "categories_tech": sorted(
            ({"category": k, "amount": v} for k, v in tecniche.items()),
            key=lambda r: -r["amount"]),
        "cumulative": {
            "month": c_mese,
            "avg": c_media,
            "avg_months": usati,
        },
        "movements": movimenti,
        "n_movements": len(dati["elenco"]),
        "q": q or None,
        "fx_incomplete": sorted(fx_incomplete),
        **_meta_valuta(conv, data_rif),
    }


def get_spese(conn: Any, ccy: str, month: Optional[str] = None,
              categoria: Optional[str] = None, oggi: Optional[date] = None) -> dict[str, Any]:
    """SPESE: categorie del mese con delta + dettaglio (6 mesi + movimenti) della `categoria`,
    o di tutte le spese del mese se `categoria` e' None."""
    oggi = oggi or clock.today()
    ym = risolvi_mese(month, oggi)
    if categoria is not None and (not categoria.strip() or len(categoria) > _Q_MAX):
        raise UserError(text("error.category_invalid"))
    dati = _carica(conn, ccy, ym, oggi)
    conv: Convertitore = dati["conv"]
    movs: list[Movimento] = dati["movs"]
    _primo, _fine, giorno = _limiti(ym, oggi)
    tot = totali_mese(movs, ym)
    categorie, usati = _righe_categorie(movs, ym)

    mesi6 = [sposta_mese(ym, -k) for k in range(MESI_MEDIA - 1, -1, -1)]
    coperti = set(mesi_coperti(movs, mesi6))
    if categoria is None:
        # Nessuna categoria scelta: dettaglio di TUTTE le spese del mese (stessa forma,
        # category = None), media = media dei totali sui mesi della media delle categorie.
        elenco = [m for m in dati["elenco"] if m["bucket"] == B_SPENDING]
        avg = (sum(totali_mese(movs, m)["totale"] for m in usati) / len(usati)) if usati else None
        dettaglio = {
            "category": None,
            "amount": tot["totale"],
            "avg": avg,
            "delta_pct": delta_pct(tot["totale"], avg),
            "months": [{
                "month": m,
                "amount": totali_mese(movs, m)["totale"] if m in coperti else None,
                "partial": m == ym and giorno is not None,
            } for m in mesi6],
            "movements": elenco,
            "n_movements": len(elenco),
        }
    else:
        note = {m.categoria for m in movs if m.spesa}
        if categoria not in note and categoria not in {r["category"] for r in categorie}:
            raise CategoriaSconosciuta(categoria)
        riga = next((r for r in categorie if r["category"] == categoria), None)
        barre = [{
            "month": m,
            "amount": per_categoria(movs, m).get(categoria, 0.0) if m in coperti else None,
            "partial": m == ym and giorno is not None,
        } for m in mesi6]
        elenco = [m for m in dati["elenco"]
                  if m["bucket"] == B_SPENDING and m["category"] == categoria]
        dettaglio = {
            "category": categoria,
            "amount": riga["amount"] if riga else 0.0,
            "avg": riga["avg"] if riga else None,
            "delta_pct": riga["delta_pct"] if riga else None,
            "months": barre,
            "movements": elenco,
            "n_movements": len(elenco),
        }

    return {
        "month": ym,
        "has_accounts": bool(dati["conti"]),     # False = no bank was ever connected
        "partial": giorno is not None,
        "spent": {"fisse": tot["fisse"], "variabili": tot["variabili"], "totale": tot["totale"]},
        "categories": categorie,
        "avg_months": usati,
        "detail": dettaglio,
        "fx_incomplete": sorted(dati["fx_incomplete"]),
        **_meta_valuta(conv, dati["data_rif"]),
    }


# --- correzione manuale della categoria (primo endpoint di scrittura) -------------

class MovimentoNonTrovato(LookupError):
    """Nessun movimento BANCARIO con quell'id (-> 404). IBKR e' fuori perimetro."""


def get_movimento(conn: Any, ccy: str, tx_id: int) -> dict[str, Any]:
    """Un movimento bancario nel formato di CASSA/SPESE (categoria effettiva + fonte)."""
    conv = Convertitore.da_db(conn, ccy)
    cur = conn.cursor()
    cur.execute(f"SELECT id, institution, currency FROM accounts WHERE {sql_fonti_bancarie(None)}")
    conti = [(int(r[0]), r[1], r[2]) for r in cur.fetchall()]
    etichette = etichette_conti(conti)
    banca = {c[0]: c[1] for c in conti}
    cur.execute(_sql_movimenti(conn) + f"AND t.id = {int(tx_id)}")
    r = cur.fetchone()
    if r is None:
        raise MovimentoNonTrovato(tx_id)
    tx, acc_id, raw_d, amount, valuta, base, valuta_base, cp, desc, cat, cat_eff, fonte = r
    d, amt, b = _to_date(raw_d), float(amount), _f(base)
    amt_val = conv.valore_riga(amt, valuta, b, valuta_base, d) if b is not None else None
    bucket = classify_bank_movement(amt, cat, cp, desc, d)
    categoria = categoria_spesa(cat_eff)
    tipo = tipo_spesa(categoria, cp, desc) if bucket == B_SPENDING else None
    return _voce_movimento(tx, d, int(acc_id), amt, valuta, amt_val, cp, desc, cat, categoria,
                           fonte, bucket, tipo, etichette, banca)


def correggi_movimento(conn: Any, ccy: str, tx_id: int, categoria: str,
                       crea_regola: bool = False) -> dict[str, Any]:
    """Scrive la correzione manuale (e la regola opzionale) e ritorna il movimento aggiornato.

    ValueError (-> 400): categoria fuori tassonomia o regola senza controparte.
    MovimentoNonTrovato (-> 404): id inesistente o non bancario. Scrive SOLO la categoria
    manuale (+ la regola per la controparte): nessun altro campo e' modificabile.
    """
    if not categoria_valida(categoria):
        raise UserError(text("error.category_outside", category=repr(categoria)))
    get_movimento(conn, ccy, tx_id)            # 404 prima di scrivere (perimetro bancario)
    try:
        correggi_categoria(conn, tx_id, categoria, crea_regola=crea_regola)
    except SenzaControparte as exc:
        raise UserError(text("error.no_counterparty")) from exc
    except MovimentoSconosciuto as exc:
        raise MovimentoNonTrovato(tx_id) from exc
    return get_movimento(conn, ccy, tx_id)
