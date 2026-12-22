// The settings service (`control`), seen from `web`.
//
// The browser talks only to Next (same origin). `app/api/control/[...path]/route.ts` calls
// `proxy()` below, which forwards a short list of known endpoints to `control` on the internal
// network and nothing else. Server components call `controlFetch()` directly.
//
// The calls to control go through node:http, not fetch: undici stops waiting for the headers
// of an answer at about 300 s, and a bank approval may take longer. Everything else is
// Web-standard Request/Response/Headers, so the module runs under `node --test` without Next.

import http from "node:http";
import https from "node:https";

// --- what control answers (no secret ever travels in these: control returns "set" and the last
// two characters, and the password and the setup code only go the other way) ----------------

export interface ControlState {
  configured: boolean; // a password exists (or its file is damaged)
  unreadable: boolean; // the password file cannot be read: nobody can log in
  authenticated: boolean;
  dashboard_protected?: boolean; // the whole dashboard asks for the password (General)
  language: string; // APP_LANGUAGE of the installation
  settings_unreadable?: boolean; // only when logged in
}

// A value a connector still needs. `upload`: a file, sent to its own endpoint.
export interface Missing {
  key: string;
  label: string;
  help: string;
  secret: boolean;
  upload: boolean;
}

// An account closed at the bank, or not approved again. Only the user knows which.
export interface LeftOut {
  id: number;
  currency: string | null;
  balance: number | null;
  date: string | null; // the day of that balance
}

// A row of GET /connectors. Texts are already in the installation's language.
export interface ConnectorRow {
  id: string; // "ibkr", "bank:revolut"
  provider: string;
  bank: string | null; // the name to give to /banks/start
  country: string | null;
  name: string;
  logo: string | null; // a file of /providers, without .svg
  kind: string; // automatic | manual
  state: string; // attention | setup | works | off
  summary: string;
  detail: string | null;
  fix_steps: string | null;
  technical: string | null;
  last_update: string | null; // a time, or only a day when no run is on record
  consent_from: string | null; // when the access was last approved
  consent_until: string | null;
  left_out: LeftOut[]; // stored accounts the access no longer covers
  accounts: number | null;
  actions: string[]; // the most useful first
  missing: Missing[];
  update_available_at: string | null; // set while the bank's daily limit is reached
  request_id: number | null; // an update queued or running
}

// A setting of GET /settings. A secret has `masked` (its last two characters) and no `value`.
export interface SettingItem {
  key: string;
  group: string; // "core", "scheduler", "notify:email", "provider:ibkr" …
  type: string;
  label: string;
  help: string;
  set: boolean;
  secret: boolean;
  source: string; // page | env | default
  env_only: boolean;
  allow_empty: boolean; // an empty value is a choice (a schedule left empty is a job that is off)
  optional: boolean; // may be absent: emptying the field removes the value, also the one of .env
  error: string | null;
  value?: string;
  masked?: string | null;
}

// GET /remote: remote access through Tailscale (control/remote.py: view).
export interface RemoteView {
  state: string; // not_running | off | starting | stopping | login | approval | https | active
  on: boolean; // what the user asked for
  name: string; // of this computer in the Tailscale network
  error: string | null;
  address: string | null; // <name>.<network>.ts.net, only when it works
  login_url: string | null; // only while Tailscale waits for the login
  known: boolean; // this computer is in the user's Tailscale account
  managed_outside: boolean; // the page is open through a Tailscale that is not ours
  base_url: string; // APP_BASE_URL
  dashboard_protected: boolean; // the whole dashboard asks for the password, not only the settings
}

export interface ControlError {
  error: string;
  message?: string;
  retry_after?: number;
}

// --- where control is ----------------------------------------------------------------------

export function controlBase(): string {
  return process.env.CONTROL_INTERNAL_URL ?? "http://127.0.0.1:8200";
}

// --- the allow-list ------------------------------------------------------------------------

export const MAX_BODY = 1024 * 1024; // control refuses more than this with a session anyway
// The proxy must not give up before control does. Control's own limits, plus up to 60 s that a
// request may wait for the child process of another one, plus a margin:
const SHORT = 10_000;
const LIST = 160_000; // bank list: 90 s + 60 s
const LONG = 250_000; // start of an approval, Alpian import: 180 s + 60 s
const COMPLETE = 370_000; // end of an approval: 300 s + 60 s
const CHECKUP = 100_000; // the checkup: 90 s + a margin
const MIGRATE = 700_000; // a database update: 600 s + 60 s of waiting for the child + a margin
// A bank statement is larger than the other bodies (control/jobs.py: STATEMENT limits).
export const MAX_STATEMENT = 8 * 1024 * 1024;

type Part = string | typeof ID | typeof NUM | typeof PROVIDER;
const ID = Symbol("connector id");
const PROVIDER = Symbol("statement provider");
const NUM = Symbol("request number");

interface Pattern {
  method: "GET" | "POST" | "PUT";
  parts: Part[];
  timeoutMs?: number;
  query?: readonly string[]; // query parameters that go through
  maxBody?: number; // bytes; MAX_BODY when absent
}

// What the page may ask for by name (control/jobs.py: JOBS, plus the database update).
const JOB_NAMES = ["backup", "notify-test", "doctor", "import-statement", "migrate"] as const;
// The statements the page can send (control/jobs.py: STATEMENTS).
const STATEMENT_PROVIDERS = ["revolutcsv", "buddybankpdf"] as const;

const PATTERNS: Pattern[] = [
  { method: "GET", parts: ["state"] },
  { method: "POST", parts: ["setup"] },
  { method: "POST", parts: ["login"] },
  { method: "POST", parts: ["logout"] },
  { method: "GET", parts: ["settings"], query: ["group"] },
  { method: "PUT", parts: ["settings"], query: ["group"] },
  { method: "GET", parts: ["connectors"] },
  { method: "POST", parts: ["connectors", ID, "enabled"] },
  { method: "POST", parts: ["connectors", ID, "update"] },
  { method: "POST", parts: ["connectors", ID, "closed"] },
  { method: "GET", parts: ["requests", NUM] },
  { method: "GET", parts: ["banks"], query: ["country", "q"], timeoutMs: LIST },
  { method: "POST", parts: ["banks", "start"], timeoutMs: LONG },
  { method: "POST", parts: ["banks", "complete"], timeoutMs: COMPLETE },
  { method: "POST", parts: ["uploads", "alpian"], timeoutMs: LONG },
  { method: "POST", parts: ["uploads", "enablebanking-key"], timeoutMs: LONG },
  { method: "GET", parts: ["schedule"] },
  { method: "GET", parts: ["backups"] },
  { method: "GET", parts: ["status"], timeoutMs: CHECKUP },
  ...JOB_NAMES.map((name): Pattern => ({ method: "POST", parts: ["jobs", name], timeoutMs: name === "migrate" ? MIGRATE : SHORT })),
  { method: "POST", parts: ["uploads", "statement", PROVIDER], timeoutMs: LONG, maxBody: MAX_STATEMENT },
  { method: "GET", parts: ["remote"] },
  { method: "PUT", parts: ["remote"] },
  { method: "POST", parts: ["remote", "logout"] },
];

export interface Route {
  path: string; // what control is asked for, already encoded
  timeoutMs: number;
  query: readonly string[];
  maxBody: number;
}

// A bank's name is part of its connector id ("bank:Example Bank"), so an id may hold spaces,
// accents and a colon. It may not hold a slash, a backslash or a control character, and it is
// not "." or "..": every other segment of a pattern is a fixed word.
function idOk(s: string): boolean {
  return s.length >= 1 && s.length <= 200 && s !== "." && s !== ".." && !/[/\\\u0000-\u001f\u007f]/.test(s);
}

function matches(p: Pattern, segments: string[]): boolean {
  return (
    p.parts.length === segments.length &&
    p.parts.every((part, i) =>
      part === ID
        ? idOk(segments[i])
        : part === NUM
          ? /^[0-9]{1,9}$/.test(segments[i])
          : part === PROVIDER
            ? (STATEMENT_PROVIDERS as readonly string[]).includes(segments[i])
            : part === segments[i],
    )
  );
}

export function routeFor(method: string, segments: string[]): Route | null {
  const p = PATTERNS.find((x) => x.method === method && matches(x, segments));
  if (!p) return null;
  return {
    path: "/" + segments.map(encodeURIComponent).join("/"),
    timeoutMs: p.timeoutMs ?? SHORT,
    query: p.query ?? [],
    maxBody: p.maxBody ?? MAX_BODY,
  };
}

// The address exists, but not for this method (405), or not at all (404).
function known(segments: string[]): boolean {
  return PATTERNS.some((p) => matches(p, segments));
}

// --- headers -------------------------------------------------------------------------------

export const SESSION_COOKIE = "aerarium_session"; // set by control (control/app.py: COOKIE)

// What control needs from the browser's request, and nothing else.
//
// X-Forwarded-Host decides which Origin control accepts, so it is never taken from the client:
// it is the Host header of this request (what the browser typed; Next gives it unchanged when
// the request comes straight from the browser or through Tailscale Serve, which keeps it), set
// once. A client's own X-Forwarded-Host is dropped. A reverse proxy that rewrites Host must be
// told to pass it on, otherwise control refuses the write (fail closed).
//
// X-Forwarded-Proto is the one header that cannot come from Host: Tailscale Serve ends https and
// speaks http to us. `web` listens only on loopback or behind such a local proxy, so an incoming
// value is kept when it is exactly "http" or "https"; anything else, or nothing, counts as http.
export function forwardHeaders(incoming: Headers): Headers {
  const out = new Headers();
  for (const name of ["origin", "content-type"]) {
    const value = incoming.get(name);
    if (value) out.set(name, value);
  }
  // On localhost the browser sends the cookies of every other local application too: only ours
  // goes on to control.
  const ours = (incoming.get("cookie") ?? "")
    .split(";")
    .map((pair) => pair.trim())
    .filter((pair) => pair.startsWith(`${SESSION_COOKIE}=`));
  if (ours.length) out.set("cookie", ours.join("; "));
  const host = incoming.get("host");
  if (host) out.set("x-forwarded-host", host);
  const proto = incoming.get("x-forwarded-proto");
  out.set("x-forwarded-proto", proto === "https" || proto === "http" ? proto : "http");
  return out;
}

// --- the call ------------------------------------------------------------------------------

// Our own answers have this one shape; nothing from the request or the failure is in them.
function failure(status: number, error: string): Response {
  return new Response(JSON.stringify({ error }), {
    status,
    headers: { "content-type": "application/json", "cache-control": "no-store" },
  });
}

export interface CallInit {
  method?: string;
  headers?: Headers;
  body?: Uint8Array;
  timeoutMs?: number;
}

interface Raw {
  status: number;
  headers: Headers;
  text: string;
}

class Timeout extends Error {}
const MAX_ANSWER = 8 * 1024 * 1024;

// One HTTP call with a deadline for the whole of it (headers and body).
function httpCall(url: URL, init: CallInit, timeoutMs: number): Promise<Raw> {
  return new Promise((resolve, reject) => {
    const mod = url.protocol === "https:" ? https : http;
    const headers: Record<string, string> = {};
    init.headers?.forEach((value, name) => (headers[name] = value));
    const body = init.body === undefined ? null : Buffer.from(init.body as Uint8Array);
    if (body) headers["content-length"] = String(body.length);
    let done = false;
    const finish = (fn: () => void) => {
      if (done) return;
      done = true;
      clearTimeout(timer);
      fn();
    };
    const request = mod.request(
      url,
      { method: init.method ?? "GET", headers, agent: false },
      (res) => {
        const chunks: Buffer[] = [];
        let size = 0;
        res.on("data", (c: Buffer) => {
          size += c.length;
          if (size > MAX_ANSWER) request.destroy(new Error("too large"));
          else chunks.push(c);
        });
        res.on("end", () =>
          finish(() => {
            const out = new Headers();
            for (const [name, value] of Object.entries(res.headers)) {
              for (const v of Array.isArray(value) ? value : value === undefined ? [] : [value]) out.append(name, v);
            }
            resolve({ status: res.statusCode ?? 502, headers: out, text: Buffer.concat(chunks).toString("utf8") });
          }),
        );
        res.on("error", (e) => finish(() => reject(e)));
        res.on("aborted", () => finish(() => reject(new Error("aborted"))));
      },
    );
    const timer = setTimeout(() => {
      finish(() => reject(new Timeout()));
      request.destroy();
    }, timeoutMs);
    request.on("error", (e) => finish(() => reject(e)));
    request.end(body);
  });
}

// Calls control and returns a clean answer: its status, a JSON body, and of its headers only
// Set-Cookie, Content-Type and Retry-After. Down: 502. Too slow, at any stage: 504 `timeout`.
// Not JSON: 502. Nothing is logged: a failure here could quote a password.
export async function controlFetch(path: string, init: CallInit = {}): Promise<Response> {
  let raw: Raw;
  try {
    raw = await httpCall(new URL(controlBase() + path), init, init.timeoutMs ?? SHORT);
  } catch (e) {
    return e instanceof Timeout ? failure(504, "timeout") : failure(502, "unavailable");
  }
  const { status, headers: upstreamHeaders, text } = raw;

  // uvicorn itself answers in plain text to a malformed request or to too many connections.
  try {
    const parsed: unknown = JSON.parse(text);
    if (typeof parsed !== "object" || parsed === null) throw new Error("not an object");
  } catch {
    return failure(502, "unavailable");
  }

  const headers = new Headers({ "cache-control": "no-store", "x-content-type-options": "nosniff" });
  const type = upstreamHeaders.get("content-type") ?? "";
  headers.set("content-type", type.startsWith("application/json") ? type : "application/json");
  const retry = upstreamHeaders.get("retry-after");
  if (retry) headers.set("retry-after", retry);
  for (const cookie of upstreamHeaders.getSetCookie()) headers.append("set-cookie", cookie);
  return new Response(text, { status, headers });
}

// Reads a request body up to `limit` bytes; null = too large.
async function readBody(req: Request, limit: number): Promise<Uint8Array<ArrayBuffer> | null> {
  const length = req.headers.get("content-length");
  if (length !== null && Number(length) > limit) return null;
  if (!req.body) return new Uint8Array(new ArrayBuffer(0));
  const reader = req.body.getReader();
  const chunks: Uint8Array[] = [];
  let size = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    size += value.byteLength;
    if (size > limit) {
      await reader.cancel();
      return null;
    }
    chunks.push(value);
  }
  const body = new Uint8Array(new ArrayBuffer(size));
  let at = 0;
  for (const c of chunks) {
    body.set(c, at);
    at += c.byteLength;
  }
  return body;
}

// The route handler: `segments` are the parts of the address after /api/control/.
export async function proxy(req: Request, segments: string[], opts: { timeoutMs?: number } = {}): Promise<Response> {
  const route = routeFor(req.method, segments);
  if (!route) return known(segments) ? failure(405, "method_not_allowed") : failure(404, "not_found");

  let path = route.path;
  let body: Uint8Array<ArrayBuffer> | undefined;
  const wanted = new URL(req.url).searchParams;
  const out = new URLSearchParams();
  for (const key of route.query) {
    const value = wanted.get(key);
    if (value !== null && value.length <= 200) out.set(key, value);
  }
  if (out.size) path += `?${out}`;
  if (req.method !== "GET") {
    const read = await readBody(req, route.maxBody).catch(() => null);
    if (read === null) return failure(413, "too_large");
    if (read.byteLength) body = read;
  }
  return controlFetch(path, {
    method: req.method,
    headers: forwardHeaders(req.headers),
    body,
    timeoutMs: opts.timeoutMs ?? route.timeoutMs,
  });
}
