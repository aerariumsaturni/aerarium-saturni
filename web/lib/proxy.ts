import { NextRequest, NextResponse } from "next/server";
import { serverApiBase } from "@/lib/api";
import { CCY_COOKIE, normCcy } from "@/lib/valuta";

// Proxy sottile verso l'API FastAPI, condiviso da TUTTI i route handler /api/*.
// Il browser parla solo con Next (loopback, stessa origine): nessun CORS, nessun
// accesso diretto all'API o al DB.
//
// ogni handler inoltra la valuta di visualizzazione. Priorita': `?ccy=`
// della richiesta > cookie `ccy` > niente (l'API usa DISPLAY_CCY_DEFAULT). Averlo
// in UN posto evita la trappola di un handler che dimentica un
// parametro. Se comunque un handler non lo inoltrasse, lo schermo resterebbe
// onesto: il simbolo arriva dal campo `currency` della risposta.
export function ccyFromRequest(req: NextRequest): string | null {
  return (
    normCcy(req.nextUrl.searchParams.get("ccy")) ??
    normCcy(req.cookies.get(CCY_COOKIE)?.value)
  );
}

// Inoltra `path` + i parametri `params` (gia' validati dal chiamante) + `ccy`.
export async function proxyGet(
  req: NextRequest,
  path: string,
  params: Record<string, string> = {},
): Promise<NextResponse> {
  const qs = new URLSearchParams(params);
  const ccy = ccyFromRequest(req);
  if (ccy) qs.set("ccy", ccy);
  const q = qs.toString();
  try {
    const upstream = await fetch(`${serverApiBase()}${path}${q ? `?${q}` : ""}`, {
      cache: "no-store",
    });
    const body = await upstream.json();
    return NextResponse.json(body, { status: upstream.status });
  } catch {
    return NextResponse.json({ error: "api_unreachable" }, { status: 502 });
  }
}
