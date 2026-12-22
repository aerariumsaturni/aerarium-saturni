import { NextRequest } from "next/server";
import { proxyGet } from "@/lib/proxy";

// Proxy sottile verso l'API FastAPI via lib/proxy.ts: il browser parla solo con
// Next (loopback, stessa origine), mai con l'API o il DB. La valuta di
// visualizzazione (`ccy`) e' inoltrata dal proxy condiviso.
export const dynamic = "force-dynamic";

export async function GET(req: NextRequest) {
  // La query string (override) passa cosi' com'e': la validazione vive nel backend.
  // `ccy` la aggiunge il proxy (URL > cookie), non la si duplica qui.
  const params: Record<string, string> = {};
  req.nextUrl.searchParams.forEach((v, k) => {
    if (k !== "ccy") params[k] = v;
  });
  return proxyGet(req, "/api/montecarlo", params);
}
