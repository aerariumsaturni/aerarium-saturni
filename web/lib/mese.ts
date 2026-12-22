// Navigation by MONTH of CASSA and SPESE: ◂ OCTOBER 2026 ▸.
// A month is a "YYYY-MM" string (like the ?month= parameter of the API). Pure functions: the
// "current month" is worked out in the zone of the application, so that the server and the browser
// agree. The month names come from `fmt(lang).monthTitle()` (lib/format.ts).

import { fmt } from "./format.ts";

const FORMA = /^(\d{4})-(0[1-9]|1[0-2])$/;

// Validates "YYYY-MM"; anything else -> null (never sent on to the API).
export function normMese(v: string | null | undefined): string | null {
  return v && FORMA.test(v) ? v : null;
}

// Today as "YYYY-MM-DD" in the zone of the application.
export function oggiCH(now: Date = new Date(), zone?: string | null): string {
  return fmt("en", zone).today(now);
}

export function meseCorrente(now: Date = new Date(), zone?: string | null): string {
  return oggiCH(now, zone).slice(0, 7);
}

// Moves by `delta` months: ("2026-01", -1) -> "2025-12".
export function spostaMese(mese: string, delta: number): string {
  const [y, m] = mese.split("-").map((s) => parseInt(s, 10));
  const tot = y * 12 + (m - 1) + delta;
  const yy = Math.floor(tot / 12);
  const mm = (tot % 12) + 1;
  return `${yy}-${String(mm).padStart(2, "0")}`;
}

export function giorniNelMese(mese: string): number {
  const [y, m] = mese.split("-").map((s) => parseInt(s, 10));
  return new Date(Date.UTC(y, m, 0)).getUTCDate();
}
