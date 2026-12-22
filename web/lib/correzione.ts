// Manual correction of the category of a movement: closed taxonomy, validation of the
// body and building of the request to the API. PURE functions, used by the POST route handler (the
// only write endpoint of the proxy) and by the UI. The category names are the stored Italian ones
// (database keys); the UI shows them through `lib/categorie.ts`.

import { tk, type Ui } from "./ui.ts";
import { CATEGORIE } from "./categorie.ts";

// The taxonomy lives in lib/categorie.ts (next to the names shown for it).
export { CATEGORIE };

export type FonteCategoria = "manuale" | "regola" | "ai" | null;

export function etichettaFonte(f: FonteCategoria | undefined, ui: Ui): string {
  if (f === "manuale") return ui.t(tk("correction.source.manual"));
  if (f === "regola") return ui.t(tk("correction.source.rule"));
  if (f === "ai") return ui.t(tk("correction.source.ai"));
  return ui.t(tk("correction.source.none"));
}

export interface CorpoCorrezione {
  categoria: string;
  crea_regola: boolean;
}

// Validates the body that comes from the browser BEFORE forwarding it: only the two allowed
// fields, a category of the taxonomy, a boolean crea_regola. The API validates again. A refusal is
// a code (`errore`), written for the person by the page (`correction.error.<code>`).
export type ErroreCorpo = "invalid_body" | "fields_not_allowed" | "category_outside" | "rule_flag";
export function validaCorpo(x: unknown): { ok: true; corpo: CorpoCorrezione } | { ok: false; errore: ErroreCorpo; campi?: string[] } {
  if (typeof x !== "object" || x === null || Array.isArray(x)) return { ok: false, errore: "invalid_body" };
  const o = x as Record<string, unknown>;
  const extra = Object.keys(o).filter((k) => k !== "categoria" && k !== "crea_regola");
  if (extra.length) return { ok: false, errore: "fields_not_allowed", campi: extra };
  if (typeof o.categoria !== "string" || !(CATEGORIE as readonly string[]).includes(o.categoria)) {
    return { ok: false, errore: "category_outside" };
  }
  if (o.crea_regola !== undefined && typeof o.crea_regola !== "boolean") {
    return { ok: false, errore: "rule_flag" };
  }
  return { ok: true, corpo: { categoria: o.categoria, crea_regola: o.crea_regola === true } };
}

// id di un movimento: solo cifre (niente percorsi o query iniettati nell'URL dell'API).
export function validaId(id: string): number | null {
  return /^\d{1,12}$/.test(id) ? Number(id) : null;
}

// Richiesta da inoltrare all'API: SEMPRE e solo POST su /api/movimenti/{id}/categoria.
export function costruisciInoltro(
  base: string,
  id: number,
  corpo: CorpoCorrezione,
  ccy: string | null,
): { url: string; init: { method: "POST"; headers: Record<string, string>; body: string } } {
  const qs = ccy ? `?ccy=${encodeURIComponent(ccy)}` : "";
  return {
    url: `${base}/api/movimenti/${id}/categoria${qs}`,
    init: { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(corpo) },
  };
}

// Short message for the person from the status of the answer. `dettaglio` is the text the API
// wrote for a 400, already in the language in use.
export function erroreDaStatus(status: number, dettaglio: unknown, ui: Ui): string {
  const d = typeof dettaglio === "string" ? dettaglio : null;
  if (status === 404) return ui.t("correction.error.not_found");
  if (status === 400) return d ?? ui.t("correction.error.refused");
  if (status === 422) return ui.t("correction.error.invalid");
  if (status === 502) return ui.t("correction.error.api_down");
  return ui.t("correction.error.status", { status });
}

// Aggiornamento ottimistico: il movimento corretto prende categoria e fonte nuove.
export function applicaCorrezione<T extends { id: number; category: string; category_source?: FonteCategoria }>(
  movimenti: T[],
  correzioni: Record<number, { category: string; category_source: FonteCategoria }>,
): T[] {
  return movimenti.map((m) => (correzioni[m.id] ? { ...m, ...correzioni[m.id] } : m));
}
