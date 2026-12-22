// Proxy to the settings service (control): allow-list, forwarded headers, timeouts, failures.
// Runs against a small fake `control` on a free port. Invented data only.
import { test, before, after, beforeEach } from "node:test";
import assert from "node:assert/strict";
import { createServer } from "node:http";
import { readFileSync } from "node:fs";

import {
  MAX_BODY,
  MAX_STATEMENT,
  controlFetch,
  forwardHeaders,
  proxy,
  routeFor,
} from "../lib/control.ts";

// ---------------------------------------------------------------- the fake control
let server;
let seen; // what the last request looked like
let reply; // what to answer: ({status, headers, body}) or a function of the request

before(async () => {
  server = createServer((req, res) => {
    const chunks = [];
    req.on("data", (c) => chunks.push(c));
    req.on("end", () => {
      seen = { method: req.method, url: req.url, headers: req.headers, rawHeaders: req.rawHeaders, body: Buffer.concat(chunks) };
      const r = typeof reply === "function" ? reply(seen) : reply;
      if (r.hang) return; // never answers
      if (r.drop) return req.socket.destroy();
      if (r.partial) {
        res.writeHead(200, { "content-type": "application/json" });
        return res.write('{"half":'); // and never ends
      }
      setTimeout(() => {
        res.writeHead(r.status ?? 200, r.headers ?? { "content-type": "application/json" });
        res.end(r.body ?? "{}");
      }, r.delay ?? 0);
    });
  });
  await new Promise((ok) => server.listen(0, "127.0.0.1", ok));
  process.env.CONTROL_INTERNAL_URL = `http://127.0.0.1:${server.address().port}`;
});
after(() => {
  server.closeAllConnections();
  server.close();
});
beforeEach(() => {
  seen = null;
  reply = { status: 200, body: '{"ok":true}' };
});

// In two pieces: the leak check looks for real tailnet names.
const TAILNET = "casa.example" + ".ts.net";

const req = (method, url, init = {}) =>
  new Request(`http://localhost:3001${url}`, { method, ...init });

// ---------------------------------------------------------------- allow-list
test("only the known endpoints are forwarded, with the right method", () => {
  const ok = [
    ["GET", ["state"], "/state"],
    ["POST", ["setup"], "/setup"],
    ["POST", ["login"], "/login"],
    ["POST", ["logout"], "/logout"],
    ["GET", ["settings"], "/settings"],
    ["PUT", ["settings"], "/settings"],
    ["GET", ["connectors"], "/connectors"],
    ["POST", ["connectors", "ibkr", "enabled"], "/connectors/ibkr/enabled"],
    ["POST", ["connectors", "ibkr", "update"], "/connectors/ibkr/update"],
    ["POST", ["connectors", "bank:demo", "closed"], "/connectors/bank%3Ademo/closed"],
    ["GET", ["requests", "12"], "/requests/12"],
    ["GET", ["banks"], "/banks"],
    ["POST", ["banks", "start"], "/banks/start"],
    ["POST", ["banks", "complete"], "/banks/complete"],
    ["POST", ["uploads", "alpian"], "/uploads/alpian"],
    ["POST", ["uploads", "enablebanking-key"], "/uploads/enablebanking-key"],
    ["GET", ["schedule"], "/schedule"],
    ["GET", ["backups"], "/backups"],
    ["GET", ["status"], "/status"],
    ["POST", ["jobs", "backup"], "/jobs/backup"],
    ["POST", ["jobs", "notify-test"], "/jobs/notify-test"],
    ["POST", ["jobs", "doctor"], "/jobs/doctor"],
    ["POST", ["jobs", "import-statement"], "/jobs/import-statement"],
    ["POST", ["jobs", "migrate"], "/jobs/migrate"],
    ["POST", ["uploads", "statement", "revolutcsv"], "/uploads/statement/revolutcsv"],
    ["POST", ["uploads", "statement", "buddybankpdf"], "/uploads/statement/buddybankpdf"],
  ];
  for (const [method, segs, path] of ok) {
    assert.equal(routeFor(method, segs)?.path, path, `${method} ${path}`);
  }
});

test("a connector id with spaces, accents or a colon is encoded, not rejected", () => {
  assert.equal(
    routeFor("POST", ["connectors", "bank:Banque Cantonale de Genève", "enabled"])?.path,
    "/connectors/bank%3ABanque%20Cantonale%20de%20Gen%C3%A8ve/enabled",
  );
});

test("everything else is refused: other paths, other methods, traversal, odd segments", () => {
  const bad = [
    ["GET", []],
    ["GET", ["health"]],
    ["DELETE", ["settings"]],
    ["GET", ["login"]], // login is POST only
    ["POST", ["state"]],
    ["GET", ["connectors", "x", "enabled"]],
    ["POST", ["connectors", "..", "enabled"]],
    ["POST", ["connectors", ".", "update"]],
    ["POST", ["connectors", "a/b", "update"]],
    ["POST", ["connectors", "a\\b", "update"]],
    ["POST", ["connectors", "", "update"]],
    ["POST", ["connectors", "x\u0000", "update"]],
    ["POST", ["connectors", "x".repeat(201), "update"]],
    ["GET", ["requests", "abc"]],
    ["GET", ["requests", "1/../2"]],
    ["GET", ["requests", "-1"]],
    ["GET", ["state", "extra"]],
    ["GET", ["state", ".."]],
    ["POST", ["uploads", "other"]],
    ["POST", ["jobs", "ingest-all"]], // bank updates have their own routes
    ["POST", ["jobs", "backup", "x"]],
    ["POST", ["jobs", ".."]],
    ["GET", ["jobs", "backup"]],
    ["POST", ["schedule"]],
    ["PUT", ["backups"]],
    ["POST", ["uploads", "statement", "ecb"]],
    ["POST", ["uploads", "statement", ".."]],
    ["POST", ["uploads", "statement"]],
    ["GET", ["settings", "..", "state"]],
  ];
  for (const [method, segs] of bad) {
    assert.equal(routeFor(method, segs), null, `${method} /${segs.join("/")}`);
  }
});

test("timeouts: 10 s by default, and above what control itself allows, child-slot wait (60 s) included", () => {
  assert.equal(routeFor("GET", ["state"]).timeoutMs, 10_000);
  assert.equal(routeFor("GET", ["connectors"]).timeoutMs, 10_000);
  assert.equal(routeFor("GET", ["settings"]).timeoutMs, 10_000);
  // control: banks list 90 s, start 180 s, Alpian import 180 s, complete 300 s, plus 60 s of waiting
  assert.ok(routeFor("GET", ["banks"]).timeoutMs > 150_000);
  assert.ok(routeFor("POST", ["banks", "start"]).timeoutMs > 240_000);
  assert.ok(routeFor("POST", ["uploads", "alpian"]).timeoutMs > 240_000);
  assert.ok(routeFor("POST", ["uploads", "enablebanking-key"]).timeoutMs > 120_000);
  assert.ok(routeFor("POST", ["banks", "complete"]).timeoutMs > 360_000);
});

test("the database update and the checkup have the time control gives them", () => {
  assert.ok(routeFor("POST", ["jobs", "migrate"]).timeoutMs > 660_000);
  assert.ok(routeFor("GET", ["status"]).timeoutMs > 90_000);
  assert.equal(routeFor("POST", ["jobs", "backup"]).timeoutMs, 10_000);
});

test("only a statement may be larger than 1 MB, and by a known amount", async () => {
  assert.equal(routeFor("POST", ["uploads", "alpian"]).maxBody, MAX_BODY);
  assert.equal(routeFor("POST", ["uploads", "statement", "revolutcsv"]).maxBody, MAX_STATEMENT);
  const big = new Uint8Array(MAX_STATEMENT + 1);
  const head = { host: "localhost:3001", origin: "http://localhost:3001", "content-type": "text/csv" };
  let res = await proxy(req("POST", "/api/control/uploads/statement/revolutcsv", { headers: head, body: big }), ["uploads", "statement", "revolutcsv"]);
  assert.equal(res.status, 413);
  assert.equal(seen, null);
  const exact = new Uint8Array(MAX_STATEMENT).fill(65);
  res = await proxy(req("POST", "/api/control/uploads/statement/revolutcsv", { headers: head, body: exact }), ["uploads", "statement", "revolutcsv"]);
  assert.equal(res.status, 200);
  assert.equal(seen.body.length, MAX_STATEMENT);
  assert.equal(seen.url, "/uploads/statement/revolutcsv");
});

test("the calls go through node:http, not fetch (undici stops waiting for headers at about 300 s)", () => {
  const src = readFileSync(new URL("../lib/control.ts", import.meta.url), "utf8");
  assert.match(src, /from "node:http"/);
  assert.doesNotMatch(src, /\bfetch\(/);
});

test("PUT /settings keeps its ?group=", async () => {
  await proxy(req("PUT", "/api/control/settings?group=provider%3Aibkr&x=1", { headers: { host: "localhost:3001", origin: "http://localhost:3001", "content-type": "application/json" }, body: "{}" }), ["settings"]);
  assert.equal(seen.method, "PUT");
  assert.equal(seen.url, "/settings?group=provider%3Aibkr");
});

test("a control that stops in the middle of its answer is a timeout (504), not a hang", async () => {
  reply = { partial: true };
  const res = await proxy(req("GET", "/api/control/state", { headers: { host: "localhost:3001" } }), ["state"], { timeoutMs: 200 });
  assert.equal(res.status, 504);
  assert.deepEqual(await res.json(), { error: "timeout" });
});

test("a control that answers late but within the limit is passed on", async () => {
  reply = (r) => ({ status: 200, body: '{"late":true}', delay: 400 });
  const res = await proxy(req("GET", "/api/control/state", { headers: { host: "localhost:3001" } }), ["state"], { timeoutMs: 3000 });
  assert.equal(res.status, 200);
  assert.deepEqual(await res.json(), { late: true });
});

test("a control that drops the connection is 502 unavailable", async () => {
  reply = { drop: true };
  const res = await proxy(req("GET", "/api/control/state", { headers: { host: "localhost:3001" } }), ["state"]);
  assert.equal(res.status, 502);
  assert.deepEqual(await res.json(), { error: "unavailable" });
});

// ---------------------------------------------------------------- headers
test("forwardHeaders: cookie, origin and content type go through", () => {
  const out = forwardHeaders(
    new Headers({ cookie: "aerarium_session=abc", origin: "http://localhost:3001", "content-type": "application/json", host: "localhost:3001" }),
  );
  assert.equal(out.get("cookie"), "aerarium_session=abc");
  assert.equal(out.get("origin"), "http://localhost:3001");
  assert.equal(out.get("content-type"), "application/json");
});

test("forwardHeaders: of the cookies only the session cookie goes on", () => {
  const out = forwardHeaders(new Headers({ cookie: "theme=dark; aerarium_session=abc; _ga=1; aerarium_session_x=no" }));
  assert.equal(out.get("cookie"), "aerarium_session=abc");
  assert.equal(forwardHeaders(new Headers({ cookie: "theme=dark; _ga=1" })).get("cookie"), null);
  assert.equal(forwardHeaders(new Headers()).get("cookie"), null);
});

test("forwardHeaders: the host comes from Host, never from a client X-Forwarded-Host", () => {
  const out = forwardHeaders(
    new Headers({ host: TAILNET, "x-forwarded-host": "evil.example.com" }),
  );
  assert.equal(out.get("x-forwarded-host"), TAILNET);
  // exactly once
  assert.equal([...out.keys()].filter((k) => k === "x-forwarded-host").length, 1);
});

test("forwardHeaders: no Host, no X-Forwarded-Host (a client one is still dropped)", () => {
  const out = forwardHeaders(new Headers({ "x-forwarded-host": "evil.example.com" }));
  assert.equal(out.get("x-forwarded-host"), null);
});

test("forwardHeaders: X-Forwarded-Proto is kept only as exactly http or https, else http", () => {
  const proto = (v) => {
    const h = new Headers({ host: "localhost:3001" });
    if (v !== undefined) h.set("x-forwarded-proto", v);
    return forwardHeaders(h).get("x-forwarded-proto");
  };
  assert.equal(proto("https"), "https");
  assert.equal(proto("http"), "http");
  assert.equal(proto(undefined), "http");
  for (const odd of ["HTTPS", "https, http", "https,http", "ftp", "", "javascript:"]) {
    assert.equal(proto(odd), "http", JSON.stringify(odd));
  }
});

test("forwardHeaders: nothing else leaks (no authorization, client IP, user agent, other cookies' headers)", () => {
  const out = forwardHeaders(
    new Headers({
      host: "localhost:3001",
      authorization: "Bearer x",
      "x-forwarded-for": "198.51.100.9",
      "x-real-ip": "198.51.100.9",
      "user-agent": "test",
      "accept-encoding": "gzip",
      "x-custom": "1",
      "content-length": "5",
    }),
  );
  assert.deepEqual([...out.keys()].sort(), ["x-forwarded-host", "x-forwarded-proto"]);
});

// ---------------------------------------------------------------- the proxy
test("the request reaches control with the forwarded headers and the exact body", async () => {
  const body = JSON.stringify({ password: "correct-horse-battery" });
  const res = await proxy(
    req("POST", "/api/control/login", {
      headers: {
        host: TAILNET,
        origin: "https://" + TAILNET,
        cookie: "aerarium_session=abc",
        "content-type": "application/json",
        "x-forwarded-proto": "https",
        "x-forwarded-host": "evil.example.com",
        authorization: "Bearer nope",
      },
      body,
    }),
    ["login"],
  );
  assert.equal(res.status, 200);
  assert.equal(seen.method, "POST");
  assert.equal(seen.url, "/login");
  assert.equal(seen.headers["x-forwarded-host"], TAILNET);
  assert.equal(seen.headers["x-forwarded-proto"], "https");
  assert.equal(seen.headers.origin, "https://" + TAILNET);
  assert.equal(seen.headers.cookie, "aerarium_session=abc");
  assert.equal(seen.headers["content-type"], "application/json");
  assert.equal(seen.headers.authorization, undefined);
  assert.equal(seen.body.toString(), body);
  // each forwarded header exactly once on the wire
  const names = seen.rawHeaders.filter((_, i) => i % 2 === 0).map((n) => n.toLowerCase());
  assert.equal(names.filter((n) => n === "x-forwarded-host").length, 1);
  assert.equal(names.filter((n) => n === "x-forwarded-proto").length, 1);
});

test("Set-Cookie (all of them), Content-Type and Retry-After come back; nothing else", async () => {
  reply = {
    status: 429,
    // a flat list lets http.writeHead send the same header twice
    headers: [
      "content-type", "application/json",
      "set-cookie", "aerarium_session=abc; HttpOnly; Path=/; SameSite=Strict",
      "set-cookie", "other=1; Path=/",
      "retry-after", "42",
      "server", "uvicorn",
      "x-internal", "secret-host",
      "cache-control", "no-store",
    ],
    body: '{"error":"too_many_attempts","retry_after":42}',
  };
  const res = await proxy(req("POST", "/api/control/login", { headers: { host: "localhost:3001", origin: "http://localhost:3001", "content-type": "application/json" }, body: "{}" }), ["login"]);
  assert.equal(res.status, 429);
  assert.equal(res.headers.get("retry-after"), "42");
  assert.match(res.headers.get("content-type"), /application\/json/);
  assert.equal(res.headers.getSetCookie().length, 2);
  assert.match(res.headers.getSetCookie()[0], /^aerarium_session=abc/);
  assert.equal(res.headers.get("server"), null);
  assert.equal(res.headers.get("x-internal"), null);
  assert.deepEqual(await res.json(), { error: "too_many_attempts", retry_after: 42 });
});

test("the status of control is kept (401, 409, 422)", async () => {
  for (const status of [401, 409, 422]) {
    reply = { status, body: '{"error":"x","message":"m"}' };
    const res = await proxy(req("GET", "/api/control/connectors", { headers: { host: "localhost:3001" } }), ["connectors"]);
    assert.equal(res.status, status);
  }
});

test("a non-JSON answer becomes 502 {error: unavailable}", async () => {
  for (const r of [
    { status: 200, headers: { "content-type": "text/plain" }, body: "Internal Server Error" },
    { status: 400, headers: { "content-type": "text/plain" }, body: "Invalid HTTP request received." },
    { status: 503, headers: { "content-type": "text/html" }, body: "<html>busy</html>" },
    { status: 200, headers: { "content-type": "application/json" }, body: "{not json" },
  ]) {
    reply = r;
    const res = await proxy(req("GET", "/api/control/state", { headers: { host: "localhost:3001" } }), ["state"]);
    assert.equal(res.status, 502);
    assert.deepEqual(await res.json(), { error: "unavailable" });
    assert.equal(res.headers.getSetCookie().length, 0);
  }
});

test("control down: 502 {error: unavailable}, and nothing of the request is echoed", async () => {
  const saved = process.env.CONTROL_INTERNAL_URL;
  process.env.CONTROL_INTERNAL_URL = "http://127.0.0.1:1"; // nothing listens there
  try {
    const res = await proxy(
      req("POST", "/api/control/login", { headers: { host: "localhost:3001", origin: "http://localhost:3001", "content-type": "application/json" }, body: '{"password":"never-echo-me-please"}' }),
      ["login"],
    );
    assert.equal(res.status, 502);
    const text = await res.text();
    assert.equal(text, '{"error":"unavailable"}');
    assert.equal(text.includes("never-echo"), false);
  } finally {
    process.env.CONTROL_INTERNAL_URL = saved;
  }
});

test("a slow control gives 504 {error: timeout} at the limit of the route", async () => {
  reply = { hang: true };
  const t0 = Date.now();
  const res = await proxy(req("GET", "/api/control/state", { headers: { host: "localhost:3001" } }), ["state"], { timeoutMs: 150 });
  assert.equal(res.status, 504);
  assert.deepEqual(await res.json(), { error: "timeout" });
  assert.ok(Date.now() - t0 < 2000);
});

test("unknown path or method: 404 / 405 and control is not called", async () => {
  let res = await proxy(req("GET", "/api/control/health", { headers: { host: "localhost:3001" } }), ["health"]);
  assert.equal(res.status, 404);
  assert.deepEqual(await res.json(), { error: "not_found" });
  res = await proxy(req("GET", "/api/control/login", { headers: { host: "localhost:3001" } }), ["login"]);
  assert.equal(res.status, 405);
  res = await proxy(req("GET", "/api/control/connectors/x/../enabled"), ["connectors", "..", "enabled"]);
  assert.equal(res.status, 404);
  assert.equal(seen, null);
});

test("a body over 1 MB is refused with 413 before control is called", async () => {
  const big = new Uint8Array(MAX_BODY + 1);
  const res = await proxy(req("POST", "/api/control/uploads/alpian", { headers: { host: "localhost:3001", origin: "http://localhost:3001", "content-type": "text/csv" }, body: big }), ["uploads", "alpian"]);
  assert.equal(res.status, 413);
  assert.deepEqual(await res.json(), { error: "too_large" });
  assert.equal(seen, null);
});

test("a body of exactly 1 MB goes through, bytes intact", async () => {
  const exact = new Uint8Array(MAX_BODY).fill(65);
  const res = await proxy(req("POST", "/api/control/uploads/alpian", { headers: { host: "localhost:3001", origin: "http://localhost:3001", "content-type": "text/csv" }, body: exact }), ["uploads", "alpian"]);
  assert.equal(res.status, 200);
  assert.equal(seen.body.length, MAX_BODY);
});

test("only the known query parameters of GET /banks and GET /settings are forwarded", async () => {
  await proxy(req("GET", "/api/control/banks?country=IT&q=ex&evil=1&q2=2", { headers: { host: "localhost:3001" } }), ["banks"]);
  assert.equal(seen.url, "/banks?country=IT&q=ex");
  await proxy(req("GET", "/api/control/settings?group=provider%3Aibkr&x=1", { headers: { host: "localhost:3001" } }), ["settings"]);
  assert.equal(seen.url, "/settings?group=provider%3Aibkr");
  await proxy(req("GET", "/api/control/state?x=1", { headers: { host: "localhost:3001" } }), ["state"]);
  assert.equal(seen.url, "/state");
});

test("nothing is written to the console, whatever happens", async () => {
  const calls = [];
  const orig = {};
  for (const k of ["log", "info", "warn", "error", "debug"]) {
    orig[k] = console[k];
    console[k] = (...a) => calls.push([k, a]);
  }
  try {
    reply = { status: 200, headers: { "content-type": "text/plain" }, body: "oops" };
    await proxy(req("POST", "/api/control/login", { headers: { host: "localhost:3001", origin: "http://localhost:3001", "content-type": "application/json" }, body: '{"password":"hunter2-hunter2"}' }), ["login"]);
    reply = { hang: true };
    await proxy(req("POST", "/api/control/login", { headers: { host: "localhost:3001", origin: "http://localhost:3001" }, body: '{"password":"hunter2-hunter2"}' }), ["login"], { timeoutMs: 50 });
  } finally {
    Object.assign(console, orig);
  }
  assert.deepEqual(calls, []);
});

test("controlFetch (for server components) has the same failure shape", async () => {
  const saved = process.env.CONTROL_INTERNAL_URL;
  process.env.CONTROL_INTERNAL_URL = "http://127.0.0.1:1";
  try {
    const res = await controlFetch("/state");
    assert.equal(res.status, 502);
    assert.deepEqual(await res.json(), { error: "unavailable" });
  } finally {
    process.env.CONTROL_INTERNAL_URL = saved;
  }
});

// ---------------------------------------------------------------- no secret in the types
test("the response types hold no secret: no password, code, token or key field", () => {
  const src = readFileSync(new URL("../lib/control.ts", import.meta.url), "utf8");
  const types = [...src.matchAll(/export (?:interface|type) (\w+)[^{=]*[{=]([\s\S]*?)\n\}|export type (\w+) =([^;]*);/g)];
  assert.ok(types.length >= 2, "the response types are declared in lib/control.ts");
  for (const m of types) {
    const body = (m[2] ?? m[4] ?? "").toString();
    // `key` is the name of a setting and `secret` a yes or no: neither carries a value.
    assert.doesNotMatch(body, /\b(password|code|token|private|passphrase)\w*\??\s*:|\bsecret\??\s*:(?! boolean;)|\b\w+_?key\??\s*:/i, `type ${m[1] ?? m[3]}`);
  }
});

test("the route handler exposes GET, POST and PUT only", () => {
  const src = readFileSync(new URL("../app/api/control/[...path]/route.ts", import.meta.url), "utf8");
  for (const verb of ["GET", "POST", "PUT"]) assert.match(src, new RegExp(`export (async )?function ${verb}\\b|export const ${verb}\\b`));
  for (const verb of ["DELETE", "PATCH", "HEAD", "OPTIONS"]) assert.doesNotMatch(src, new RegExp(`export (async )?function ${verb}\\b|export const ${verb}\\b`));
  assert.match(src, /dynamic\s*=\s*"force-dynamic"/);
});
