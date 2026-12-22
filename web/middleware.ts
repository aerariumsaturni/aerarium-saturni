import { NextResponse, type NextRequest } from "next/server";
import { controlFetch, forwardHeaders } from "@/lib/control";
import { serverApiBase } from "@/lib/api";
import { createGate } from "@/lib/dashboardGate";
import { LANG_COOKIE, pickLang, t } from "@/lib/i18n";

// Runs in Node, not in the edge sandbox: it calls `control` with the same code as the settings
// proxy (lib/control.ts).
export const runtime = "nodejs";

// Two jobs:
// 1. Tells the root layout that the request is for the settings area, which must open without
//    waiting for the money API (the layout skips its currency lookup there).
// 2. When the switch "ask the password to open the dashboard" is on (General), lets through only
//    a session that `control` accepts: every page, every API route, every data route. Off by
//    default, and then it costs one short answer of `control` every few seconds.
const gate = createGate<NextRequest>({ state: controlState, api: apiAnswer, now: () => Date.now() });

async function controlState(req: NextRequest): Promise<unknown> {
  const res = await controlFetch("/state", { headers: forwardHeaders(req.headers), timeoutMs: 2500 });
  return res.ok ? await res.json().catch(() => null) : null;
}

async function apiAnswer(): Promise<boolean | null> {
  try {
    const res = await fetch(`${serverApiBase()}/api/access`, { cache: "no-store", signal: AbortSignal.timeout(2500) });
    const body: unknown = res.ok ? await res.json() : null;
    const flag = (body as { login_required?: unknown } | null)?.login_required;
    return typeof flag === "boolean" ? flag : null;
  } catch {
    return null;
  }
}

function plain(status: number, error: string): NextResponse {
  return NextResponse.json({ error }, { status, headers: { "cache-control": "no-store" } });
}

function unavailablePage(req: NextRequest): NextResponse {
  const lang = pickLang(req.cookies.get(LANG_COOKIE)?.value, req.headers.get("accept-language"));
  const html =
    `<!doctype html><html lang="${lang}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">` +
    `<title>${t(lang, "gate.unavailable.title")}</title></head>` +
    `<body style="font-family:system-ui,sans-serif;max-width:40rem;margin:4rem auto;padding:0 1rem;line-height:1.5">` +
    `<h1 style="font-size:1.25rem">${t(lang, "gate.unavailable.title")}</h1><p>${t(lang, "gate.unavailable.body")}</p></body></html>`;
  return new NextResponse(html, { status: 503, headers: { "content-type": "text/html; charset=utf-8", "cache-control": "no-store" } });
}

export async function middleware(req: NextRequest) {
  const path = req.nextUrl.pathname;
  const headers = new Headers(req.headers);
  // Set here, so a client cannot send it for another page and gets nothing by sending it for
  // this one: all it hides is the currency selector.
  if (path === "/settings" || path.startsWith("/settings/")) headers.set("x-area", "settings");

  const verdict = await gate(path, req.method, req);

  switch (verdict) {
    case "unauthorized":
      return plain(401, "login_required");
    case "login": {
      const back = new URL("/settings/connectors", req.url);
      back.searchParams.set("next", path + req.nextUrl.search);
      return NextResponse.redirect(back, 307);
    }
    case "unavailable":
      return path.startsWith("/api/") ? plain(503, "settings_unavailable") : unavailablePage(req);
    default:
      return NextResponse.next({ request: { headers } });
  }
}

// Everything but the files Next serves for the browser to draw a page.
// The proxy to control is left out: control checks the session itself, and a statement is a large
// body that the middleware would have to hold in memory.
export const config = { matcher: ["/((?!_next/static|favicon.ico|icon.svg|providers/|api/control/).*)"] };
