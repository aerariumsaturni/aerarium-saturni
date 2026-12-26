"""normalize() — parse del FlexQueryResponse IBKR verso lo schema comune.

Riferimenti:
- schema del Flex XML: nomi
  ESATTI di elementi/attributi (OpenPosition, EquitySummaryByReportDateInBase,
  CashReportCurrency).
- db/schema.sql: tabelle positions/balances/net_worth_snapshots.

Principi rispettati:
- Valuta nativa preservata: positions.currency = currency dello strumento;
  balances.currency = currency della riga cash. Non si converte in valuta base.
- Tollerante sulle assunzioni residue:
  - isin best-effort da `isin` -> `securityID` (se securityIDType=ISIN).
  - la riga aggregata in valuta base del CashReport va distinta dalle
    valute reali: riconosciuta sia per currency=="BASE_SUMMARY" sia per
    levelOfDetail diverso da "Currency".
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Optional
import logging
import xml.etree.ElementTree as ET

logger = logging.getLogger("connectors.ibkr.normalize")


# Marcatore della riga aggregata in valuta base del CashReport / EquitySummary.
BASE_CURRENCY_MARKER = "BASE_SUMMARY"
# levelOfDetail che identifica una riga di una valuta REALE (non aggregato base).
CURRENCY_LEVEL_OF_DETAIL = "Currency"

# Marcatori del type di CashTransaction per depositi e prelievi.
# Il valore REALE di `type` in IBKR è "Deposits & Withdrawals" (ampersand);
# nell'XML raw appare come "Deposits &amp; Withdrawals".
# Il matching è tollerante per sottostringa (lowercase), quindi copre entrambe le varianti.
DEPOSIT_WITHDRAWAL_MARKERS = ("deposit", "withdrawal")

# Dividendi e ritenute: type -> category dello schema comune.
# Match ESATTO (lowercase) e non per sottostringa: "Payment In Lieu Of Dividends"
# contiene "Dividends" ma NON è un dividendo ordinario e non va catturato qui.
# Valori del formato Flex.
DIVIDEND_TYPE_CATEGORIES = {
    "dividends": "DIVIDEND",
    "withholding tax": "DIVIDEND_TAX",
}

# Commissioni/fee del broker: type -> category.
# Match ESATTO (lowercase), stessa regola dei dividendi. Sono
# righe piccole (fee ADR e fee su dividendi): se il normalizzatore le scartasse,
# questi costi sarebbero dentro il NAV ma invisibili.
# La category e' NUOVA di proposito: il filtro dei flussi di capitale e'
# `category IN ('deposit','withdrawal')`, quindi FEE_BROKER resta AUTOMATICAMENTE
# fuori da versato_netto (una fee non e' denaro versato dal titolare).
FEE_TYPE_CATEGORIES = {
    "other fees": "FEE_BROKER",
}

# Valore di `assetCategory` che marca una CONVERSIONE VALUTARIA e non un titolo.
# Nel formato Flex le righe
# `symbol="EUR.USD"` hanno assetCategory="CASH", le righe su titoli hanno "STK".
# Il punto nel simbolo NON basta come criterio (BRK.B e' un'azione).
FX_ASSET_CATEGORY = "CASH"

# levelOfDetail delle righe AGGREGATE della sezione Trades: sono riepiloghi, non
# esecuzioni. Sommarle alle esecuzioni raddoppierebbe commissioni e investito.
TRADE_AGGREGATE_LEVELS = {"SUMMARY", "SYMBOL_SUMMARY", "ASSET_SUMMARY"}
# levelOfDetail della granularita' piu' fine (quella prodotta dalla query attuale).
TRADE_EXECUTION_LEVEL = "EXECUTION"


# --- Righe normalizzate (mappano 1:1 lo schema comune) ------------------------

@dataclass
class PositionRow:
    account_id: str          # IBKR accountId (verso accounts.name della fonte ibkr)
    symbol: str
    asset_class: Optional[str]   # da assetCategory
    quantity: Decimal            # da position
    avg_cost: Optional[Decimal]  # da costBasisPrice
    market_value: Optional[Decimal]  # da positionValue (valuta nativa)
    currency: str                # valuta nativa dello strumento
    as_of_date: date             # da reportDate
    isin: Optional[str] = None   # best-effort
    conid: Optional[str] = None
    # Arricchimento: valore in valuta base comparabile tra valute,
    # cambio usato e sotto-categoria per distinguere ETF vs azioni. Tolleranti se assenti.
    market_value_base: Optional[Decimal] = None  # da positionValueInBase
    fx_rate: Optional[Decimal] = None            # da fxRateToBase
    sub_category: Optional[str] = None           # da subCategory (es. ETF, COMMON)
    # valuta in cui sono espressi market_value_base/fx_rate (base dichiarata
    # dall'export, riga per riga; mai cablata). Vedi _assegna_base_currency.
    base_currency: Optional[str] = None


@dataclass
class BalanceRow:
    account_id: str
    balance: Decimal             # da endingCash
    currency: str                # valuta nativa della riga cash
    as_of_date: date             # da toDate (CashReport è di periodo)
    # IBKR non converte i saldi, quindi la fonte «non dichiara una base» per loro: base = valuta del saldo, balance_base =
    # balance, fx_rate = 1 (vedi _assegna_base_saldi). Mai la base dell'export.
    base_currency: Optional[str] = None
    balance_base: Optional[Decimal] = None
    fx_rate: Optional[Decimal] = None


@dataclass
class NetWorthSnapshot:
    account_id: str
    snapshot_date: date          # da reportDate
    total_assets: Decimal        # da total (NAV)
    cash: Optional[Decimal]      # componente cash
    stock: Optional[Decimal]     # componente azionaria
    currency_ref: str            # valuta base dello snapshot


@dataclass
class TransactionRow:
    account_id: str
    date: date                       # da dateTime/settleDate/reportDate
    amount: Decimal                  # valuta nativa: >0 deposito, <0 prelievo
    currency: str
    amount_base: Optional[Decimal]   # amount * fxRateToBase (valuta base EUR)
    fx_rate: Optional[Decimal]       # da fxRateToBase
    description: Optional[str]
    raw_ref: str                     # "ibkr:" + transactionID (idempotenza)
    category: str                    # "deposit" | "withdrawal" | "DIVIDEND" | "DIVIDEND_TAX"
    symbol: Optional[str] = None     # titolo pagante (solo dividendi/ritenute)
    base_currency: Optional[str] = None  # valuta di amount_base/fx_rate


@dataclass
class TradeRow:
    """Una OPERAZIONE del broker (acquisto, vendita o conversione valutaria).

    CONVENZIONE DEI SEGNI — si conservano ESATTAMENTE quelli di IBKR:
    `proceeds` < 0 in acquisto e > 0 in vendita, `commission` <= 0 (e' un costo).
    Cosi' `sum(commission)` e' direttamente il costo col segno giusto, e chi legge
    non deve ricordare una convenzione nostra.
    """

    account_id: str                  # IBKR accountId (verso accounts.name della fonte ibkr)
    # OPERAZIONE: tradeID; sulle cancellazioni (tradeID vuoto) = origTradeID.
    # NON è unico: IBKR può annullare e ri-registrare con lo stesso tradeID.
    trade_id: str
    trade_date: date                 # da tradeDate
    symbol: str
    currency: str                    # valuta nativa dell'operazione
    quantity: Optional[Decimal] = None        # negativa in vendita, frazionaria ammessa
    trade_price: Optional[Decimal] = None     # valuta nativa
    proceeds: Optional[Decimal] = None        # < 0 acquisto, > 0 vendita
    commission: Optional[Decimal] = None      # <= 0 (costo)
    commission_currency: Optional[str] = None  # da ibCommissionCurrency (puo' != currency)
    proceeds_base: Optional[Decimal] = None    # proceeds * fxRateToBase (EUR base)
    commission_base: Optional[Decimal] = None  # None se il cambio non e' sulla riga
    fx_rate: Optional[Decimal] = None          # da fxRateToBase
    settle_date: Optional[date] = None         # da settleDateTarget (NON settleDate)
    isin: Optional[str] = None
    asset_category: Optional[str] = None       # STK per i titoli, CASH per i cambi
    sub_category: Optional[str] = None         # ETF | COMMON
    buy_sell: Optional[str] = None             # BUY | SELL
    is_fx_conversion: bool = False             # True = cambio valuta, non investimento
    conid: Optional[str] = None
    # La ROTTA dell'ordine, ed e' il campo che spiega il COSTO (non un dettaglio):
    # su IBRECINV (investimento ricorrente) il costo puo' essere PROPORZIONALE, su un
    # ordine in borsa (NASDAQ/DARK) un FISSO. Senza
    # questa colonna si sa quanto si paga ma non perche', ne' se accorpare gli
    # acquisti serva: su un costo proporzionale non serve.
    exchange: Optional[str] = None
    level_of_detail: Optional[str] = None      # atteso EXECUTION
    description: Optional[str] = None
    # RIGA di IBKR: transactionID, unico per riga (anche sulle cancellazioni).
    # È la chiave di IDEMPOTENZA (migr. 008).
    transaction_id: str = ""
    # ExchTrade | TradeCancel | ... come lo dà IBKR: marca la cancellazione.
    transaction_type: Optional[str] = None
    # valuta di proceeds_base/commission_base/fx_rate (base dichiarata).
    base_currency: Optional[str] = None


@dataclass
class CorporateActionRow:
    """Una riga di AZIONE SOCIETARIA (sezione <CorporateActions>).

    Un raggruppamento/frazionamento arriva come PIÙ righe dello stesso `actionID`:
    il titolo vecchio che esce (quantità negativa) e il nuovo che entra (positiva),
    con conid/ISIN diversi. Segni conservati come li dà IBKR. Esempio
    (raggruppamento 1:30): ACME.OLD −400 e ACME +13,3333, type="RS".
    """

    account_id: str
    transaction_id: str               # chiave d'idempotenza (unica per riga)
    action_type: str                  # type IBKR: RS, FS, SO, ... (conservato anche se ignoto)
    report_date: date                 # reportDate: data contabile, confine
    symbol: str
    currency: str
    action_id: Optional[str] = None   # actionID: lega le righe della stessa azione
    action_date: Optional[date] = None  # da dateTime ("AAAAMMGG;hhmmss")
    conid: Optional[str] = None
    isin: Optional[str] = None
    asset_category: Optional[str] = None
    sub_category: Optional[str] = None
    quantity: Optional[Decimal] = None
    amount: Optional[Decimal] = None
    proceeds: Optional[Decimal] = None
    value: Optional[Decimal] = None
    fx_rate: Optional[Decimal] = None
    level_of_detail: Optional[str] = None
    description: Optional[str] = None
    base_currency: Optional[str] = None  # valuta di fx_rate (fxRateToBase)


@dataclass
class NormalizedData:
    positions: list[PositionRow] = field(default_factory=list)
    balances: list[BalanceRow] = field(default_factory=list)
    snapshots: list[NetWorthSnapshot] = field(default_factory=list)
    transactions: list[TransactionRow] = field(default_factory=list)
    trades: list[TradeRow] = field(default_factory=list)
    corporate_actions: list[CorporateActionRow] = field(default_factory=list)


# --- Helper di parsing tolleranti --------------------------------------------

def _to_decimal(value: Optional[str]) -> Optional[Decimal]:
    """Converte una stringa in Decimal; stringa vuota/None/non valida -> None."""
    if value is None:
        return None
    value = value.strip()
    if value == "":
        return None
    try:
        return Decimal(value)
    except (InvalidOperation, ValueError):
        return None


def _to_date(value: Optional[str]) -> Optional[date]:
    """Converte una data Flex (YYYYMMDD, anche con ';HHMMSS') in date."""
    if value is None:
        return None
    value = value.strip()
    if value == "":
        return None
    # alcuni campi sono "YYYYMMDD;HHMMSS": teniamo solo la parte data
    value = value.split(";", 1)[0]
    for fmt in ("%Y%m%d", "%Y-%m-%d"):
        try:
            return datetime.strptime(value, fmt).date()
        except ValueError:
            continue
    return None


def _extract_isin(attrs: dict[str, str]) -> Optional[str]:
    """Best-effort ISIN da OpenPosition.

    Priorità: attributo `isin` dedicato; in fallback `securityID` quando
    `securityIDType` == ISIN.
    """
    isin = (attrs.get("isin") or "").strip()
    if isin:
        return isin
    sec_id = (attrs.get("securityID") or "").strip()
    sec_type = (attrs.get("securityIDType") or "").strip().upper()
    if sec_id and sec_type == "ISIN":
        return sec_id
    return None


def _market_value_base(attrs: dict[str, str]) -> Optional[Decimal]:
    """Valore della posizione in VALUTA BASE del conto.

    Priorità: attributo dedicato `positionValueInBase` (se presente nell'export).
    Fallback: NON tutti gli export
    espongono `positionValueInBase`; quando manca, lo si ricostruisce come
    `positionValue * fxRateToBase` (definizione stessa del valore in base).
    Per le posizioni già in valuta base, fxRateToBase=1 quindi base == nativo.
    """
    direct = _to_decimal(attrs.get("positionValueInBase"))
    if direct is not None:
        return direct
    native = _to_decimal(attrs.get("positionValue"))
    fx = _to_decimal(attrs.get("fxRateToBase"))
    if native is not None and fx is not None:
        return native * fx
    return None


def _is_deposit_withdrawal(tx_type: Optional[str]) -> bool:
    """True se il type di CashTransaction è un deposito o prelievo."""
    t = (tx_type or "").lower()
    return any(m in t for m in DEPOSIT_WITHDRAWAL_MARKERS)


def _dividend_category(tx_type: Optional[str]) -> Optional[str]:
    """Category dei dividendi ("DIVIDEND"/"DIVIDEND_TAX") o None se il type non
    è un dividendo/ritenuta. Match ESATTO lowercase (vedi DIVIDEND_TYPE_CATEGORIES)."""
    return DIVIDEND_TYPE_CATEGORIES.get((tx_type or "").strip().lower())


def _fee_category(tx_type: Optional[str]) -> Optional[str]:
    """Category delle commissioni/fee del broker ("FEE_BROKER") o None.

    Match ESATTO lowercase come i dividendi: "Other Fees" è il type che IBKR usa
    per le fee ADR e le fee trattenute sui dividendi.
    """
    return FEE_TYPE_CATEGORIES.get((tx_type or "").strip().lower())


def _parse_cash_transactions(statement, default_account_id: str) -> list["TransactionRow"]:
    """Estrae depositi/prelievi e dividendi/ritenute da un FlexStatement.

    Salta:
    - righe con type non gestito (es. commissioni, payment in lieu)
    - righe aggregate (levelOfDetail=="SUMMARY")
    - righe senza transactionID (non identificabili per idempotenza)
    - righe senza amount o data
    """
    rows: list[TransactionRow] = []
    seen: set[str] = set()
    for tx in statement.iter("CashTransaction"):
        a = tx.attrib
        # dividendi/ritenute e fee del broker condividono lo stesso meccanismo:
        # un type noto -> una category dello schema comune. Tutto il resto si salta.
        typed_category = _dividend_category(a.get("type")) or _fee_category(a.get("type"))
        if not _is_deposit_withdrawal(a.get("type")) and typed_category is None:
            continue
        # evita doppio conteggio: salta le righe aggregate SUMMARY
        if (a.get("levelOfDetail") or "").strip().upper() == "SUMMARY":
            continue
        tx_id = (a.get("transactionID") or "").strip()
        if not tx_id:
            continue
        raw_ref = f"ibkr:{tx_id}"
        if raw_ref in seen:
            continue
        amount = _to_decimal(a.get("amount"))
        d = (_to_date(a.get("dateTime"))
             or _to_date(a.get("settleDate"))
             or _to_date(a.get("reportDate")))
        if amount is None or d is None:
            continue
        # amount == 0 è patologico (movimento senza valore economico): scarta
        if amount == 0:
            continue
        fx = _to_decimal(a.get("fxRateToBase"))
        amount_base = (amount * fx) if fx is not None else amount
        seen.add(raw_ref)
        if typed_category is not None:
            # dividendi/ritenute/fee: segno com'è nel dato (ritenute e fee sono
            # negative, sono costi). Il symbol è il titolo che le ha generate e
            # serve all'aggregazione by_symbol dell'API.
            category = typed_category
            symbol = (a.get("symbol") or "").strip() or None
        else:
            category = "deposit" if amount > 0 else "withdrawal"
            symbol = None
        rows.append(TransactionRow(
            account_id=a.get("accountId", default_account_id),
            date=d,
            amount=amount,
            currency=a.get("currency", ""),
            amount_base=amount_base,
            fx_rate=fx,
            description=(a.get("description") or None),
            raw_ref=raw_ref,
            category=category,
            symbol=symbol,
        ))
    return rows


def _is_fx_conversion(attrs: dict[str, str]) -> bool:
    """True se la riga Trade è una CONVERSIONE VALUTARIA e non un investimento.

    Criterio autorevole: `assetCategory == "CASH"`. Nel
    formato Flex tutte le righe
    `symbol="EUR.USD"` hanno assetCategory="CASH", tutte le righe su titoli
    hanno "STK".

    NON si usa "il simbolo contiene un punto": BRK.B, RDS.A e molti altri ticker
    reali hanno il punto e sono azioni. Con quel criterio un acquisto vero
    finirebbe fra i cambi e SPARIREBBE dal conto dei costi — un errore silenzioso.
    """
    return (attrs.get("assetCategory") or "").strip().upper() == FX_ASSET_CATEGORY


def _commission_base(attrs: dict[str, str], commission: Optional[Decimal],
                     fx: Optional[Decimal],
                     base_currency: Optional[str] = None) -> Optional[Decimal]:
    """Commissione in valuta base (EUR).

    `ibCommissionCurrency` può differire da `currency` (sulle conversioni EUR.USD
    la riga è in USD ma la commissione è dichiarata in EUR), e `fxRateToBase` è il
    cambio di `currency`, non della valuta della commissione. Quindi:

    - commissione 0 -> 0 (nessuna conversione necessaria, nessun rischio);
    - stessa valuta della riga -> commission * fxRateToBase;
    - commissione nella VALUTA BASE del conto -> commission (il cambio è 1, non
      serve cercarlo). Caso tipico: una
      conversione EUR.CHF con riga in CHF e commissione in EUR. La valuta base NON è cablata: è quella che IBKR dichiara
      nell'export (`EquitySummaryByReportDateInBase@currency`); se l'export non la
      dichiara, `base_currency` è None e si ricade nel caso sotto;
    - altrimenti -> None. Il cambio di QUELLA valuta non è sulla riga e non si
      inventa: chi aggrega deve escludere la riga e dichiararla.
    """
    if commission is None:
        return None
    if commission == 0:
        return Decimal(0)
    row_ccy = (attrs.get("currency") or "").strip().upper()
    comm_ccy = (attrs.get("ibCommissionCurrency") or "").strip().upper()
    if comm_ccy == "" or comm_ccy == row_ccy:
        return commission * fx if fx is not None else None
    if base_currency and comm_ccy == base_currency.strip().upper():
        return commission
    return None


def _declared_base_currency(statement) -> Optional[str]:
    """Valuta base del conto COME LA DICHIARA IBKR nell'export, o None.

    Fonte: l'attributo `currency` di `EquitySummaryByReportDateInBase` (la sezione
    «in base»: tutte le sue righe sono per costruzione nella valuta base).
    Non si cabla "EUR": la valuta base del conto può essere un'altra e può cambiare.
    """
    for summ in statement.iter("EquitySummaryByReportDateInBase"):
        ccy = (summ.get("currency") or "").strip().upper()
        if ccy:
            return ccy
    return None


def trade_executions(statement) -> list[dict[str, str]]:
    """Attributes of the <Trade> rows at the finest granularity: no summaries, and no ORDER rows
    when the export has the EXECUTION ones too (the same operation would count twice)."""
    candidates: list[tuple[dict[str, str], str]] = []
    for tr in statement.iter("Trade"):
        level = (tr.get("levelOfDetail") or "").strip().upper()
        if level not in TRADE_AGGREGATE_LEVELS:
            candidates.append((tr.attrib, level))
    if any(level == TRADE_EXECUTION_LEVEL for _, level in candidates):
        candidates = [(a, lv) for a, lv in candidates if lv == TRADE_EXECUTION_LEVEL]
    return [a for a, _ in candidates]


def _parse_trades(statement, default_account_id: str) -> list["TradeRow"]:
    """Estrae le OPERAZIONI (sezione <Trades>) da un FlexStatement.

    Perché esiste: la sezione è l'unica fonte del costo di
    investire, cioè della commissione pagata su ogni operazione.

    UNA RIGA PER RIGA DI IBKR (chiave `transactionID`), non una per tradeID.
    IBKR a volte annulla e ri-registra
    un'esecuzione, e l'export contiene allora TRE righe della stessa operazione:
      1. l'originale      (ExchTrade,   tradeID=T, commissione −2);
      2. la cancellazione (TradeCancel, tradeID VUOTO, origTradeID=T, quantità e
         controvalore di segno opposto, commissione 0: restituisce SOLO il
         controvalore — la commissione resta addebitata, lo conferma il CashReport);
      3. la ri-registrazione (ExchTrade, STESSO tradeID=T, commissione 0).
    Sommate coi segni della fonte danno esattamente ciò che è successo (1 volta la
    quantità, 1 volta il controvalore, la commissione davvero pagata). Tenerne una
    sola per tradeID perderebbe i −2 €.
    `trade_id` è l'identificatore dell'OPERAZIONE (sulla cancellazione =
    origTradeID): chi aggrega per operazione somma per trade_id.

    Salta:
    - righe di RIEPILOGO (levelOfDetail in TRADE_AGGREGATE_LEVELS): sommarle alle
      esecuzioni raddoppierebbe commissioni e investito;
    - righe di livello ORDER quando nello stesso statement esistono anche le
      EXECUTION (un ordine eseguito in 3 tranche comparirebbe due volte: come
      ordine e come 3 esecuzioni). Si tiene la granularità più fine;
    - righe senza transactionID (idempotenza impossibile), senza operazione
      (né tradeID né origTradeID) o senza tradeDate — con un WARNING nel log;
    - transactionID duplicati (l'ultima riga vista vince, coerente con l'UPSERT).
    """
    base_currency = _declared_base_currency(statement)
    rows: dict[str, TradeRow] = {}
    for a in trade_executions(statement):
        transaction_id = (a.get("transactionID") or "").strip()
        # sulla cancellazione tradeID è vuoto: l'operazione è quella che annulla
        trade_id = (a.get("tradeID") or "").strip() or (a.get("origTradeID") or "").strip()
        trade_date = _to_date(a.get("tradeDate"))
        if not transaction_id or not trade_id or trade_date is None:
            # scartata ma NON in silenzio: una riga persa qui è un costo che manca
            logger.warning(
                "Trade scartato (transactionID=%r tradeID=%r origTradeID=%r "
                "tradeDate=%r): chiave o data mancante",
                transaction_id, a.get("tradeID"), a.get("origTradeID"), a.get("tradeDate"),
            )
            continue
        fx = _to_decimal(a.get("fxRateToBase"))
        proceeds = _to_decimal(a.get("proceeds"))
        commission = _to_decimal(a.get("ibCommission"))
        # CONVERSIONE IN EURO — convenzione IBKR: `amount * fxRateToBase`.
        # Nel progetto esistono DUE convenzioni in conflitto sulla stessa colonna:
        # quella BCE (`amount / rate_to_eur`, usata da ecb/convert.py, che ogni
        # notte riscrive le righe non-EUR) e quella IBKR. È un bug aperto:
        
        # Qui si usa IBKR perché la fonte del dato È IBKR: il cambio è dichiarato
        # sulla riga stessa dell'operazione, alla data dell'operazione, ed è quello
        # con cui IBKR ha valorizzato la cassa. La somma dei commission_base così
        # calcolati riproduce il totale `commissions` che IBKR dichiara nel proprio
        # CashReport in valuta base (test_trades_cancel_rebook.py).
        proceeds_base = (proceeds * fx) if (proceeds is not None and fx is not None) else None
        rows[transaction_id] = TradeRow(
            account_id=a.get("accountId", default_account_id),
            trade_id=trade_id,
            transaction_id=transaction_id,
            transaction_type=(a.get("transactionType") or None),
            trade_date=trade_date,
            symbol=a.get("symbol", ""),
            currency=a.get("currency", ""),
            quantity=_to_decimal(a.get("quantity")),
            trade_price=_to_decimal(a.get("tradePrice")),
            proceeds=proceeds,
            commission=commission,
            commission_currency=(a.get("ibCommissionCurrency") or None),
            proceeds_base=proceeds_base,
            commission_base=_commission_base(a, commission, fx, base_currency),
            fx_rate=fx,
            # la data di regolamento sta in `settleDateTarget` nella sezione Trades
            # (formato Flex); `settleDate` è l'attributo dei
            # CashTransaction ed è tenuto solo come fallback difensivo.
            settle_date=_to_date(a.get("settleDateTarget")) or _to_date(a.get("settleDate")),
            isin=_extract_isin(a),
            exchange=(a.get("exchange") or None),
            asset_category=(a.get("assetCategory") or None),
            sub_category=(a.get("subCategory") or None),
            buy_sell=(a.get("buySell") or None),
            is_fx_conversion=_is_fx_conversion(a),
            conid=(a.get("conid") or None),
            level_of_detail=(a.get("levelOfDetail") or None),
            description=(a.get("description") or None),
        )
    return sorted(rows.values(), key=lambda t: (t.trade_date, t.trade_id, t.transaction_id))


# levelOfDetail della granularità più fine nella sezione CorporateActions
CORPORATE_ACTION_DETAIL_LEVEL = "DETAIL"


def corporate_action_details(statement) -> list[dict[str, str]]:
    """Attributes of the <CorporateAction> rows; only the DETAIL ones when the export has them."""
    candidates = [ca.attrib for ca in statement.iter("CorporateAction")]
    levels = {(a.get("levelOfDetail") or "").strip().upper() for a in candidates}
    if CORPORATE_ACTION_DETAIL_LEVEL in levels:
        candidates = [a for a in candidates
                      if (a.get("levelOfDetail") or "").strip().upper()
                      == CORPORATE_ACTION_DETAIL_LEVEL]
    return candidates


def _parse_corporate_actions(statement, default_account_id: str) -> list["CorporateActionRow"]:
    """Estrae le AZIONI SOCIETARIE (sezione <CorporateActions>) da un FlexStatement.

    Perché esiste: un raggruppamento di azioni non è un'operazione, e
    senza questa sezione le quantità ricostruite dalle operazioni sono sbagliate.

    - Sezione assente o vuota: lista vuota (la Flex Query può non esportarla).
    - Tipo sconosciuto: conservato così com'è (non si scarta in silenzio).
    - Se ci sono righe DETAIL, le altre (riepiloghi) si scartano: contarle doppio
      sposterebbe le quantità.
    - Righe senza transactionID o reportDate: scartate con WARNING.
    - transactionID duplicati: l'ultima vince (coerente con l'UPSERT).
    """
    rows: dict[str, CorporateActionRow] = {}
    for a in corporate_action_details(statement):
        transaction_id = (a.get("transactionID") or "").strip()
        report_date = _to_date(a.get("reportDate"))
        if not transaction_id or report_date is None:
            logger.warning(
                "CorporateAction scartata (transactionID=%r reportDate=%r symbol=%r "
                "type=%r): chiave o data mancante",
                transaction_id, a.get("reportDate"), a.get("symbol"), a.get("type"),
            )
            continue
        dt = (a.get("dateTime") or "").split(";")[0]
        rows[transaction_id] = CorporateActionRow(
            account_id=a.get("accountId", default_account_id),
            transaction_id=transaction_id,
            action_type=(a.get("type") or "").strip(),
            report_date=report_date,
            symbol=a.get("symbol", ""),
            currency=a.get("currency", ""),
            action_id=(a.get("actionID") or None),
            action_date=_to_date(dt) if dt else None,
            conid=(a.get("conid") or None),
            isin=_extract_isin(a),
            asset_category=(a.get("assetCategory") or None),
            sub_category=(a.get("subCategory") or None),
            quantity=_to_decimal(a.get("quantity")),
            amount=_to_decimal(a.get("amount")),
            proceeds=_to_decimal(a.get("proceeds")),
            value=_to_decimal(a.get("value")),
            fx_rate=_to_decimal(a.get("fxRateToBase")),
            level_of_detail=(a.get("levelOfDetail") or None),
            description=(a.get("description") or a.get("actionDescription") or None),
        )
    return sorted(rows.values(), key=lambda r: (r.report_date, r.action_id or "", r.transaction_id))


def _is_base_summary_row(attrs: dict[str, str]) -> bool:
    """True se la riga CashReport è l'aggregato in valuta base, non una valuta reale.

 Doppio criterio per robustezza: marcatore di currency oppure
    levelOfDetail diverso da "Currency".
    """
    currency = (attrs.get("currency") or "").strip().upper()
    if currency == BASE_CURRENCY_MARKER.upper():
        return True
    level = (attrs.get("levelOfDetail") or "").strip()
    if level and level != CURRENCY_LEVEL_OF_DETAIL:
        return True
    return False


# --- valuta base per riga -----------------------------------------

# Liste di NormalizedData le cui righe portano colonne «in base» (o fx_rate) espresse
# nella base DICHIARATA dall'export. I saldi (`balances`) non ci sono: IBKR non li
# converte, seguono la regola «base = nativa» (vedi _assegna_base_saldi).
_TABELLE_CON_BASE = ("positions", "transactions", "trades", "corporate_actions")

# Colonne che una riga esprime NELLA valuta base: se una sola e' valorizzata, la
# riga ha bisogno di una base dichiarata per essere etichettata.
_COLONNE_IN_BASE = ("market_value_base", "amount_base", "proceeds_base",
                    "commission_base", "fx_rate")


def _assegna_base_currency(rows: list, base_dichiarata: Optional[str]) -> None:
    """Copia la valuta base DICHIARATA dallo statement su ogni riga.

    * statement che dichiara la base (EquitySummaryByReportDateInBase@currency):
      ogni riga riceve quella valuta, presa dall'export e mai cablata;
    * statement che NON la dichiara: una riga senza alcun valore in base (nessun
      `*_base` ne' `fx_rate`) non ha nulla da qualificare e riceve la propria
      valuta nativa (regola «base = nativa» di); una riga CON valori in
      base resta None, e la scrittura fallisce rumorosamente sul NOT NULL della
      colonna (una base non dichiarata non si inventa). Prima di ogni scrittura
      `db.check_export_coherence` la rifiuta in modo pulito (ExportIncoerente, exit 5,
      0 righe scritte).
    """
    for r in rows:
        if base_dichiarata:
            r.base_currency = base_dichiarata
        elif all(getattr(r, c, None) is None for c in _COLONNE_IN_BASE):
            r.base_currency = (r.currency or "").strip().upper() or None
        else:
            r.base_currency = None


def _assegna_base_saldi(rows: list) -> None:
    """Saldi IBKR: `base_currency = currency`, `balance_base = balance`, `fx_rate = 1`.

    Applica la regola «una fonte
    che non converte scrive base = nativa». Il CashReport per valuta non
    porta alcun valore in base, quindi la base dell'export non lo qualifica. Il backfill
    BCE (ristretto a `base_currency = 'EUR'`) tocca solo i saldi in EUR, dove scrive gli
    stessi valori (balance_base = balance, fx_rate = 1): nessun conflitto.
    """
    for r in rows:
        ccy = (r.currency or "").strip().upper() or None
        r.base_currency = ccy
        r.balance_base = r.balance if ccy else None
        r.fx_rate = Decimal(1) if ccy else None


# --- normalize() --------------------------------------------------------------

def normalize(xml: str | bytes) -> NormalizedData:
    """Parse del FlexQueryResponse -> righe nello schema comune.

    Args:
        xml: contenuto dello statement (root FlexQueryResponse).

    Returns:
        NormalizedData con positions, balances, snapshots.

    Raises:
        ValueError: se la root non è FlexQueryResponse (es. ci è arrivato per
            errore un FlexStatementResponse di errore, che va gestito in fetch()).
    """
    root = ET.fromstring(xml)
    if root.tag != "FlexQueryResponse":
        raise ValueError(
            f"Root XML inattesa: '{root.tag}' (atteso 'FlexQueryResponse'). "
            "Probabile FlexStatementResponse di errore: va gestito in fetch()."
        )

    data = NormalizedData()

    for statement in root.iter("FlexStatement"):
        account_id = statement.get("accountId", "")
        # la base dichiarata si legge UNA volta per statement e si
        # copia su ogni riga di quello statement (vedi _assegna_base_currency).
        base_dichiarata = _declared_base_currency(statement)
        inizio = {nome: len(getattr(data, nome)) for nome in _TABELLE_CON_BASE}
        inizio_saldi = len(data.balances)

        # --- OpenPositions -> positions ---
        for pos in statement.iter("OpenPosition"):
            a = pos.attrib
            as_of = _to_date(a.get("reportDate"))
            quantity = _to_decimal(a.get("position"))
            if as_of is None or quantity is None:
                # senza data o quantità la riga è inutilizzabile: la saltiamo
                continue
            data.positions.append(
                PositionRow(
                    account_id=a.get("accountId", account_id),
                    symbol=a.get("symbol", ""),
                    asset_class=a.get("assetCategory") or None,
                    quantity=quantity,
                    avg_cost=_to_decimal(a.get("costBasisPrice")),
                    market_value=_to_decimal(a.get("positionValue")),
                    currency=a.get("currency", ""),
                    as_of_date=as_of,
                    isin=_extract_isin(a),
                    conid=(a.get("conid") or None),
                    # arricchimento: valuta base (con fallback positionValue*fxRateToBase),
                    # cambio, sotto-categoria (tolleranti se assenti)
                    market_value_base=_market_value_base(a),
                    fx_rate=_to_decimal(a.get("fxRateToBase")),
                    sub_category=(a.get("subCategory") or None),
                )
            )

        # --- EquitySummaryByReportDateInBase -> net_worth_snapshots ---
        # STORICO: una riga per reportDate. Su una query a intervallo l'export ha
        # UNA riga per ogni giorno: emettiamo UNO snapshot per ciascuna data, così
        # la curva Net Worth nel tempo si popola (non solo l'ultimo giorno).
        # L'upsert è idempotente su snapshot_date, quindi un backfill multi-giorno è
        # sicuro e non duplica. Se per la stessa data comparissero più righe (caso
        # anomalo), l'ultima vista vince (coerente con l'UPSERT a valle).
        snapshots_by_date: dict[date, NetWorthSnapshot] = {}
        for summ in statement.iter("EquitySummaryByReportDateInBase"):
            a = summ.attrib
            snap_date = _to_date(a.get("reportDate"))
            total = _to_decimal(a.get("total"))
            if snap_date is None or total is None:
                continue
            snapshots_by_date[snap_date] = NetWorthSnapshot(
                account_id=a.get("accountId", account_id),
                snapshot_date=snap_date,
                total_assets=total,
                cash=_to_decimal(a.get("cash")),
                stock=_to_decimal(a.get("stock")),
                currency_ref=a.get("currency", ""),
            )
        # ordinati per data crescente: utile per leggibilità/test deterministici
        for snap in sorted(snapshots_by_date.values(), key=lambda s: s.snapshot_date):
            data.snapshots.append(snap)

        # --- CashReportCurrency -> balances (solo valute reali) ---
        for cash in statement.iter("CashReportCurrency"):
            a = cash.attrib
            if _is_base_summary_row(a):
                # riga aggregata in valuta base: non è un saldo per valuta reale,
                # la escludiamo da balances
                continue
            # CashReport è di periodo: la data del saldo è toDate (saldo finale).
            as_of = _to_date(a.get("toDate")) or _to_date(a.get("fromDate"))
            ending = _to_decimal(a.get("endingCash"))
            if as_of is None or ending is None:
                continue
            data.balances.append(
                BalanceRow(
                    account_id=a.get("accountId", account_id),
                    balance=ending,
                    currency=a.get("currency", ""),
                    as_of_date=as_of,
                )
            )

        # --- CashTransaction -> transactions (depositi/prelievi, dividendi, fee) ---
        data.transactions.extend(_parse_cash_transactions(statement, account_id))

        # --- Trade -> trades (operazioni e conversioni valutarie) ---
        data.trades.extend(_parse_trades(statement, account_id))

        # --- CorporateAction -> corporate_actions (raggruppamenti, frazionamenti...) ---
        data.corporate_actions.extend(_parse_corporate_actions(statement, account_id))

        for nome in _TABELLE_CON_BASE:
            _assegna_base_currency(getattr(data, nome)[inizio[nome]:], base_dichiarata)
        _assegna_base_saldi(data.balances[inizio_saldi:])

    return data
