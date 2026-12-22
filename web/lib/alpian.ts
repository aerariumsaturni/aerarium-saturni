// Upload dell'estratto Alpian dal Comando rapido iOS: secondo inoltro di
// SCRITTURA del proxy. Solo POST, solo questo percorso, corpo = file CSV grezzo; la
// validazione vera (token, parser Alpian) la fa l'API. Nessun passthrough generico.

export const MAX_BYTES_ESTRATTO = 512 * 1024;

export function costruisciInoltroAlpian(
  base: string,
  dati: ArrayBuffer,
  token: string | null,
): { url: string; init: { method: "POST"; headers: Record<string, string>; body: ArrayBuffer } } {
  const headers: Record<string, string> = { "content-type": "text/csv" };
  // The header keeps its first name: iOS shortcuts already installed send it.
  if (token) headers["x-vault-token"] = token;
  return { url: `${base}/api/alpian/estratto`, init: { method: "POST", headers, body: dati } };
}

// Risposta d'errore del proxy: stessa forma dell'API (`messaggio` per la notifica).
export function rispostaErrore(messaggio: string): { messaggio: string; detail: string } {
  return { messaggio, detail: messaggio };
}
