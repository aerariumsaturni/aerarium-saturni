// Valuta di visualizzazione. Il registro resta in EUR e la conversione
// avviene SOLO nell'API: qui si decide soltanto QUALE valuta chiedere.
//
// Priorita' della scelta: URL `?ccy=` > cookie `ccy` > default del server
// (DISPLAY_CCY_DEFAULT). Cookie e non localStorage: le pagine sono renderizzate
// lato server e un valore che il server non vede darebbe il mismatch di hydration
// gia' incontrato con le date nel fuso del server.
//
// Regola anti-etichetta-bugiarda: il simbolo a schermo si prende SEMPRE dal campo
// `currency` della risposta, mai da questo stato. Se un handler dimentica di
// inoltrare `ccy`, lo schermo mostra onestamente la valuta che l'API ha usato.

export const CCY_COOKIE = "ccy";

// Un codice valuta e' di 3 lettere: tutto il resto si scarta (mai inoltrato).
const CODICE = /^[A-Za-z]{3}$/;

export function normCcy(v: string | null | undefined): string | null {
  if (!v || !CODICE.test(v)) return null;
  return v.toUpperCase();
}

// Aggiunge `ccy=` a un path (che puo' avere gia' una query string).
export function withCcy(path: string, ccy: string | null | undefined): string {
  const c = normCcy(ccy);
  if (!c) return path;
  return `${path}${path.includes("?") ? "&" : "?"}ccy=${c}`;
}

// Scrive la scelta nel cookie (1 anno, stessa origine, niente JS di terzi).
export function saveCcyCookie(ccy: string): void {
  const c = normCcy(ccy);
  if (!c || typeof document === "undefined") return;
  document.cookie = `${CCY_COOKIE}=${c}; path=/; max-age=31536000; samesite=lax`;
}

// Tiene l'URL allineato alla scelta (condivisibile, ricaricabile) senza navigare.
export function syncCcyInUrl(ccy: string): void {
  if (typeof window === "undefined") return;
  const url = new URL(window.location.href);
  url.searchParams.set("ccy", ccy);
  window.history.replaceState(null, "", url.toString());
}

// Valuta del selettore quando la lista arriva dopo il primo caricamento (si e' entrati nel
// cruscotto dalle impostazioni, che non la chiedono): il cookie se e' ammessa, altrimenti il default.
export function ccyAlCaricamento(
  cookie: string | null | undefined,
  valute: { default: string; allowed: string[] },
): string | null {
  const c = normCcy(cookie);
  return c && valute.allowed.includes(c) ? c : normCcy(valute.default);
}
