// Stored category names are Italian keys of the database and of the API (analytics/categorie.py):
// they stay as they are there, and this module gives the name shown in the language in use.

import { t } from "./i18n.ts";

// Copy of the taxonomy of analytics/categorie.CATEGORIE (the only source on the API side);
// tests/correzione.test.mjs fails if the two lists differ.
export const CATEGORIE = [
  "Spesa alimentare",
  "Ristoranti e bar",
  "Trasporti",
  "Viaggi",
  "Shopping",
  "Abbonamenti e digitale",
  "Salute e benessere",
  "Casa e utenze",
  "Affitto",
  "Assicurazioni",
  "Contanti",
  "Commissioni bancarie",
  "Trasferimenti e giroconti",
  "Investimenti",
  "Donazioni",
  "Entrate",
  "Altro",
] as const;

// The category of the spending the AI has not sorted yet (analytics/spese.py).
export const NON_CATEGORIZZATO = "Non categorizzato";

export const CATEGORY_KEYS: readonly string[] = [...CATEGORIE, NON_CATEGORIZZATO];

// "Spesa alimentare" -> "spesa_alimentare": same rule as api/language.py (a test keeps the English
// names of the two catalogs in step).
export function categorySlug(stored: string): string {
  return stored
    .normalize("NFKD")
    .replace(/[̀-ͯ]/g, "")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, " ")
    .trim()
    .replace(/ /g, "_");
}

// Display name of a stored category; a name the catalog does not know stays as stored.
export function categoryLabel(lang: string | null | undefined, stored: string): string {
  const key = `cat.${categorySlug(stored)}`;
  const text = t(lang, key);
  return text === key ? stored : text;
}
