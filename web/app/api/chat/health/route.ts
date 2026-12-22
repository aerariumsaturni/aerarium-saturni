import { NextResponse } from "next/server";
import { chatServiceBase } from "@/lib/api";

// Status of the chat service (on the host, outside Docker) for the "AI OFFLINE" badge.
// Capped at 2 s: with no chat service on the host the answer must still come back quickly.
export const dynamic = "force-dynamic";

export async function GET() {
  try {
    const r = await fetch(`${chatServiceBase()}/health`, { cache: "no-store", signal: AbortSignal.timeout(2000) });
    return NextResponse.json({ online: r.ok });
  } catch {
    return NextResponse.json({ online: false });
  }
}
