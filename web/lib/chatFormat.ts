// Formatting of the result of the chat tools: readable JSON keys and numbers
// in the format of the language, like the rest of the UI. The result keys come from the tools
// (some are Italian names): the known ones have a catalog entry `chat.key.<name>`, any other is
// shown as it is, in capitals.

import { CATEGORY_KEYS } from "./categorie.ts";
import type { Ui } from "./ui.ts";

// "importo_totale" -> "IMPORTO TOTALE"; "categoriaAi" -> "CATEGORIA AI"; a known key in the language.
export function etichettaChiave(k: string, ui?: Ui): string {
  if (ui) {
    const key = `chat.key.${k}`;
    const text = ui.t(key);
    if (text !== key) return text;
  }
  return k
    .replace(/([a-z])([A-Z])/g, "$1 $2")
    .replace(/[_-]+/g, " ")
    .trim()
    .toUpperCase();
}

export function valoreChat(v: unknown, ui: Ui): string {
  if (v === null || v === undefined) return "-";
  if (typeof v === "number") return Number.isInteger(v) && Math.abs(v) < 10000 ? String(v) : ui.f.num(v, Number.isInteger(v) ? 0 : 2);
  if (typeof v === "boolean") return v ? ui.t("common.yes") : ui.t("common.no");
  if (typeof v === "string" && /^\d{4}-\d{2}-\d{2}$/.test(v)) return ui.f.dateFull(v);
  // a stored category name (Italian key of the database) in the language in use
  if (typeof v === "string" && CATEGORY_KEYS.includes(v)) return ui.category(v);
  return String(v);
}
