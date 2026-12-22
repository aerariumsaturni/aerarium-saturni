// Asse X temporale con tick ADATTIVI al periodo (requisito del design):
//   1M            -> days/weeks      ("20 mag" / "May 20")
//   6M / YTD / 1A -> months          ("gen", "feb" / "Jan", "Feb")
//   MAX (long)    -> quarters/years  ("T1 26" / "Q1 26")
// La scelta dipende dallo SPAN reale dei dati, non solo dall'etichetta del range,
// cosi resta corretta anche se la storia disponibile e piu corta del range.

import type { Fmt } from "./format.ts";
import type { Range } from "./api.ts";

const DAY = 86_400_000;

// ISO AAAA-MM-GG -> timestamp UTC mezzanotte. UTC ovunque: niente derive di fuso
// tra render server e client.
export function isoToMs(iso: string): number {
  return Date.parse(`${iso}T00:00:00Z`);
}

function utcParts(ms: number) {
  const d = new Date(ms);
  return {
    y: d.getUTCFullYear(),
    m: d.getUTCMonth(),
    day: d.getUTCDate(),
  };
}

function monthStartMs(y: number, m: number): number {
  return Date.UTC(y, m, 1);
}

export interface XAxisModel {
  domain: [number, number];
  ticks: number[];
  format: (ms: number) => string;
}

// Costruisce dominio, tick e formatter per una serie di date ISO.
export function buildXAxis(dates: string[], range: Range, f: Fmt): XAxisModel {
  if (dates.length === 0) {
    const now = Date.now();
    return { domain: [now, now], ticks: [now], format: () => "" };
  }

  const first = isoToMs(dates[0]);
  const last = isoToMs(dates[dates.length - 1]);
  const spanDays = (last - first) / DAY;
  const multiYear = utcParts(first).y !== utcParts(last).y;

  // --- 1M (o storia <= ~45g): tick settimanali, etichetta "g mes" ---
  if (range === "1M" || spanDays <= 45) {
    const ticks: number[] = [];
    for (let t = first; t <= last + 1; t += 7 * DAY) ticks.push(t);
    // assicura il bordo destro
    if (ticks[ticks.length - 1] < last - 2 * DAY) ticks.push(last);
    return {
      domain: [first, last],
      ticks,
      format: (ms) => {
        const p = utcParts(ms);
        return f.lang === "en" ? `${f.monthAbbr(p.m)} ${p.day}` : `${p.day} ${f.monthAbbr(p.m)}`;
      },
    };
  }

  // --- 6M/YTD/1A (o storia <= ~2 anni): tick mensili ---
  if (range === "6M" || range === "YTD" || range === "1A" || spanDays <= 750) {
    const ticks: number[] = [];
    const start = utcParts(first);
    let y = start.y;
    let m = start.m;
    // primo tick: inizio mese >= first (se first e il giorno 1, parte da li)
    if (start.day > 1) {
      m += 1;
      if (m > 11) { m = 0; y += 1; }
    }
    for (let ms = monthStartMs(y, m); ms <= last; ) {
      ticks.push(ms);
      m += 1;
      if (m > 11) { m = 0; y += 1; }
      ms = monthStartMs(y, m);
    }
    if (ticks.length === 0) ticks.push(first);
    return {
      domain: [first, last],
      ticks,
      format: (ms) => {
        const p = utcParts(ms);
        return multiYear
          ? `${f.monthAbbr(p.m)} ${String(p.y).slice(2)}`
          : f.monthAbbr(p.m);
      },
    };
  }

  // --- MAX lungo: tick trimestrali, etichetta "Tn yy" ---
  const ticks: number[] = [];
  const start = utcParts(first);
  let y = start.y;
  let q = Math.floor(start.m / 3);
  for (let ms = monthStartMs(y, q * 3); ms <= last; ) {
    if (ms >= first) ticks.push(ms);
    q += 1;
    if (q > 3) { q = 0; y += 1; }
    ms = monthStartMs(y, q * 3);
  }
  if (ticks.length === 0) ticks.push(first);
  return {
    domain: [first, last],
    ticks,
    format: (ms) => {
      const p = utcParts(ms);
      const quarter = Math.floor(p.m / 3) + 1;
      return `${f.lang === "it" ? "T" : "Q"}${quarter} ${String(p.y).slice(2)}`;
    },
  };
}

// Domino Y "zoomato" con padding, arrotondato a step leggibili. Per i grafici
// valore: evita che le linee restino schiacciate in cima a un asse 0-based.
export function niceDomain(min: number, max: number, padFrac = 0.08): [number, number] {
  if (min === max) return [min - 1, max + 1];
  const pad = (max - min) * padFrac;
  const lo = min - pad;
  const hi = max + pad;
  const step = niceStep((hi - lo) / 4);
  return [Math.floor(lo / step) * step, Math.ceil(hi / step) * step];
}

function niceStep(raw: number): number {
  const mag = Math.pow(10, Math.floor(Math.log10(raw)));
  const norm = raw / mag;
  const nice = norm <= 1 ? 1 : norm <= 2 ? 2 : norm <= 5 ? 5 : 10;
  return nice * mag;
}
