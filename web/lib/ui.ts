// What a component needs to speak: the texts of the dashboard catalog, the plural rule and the
// formats of the language, bound to one language and one time zone. Built from two plain strings
// (`makeUi`), so that a server component can pass `lang` and `zone` to a client one.

import { normLang, t, tn, type Lang, type Params } from "./i18n.ts";
import { fmt, type Fmt } from "./format.ts";
import { categoryLabel } from "./categorie.ts";

export interface Ui {
  lang: Lang;
  zone: string;
  t: (key: string, params?: Params) => string;
  tn: (key: string, count: number, params?: Params) => string;
  f: Fmt;
  category: (stored: string) => string;
  // "OTTOBRE" -> "A OTTOBRE", "APRILE" -> "AD APRILE", "OCTOBER" -> "IN OCTOBER".
  inMonth: (monthName: string) => string;
}

export function makeUi(language: string | null | undefined, zone?: string | null): Ui {
  const lang: Lang = normLang(language) ?? "en";
  const f = fmt(lang, zone);
  return {
    lang,
    zone: f.zone,
    t: (key, params) => t(lang, key, params),
    tn: (key, count, params) => tn(lang, key, count, params),
    f,
    category: (stored) => categoryLabel(lang, stored),
    // `month.in_vowel` is the form before a vowel (Italian "AD"); a language without one has the
    // same text in both keys.
    inMonth: (name) => t(lang, /^[AEIOUÀÈÉÌÒÙ]/i.test(name) ? tk("month.in_vowel") : tk("month.in"), { month: name }),
  };
}

// Marks a key kept in a table (`label: tk("nav.cash")`) so that the tests see it; read it later
// with `ui.t(key)`.
export const tk = (key: string): string => key;
