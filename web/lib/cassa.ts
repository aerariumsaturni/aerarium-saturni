// CASSA e SPESE (UI v3): tipi del contratto di /api/cassa e /api/spese
// e funzioni PURE che
// trasformano la risposta in righe da disegnare. Nessun ricalcolo dei numeri
// qui si decidono solo scale, colori, etichette e cosa mostrare.

import type { ValutaMeta } from "./api.ts";
import { cleanDescription, type Fmt } from "./format.ts";
import { NON_CATEGORIZZATO } from "./categorie.ts";
import { tk, type Ui } from "./ui.ts";

// --- contratto -------------------------------------------------------------

export type Bucket = "spending" | "income" | "cash_deposit" | "internal" | "invested";

export interface ContoCassa {
  id: number;
  name: string; // «banca valuta», mai l'id tecnico
  bank: string | null;
  currency: string;
  balance: number; // nativo
  balance_value: number | null; // nella valuta della risposta; null = non convertibile
  balance_date: string | null;
  updated: string | null; // max(data saldo, ultimo movimento)
  // true = fonte MANUALE (estratto scaricato a mano, es. Alpian CSV): la freschezza non
  // si giudica sulle 48 h. Assente nelle risposte vecchie = false.
  manual?: boolean;
  stale: boolean; // automatiche: > 48 h; manuali: ultimo estratto > 35 giorni
  history: (number | null)[]; // 90 saldi nativi
}

export interface Spesi {
  fisse: number;
  variabili: number;
  totale: number;
}

export interface CategoriaSpesa {
  category: string;
  amount: number;
  amount_fisse: number;
  avg: number | null;
  delta_pct: number | null;
  sopra_media: boolean;
}

export interface MovimentoCassa {
  id: number;
  date: string;
  account_id: number;
  account: string;
  bank: string | null;
  amount: number; // nativo, con segno
  currency: string;
  amount_value: number | null;
  counterparty: string | null;
  description: string | null;
  category: string; // categoria effettiva (manuale > regola > AI)
  category_source?: "manuale" | "regola" | "ai" | null; // da dove viene la categoria
  category_tech: string | null;
  bucket: Bucket;
  tipo: "fissa" | "variabile" | null;
}

export interface Cassa extends ValutaMeta {
  month: string;
  has_accounts?: boolean; // false = no bank was ever connected
  partial: boolean;
  day: number;
  days_in_month: number;
  month_progress: number;
  accounts: ContoCassa[];
  total: number;
  n_accounts: number;
  liquidity_90d: { date: string; value: number | null }[];
  spent: Spesi;
  income: number;
  variabili_vs_avg: {
    amount: number;
    avg: number | null;
    pct: number | null;
    avg_to_day: number | null;
    month_progress: number;
    avg_months: string[];
  };
  categories: CategoriaSpesa[];
  cumulative: {
    month: (number | null)[];
    avg: (number | null)[] | null;
    avg_months: string[];
  };
  movements: MovimentoCassa[];
  n_movements: number;
  q: string | null;
  fx_incomplete: string[];
}

export interface DettaglioCategoria {
  category: string | null; // null = tutte le spese del mese

  amount: number;
  avg: number | null;
  delta_pct: number | null;
  months: { month: string; amount: number | null; partial: boolean }[];
  movements: MovimentoCassa[];
  n_movements: number;
}

export interface Spese extends ValutaMeta {
  month: string;
  has_accounts?: boolean; // false = no bank was ever connected
  partial: boolean;
  spent: Spesi;
  categories: CategoriaSpesa[];
  avg_months: string[];
  detail: DettaglioCategoria | null;
  fx_incomplete: string[];
}

// --- categorie --------------------------------------------------------------

// Name the API uses for spending the AI has not sorted (analytics/spese.py).
export { NON_CATEGORIZZATO };

// Vero quando TUTTA la spesa del mese e' «Non categorizzato» (categorie AI ferme). In quel caso le altre categorie della media sarebbero
// tutte a 0 e −100%: una ripartizione finta. Si mostra una riga sola, onesta.
export function soloNonCategorizzato(categorie: CategoriaSpesa[]): boolean {
  const conSpesa = categorie.filter((c) => c.amount > 0);
  return conSpesa.length > 0 && conSpesa.every((c) => c.category === NON_CATEGORIZZATO);
}

export interface RigaCategoria {
  category: string;
  label: string; // uppercase, in the language in use, as in the mockup
  amount: number;
  fill: number; // 0..1, larghezza della barra
  marker: number | null; // 0..1, posizione della media; null = nessun confronto
  sopra: boolean; // sopra la media -> colore attenzione (lilla)
  delta: string; // «+12%», «−6%», «-» se non confrontabile
  barra: boolean; // false = riga senza barra (solo «Non categorizzato»)
}

// Righe del grafico «spese per categoria»: una scala COMUNE (il massimo fra
// importi e medie) cosi' barre e marcatori si confrontano fra le righe.
export function righeCategorie(categorie: CategoriaSpesa[], ui: Ui): RigaCategoria[] {
  if (soloNonCategorizzato(categorie)) {
    const c = categorie.find((x) => x.category === NON_CATEGORIZZATO)!;
    // Nessun confronto con la media: nei mesi passati la stessa spesa era
    // ripartita in categorie, la media di «Non categorizzato» non e' omogenea.
    return [
      { category: c.category, label: ui.category(c.category).toUpperCase(), amount: c.amount, fill: 1, marker: null, sopra: false, delta: "-", barra: false },
    ];
  }
  const scala = Math.max(0, ...categorie.map((c) => Math.max(c.amount, c.avg ?? 0)));
  const frac = (n: number) => (scala > 0 ? Math.min(1, Math.max(0, n / scala)) : 0);
  return categorie.map((c) => ({
    category: c.category,
    label: ui.category(c.category).toUpperCase(),
    amount: c.amount,
    fill: frac(c.amount),
    marker: c.avg == null ? null : frac(c.avg),
    sopra: c.sopra_media,
    delta: deltaTesto(c.delta_pct),
    barra: true,
  }));
}

// Frazione (0.44) -> «+44%»; (−0.06) -> «−6%»; null -> «-».
export function deltaTesto(d: number | null | undefined): string {
  if (d == null || !Number.isFinite(d)) return "-";
  const p = Math.round(d * 100);
  if (p === 0) return "0%";
  return p > 0 ? `+${p}%` : `−${Math.abs(p)}%`;
}

// Percentuale semplice senza segno: 0.38 -> «38%».
export function pctTesto(f: number | null | undefined): string {
  if (f == null || !Number.isFinite(f)) return "-";
  return `${Math.round(f * 100)}%`;
}

// --- variabili vs media ------------------------------------------------------

// Si spende «piu' del solito» se le variabili a oggi superano il mese medio allo
// stesso giorno (marcatore «MEDIA AL 10»). Senza media: nessun giudizio.
export function sopraRitmo(v: Cassa["variabili_vs_avg"]): boolean {
  return v.avg_to_day != null && v.amount > v.avg_to_day;
}

// --- movimenti ---------------------------------------------------------------

const ETICHETTA_BUCKET: Record<Exclude<Bucket, "spending">, string> = {
  income: tk("cassa.bucket.income"),
  cash_deposit: tk("cassa.bucket.cash_deposit"),
  internal: tk("cassa.bucket.internal"),
  invested: tk("cassa.bucket.invested"),
};

// Colonna «categoria» di un movimento: la categoria di spesa per le spese, il
// tipo di flusso per tutto il resto (un giroconto non e' una spesa).
export function categoriaMovimento(m: Pick<MovimentoCassa, "bucket" | "category">, ui: Ui): string {
  if (m.bucket === "spending") return ui.category(m.category).toUpperCase();
  const key = ETICHETTA_BUCKET[m.bucket];
  return key ? ui.t(key) : m.bucket.toUpperCase();
}

const PER_TECNICA: Record<string, string> = {
  TRANSFER: tk("cassa.tech.transfer"),
  EXCHANGE: tk("cassa.tech.exchange"),
  ATM: tk("cassa.tech.atm"),
  TOPUP: tk("cassa.tech.topup"),
  CARD_PAYMENT: tk("cassa.tech.card_payment"),
  CARD_REFUND: tk("cassa.tech.card_refund"),
  FEE: tk("cassa.tech.fee"),
};

// Testo del movimento: controparte > descrizione ripulita > tipo tecnico.
export function descrizioneMovimento(
  m: Pick<MovimentoCassa, "counterparty" | "description" | "category_tech">,
  ui: Ui,
): string {
  const cp = m.counterparty?.trim();
  if (cp) return cp;
  const d = m.description ? cleanDescription(m.description) : "";
  if (d) return d;
  const tech = m.category_tech && PER_TECNICA[m.category_tech];
  return tech ? ui.t(tech) : ui.t("cassa.movement");
}

// Classe del colore dell'importo: verde solo per le entrate, grigio per
// i flussi che non sono spesa (giroconti, investimenti), testo normale per le spese.
export function toneMovimento(m: Pick<MovimentoCassa, "bucket">): string {
  if (m.bucket === "income" || m.bucket === "cash_deposit") return "text-pos-text";
  if (m.bucket === "internal" || m.bucket === "invested") return "text-text2";
  return "text-text";
}

// Importo mostrato: nella valuta della risposta se convertibile, altrimenti nativo
// con il suo codice (onesta': mai un numero in una valuta che non e' la sua).
export function importoMovimento(m: Pick<MovimentoCassa, "amount" | "amount_value" | "currency">, f: Fmt): string {
  if (m.amount_value != null) return f.num(m.amount_value);
  return `${m.currency} ${f.num(m.amount)}`;
}

// --- grafici SVG -------------------------------------------------------------

// Punti di una polilinea in un riquadro w×h (y verso il basso) con scala 0..yMax.
// I null interrompono la linea (giorni futuri del mese in corso): si disegna
// solo il tratto iniziale continuo.
export function polilinea(
  valori: (number | null)[],
  w: number,
  h: number,
  yMin: number,
  yMax: number,
): string {
  const n = valori.length;
  if (n === 0) return "";
  const span = yMax - yMin || 1;
  const out: string[] = [];
  for (let i = 0; i < n; i++) {
    const v = valori[i];
    if (v == null) break;
    const x = n === 1 ? 0 : (i / (n - 1)) * w;
    const y = h - ((v - yMin) / span) * h;
    out.push(`${round1(x)},${round1(y)}`);
  }
  return out.join(" ");
}

function round1(n: number): number {
  return Math.round(n * 10) / 10;
}

// Massimo «tondo» dell'asse (1, 2, 2.5, 5 × 10^k) >= v; 0 -> 1.
export function massimoTondo(v: number): number {
  if (!(v > 0)) return 1;
  const mag = Math.pow(10, Math.floor(Math.log10(v)));
  for (const k of [1, 1.2, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10]) {
    if (k * mag >= v) return k * mag;
  }
  return 10 * mag;
}

// Etichette dei mesi lungo una serie giornaliera: una per ogni primo del mese,
// con la posizione (0..1) sull'asse. Se la serie non contiene un «primo» si
// etichetta il mese del primo punto all'inizio.
export function tacchineMesi(date: string[], f: Fmt): { label: string; x: number }[] {
  const n = date.length;
  if (n === 0) return [];
  const out: { label: string; x: number }[] = [];
  date.forEach((d, i) => {
    if (d.endsWith("-01")) out.push({ label: f.monthShort(d.slice(0, 7)), x: n === 1 ? 0 : i / (n - 1) });
  });
  if (out.length === 0 || out[0].x > 0.08) out.unshift({ label: f.monthShort(date[0].slice(0, 7)), x: 0 });
  return out;
}

// --- freschezza del singolo conto ---------------------------------------------
// Automatico: verde «aggiornato GG.MM», lilla se > 48 h. Manuale: «manuale · GG.MM»
// (data dell'ultimo estratto) con puntino NEUTRO; lilla solo se l'estratto ha > 35 giorni.
export type TonoPuntino = "pos" | "attn" | "neutro";

export function statoConto(c: Pick<ContoCassa, "updated" | "manual">, ui: Ui): string {
  if (c.manual) return c.updated ? ui.t("cassa.state.manual", { date: ui.f.date(c.updated) }) : ui.t("cassa.state.manual_never");
  return c.updated ? ui.t("cassa.state.updated", { date: ui.f.date(c.updated) }) : ui.t("cassa.state.never");
}

export function tonoPuntinoConto(c: Pick<ContoCassa, "stale" | "manual">): TonoPuntino {
  if (c.stale) return "attn";
  return c.manual ? "neutro" : "pos";
}

export function descrizionePuntinoConto(c: Pick<ContoCassa, "stale" | "manual">, ui: Ui): string {
  if (c.manual) return ui.t(c.stale ? tk("cassa.dot.manual_old") : tk("cassa.dot.manual"));
  return ui.t(c.stale ? tk("cassa.dot.old") : tk("cassa.dot.fresh"));
}

// Freschezza da dichiarare nell'header: il dato bancario PIU' RECENTE fra i conti
// (= quando e' girato l'ultimo import). Lo stato dei singoli conti lo dice il
// puntino accanto a ciascuno.
export function freschezzaConti(conti: Pick<ContoCassa, "updated">[]): string | null {
  const date = conti.map((c) => c.updated).filter((d): d is string => !!d);
  return date.length ? date.reduce((a, b) => (a > b ? a : b)) : null;
}

// Conti mostrati per esteso: quelli con saldo diverso da zero. I conti a zero
// (dormienti) restano contati ma raccolti in una riga sola.
export function divideConti<T extends Pick<ContoCassa, "balance">>(conti: T[]): { attivi: T[]; zero: T[] } {
  return {
    attivi: conti.filter((c) => Math.abs(c.balance) >= 0.005),
    zero: conti.filter((c) => Math.abs(c.balance) < 0.005),
  };
}
