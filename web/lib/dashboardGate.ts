// The password for the whole dashboard (settings, General). Off by default.
//
// `middleware.ts` asks `gate()` for every request. Two sources say whether the switch is on:
// the settings service (`control`), which also knows the session, and, when it does not answer,
// the API (`/api/access`), which reads the same switch from its own copy of the settings. When
// neither can say, the dashboard stays closed. Nothing here trusts the request for more than its
// path, its method and the cookie that `control` checks.

// What `control` answers to GET /state, as far as the gate needs it.
export interface GateState {
  dashboard_protected: boolean;
  authenticated: boolean;
}

export type Verdict = "allow" | "login" | "unauthorized" | "unavailable";

// Served without the dashboard's login: the settings area (its own login, and the bank's
// return page), its proxy (control checks the session), files the browser needs to draw the
// login, and the phone's statement upload, which has its own token.
const EXEMPT_PREFIXES = ["/settings", "/api/control", "/_next/static", "/providers"];
const EXEMPT_FILES = new Set(["/favicon.ico", "/icon.svg"]);
const PHONE_UPLOAD = "/api/alpian/estratto";

// The address as the router will read it: decoded once, and with no `.`, `..` or empty segment
// and no backslash, so that a path cannot look like an exempt one and mean another.
function plain(path: string): string[] | null {
  let decoded: string;
  try {
    decoded = decodeURIComponent(path);
  } catch {
    return null;
  }
  if (!decoded.startsWith("/") || decoded.includes("\\") || /[\u0000-\u001f\u007f]/.test(decoded)) return null;
  const parts = decoded.split("/").slice(1);
  const last = parts.length - 1;
  if (parts.some((p, i) => p === "." || p === ".." || (p === "" && i !== last))) return null;
  // an encoded slash would change the segments after the router decodes them again
  if (/%2f|%5c/i.test(path) || /%2e/i.test(path)) return null;
  return parts;
}

export function isExempt(path: string, method: string): boolean {
  const parts = plain(path);
  if (!parts) return false;
  const clean = "/" + parts.join("/");
  if (EXEMPT_FILES.has(clean)) return true;
  if (clean === PHONE_UPLOAD) return method === "POST";
  return EXEMPT_PREFIXES.some((prefix) => clean === prefix || clean.startsWith(`${prefix}/`)) && clean !== "/api/control";
}

function isGateState(x: unknown): x is GateState {
  const s = x as Partial<GateState> | null;
  return typeof s === "object" && s !== null && !Array.isArray(s) && typeof s.dashboard_protected === "boolean";
}

export interface GateDeps<R> {
  state: (request: R) => Promise<unknown>; // GET /state of control with the request's cookie; null when it does not answer
  api: () => Promise<boolean | null>; // `login_required` of the API; null when it does not answer
  now: () => number;
}

const KEEP_OPEN_MS = 3000;

export function createGate<R = undefined>(deps: GateDeps<R>) {
  let openUntil = 0; // only "off" is kept: a session must be checked every time

  return async function gate(path: string, method: string, request: R): Promise<Verdict> {
    if (isExempt(path, method)) return "allow";
    if (deps.now() < openUntil) return "allow";
    const state = await deps.state(request).catch(() => null);
    if (!isGateState(state)) {
      // `control` cannot say. The API can say "off"; "on" and "no answer" both close the page.
      if ((await deps.api().catch(() => null)) !== false) return "unavailable";
      openUntil = deps.now() + KEEP_OPEN_MS;
      return "allow";
    }
    if (!state.dashboard_protected) {
      openUntil = deps.now() + KEEP_OPEN_MS;
      return "allow";
    }
    if (state.authenticated === true) return "allow";
    return path.startsWith("/api/") || method !== "GET" ? "unauthorized" : "login";
  };
}

// Where the login sends the user back to: a path of this site that is not in the settings area
// or the API. Anything else is dropped.
export function safeNext(value: string | null | undefined): string | null {
  if (typeof value !== "string" || !value.startsWith("/") || value.startsWith("//")) return null;
  if (/[\\\u0000-\u001f\u007f]/.test(value) || /%2f|%5c/i.test(value)) return null;
  const path = value.split(/[?#]/)[0];
  if (path === "/settings" || path.startsWith("/settings/") || path === "/api" || path.startsWith("/api/")) return null;
  return value;
}
