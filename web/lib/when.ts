// Dates of the settings area, in its language and in the time zone of the application, written
// like the texts of control ("Dec 25, 2026", "25/12/2026", 24-hour times).

import { normLang, t, type Lang } from "./i18n.ts";

const STYLE: Record<Lang, [string, Intl.DateTimeFormatOptions]> = {
  en: ["en-US", { month: "short", day: "numeric", year: "numeric" }],
  it: ["it-IT", { day: "2-digit", month: "2-digit", year: "numeric" }],
};

export interface Moment {
  rel: "yesterday" | "today" | "tomorrow" | null;
  date: string;
  time: string | null; // null: only the day is known
}

// The browser's own zone when the application's is not known or not valid.
function zoneOf(zone: string | null | undefined): string | undefined {
  if (!zone) return undefined;
  try {
    new Intl.DateTimeFormat("en", { timeZone: zone });
    return zone;
  } catch {
    return undefined;
  }
}

// The calendar day of an instant in a zone, as a number of days.
function dayNumber(d: Date, timeZone: string | undefined): number {
  const p = Object.fromEntries(
    new Intl.DateTimeFormat("en-US", { timeZone, year: "numeric", month: "numeric", day: "numeric" }).formatToParts(d).map((x) => [x.type, +x.value]),
  );
  return Date.UTC(p.year, p.month - 1, p.day) / 86_400_000;
}

export function moment(value: string | null | undefined, lang: string, zone: string | null | undefined, now: Date): Moment | null {
  if (!value) return null;
  const at = new Date(value);
  if (Number.isNaN(at.getTime())) return null;
  // A day alone ("2026-12-21") belongs to no zone: read as midnight UTC, written as UTC.
  const dayOnly = /^\d{4}-\d{2}-\d{2}$/.test(value);
  const here = zoneOf(zone);
  const timeZone = dayOnly ? "UTC" : here;
  const [locale, options] = STYLE[normLang(lang) ?? "en"];
  const distance = dayNumber(at, timeZone) - dayNumber(now, here);
  return {
    rel: distance === 0 ? "today" : distance === 1 ? "tomorrow" : distance === -1 ? "yesterday" : null,
    date: new Intl.DateTimeFormat(locale, { ...options, timeZone }).format(at),
    time: dayOnly ? null : new Intl.DateTimeFormat("en-GB", { hour: "2-digit", minute: "2-digit", hourCycle: "h23", timeZone }).format(at),
  };
}

// "today at 08:02", "il 01/12/2026": to be put inside a sentence. "" when there is no date.
export function whenText(value: string | null | undefined, lang: string, zone: string | null | undefined, now: Date): string {
  const m = moment(value, lang, zone, now);
  if (!m) return "";
  const day = m.rel ? t(lang, `when.${m.rel}`) : t(lang, "when.on", { date: m.date });
  return m.time ? t(lang, "when.at", { day, time: m.time }) : day;
}

export function dayText(value: string | null | undefined, lang: string, zone: string | null | undefined): string {
  return moment(value, lang, zone, new Date())?.date ?? "";
}
