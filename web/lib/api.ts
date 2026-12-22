// Client tipizzato verso la API FastAPI (fonte unica delle metriche).
// Il frontend NON ricalcola nulla e NON legge Postgres: chiede e disegna.
// I tipi rispecchiano le risposte di api/main.py.

import { withCcy } from "@/lib/valuta";
import type { Cassa, Spese } from "@/lib/cassa";

export type Range = "1M" | "6M" | "YTD" | "1A" | "MAX";
export const RANGES: Range[] = ["1M", "6M", "YTD", "1A", "MAX"];

// ogni risposta monetaria dichiara la valuta dei suoi importi neutri.
// Il simbolo a schermo si prende da `currency`, MAI dallo stato del selettore.
export interface ValutaMeta {
  currency: string; // "CHF" | "EUR" | ...
  fx_stale?: boolean; // true = fixing BCE piu' vecchio di 5 giorni (job fermo?)
  fx_fixing_date?: string | null; // data del fixing usato (null in EUR)
}

// GET /api/valute — configurazione del selettore (da env dell'API).
export interface Valute {
  default: string;
  allowed: string[];
  language?: string; // APP_LANGUAGE ("en", "it"): the language of the dashboard
  timezone?: string; // APP_TIMEZONE: the zone the dates are written in
}

// GET /api/ready — what this install has data for. A page reads it to say what is missing
// instead of asking for a figure that cannot exist yet.
export interface Ready {
  bank: boolean; // at least one bank account
  spending: boolean; // a full month with spending: the FIRE default can be estimated
  nav_days: number; // days with an account value at the broker (returns need two)
}

// GET /api/summary?range=
export interface Summary extends ValutaMeta {
  range: Range;
  nav: number; // patrimonio netto (in `currency`), include cash
  versato_netto: number; // depositi - prelievi nel periodo (EUR base)
  guadagno: number; // nav - nav_inizio - versato_netto (EUR)
  twr: number; // frazione (0.084 = 8,4%)
  xirr: number; // frazione annualizzata
  delta_30g: number; // variazione NAV su 30 giorni (EUR)
}

// GET /api/timeseries?range=
export interface TimePoint {
  date: string; // ISO AAAA-MM-GG
  value: number; // NAV del giorno (EUR)
  contributions: number; // versato cumulato nel periodo (EUR base)
}
export interface TwrPoint {
  date: string;
  pct: number; // gia in punti percentuali (es. 13.88)
}
export interface Timeseries extends ValutaMeta {
  range: Range;
  points: TimePoint[];
  twr: TwrPoint[];
}

// GET /api/allocation
// avg_cost / current_price / cost_basis / market_value / pnl sono in valuta
// NATIVA (`currency`); value_base e' il valore corrente in EUR.
export interface Holding {
  symbol: string;
  sub_category: string | null; // ETF | COMMON | ADR | GDR | PREFERRED | ...
  asset_class: string | null;
  currency: string;
  isin: string | null;
  quantity: number | null;
  avg_cost: number | null; // prezzo medio di carico (nativo)
  current_price: number | null; // prezzo attuale (nativo)
  cost_basis: number | null; // costo totale (nativo)
  market_value: number | null; // valore attuale (nativo)
  value_base: number; // valore attuale (EUR, registro) — legacy
  value: number; // valore attuale nella valuta `currency` della risposta
  fx_rate: number | null;
  pnl: number | null; // guadagno/perdita (nativo)
  pnl_pct: number | null;
  multiple: number | null; // moltiplicatore del capitale
  pct: number; // % sul totale posizioni (lo ricalcoliamo su NAV lato UI)
}
export interface Allocation extends ValutaMeta {
  total: number; // totale posizioni (in `currency`), SENZA cash
  holdings: Holding[];
}

// GET /api/liquidity?range=
// Liquidita bancaria (Enable Banking / Revolut), IBKR escluso. total_eur e' uno
// snapshot dei saldi correnti (NON dipende dal range); cashflow/categories/recent
// si riferiscono al periodo selezionato.
export interface CurrencyBalance {
  currency: string; // EUR | USD | CHF | MXN | JPY
  balance: number; // saldo in valuta nativa
  balance_eur: number; // equivalente in EUR (tassi BCE) — legacy
  balance_value: number | null; // equivalente in `currency`
}
export interface CashflowMonth {
  month: string; // "AAAA-MM"
  inflow_eur: number; // entrate del mese (EUR)
  outflow_eur: number; // uscite del mese (EUR, valore positivo)
  net_eur: number; // inflow - outflow (EUR)
  inflow: number; // come sopra, in `currency`
  outflow: number;
  net: number;
}
export interface SpendCategory {
  category: string; // CARD_PAYMENT | TRANSFER | ATM | EXCHANGE | ...
  amount_eur: number; // uscite per categoria (EUR)
  amount_value: number; // idem in `currency`
}
export interface BankBalance {
  bank: string; // institution: Revolut | Buddy Bank | ...
  balance_eur: number; // saldo della banca in EUR (somma conti EB di quella banca)
  balance_value: number; // idem in `currency`
}
export interface RecentMovement {
  date: string; // ISO AAAA-MM-GG
  amount: number; // importo in valuta nativa (con segno)
  currency: string;
  amount_eur: number; // equivalente in EUR (con segno)
  amount_value: number | null; // equivalente in `currency` (con segno)
  counterparty: string | null;
  description: string | null;
  category: string | null; // CARD_PAYMENT | TRANSFER | EXCHANGE | ATM | TOPUP | ...
  direction: "in" | "out";
}
export interface Liquidity extends ValutaMeta {
  range: Range;
  total_eur: number; // liquidita totale corrente (EUR) — legacy
  total: number; // liquidita totale corrente in `currency`
  by_currency: CurrencyBalance[];
  by_bank: BankBalance[]; // ripartizione per banca (Revolut, Buddy Bank, ...), EUR
  cashflow: CashflowMonth[];
  categories: SpendCategory[];
  recent: RecentMovement[];
  fx_incomplete: string[]; // valute senza tasso (onesta); vuoto = tutto convertito
}

// GET /api/benchmark?range=
// Confronto portafoglio vs indici. Tutte le serie arrivano GIA
// ribasate a 100 sul primo punto del range: il frontend non ricalcola nulla,
// disegna e basta.
export interface BenchmarkPoint {
  date: string; // ISO AAAA-MM-GG
  value: number; // indice base 100 a inizio periodo
}
export interface BenchmarkSeries {
  key: string; // "portfolio" | chiave dell'indice benchmark (es. "MSCI_ACWI_NR_EUR")
  label: string; // etichetta pronta per la legenda (dal contratto API)
  points: BenchmarkPoint[];
}
export interface Benchmark extends ValutaMeta {
  range: Range;
  series: BenchmarkSeries[];
  fx_incomplete: boolean; // true = tassi BCE mancanti ad alcune date (onesta)
}

// Base URL lato server (Server Component + route handlers). In Docker l'API e
// raggiungibile dal nome del servizio; in dev e su loopback. Mai esposto al browser.
export function serverApiBase(): string {
  return process.env.API_INTERNAL_URL ?? "http://127.0.0.1:8000";
}

// Base URL del servizio host della chat (fuori Docker). In dev via `npm run dev`
// e in loopback; nel container web e raggiungibile via host-gateway. Mai esposto
// al browser (solo il route handler /api/chat lo chiama, lato server).
export function chatServiceBase(): string {
  return process.env.CHAT_INTERNAL_URL ?? "http://127.0.0.1:8100";
}

// --- Fetch lato SERVER (Server Component / route handler) -------------------

// Errore HTTP dell'API con lo status (400 = parametro rifiutato, 404 = non trovato):
// le pagine distinguono «API giu'» da «richiesta non valida».
export class ApiError extends Error {
  constructor(
    message: string,
    public status: number,
  ) {
    super(message);
  }
}

async function serverGet<T>(path: string): Promise<T> {
  const res = await fetch(`${serverApiBase()}${path}`, { cache: "no-store" });
  if (!res.ok) {
    throw new ApiError(`API ${path} -> HTTP ${res.status}`, res.status);
  }
  return (await res.json()) as T;
}

function conQuery(path: string, params: Record<string, string | null | undefined>): string {
  const qs = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v) qs.set(k, v);
  const s = qs.toString();
  return s ? `${path}?${s}` : path;
}

// `ccy` null = nessuna scelta: l'API usa DISPLAY_CCY_DEFAULT.
type Ccy = string | null | undefined;
export const fetchValuteServer = () => serverGet<Valute>(`/api/valute`);
export const fetchReadyServer = (ccy?: Ccy) => serverGet<Ready>(withCcy(`/api/ready`, ccy));
export const fetchSummaryServer = (range: Range, ccy?: Ccy) =>
  serverGet<Summary>(withCcy(`/api/summary?range=${range}`, ccy));
export const fetchTimeseriesServer = (range: Range, ccy?: Ccy) =>
  serverGet<Timeseries>(withCcy(`/api/timeseries?range=${range}`, ccy));
export const fetchAllocationServer = (ccy?: Ccy) =>
  serverGet<Allocation>(withCcy(`/api/allocation`, ccy));
export const fetchBenchmarkServer = (range: Range, ccy?: Ccy) =>
  serverGet<Benchmark>(withCcy(`/api/benchmark?range=${range}`, ccy));
export const fetchDividendsServer = (range: Range, ccy?: Ccy) =>
  serverGet<Dividends>(withCcy(`/api/dividends?range=${range}`, ccy));
export const fetchCostiServer = (anno: number | null, ccy?: Ccy) =>
  serverGet<Costi>(withCcy(anno == null ? "/api/costi" : `/api/costi?anno=${anno}`, ccy));
export const fetchRealizedServer = (year: number | null, ccy?: Ccy) =>
  serverGet<Realized>(withCcy(year == null ? "/api/realized" : `/api/realized?anno=${year}`, ccy));
// CASSA / SPESE (UI v3): tipi in lib/cassa.ts.
export const fetchCassaServer = (month: string, ccy?: Ccy, q?: string | null) =>
  serverGet<Cassa>(withCcy(conQuery(`/api/cassa`, { month, q }), ccy));
export const fetchSpeseServer = (month: string, categoria?: string | null, ccy?: Ccy) =>
  serverGet<Spese>(withCcy(conQuery(`/api/spese`, { month, categoria }), ccy));

// --- Fetch lato CLIENT (browser) -------------------------------------------
// Solo PIANO (FIRE, Monte Carlo) carica dal browser; il resto e' renderizzato sul
// server. Le route proxy /api/* restano anche per le verifiche a mano.
// Il browser parla SOLO con il server Next (stessa origine, loopback): niente
// CORS, niente accesso diretto all'API. Le route /api/* fanno da proxy sottile.

async function clientGet<T>(path: string): Promise<T> {
  const res = await fetch(path, { cache: "no-store" });
  if (!res.ok) {
    throw new Error(`${path} -> HTTP ${res.status}`);
  }
  return (await res.json()) as T;
}


// --- Savings ------------------------------------------------------
// GET /api/savings?range=
// Saving rate e burn rate mensili dai movimenti bancari EB. Regole applicate
// dal backend (giroconti interni esclusi, bonifici IBKR = investimento,
// contante marcato a parte) dichiarate in rules_notes (trasparenza).
export interface SavingsMonth {
  month: string; // "AAAA-MM"
  income: number; // entrate esterne del mese (EUR), incluso il contante
  spending: number; // spese di consumo (EUR, valore positivo)
  invested: number; // bonifici verso IBKR (EUR, risparmio investito)
  cash_deposits: number; // quota di income versata in contanti ATM (EUR)
  saving_rate: number | null; // (income - spending) / income; null se income 0
  partial: boolean; // true = mese corrente, dati incompleti
}
export interface Savings extends ValutaMeta {
  range: Range;
  months: SavingsMonth[];
  burn_rate: number | null; // spese medie mensili, ultimi 3 mesi pieni (EUR)
  avg_saving_rate: number | null; // aggregato sui mesi pieni del range
  rules_notes: string[]; // esclusioni applicate, in italiano
}

// --- FIRE ---------------------------------------------------------
// GET /api/fire — FOTOGRAFIA: nessun parametro range. Numero FIRE (multiplo
// delle spese annue), progresso e data FI per 3 scenari deterministici
// (rendimenti REALI 2%/5%/8%). Le ipotesi arrivano dal backend in assumptions
// (mai numeri senza ipotesi a schermo). Le traiettorie Monte Carlo sono in un altro endpoint, non qui.
export interface FireScenario {
  nome: string; // "prudente" | "base" | "ottimista"
  rendimento_annuo: number; // frazione REALE annua (0.05 = 5%)
  data_fi: string | null; // "AAAA-MM"; null = oltre 60 anni (non raggiungibile)
  anni: number | null; // anni alla FI (1 decimale); null come sopra
}
export interface Fire extends ValutaMeta {
  fire_number: number; // capitale obiettivo (EUR reali)
  patrimonio: number; // NAV IBKR + liquidita' bancaria corrente (EUR)
  progress: number; // frazione patrimonio/fire_number (puo' superare 1)
  spese_annue: number; // spese annue usate (default: burn rate x 12)
  contributo_mensile: number; // versamento mensile usato (default: media 6 mesi)
  multiplo: number; // multiplo FIRE (default 25 = SWR 4%)
  scenarios: FireScenario[];
  assumptions: string[]; // ipotesi e limiti, in italiano
}
// Override opzionali: arrivano dai controlli UI della card FIRE.
// null/undefined = default automatico dai dati (decide il backend). La
// validazione dei domini (contributo >= 0, spese > 0) vive nel backend via
// Query; il client la anticipa solo per UX (bordo rosso, niente fetch).
export interface FireOverrides {
  contributoMensile?: number | null; // -> contributo_mensile
  speseAnnue?: number | null; // -> spese_annue
}
export function fetchFire(overrides?: FireOverrides, ccy?: Ccy): Promise<Fire> {
  const qs = new URLSearchParams();
  if (overrides?.contributoMensile != null) {
    qs.set("contributo_mensile", String(overrides.contributoMensile));
  }
  if (overrides?.speseAnnue != null) {
    qs.set("spese_annue", String(overrides.speseAnnue));
  }
  const s = qs.toString();
  return clientGet<Fire>(withCcy(`/api/fire${s ? `?${s}` : ""}`, ccy));
}

// --- Monte Carlo ----------------------------------------------------
// GET /api/montecarlo — FOTOGRAFIA come /api/fire: nessun parametro range.
// 10.000 traiettorie simulate in NumPy nel backend (bootstrap dei rendimenti
// giornalieri REALI dell'indice TWR, seed fisso): il frontend disegna e basta
// (i CALCOLI non vivono mai qui ne' in un LLM). Le ipotesi e i
// limiti del metodo arrivano in assumptions (mai numeri senza ipotesi).
export interface MonteCarloPoint {
  anno: number; // 1..20 (punti ANNUALI: payload leggero)
  valore: number; // patrimonio simulato a fine anno (EUR)
}
export interface MonteCarloPercentili {
  p10: MonteCarloPoint[]; // scenario sfavorevole (10° percentile)
  p50: MonteCarloPoint[]; // mediana
  p90: MonteCarloPoint[]; // scenario favorevole (90° percentile)
}
export interface MonteCarloHorizon {
  anni: number; // 5 | 10 | 20
  p10: number;
  p50: number;
  p90: number;
}
export interface MonteCarloFireProb {
  anni: number; // 5 | 10 | 20
  probabilita: number; // quota di traiettorie >= fire_number (0..1)
}
export interface MonteCarlo extends ValutaMeta {
  percentili: MonteCarloPercentili;
  orizzonti: MonteCarloHorizon[];
  prob_fire: MonteCarloFireProb[]; // vuota se fire_number non stimabile
  fire_number: number | null; // null = burn rate non disponibile (onesta)
  patrimonio: number; // W(0): NAV IBKR + liquidita' bancaria (perimetro Hero)
  contributo_mensile: number; // contributo usato (default = stesso di /api/fire)
  traiettorie: number; // numero di traiettorie simulate
  rendimento_atteso_reale: number; // drift dichiarato (media geometrica annua reale)
  assumptions: string[]; // ipotesi e limiti, in italiano
  elapsed_ms: number; // tempo di calcolo misurato nel backend (evidenza)
}
// Override del contributo: stesso valore condiviso con la card FIRE
// (lift state in Dashboard). null/undefined = default automatico dai dati.
export function fetchMonteCarlo(
  contributoMensile?: number | null,
  ccy?: Ccy,
): Promise<MonteCarlo> {
  const qs =
    contributoMensile != null
      ? `?contributo_mensile=${encodeURIComponent(String(contributoMensile))}`
      : "";
  return clientGet<MonteCarlo>(withCcy(`/api/montecarlo${qs}`, ccy));
}

// --- Dividendi ------------------------------------------------------
// GET /api/dividends?range=
// Dividendi e ritenute IBKR aggregati per mese, su amount_base (EUR).
// Convenzione segni fedele al dato Flex: gross >= 0, tax <= 0 (le ritenute
// arrivano negative), net = gross + tax. Vista INFORMATIVA: i dividendi sono
// GIA' dentro il NAV, non entrano in TWR/XIRR ne' nel versato dell'Hero.
export interface DividendMonth {
  month: string; // "AAAA-MM"
  gross: number; // lordo del mese (EUR, >= 0)
  tax: number; // ritenute del mese (EUR, <= 0: com'e' nel dato)
  net: number; // gross + tax
}
export interface DividendSymbol {
  symbol: string; // titolo pagante (es. ACME)
  net: number; // netto cumulato del titolo nel range (EUR)
}
export interface Dividends extends ValutaMeta {
  range: Range;
  months: DividendMonth[];
  cumulato_net: number; // netto cumulato nel range (EUR)
  by_symbol: DividendSymbol[]; // ordinati per net decrescente
  fx_note: string | null; // nota se righe senza controvalore EUR (di norma null)
}

// Costi di investire. `tipo` e' dedotto dai dati, non da un
// listino: "proporzionale" = la stessa percentuale su importi diversi (accorpare
// gli acquisti NON riduce nulla), "fisso" = lo stesso importo (accorpare li
// dimezza), null = con una sola operazione non si puo' dire. incidenza_pct e'
// null e non 0 quando il volume e' zero: indefinita, non nulla.
export interface CostiRotta {
  rotta: string;
  operazioni: number;
  volume: number;
  commissioni: number;
  incidenza_pct: number | null;
  tipo: "proporzionale" | "fisso" | null;
}

export interface CostiAnno {
  anno: number;
  operazioni: number;
  volume: number;
  commissioni: number;
  fee: number;
  totale: number;
  incidenza_pct: number | null;
}

export interface Costi extends ValutaMeta {
  anno: number | null;
  operazioni: number;
  volume: number;
  commissioni: number;
  fee: number;
  totale: number;
  incidenza_pct: number | null;
  per_rotta: CostiRotta[];
  per_anno: CostiAnno[];
}

// GET /api/realized?anno= — realized gains as IBKR states them, net of commissions.
export interface RealizedSum {
  realized: number | null; // in `currency` of the answer; null = not read or not convertible, never zero
  sales_count: number;
  unconverted: { currency: string; realized: number }[]; // left out of `realized`: no exchange rate
  without_pnl: number; // sales IBKR gives no result for, left out as well
}
export interface RealizedSale {
  date: string;
  kind: "sale" | "cover" | "corporate_action";
  quantity: number;
  price: number | null; // in the currency of the sale, like realized_native
  currency: string;
  commission: number | null; // already inside `realized`
  commission_currency: string;
  realized: number | null;
  realized_native: number | null;
}
export interface RealizedSecurity extends RealizedSum {
  id: string;
  symbol: string;
  former_symbols: string[];
  isin: string | null;
  closed: boolean;
  sales: RealizedSale[];
}
export interface RealizedYear extends RealizedSum {
  anno: number;
  complete: boolean;
  status: "pending" | "ok" | "no_field" | "no_section" | "refused" | "before_account";
  first_day: string | null; // days read from IBKR; null = none
  last_day: string | null;
  missing_field: string[]; // sections of the Flex query without the field
  missing_section: string[]; // sections the export does not have
  unavailable: boolean; // IBKR does not give it: before the account, or too old
}
export interface RealizedPosition {
  symbol: string;
  realized: number | null; // every year, whatever `anno`
  unrealized: number | null;
  total: number | null;
  shared_with: string[]; // other lines of the same security that `realized` covers too: no total then
}
export interface RealizedCoverage {
  complete: boolean;
  complete_from: number | null;
  missing: number[]; // years with sales not read
  missing_section: string[];
}
export interface Realized extends ValutaMeta, RealizedSum {
  anno: number | null;
  securities: RealizedSecurity[];
  per_anno: RealizedYear[]; // newest first
  positions: RealizedPosition[];
  coverage: RealizedCoverage;
}
