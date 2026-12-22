"""normalize() — parse del JSON Enable Banking verso lo schema comune.

Riferimenti:
- connettore EB custom e sottile verso lo schema Postgres esistente
  (transactions/balances/accounts).
- db/schema.sql: tabelle accounts/transactions/balances (chiavi univoche).
- Struttura dati: le risposte dell'API EB.

Pattern IMITATO dal connettore IBKR (connectors/ibkr/normalize.py): funzioni pure
EB-JSON -> dataclass-righe, helper di parsing tolleranti, nessun side effect.

Principi rispettati:
- Valuta nativa preservata: ogni conto/transazione mantiene la sua valuta. NON si
  converte verso EUR base se la valuta non è già EUR (vincolo FX, vedi sotto).
- VINCOLO FX->EUR: la conversione alla scrittura vale solo per EUR; per le altre valute
  il cambio arriva dopo dal backfill BCE (connectors/ecb). Quindi:
    * EUR  -> amount_base = amount, fx_rate = 1.0
    * !=EUR -> amount_base = None,  fx_rate = None  (NON inventiamo un tasso)
- Segno della transazione dal `credit_debit_indicator`:
    * "DBIT" = uscita -> amount negativo
    * "CRDT" = entrata -> amount positivo
  (l'`amount` grezzo EB è SEMPRE positivo).
- Idempotenza: raw_ref = "eb:<identification_hash>:<entry_reference>" (raw_ref_eb).
  Con il conto nella chiave: su Revolut le due gambe di un giroconto fra sottoconti in
  valuta hanno lo STESSO entry_reference; con la vecchia chiave globale "eb:<entry_reference>"
  se ne teneva una sola. Migrazione: db/migrations/013.
- Identità STABILE del conto: identification_hash (da /accounts/{uid}/details),
  perché gli `uid` sono per-sessione/effimeri. Va in accounts.name.
- Stato transazione: si importano solo le BOOK (registrate/contabilizzate). Le pending
  (status != BOOK) sono volutamente SCARTATE: il loro entry_reference può cambiare quando
  vengono contabilizzate, romperebbe l'idempotenza. Vengono contate e loggate a parte.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Optional

from .banks import display_name

SOURCE = "enablebanking"
# Banca di default quando non si riesce a dedurla dai dettagli del conto (vedi
# institution_from_details). Revolut spesso non dichiara il servicer.
INSTITUTION_DEFAULT = "Revolut"

# Deduzione della banca dal BIC del servicer (account_servicer.bic_fi). Buddy Bank è
# UniCredit (BIC UNCRITMM...). Revolut spesso NON espone il servicer (bic vuoto) ->
# si ricade su INSTITUTION_DEFAULT. Basato sull'identità della banca, non sull'ordine.
BANK_BY_BIC_PREFIX = (
    ("UNCRIT", "Buddy Bank"),   # UniCredit / Buddybank
    ("REVO", "Revolut"),
    ("REVL", "Revolut"),
    # PayPal (Europe) S.à r.l. et Cie: BIC PPLXLULL (fonte terza).
    # Di norma PayPal non espone alcun servicer.
    ("PPLX", "PayPal"),
)

# PayPal via EB: nessun servicer, ma `product` =
# «PAYPAL_PREMIER_ACCOUNT». Si riconosce dal prefisso del product PRIMA del ripiego su
# INSTITUTION_DEFAULT, altrimenti PayPal entrerebbe come «Revolut».
INSTITUTION_PAYPAL = "PayPal"
PRODUCT_PREFIX_PAYPAL = "PAYPAL"

# Chiave d'idempotenza dei movimenti EB: prefisso + hash del conto + entry_reference.
# Il prefisso "eb:" resta: revolutcsv lo usa per riconoscere le righe EB (cutoff).
PREFISSO_RAW_REF = "eb:"


def raw_ref_eb(hash_conto: str, entry_reference: str) -> str:
    """`eb:<hash del conto>:<entry_reference>`. Per un conto multivaluta l'hash è quello
    del padre (chiave stabile anche se una valuta compare o sparisce)."""
    return f"{PREFISSO_RAW_REF}{hash_conto}:{entry_reference}"


# credit_debit_indicator -> segno dell'amount
DBIT = "DBIT"  # uscita (negativo)
CRDT = "CRDT"  # entrata (positivo)

# status della transazione: solo BOOK viene importato (le pending sono instabili).
STATUS_BOOKED = "BOOK"

# Priorità dei balance_type per scegliere il "saldo corrente" di un conto.
# Si preferisce il saldo CONTABILE corrente.
#   CLBD = Closing Booked      (saldo contabile di chiusura) -> preferito
#   PRCD = Previously Closed Booked
#   ITBD = Interim Booked
#   ITAV = Interim Available    (disponibile, include autorizzazioni/pending) -> fallback
#   CLAV = Closing Available
#   XPCD = Expected            (saldo "atteso"; Buddy Bank espone SOLO questo)
#   OTHR = Other
# Revolut tipicamente espone ITAV; per i conti "classici" CLBD è il saldo contabile;
# Buddy Bank espone solo XPCD. La lista definisce l'ordine di preferenza; se nessuno
# combacia si prende il primo.
BALANCE_TYPE_PRIORITY = ("CLBD", "PRCD", "ITBD", "CLAV", "ITAV", "XPCD", "OTHR")


# --- Righe normalizzate (mappano 1:1 lo schema comune) ------------------------

@dataclass
class AccountRow:
    """Un conto EB -> accounts. La chiave stabile è identification_hash."""
    identification_hash: str     # identità STABILE tra sessioni -> accounts.name
    name: Optional[str]          # nome leggibile (product/name) -> usato solo informativo
    currency: str                # valuta del conto
    institution: str = INSTITUTION_DEFAULT
    # True: the name of the bank as connected (session file). False: a guess from the details.
    institution_known: bool = False


@dataclass
class BalanceRow:
    account_key: str             # identification_hash del conto (FK logica)
    balance: Decimal
    currency: str
    as_of_date: date             # da reference_date
    balance_type: str            # da balance_type (CLBD/ITAV/...): chiave idempotenza


@dataclass
class TransactionRow:
    account_key: str             # identification_hash del conto (FK logica)
    date: date                   # booking_date (o value_date in fallback)
    amount: Decimal              # con segno (DBIT<0, CRDT>0)
    currency: str
    amount_base: Optional[Decimal]   # EUR: =amount; !=EUR: None (vincolo FX EB-FX)
    fx_rate: Optional[Decimal]       # EUR: 1.0; !=EUR: None
    counterparty: Optional[str]
    description: Optional[str]
    category: Optional[str]          # da bank_transaction_code (best-effort)
    raw_ref: str                     # raw_ref_eb(hash conto, entry_reference)


@dataclass
class NormalizedData:
    accounts: list[AccountRow] = field(default_factory=list)
    balances: list[BalanceRow] = field(default_factory=list)
    transactions: list[TransactionRow] = field(default_factory=list)
    # diagnostica non-bloccante (loggata da run.py, non scritta a DB)
    skipped_pending: int = 0      # transazioni non-BOOK saltate
    skipped_invalid: int = 0      # transazioni senza entry_reference/amount/data
    skipped_accounts: int = 0     # conti saltati per errore fetch (isolamento per-conto)
    # motivo breve di ogni conto saltato ("HTTP 400"): mai uid, IBAN o nomi (riga PROVIDER_PARTIAL)
    skipped_reasons: list[str] = field(default_factory=list)
    accounts_total: int = 0       # conti della sessione EB che il run ha provato a leggere
    # Conti multivaluta scomposti: hash del conto «padre» -> (valute con un
    # saldo in questo fetch, data del fetch). Serve allo scrittore per mettere a 0 il
    # saldo dei sottoconti la cui valuta è scomparsa dalla risposta.
    multivaluta: dict[str, tuple[frozenset[str], date]] = field(default_factory=dict)
    # Movimenti dei conti in ISTITUTI_ANTICAMERA (PayPal): vanno in
    # `paypal_movimenti`, MAI in `transactions` (lì entrano solo se promossi dal passo
    # `paypal` dell'ingest).
    anticamera: list[TransactionRow] = field(default_factory=list)
    # Giorno a cui risalgono i dati (run.py: oggi; `paypal importa`: la data in cui i JSON sono
    # stati scaricati): se valorizzato, lo scrittore aggiorna accounts.ultimo_fetch dei conti
    # scritti (migr. 012). None = non toccare ultimo_fetch (test e scritture senza fetch).
    fetch_date: Optional[date] = None


# --- Helper di parsing tolleranti --------------------------------------------

def _to_decimal(value) -> Optional[Decimal]:
    """Converte un valore (str/num) in Decimal; vuoto/None/non valido -> None."""
    if value is None:
        return None
    s = str(value).strip()
    if s == "":
        return None
    try:
        return Decimal(s)
    except (InvalidOperation, ValueError):
        return None


def _to_date(value) -> Optional[date]:
    """Converte una data EB (ISO 'YYYY-MM-DD', anche con tempo) in date."""
    if value is None:
        return None
    s = str(value).strip()
    if s == "":
        return None
    # alcune date possono arrivare come 'YYYY-MM-DDThh:mm:ss...': teniamo la parte data
    s = s.split("T", 1)[0]
    for fmt in ("%Y-%m-%d", "%Y%m%d"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


def _amount_with_sign(raw_amount, indicator: Optional[str]) -> Optional[Decimal]:
    """Applica il segno secondo credit_debit_indicator (DBIT=uscita -> negativo).

    L'amount grezzo EB è sempre positivo. Se l'indicatore manca, si lascia il
    valore così com'è (positivo) — caso anomalo, ma non si inventa un segno.
    """
    amt = _to_decimal(raw_amount)
    if amt is None:
        return None
    amt = abs(amt)  # robustezza: EB lo dà positivo, ma non ci fidiamo del segno grezzo
    ind = (indicator or "").strip().upper()
    if ind == DBIT:
        return -amt
    return amt  # CRDT o mancante -> positivo


def _fx_for_currency(currency: str) -> tuple[Optional[Decimal], bool]:
    """Ritorna (fx_rate, is_eur) per il vincolo FX->EUR.

    EUR -> (1.0, True); altra valuta -> (None, False) [non inventiamo un tasso].
    """
    if (currency or "").strip().upper() == "EUR":
        return Decimal("1.0"), True
    return None, False


# Regex per estrarre l'esercente dalla coda di un pagamento carta in formato
# bancario italiano: "... DI EUR 15,00 EXAMPLE BEACH BAR TOWN" -> "EXAMPLE BEACH BAR TOWN".
# La valuta nella descrizione è quella ORIGINALE dell'operazione e per i pagamenti
# all'estero NON è EUR (es. "DI CHF 28,00 <ESERCENTE>"):
# si accetta un qualunque codice valuta a 3 lettere, ancorato all'importo che segue.
_MERCHANT_AFTER_AMOUNT = re.compile(r"\bDI [A-Z]{3}\s+[0-9.,]+\s+(.*)$", re.IGNORECASE)
# "DI <VALUTA> <importo>" senza pretendere la coda esercente: serve al riconoscimento
# del pagamento carta generico (la coda può mancare, la categoria resta valida).
_DI_CURRENCY_AMOUNT = re.compile(r"\bDI [A-Z]{3}\s+[0-9.,]+", re.IGNORECASE)
# Collassa run di spazi multipli in uno solo (descrizioni bancarie con doppi spazi).
_MULTISPACE = re.compile(r"\s{2,}")


def _collapse_spaces(s: str) -> str:
    """strip() + collassa spazi multipli interni in uno solo."""
    return _MULTISPACE.sub(" ", s.strip())


def _parse_italian_description(
    description: Optional[str], indicator: Optional[str]
) -> tuple[Optional[str], Optional[str]]:
    """Parser-fallback per le descrizioni Buddybank in formato bancario italiano.

    Si usa SOLO quando mancano i campi EB strutturati (bank_transaction_code,
    creditor/debtor.name): Buddybank non li espone, ma la descrizione è in un formato
    UniCredit fisso e deterministico. Revolut espone bank_transaction_code, quindi NON
    passa di qui (mantiene la priorità della categoria strutturata).

    Ritorna (category_code, party):
    - category_code: codice canonico coerente con Revolut (CARD_PAYMENT / TRANSFER /
      FEE) oppure None se nessun pattern noto matcha (non si inventano categorie).
    - party: controparte estratta (esercente carta, beneficiario/ordinante bonifico,
      "Versamento contante") oppure None.

    Pagamenti carta in negozio (Apple Pay NFC) e online (e-commerce) sono UNIFICATI in
    CARD_PAYMENT, coerentemente con Revolut.
    """
    if not description:
        return None, None
    desc = description.strip()
    if not desc:
        return None, None
    up = desc.upper()
    ind = (indicator or "").strip().upper()

    # --- Pagamenti carta (POS contactless + online) -> CARD_PAYMENT ---
    # Tipi noti: "PAGAMENTO APPLE PAY NFC", "PAGAMENTO APPLE PAY E-Commerce",
    # "PAGAMENTO E-Commerce", e il generico "PAGAMENTO ... CARTA ... DI <VALUTA> <importo>"
    # (la valuta è quella originale dell'operazione: EUR in Italia, CHF/USD/... all'estero).
    is_card = (
        up.startswith("PAGAMENTO APPLE PAY")
        or up.startswith("PAGAMENTO E-COMMERCE")
        or (up.startswith("PAGAMENTO") and "CARTA" in up
            and _DI_CURRENCY_AMOUNT.search(up) is not None)
    )
    if is_card:
        merchant = None
        m = _MERCHANT_AFTER_AMOUNT.search(desc)
        if m:
            tail = _collapse_spaces(m.group(1))
            merchant = tail or None
        return "CARD_PAYMENT", merchant

    # --- Bonifico in USCITA -> TRANSFER, beneficiario dopo " A " (doppio spazio) ---
    if up.startswith("DISPOSIZIONE DI BONIFICO"):
        party = _party_after_keyword(desc, "A")
        return "TRANSFER", party

    # --- Bonifico in ENTRATA -> ordinante dopo " DA " se presente ---
    if up.startswith("ORDINE DI BONIFICO") or up.startswith("BONIFICO A VOSTRO FAVORE"):
        party = _party_after_keyword(desc, "DA")
        return "TRANSFER", party

    # --- Versamento contante via ATM -> controparte sintetica ---
    if up.startswith("VERSAMENTO") and "ATM" in up:
        return None, "Versamento contante"

    # --- Imposte e commissioni -> FEE (nessuna controparte) ---
    if up.startswith("IMPOSTA BOLLO") or up.startswith("COMMISSIONI"):
        return "FEE", None

    # Nessun pattern noto: fallback onesto, non si inventa nulla.
    return None, None


def _party_after_keyword(desc: str, keyword: str) -> Optional[str]:
    """Estrae il nome della controparte dopo una parola chiave isolata (es. " A " o
    " DA "), gestendo il doppio spazio del formato bancario. Ritorna None se assente.

    Es.: "DISPOSIZIONE DI BONIFICO BONIFICO SEPA A  INTERACTIVE BROKERS ..." con
    keyword="A" -> "INTERACTIVE BROKERS ...".
    """
    # \b<keyword>\b seguito da uno o più spazi; cattura il resto della stringa.
    pattern = re.compile(rf"\b{re.escape(keyword)}\b\s+(.*)$", re.IGNORECASE)
    m = pattern.search(desc)
    if not m:
        return None
    party = _collapse_spaces(m.group(1))
    return party or None


def _counterparty(tx: dict, indicator: str) -> Optional[str]:
    """Controparte: per DBIT il creditor (chi riceve), per CRDT il debtor (chi paga).

    Priorità al campo EB strutturato (creditor/debtor.name). Se assente — caso
    Buddybank, che non lo espone — si ricade sul parser della descrizione italiana.
    """
    ind = (indicator or "").strip().upper()
    if ind == DBIT:
        party = tx.get("creditor") or {}
    else:
        party = tx.get("debtor") or {}
    if isinstance(party, dict):
        name = (party.get("name") or "").strip()
        if name:
            return name
    # Fallback Buddybank: parse della descrizione bancaria italiana.
    _, parsed_party = _parse_italian_description(_description(tx), indicator)
    return parsed_party


def _description(tx: dict) -> Optional[str]:
    """remittance_information è una lista di stringhe -> join non vuoto."""
    rem = tx.get("remittance_information")
    if isinstance(rem, list):
        parts = [str(p).strip() for p in rem if str(p).strip()]
        if parts:
            return " ".join(parts)
    if isinstance(rem, str) and rem.strip():
        return rem.strip()
    return None


def _category(tx: dict, indicator: Optional[str] = None) -> Optional[str]:
    """Categoria best-effort.

    Priorità ASSOLUTA a bank_transaction_code (Revolut). Solo se MANCA del tutto —
    caso Buddybank — si ricade sul parser della descrizione bancaria italiana, che
    emette codici canonici (CARD_PAYMENT/TRANSFER/FEE) coerenti con Revolut.
    """
    btc = tx.get("bank_transaction_code")
    if isinstance(btc, dict):
        desc = (btc.get("description") or "").strip()
        if desc:
            return desc
        code = (btc.get("code") or "").strip()
        sub = (btc.get("sub_code") or "").strip()
        if code:
            return f"{code}/{sub}" if sub else code
    # Fallback Buddybank: parse della descrizione bancaria italiana.
    category_code, _ = _parse_italian_description(_description(tx), indicator)
    return category_code


# --- normalize per-pezzo ------------------------------------------------------

def institution_from_details(details: dict) -> Optional[str]:
    """Deduce la banca dal BIC del servicer (account_servicer.bic_fi).

    Buddy Bank espone bic_fi=UNCRITMM... -> "Buddy Bank"; PayPal non espone il servicer
    ma ha product «PAYPAL_…» -> "PayPal"; Revolut spesso non espone
    il servicer (bic vuoto) -> None (il chiamante usa INSTITUTION_DEFAULT). Robusto:
    si basa sull'identità della banca, NON sull'ordine dei conti nella sessione.
    """
    serv = details.get("account_servicer") or {}
    bic = (serv.get("bic_fi") or "").strip().upper()
    if bic:
        for prefix, bank in BANK_BY_BIC_PREFIX:
            if bic.startswith(prefix):
                return bank
    # PayPal non espone il servicer: lo si riconosce dal product
    product = (details.get("product") or "").strip().upper()
    if product.startswith(PRODUCT_PREFIX_PAYPAL):
        return INSTITUTION_PAYPAL
    return None


def normalize_account_details(details: dict,
                              institution: Optional[str] = None) -> Optional[AccountRow]:
    """Da /accounts/{uid}/details -> AccountRow. None se manca l'identità stabile.

    `institution` is the bank's name in the session file and wins. Without it (accounts tied to no
    bank, in older files) the bank is guessed from the servicer (institution_from_details), with
    INSTITUTION_DEFAULT as a fallback. PayPal is always "PayPal": its movements must go through
    `paypal_movimenti`, whatever the consent was called.
    """
    ident = (details.get("identification_hash") or "").strip()
    if not ident:
        return None
    name = (details.get("name") or details.get("product") or "").strip() or None
    currency = (details.get("currency") or "").strip()
    guess = institution_from_details(details)
    known = bool(institution and institution.strip())
    if known and guess != INSTITUTION_PAYPAL:
        stored = display_name(institution)
    else:
        stored = guess or INSTITUTION_DEFAULT
    return AccountRow(identification_hash=ident, name=name, currency=currency,
                      institution=stored, institution_known=known)


def normalize_balances(
    payload: dict, account_key: str, as_of_fallback: Optional[date] = None
) -> list[BalanceRow]:
    """Da {'balances': [...]} -> lista BalanceRow (una per balance_type valido).

    Si tengono tutti i balance_type disponibili (idempotenza su account+data+tipo);
    la SCELTA di quale rappresenti il "saldo corrente" è di chi legge (analytics):
    il run e questo modulo NON scartano i tipi, li registrano tutti datati.

    Data del saldo (as_of_date): si prova `reference_date`, poi `last_change_date_time`;
    se ENTRAMBE assenti (es. Buddy Bank espone saldi XPCD senza alcuna data) si usa
    `as_of_fallback` — la data del fetch, passata da run.py. È un saldo "corrente":
    datarlo col giorno del fetch è onesto (non si inventa l'importo) e idempotente
    per-giorno. Senza fallback, un saldo privo di data resta scartato (comportamento
    storico preservato, per non datare a caso in contesti di solo-parsing/test).
    """
    rows: list[BalanceRow] = []
    for b in payload.get("balances", []) or []:
        if not isinstance(b, dict):
            continue
        amt = b.get("balance_amount") or {}
        balance = _to_decimal(amt.get("amount"))
        currency = (amt.get("currency") or "").strip()
        as_of = (
            _to_date(b.get("reference_date"))
            or _to_date(b.get("last_change_date_time"))
            or as_of_fallback
        )
        btype = (b.get("balance_type") or "OTHR").strip() or "OTHR"
        if balance is None or as_of is None or not currency:
            continue
        rows.append(BalanceRow(
            account_key=account_key,
            balance=balance,
            currency=currency,
            as_of_date=as_of,
            balance_type=btype,
        ))
    return rows


def preferred_balance(rows: list[BalanceRow]) -> Optional[BalanceRow]:
    """Sceglie il saldo "corrente" tra più balance_type (BALANCE_TYPE_PRIORITY).

    Se la banca espone PIÙ saldi dello STESSO tipo per lo stesso conto/valuta/data
    — è il caso di Buddy Bank, che ritorna due XPCD indistinguibili nei metadati:
    "Disponibile" (available) e "Contabile" (booked) — si tiene il **minimo**, cioè
    il **Disponibile** (la liquidità realmente spendibile).
    Available ≤ Booked quando ci sono autorizzazioni/holds pendenti (caso normale di
    un conto di spesa). Per i tipi con un solo saldo (es. Revolut) il minimo coincide
    col saldo stesso: nessun cambiamento. La scelta è così robusta all'ordine di EB.
    """
    if not rows:
        return None
    for wanted in BALANCE_TYPE_PRIORITY:
        matches = [r for r in rows if r.balance_type.upper() == wanted]
        if matches:
            return min(matches, key=lambda r: r.balance)
    return min(rows, key=lambda r: r.balance)


def normalize_transactions(payload: dict, account_key: str) -> tuple[list[TransactionRow], int, int]:
    """Da {'transactions': [...]} -> (righe BOOK, n_pending_saltate, n_invalide).

    - Solo status == BOOK viene importato (le pending sono instabili sull'entry_reference).
    - raw_ref = raw_ref_eb(account_key, entry_reference): `account_key` è l'hash del conto
      (del padre, se multivaluta). Senza entry_reference la riga è invalida.
    - segno da credit_debit_indicator; amount_base/fx_rate dal vincolo FX.
    """
    rows: list[TransactionRow] = []
    seen: set[str] = set()
    skipped_pending = 0
    skipped_invalid = 0

    for tx in payload.get("transactions", []) or []:
        if not isinstance(tx, dict):
            continue

        status = (tx.get("status") or "").strip().upper()
        if status and status != STATUS_BOOKED:
            skipped_pending += 1
            continue

        entry_ref = (tx.get("entry_reference") or "").strip()
        if not entry_ref:
            # senza riferimento stabile non c'è idempotenza: scarta
            skipped_invalid += 1
            continue
        raw_ref = raw_ref_eb(account_key, entry_ref)
        if raw_ref in seen:
            continue

        amt_obj = tx.get("transaction_amount") or {}
        indicator = tx.get("credit_debit_indicator")
        amount = _amount_with_sign(amt_obj.get("amount"), indicator)
        currency = (amt_obj.get("currency") or "").strip()

        # data: booking_date preferita, poi value_date, poi transaction_date
        d = (_to_date(tx.get("booking_date"))
             or _to_date(tx.get("value_date"))
             or _to_date(tx.get("transaction_date")))

        if amount is None or d is None or not currency:
            skipped_invalid += 1
            continue
        if amount == 0:
            # movimento senza valore economico: scarta (coerente con IBKR)
            skipped_invalid += 1
            continue

        fx_rate, is_eur = _fx_for_currency(currency)
        amount_base = amount if is_eur else None

        seen.add(raw_ref)
        rows.append(TransactionRow(
            account_key=account_key,
            date=d,
            amount=amount,
            currency=currency,
            amount_base=amount_base,
            fx_rate=fx_rate,
            counterparty=_counterparty(tx, indicator),
            description=_description(tx),
            category=_category(tx, indicator),
            raw_ref=raw_ref,
        ))

    return rows, skipped_pending, skipped_invalid


# --- conto completo (details + balances + transactions) -------------------------------

# Valute che dichiarano un conto MULTIVALUTA: «XXX» è il codice ISO 4217
# «no currency» (PayPal via EB); vuota = valuta non dichiarata.
VALUTE_MULTIVALUTA = frozenset({"XXX", ""})
# Separatore fra l'hash del conto padre e la valuta del sottoconto: `<hash>:<VALUTA>`.
SEP_SOTTOCONTO = ":"


@dataclass
class ContoNormalizzato:
    """Un conto EB normalizzato, eventualmente scomposto in un sottoconto per valuta."""
    accounts: list[AccountRow]
    balances: list[BalanceRow]
    transactions: list[TransactionRow]
    n_pending: int = 0
    n_invalid: int = 0
    # (hash del padre, valute con un saldo, data del fetch) se scomposto, altrimenti None
    multivaluta: Optional[tuple[str, frozenset[str], date]] = None


def is_multivaluta(account: AccountRow) -> bool:
    return (account.currency or "").strip().upper() in VALUTE_MULTIVALUTA


def chiave_sottoconto(hash_padre: str, valuta: str) -> str:
    return f"{hash_padre}{SEP_SOTTOCONTO}{valuta.strip().upper()}"


def _scomponi(account: AccountRow, balances: list[BalanceRow],
              txs: list[TransactionRow], oggi: date) -> ContoNormalizzato:
    """Un AccountRow per ogni valuta che compare nei saldi O nei movimenti.

    `name = <hash>:<VALUTA>`, `currency = <VALUTA>`, stesso istituto del padre; saldi e
    movimenti passano al sottoconto della loro valuta. Regola generica, non PayPal-specifica.
    """
    padre = account.identification_hash
    valute_saldi = {b.currency.strip().upper() for b in balances}
    valute = sorted(valute_saldi | {t.currency.strip().upper() for t in txs})
    sotto = [AccountRow(identification_hash=chiave_sottoconto(padre, v), name=account.name,
                        currency=v, institution=account.institution,
                        institution_known=account.institution_known) for v in valute]
    for b in balances:
        b.account_key = chiave_sottoconto(padre, b.currency)
    for t in txs:
        t.account_key = chiave_sottoconto(padre, t.currency)
    return ContoNormalizzato(accounts=sotto, balances=balances, transactions=txs,
                             multivaluta=(padre, frozenset(valute_saldi), oggi))


def normalize_conto(details: dict, bal_payload: dict, tx_payload: dict,
                    oggi: date, institution: Optional[str] = None) -> Optional[ContoNormalizzato]:
    """details + balances + transactions di UN conto -> righe normalizzate (pure).

    È il passo condiviso da `run.py` (fetch quotidiano) e dagli import da file (storico
    PayPal): stessa normalizzazione, nessuna chiamata. `oggi` = data del
    fetch, usata per i saldi senza data (Buddy XPCD, PayPal XPCD). None se manca
    l'identità stabile del conto. `institution`: the bank's name in the session file, if known.
    """
    account = normalize_account_details(details, institution)
    if account is None:
        return None
    key = account.identification_hash
    balances = normalize_balances(bal_payload, key, as_of_fallback=oggi)
    txs, n_pending, n_invalid = normalize_transactions(tx_payload, key)
    if is_multivaluta(account):
        conto = _scomponi(account, balances, txs, oggi)
        conto.n_pending, conto.n_invalid = n_pending, n_invalid
        return conto
    return ContoNormalizzato(accounts=[account], balances=balances, transactions=txs,
                             n_pending=n_pending, n_invalid=n_invalid)


# Istituti i cui movimenti passano dall'anticamera: un acquisto PayPal pagato
# con carta è già nella banca come riga «PAYPAL…», quindi il movimento PayPal entra in
# `transactions` solo quando il passo `paypal` decide che ha toccato il saldo PayPal.
ISTITUTI_ANTICAMERA = frozenset({INSTITUTION_PAYPAL})


def va_in_anticamera(conto: ContoNormalizzato) -> bool:
    return any(a.institution in ISTITUTI_ANTICAMERA for a in conto.accounts)


def aggiungi_conto(data: NormalizedData, conto: ContoNormalizzato) -> None:
    """Accoda un conto normalizzato al lotto da scrivere (movimenti PayPal -> anticamera)."""
    data.accounts.extend(conto.accounts)
    data.balances.extend(conto.balances)
    if va_in_anticamera(conto):
        data.anticamera.extend(conto.transactions)
    else:
        data.transactions.extend(conto.transactions)
    data.skipped_pending += conto.n_pending
    data.skipped_invalid += conto.n_invalid
    if conto.multivaluta is not None:
        padre, valute, oggi = conto.multivaluta
        data.multivaluta[padre] = (valute, oggi)
