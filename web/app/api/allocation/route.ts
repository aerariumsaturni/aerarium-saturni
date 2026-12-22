import { NextRequest } from "next/server";
import { proxyGet } from "@/lib/proxy";

// Proxy sottile verso l'API FastAPI via lib/proxy.ts: il browser parla solo con
// Next (loopback, stessa origine), mai con l'API o il DB. La valuta di
// visualizzazione (`ccy`) e' inoltrata dal proxy condiviso.
export const dynamic = "force-dynamic";

export async function GET(req: NextRequest) {
  return proxyGet(req, "/api/allocation");
}
