import { cache } from "react";
import { cookies } from "next/headers";
import { fetchValuteServer, type Valute } from "@/lib/api";
import { CCY_COOKIE, normCcy } from "@/lib/valuta";

// Valuta chiesta lato server, condivisa da layout e pagine:
// URL `?ccy=` > cookie `ccy` > null (= default dell'API, DISPLAY_CCY_DEFAULT).
// Una valuta non ammessa si ignora qui, invece di far rispondere 400 alla pagina.
export function scegliCcy(
  daUrl: string | null,
  daCookie: string | null,
  valute: Valute | null,
): string | null {
  const ammessa = (c: string | null) =>
    c != null && (valute == null || valute.allowed.includes(c)) ? c : null;
  return ammessa(daUrl) ?? ammessa(daCookie);
}

// La configurazione del selettore e' OPZIONALE: un'API vecchia o spenta senza
// /api/valute non deve rompere la pagina (niente selettore, default server).
// Tetto di 2 s: il guscio non deve restare appeso a un'API che non risponde.
// One answer per request (`cache`): the layout, the language and the page share it.
export const valuteOpzionali = cache(async (): Promise<Valute | null> => {
  const scaduto = new Promise<null>((ok) => setTimeout(() => ok(null), 2000));
  return Promise.race([fetchValuteServer().catch(() => null), scaduto]);
});

export async function ccyDaRichiesta(
  sp: Record<string, string | string[] | undefined>,
  valute: Valute | null,
): Promise<string | null> {
  const grezzo = Array.isArray(sp.ccy) ? sp.ccy[0] : sp.ccy;
  const jar = await cookies();
  return scegliCcy(normCcy(grezzo), normCcy(jar.get(CCY_COOKIE)?.value), valute);
}

// Valuta del cookie (il layout non vede i searchParams): quella che il selettore
// mostra al primo paint; il client corregge con ?ccy= dopo il mount.
export async function ccyDaCookie(valute: Valute | null): Promise<string | null> {
  const jar = await cookies();
  return scegliCcy(null, normCcy(jar.get(CCY_COOKIE)?.value), valute) ?? valute?.default ?? null;
}
