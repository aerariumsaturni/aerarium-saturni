// Minimal SSE parser for the chat: reads the stream of the /api/chat route handler
// (`event:`/`data:` frames separated by a blank line) and yields typed ChatEvents.
// No external dependency (EventSource is GET-only: we use fetch POST).

export type ChatEvent =
  | { evento: "instradato"; strumento: string; parametri?: Record<string, unknown>; ignorati?: string[]; motivo?: string }
  | { evento: "dati"; risultato: Record<string, unknown> }
  | { evento: "spiegazione"; spiegazione: string | null }
  | { evento: "errore"; tipo: string; codice?: string; messaggio: string }
  | { evento: "fine" };

function parseFrame(frame: string): ChatEvent | null {
  let evento = "";
  let data = "";
  for (const line of frame.split("\n")) {
    if (line.startsWith("event:")) evento = line.slice(6).trim();
    else if (line.startsWith("data:")) {
      // spec SSE: piu righe `data:` nello stesso frame si uniscono con \n;
      // si toglie il solo spazio opzionale dopo "data:", non un trim completo.
      if (data) data += "\n";
      data += line.startsWith("data: ") ? line.slice(6) : line.slice(5);
    }
  }
  if (!evento) return null;
  const payload = data ? JSON.parse(data) : {};
  return { evento, ...payload } as ChatEvent;
}

export async function* leggiSSE(res: Response): AsyncGenerator<ChatEvent> {
  if (!res.body) return;
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let idx: number;
    while ((idx = buffer.indexOf("\n\n")) !== -1) {
      const frame = buffer.slice(0, idx);
      buffer = buffer.slice(idx + 2);
      const ev = parseFrame(frame);
      if (ev) yield ev;
    }
  }
  // flush del frame residuo se lo stream si chiude senza \n\n finale
  if (buffer.trim()) {
    const ev = parseFrame(buffer);
    if (ev) yield ev;
  }
}
