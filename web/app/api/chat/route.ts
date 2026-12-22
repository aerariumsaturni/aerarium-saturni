import { NextRequest } from "next/server";
import { chatServiceBase } from "@/lib/api";

// Proxy SSE sottile verso il servizio host della chat. Il browser parla SOLO con
// Next (stessa origine, niente CORS, niente accesso diretto al servizio o al DB).
// Su servizio giu -> un mini-stream SSE d'errore, cosi il client lo gestisce
// come qualunque altro evento.
export const dynamic = "force-dynamic";

const SSE_HEADERS = { "content-type": "text/event-stream", "cache-control": "no-store" };

// The error travels as a code (`codice`): the page writes it in the language in use.
function streamErrore(codice: "chat_error" | "chat_unreachable" | "chat_off" | "chat_settings_unreadable"): Response {
  const body =
    `event: errore\ndata: {"tipo":"rete","codice":${JSON.stringify(codice)},"messaggio":${JSON.stringify(codice)}}\n\n` +
    `event: fine\ndata: {}\n\n`;
  return new Response(body, { status: 200, headers: SSE_HEADERS });
}

export async function POST(req: NextRequest) {
  const body = await req.text();
  try {
    const upstream = await fetch(`${chatServiceBase()}/chat`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body,
    });
    if (!upstream.ok || !upstream.body) {
      // why the service refused, when it is one of the reasons the page has words for
      const said = (await upstream.json().catch(() => null))?.codice;
      return streamErrore(said === "chat_off" || said === "chat_settings_unreadable" ? said : "chat_error");
    }
    return new Response(upstream.body, { status: 200, headers: SSE_HEADERS });
  } catch {
    return streamErrore("chat_unreachable");
  }
}
