// Numbers, dates and months of the dashboard, in the language and the time zone of the
// application (APP_LANGUAGE, APP_TIMEZONE). Every number on screen goes through `fmt(lang, zone)`
// so that it stays consistent, and the server and the browser write the same text
// (no hydration mismatch): nothing here reads the locale or the zone of the machine.
// The currency always comes from the `currency` field of the API answer, never from
// the state of the selector.

import { normLang, type Lang } from "./i18n.ts";

// Raw description of a bank movement, without the technical references:
// - "MB:<uuid>" (machine id of internal transfers),
// - leftovers "To EUR" / "Exchanged to EUR" with no counterparty.
// Returns "" when nothing informative is left.
export function cleanDescription(desc: string): string {
  let s = desc
    .replace(/MB:[0-9a-f-]+/gi, "") // technical id of the transfer
    // compound patterns BEFORE the generic "To EUR" (order matters):
    .replace(/\bExchanged\s+to\s+[A-Z]{3}\b/gi, "")
    .replace(/\bTo\s+[A-Z]{3}\b/gi, "")
    .replace(/\s{2,}/g, " ")
    .trim();
  // isolated "to"/"from" left at the start or at the end
  s = s.replace(/^(to|from)\s+/i, "").replace(/\s+(to|from)$/i, "").trim();
  return s;
}

// Colour class for the sign (gains and losses only).
export function toneSegno(n: number): string {
  return n > 0 ? "text-pos-text" : n < 0 ? "text-neg-text" : "text-text2";
}

const MONTHS: Record<Lang, { long: string[]; abbr: string[] }> = {
  en: {
    long: ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"],
    abbr: ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"],
  },
  it: {
    long: ["gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno", "luglio", "agosto", "settembre", "ottobre", "novembre", "dicembre"],
    abbr: ["gen", "feb", "mar", "apr", "mag", "giu", "lug", "ago", "set", "ott", "nov", "dic"],
  },
};

const DAY_ONLY = /^(\d{4})-(\d{2})-(\d{2})$/;

// A zone name the runtime knows, else UTC (the default of APP_TIMEZONE).
export function normZone(zone: string | null | undefined): string {
  if (!zone) return "UTC";
  try {
    new Intl.DateTimeFormat("en", { timeZone: zone });
    return zone;
  } catch {
    return "UTC";
  }
}

interface Parts {
  y: string;
  mo: string;
  d: string;
  h: string;
  mi: string;
}

// An instant written in the zone of the application.
function zoned(date: Date, timeZone: string): Parts {
  const p: Record<string, string> = {};
  for (const x of new Intl.DateTimeFormat("en-GB", {
    timeZone,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
  }).formatToParts(date)) {
    p[x.type] = x.value;
  }
  return { y: p.year, mo: p.month, d: p.day, h: p.hour, mi: p.minute };
}

// An amount typed by a person, read with the separators of the language: "40,000" is forty thousand
// in English and nothing in Italian ("40.000" there). Apostrophes and spaces group in both.
// Returns null for an empty field and undefined for a text that is not clearly one amount: a
// grouping sign out of place, two kinds of grouping, or more than two decimals ("40.000" in
// English is most likely forty thousand written the other way).
// Never a guess: a wrong guess is off by a factor of a thousand.
export function parseAmount(text: string, language: string | null | undefined): number | null | undefined {
  const s = text.trim();
  if (s === "") return null;
  const it = normLang(language) === "it";
  const m = (it ? /^([+\-−]?)([\d.'’\s]*\d)(?:,(\d{1,2}))?$/ : /^([+\-−]?)([\d,'’\s]*\d)(?:\.(\d{1,2}))?$/).exec(s);
  if (!m) return undefined;
  const [, sign, whole, decimals = "0"] = m;
  const signs = new Set((whole.match(/\D/g) ?? []).map((c) => (c === "’" ? "'" : /\s/.test(c) ? " " : c)));
  if (signs.size > 1 || (signs.size === 1 && !/^[1-9]\d{0,2}(?:\D\d{3})+$/.test(whole))) return undefined;
  const n = Number(`${whole.replace(/\D/g, "")}.${decimals}`);
  if (!Number.isFinite(n)) return undefined;
  return sign && sign !== "+" && n !== 0 ? -n : n;
}

export interface Fmt {
  lang: Lang;
  zone: string;
  num(n: number, decimals?: number): string;
  numSigned(n: number, decimals?: number): string;
  pct(points: number, decimals?: number, signed?: boolean): string;
  axis(n: number): string;
  axisSmall(n: number): string;
  date(iso: string): string;
  dateTime(iso: string): string;
  dateFull(iso: string): string;
  monthTitle(ym: string): string;
  monthName(ym: string): string;
  monthShort(ym: string): string;
  monthWord(ym: string): string;
  monthAbbr(monthIndex: number): string;
  today(now?: Date): string;
  note(text: string): string;
}

export function fmt(language: string | null | undefined, zone?: string | null): Fmt {
  const lang: Lang = normLang(language) ?? "en";
  const timeZone = normZone(zone);
  const months = MONTHS[lang];
  const decimal = lang === "it" ? "," : ".";

  // 124905.1 -> "124,905.10" (en) / "124.905,10" (it); negative with the typographic minus.
  const grouped = (abs: number, decimals: number): string => {
    const v = new Intl.NumberFormat("en-US", {
      minimumFractionDigits: decimals,
      maximumFractionDigits: decimals,
      useGrouping: true,
    }).format(abs);
    return lang === "en" ? v : v.replace(/[,.]/g, (c) => (c === "," ? "." : ","));
  };

  const f: Fmt = {
    lang,
    zone: timeZone,
    num(n, decimals = 2) {
      if (!Number.isFinite(n)) return "-";
      const v = grouped(Math.abs(n), decimals);
      // -0.004 rounded to 2 decimals is "0.00": no sign in front of a zero
      return n < 0 && /[1-9]/.test(v) ? `−${v}` : v;
    },
    numSigned(n, decimals = 2) {
      const v = f.num(n, decimals);
      if (v.startsWith("−") || !/[1-9]/.test(v)) return v;
      return `+${v}`;
    },
    // Percentage from POINTS (8.12 -> "+8.12%"). signed=false for shares and progress.
    pct(points, decimals = 2, signed = true) {
      if (!Number.isFinite(points)) return "-";
      const v = grouped(Math.abs(points), decimals);
      if (!/[1-9]/.test(v)) return `${v}%`;
      if (points < 0) return `−${v}%`;
      return signed ? `+${v}%` : `${v}%`;
    },
    // Compact axis: 48250 -> "48k", 1.25e6 -> "1.3M" / "1,3M".
    axis(n) {
      const a = Math.abs(n);
      const s = n < 0 ? "−" : "";
      if (a >= 1_000_000) return `${s}${(a / 1_000_000).toFixed(1).replace(".", decimal)}M`;
      if (a >= 1_000) return `${s}${Math.round(a / 1_000)}k`;
      return `${s}${Math.round(a)}`;
    },
    // Compact axis label of a small chart: 2200 -> "2.2k", 850 -> "850".
    axisSmall(n) {
      if (Math.abs(n) >= 1000) {
        const k = n / 1000;
        return `${Number.isInteger(k) ? k : k.toFixed(1).replace(".", decimal)}k`;
      }
      return String(Math.round(n));
    },
    // "2026-10-09" -> "Oct 9" / "09/10". A day alone is read as it is (a calendar day has no
    // zone); an instant is written in the zone of the application.
    date(iso) {
      const m = DAY_ONLY.exec(iso);
      let mo: string, d: string;
      if (m) [, , mo, d] = m;
      else {
        const at = new Date(iso);
        if (Number.isNaN(at.getTime())) return iso;
        ({ mo, d } = zoned(at, timeZone));
      }
      return lang === "en" ? `${months.abbr[+mo - 1]} ${+d}` : `${d}/${mo}`;
    },
    // Instant -> "Oct 10, 02:01" / "10/10 02:01"; a day alone -> the day.
    dateTime(iso) {
      if (DAY_ONLY.test(iso)) return f.date(iso);
      const at = new Date(iso);
      if (Number.isNaN(at.getTime())) return iso;
      const p = zoned(at, timeZone);
      const day = f.date(iso);
      return lang === "en" ? `${day}, ${p.h}:${p.mi}` : `${day} ${p.h}:${p.mi}`;
    },
    // With the year, for texts: "Oct 9, 2026" / "09/10/2026".
    dateFull(iso) {
      const m = DAY_ONLY.exec(iso);
      let y: string, mo: string, d: string;
      if (m) [, y, mo, d] = m;
      else {
        const at = new Date(iso);
        if (Number.isNaN(at.getTime())) return iso;
        ({ y, mo, d } = zoned(at, timeZone));
      }
      return lang === "en" ? `${months.abbr[+mo - 1]} ${+d}, ${y}` : `${d}/${mo}/${y}`;
    },
    // "2026-10" -> "OCTOBER 2026" / "OTTOBRE 2026"
    monthTitle(ym) {
      return `${f.monthName(ym)} ${ym.slice(0, 4)}`;
    },
    monthName(ym) {
      return (months.long[parseInt(ym.slice(5, 7), 10) - 1] ?? ym).toUpperCase();
    },
    monthShort(ym) {
      return (months.abbr[parseInt(ym.slice(5, 7), 10) - 1] ?? ym).toUpperCase();
    },
    // The month as a word inside a sentence: "december" is wrong in English, "dicembre" is right.
    monthWord(ym) {
      const name = months.long[parseInt(ym.slice(5, 7), 10) - 1] ?? ym;
      return lang === "en" ? name : name.toLowerCase();
    },
    monthAbbr(i) {
      return months.abbr[i] ?? String(i + 1);
    },
    // Today as "YYYY-MM-DD" in the zone of the application.
    today(now = new Date()) {
      const p = zoned(now, timeZone);
      return `${p.y}-${p.mo}-${p.d}`;
    },
    // Methodology notes the API sends (FIRE, Monte Carlo), cleaned for the screen:
    // no internal ids (ADR-…, T2.6), amounts like "1234.56 CHF" and shares like "5.0%"
    // in the format of the language, ISO dates written out, no long dashes.
    note(text) {
      return text
        .replace(/\s*\((?:stesso default di|same default as|vedi|see)\s+T\d+\.\d+\w?\)/g, "")
        .replace(/,\s*ADR-\d{3}\b/g, "")
        .replace(/\s*\((?:ADR-\d{3}|T\d+\.\d+\w?)\)/g, "")
        .replace(/\b(?:ADR-\d{3}|T\d+\.\d+\w?)\b\s*/g, "")
        .replace(/\b(\d{4}-\d{2}-\d{2})\b/g, (_, iso: string) => f.dateFull(iso))
        .replace(/(-?\d+\.\d+)\s+(CHF|EUR|USD|€)/g, (_, n: string, c: string) => `${f.num(parseFloat(n))} ${c === "€" ? "EUR" : c}`)
        .replace(/(\d+)\.(\d+)%/g, (_, a: string, b: string) => `${a}${decimal}${b}%`)
        .replace(/\s+—\s+/g, ": ")
        .replace(/–/g, "-")
        .replace(/\s{2,}/g, " ")
        .replace(/\s+([.,;:)])/g, "$1")
        .trim();
    },
  };
  return f;
}
