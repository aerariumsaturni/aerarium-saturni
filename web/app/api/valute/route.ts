import { NextResponse } from "next/server";
import { fetchValuteServer } from "@/lib/api";

// Valute selezionabili per il guscio: lo chiede quando si arriva nel cruscotto dalle
// impostazioni, che non toccano l'API metriche e quindi non le hanno caricate.
export const dynamic = "force-dynamic";

export async function GET() {
  try {
    return NextResponse.json(await fetchValuteServer(), { headers: { "cache-control": "no-store" } });
  } catch {
    return NextResponse.json({ error: "api_unreachable" }, { status: 502 });
  }
}
