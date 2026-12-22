import { NextRequest, NextResponse } from "next/server";
import { serverApiBase } from "@/lib/api";
import { MAX_BYTES_ESTRATTO, costruisciInoltroAlpian, rispostaErrore } from "@/lib/alpian";
import { getUi } from "@/lib/langServer";

// Estratto CSV Alpian dal Comando rapido iOS. Solo POST, solo questo percorso:
// inoltra il file e il token all'API, che valida e importa. Ogni risposta ha `messaggio`.
export const dynamic = "force-dynamic";

export async function POST(req: NextRequest) {
  const { t } = await getUi();
  const dichiarata = Number(req.headers.get("content-length") ?? "0");
  if (dichiarata > MAX_BYTES_ESTRATTO) {
    return NextResponse.json(rispostaErrore(t("alpian.too_big", { kb: MAX_BYTES_ESTRATTO / 1024 })), { status: 413 });
  }
  const dati = await req.arrayBuffer();
  if (dati.byteLength > MAX_BYTES_ESTRATTO) {
    return NextResponse.json(rispostaErrore(t("alpian.too_big", { kb: MAX_BYTES_ESTRATTO / 1024 })), { status: 413 });
  }
  const { url, init } = costruisciInoltroAlpian(serverApiBase(), dati, req.headers.get("x-vault-token"));
  try {
    const r = await fetch(url, { ...init, cache: "no-store", signal: AbortSignal.timeout(60000) });
    const body = await r.json().catch(() => rispostaErrore(t("alpian.bad_answer", { status: r.status })));
    return NextResponse.json(body, { status: r.status });
  } catch {
    return NextResponse.json(rispostaErrore(t("alpian.api_down")), { status: 502 });
  }
}
