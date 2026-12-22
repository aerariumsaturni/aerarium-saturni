// Texts of the web interface, in English and Italian. English is the source and the fallback.
// Texts live in messages/ (flat keys, {name} placeholders): dashboard.<lang>.json for the
// dashboard, remote.<lang>.json for remote access, <lang>.json for the rest of the settings. A language is
// a catalog file: add one here and in LANGS to offer it.

import en from "../messages/en.json" with { type: "json" };
import it from "../messages/it.json" with { type: "json" };
import dashboardEn from "../messages/dashboard.en.json" with { type: "json" };
import dashboardIt from "../messages/dashboard.it.json" with { type: "json" };
import remoteEn from "../messages/remote.en.json" with { type: "json" };
import remoteIt from "../messages/remote.it.json" with { type: "json" };

export const LANGS = ["en", "it"] as const;
export type Lang = (typeof LANGS)[number];

const CATALOGS: Record<Lang, Record<string, string>> = {
  en: { ...dashboardEn, ...remoteEn, ...en },
  it: { ...dashboardIt, ...remoteIt, ...it },
};

// "it", "IT-ch" -> "it"; anything we have no catalog for -> null.
export function normLang(value: unknown): Lang | null {
  if (typeof value !== "string") return null;
  const base = value.trim().toLowerCase().split("-")[0];
  return (LANGS as readonly string[]).includes(base) ? (base as Lang) : null;
}

// Language from an Accept-Language header: the best-weighted one we have, else English.
// Used only when the settings service cannot say which language the page should use.
export function negotiate(header: string | null | undefined): Lang {
  if (!header) return "en";
  let best: Lang = "en";
  let bestQ = 0;
  for (const part of header.split(",")) {
    const [tag, ...params] = part.trim().split(";");
    const lang = normLang(tag);
    if (!lang) continue;
    const weight = params.map((p) => p.trim()).find((p) => p.startsWith("q="));
    const q = weight === undefined ? 1 : Number(weight.slice(2));
    if (Number.isFinite(q) && q > bestQ) [best, bestQ] = [lang, q];
  }
  return best;
}

export type Params = Record<string, string | number>;

// A key missing in `lang` falls back to English; missing there too, the key itself shows
// (a bug that a test catches, never a blank). A placeholder without a value stays visible.
export function t(lang: string | null | undefined, key: string, params: Params = {}): string {
  const text = CATALOGS[normLang(lang) ?? "en"][key] ?? CATALOGS.en[key] ?? key;
  return text.replace(/\{(\w+)\}/g, (hole, name: string) => (name in params ? String(params[name]) : hole));
}

// Plain preference cookie: the language control last reported, kept so that the page can speak it
// when control does not answer. No session data in it.
export const LANG_COOKIE = "settings_lang";

// The remembered language first, then the browser's.
export function pickLang(remembered: string | null | undefined, acceptLanguage: string | null | undefined): Lang {
  return normLang(remembered) ?? negotiate(acceptLanguage);
}

// A text with a count: `<key>_one` for one, `<key>` for any other number (enough for the two
// languages we have, and the same rule as control's catalogs). `{count}` is filled in.
export function tn(lang: string | null | undefined, key: string, count: number, params: Params = {}): string {
  return t(lang, count === 1 ? `${key}_one` : key, { ...params, count });
}
