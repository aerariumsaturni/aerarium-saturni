import { NextRequest, NextResponse } from "next/server";
import { serverApiBase } from "@/lib/api";
import { ccyFromRequest } from "@/lib/proxy";
import { costruisciInoltro, validaCorpo, validaId } from "@/lib/correzione";

// UNICO inoltro di SCRITTURA del proxy: correzione manuale della categoria
// di un movimento. Solo POST, solo questo percorso, corpo rivalidato qui (due campi,
// categoria della tassonomia) prima di arrivare all'API. Nessun passthrough generico.
export const dynamic = "force-dynamic";

export async function POST(req: NextRequest, ctx: { params: Promise<{ id: string }> }) {
  const id = validaId((await ctx.params).id);
  if (id == null) return NextResponse.json({ code: "not_found" }, { status: 404 });
  let grezzo: unknown;
  try {
    grezzo = await req.json();
  } catch {
    return NextResponse.json({ code: "invalid_body" }, { status: 422 });
  }
  const v = validaCorpo(grezzo);
  if (!v.ok) return NextResponse.json({ code: v.errore }, { status: 422 });
  const { url, init } = costruisciInoltro(serverApiBase(), id, v.corpo, ccyFromRequest(req));
  try {
    const r = await fetch(url, { ...init, cache: "no-store", signal: AbortSignal.timeout(10000) });
    const body = await r.json().catch(() => ({}));
    return NextResponse.json(body, { status: r.status });
  } catch {
    return NextResponse.json({ code: "api_down" }, { status: 502 });
  }
}
