import { NextRequest, NextResponse } from "next/server";
import { proxyGet } from "@/lib/proxy";

// Proxy sottile verso l'API FastAPI via lib/proxy.ts: il browser parla solo con
// Next (loopback, stessa origine), mai con l'API o il DB. La valuta di
// visualizzazione (`ccy`) e' inoltrata dal proxy condiviso.
//
// `anno` e' opzionale: omesso = tutto lo storico. Si valida qui che sia un
// intero, cosi' l'API a valle non riceve mai una stringa arbitraria dal browser.
export const dynamic = "force-dynamic";

export async function GET(req: NextRequest) {
  const grezzo = req.nextUrl.searchParams.get("anno");
  if (grezzo != null && grezzo !== "") {
    if (!/^\d{4}$/.test(grezzo)) {
      return NextResponse.json({ error: "invalid_year" }, { status: 422 });
    }
    return proxyGet(req, "/api/costi", { anno: grezzo });
  }
  return proxyGet(req, "/api/costi");
}
