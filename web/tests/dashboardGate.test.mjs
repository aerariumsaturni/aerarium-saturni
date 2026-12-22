// The password for the whole dashboard: what is let through without it, and that nothing else is.
// Off by default. Invented data only.
import { test } from "node:test";
import assert from "node:assert/strict";

import { createGate, isExempt, safeNext } from "../lib/dashboardGate.ts";

// The settings service as `gate` sees it.
const control = (state) => async () => state;
const api = (flag) => async () => flag;
const open = { dashboard_protected: false, authenticated: false };
const closedOut = { dashboard_protected: true, authenticated: false };
const closedIn = { dashboard_protected: true, authenticated: true };

const run = (state, apiFlag, path = "/spese", method = "GET", options = {}) =>
  createGate({ state: control(state), api: api(apiFlag), now: options.now ?? (() => 0) })(path, method);

test("it is off by default: an answer without the field opens everything", async () => {
  assert.equal(await run({ configured: false, authenticated: false }, false), "allow");
  assert.equal(await run(open, null), "allow");
});

test("switched on, a page needs a session and an API route answers 401", async () => {
  assert.equal(await run(closedOut, null, "/"), "login");
  assert.equal(await run(closedOut, null, "/spese"), "login");
  assert.equal(await run(closedOut, null, "/api/summary"), "unauthorized");
  assert.equal(await run(closedOut, null, "/api/chat", "POST"), "unauthorized");
  assert.equal(await run(closedOut, null, "/spese", "POST"), "unauthorized"); // not a page load
  assert.equal(await run(closedIn, null, "/spese"), "allow");
  assert.equal(await run(closedIn, null, "/api/summary"), "allow");
});

test("every API proxy route is behind it, not only the ones we remembered", async () => {
  for (const name of ["summary", "timeseries", "allocation", "liquidity", "cassa", "spese", "benchmark", "savings",
    "fire", "dividends", "costi", "montecarlo", "valute", "chat", "chat/health", "anything-new", "movimenti/12/categoria"]) {
    assert.equal(await run(closedOut, null, `/api/${name}`), "unauthorized", name);
  }
});

test("a missing control does not open it: the API says whether the switch is on", async () => {
  assert.equal(await run(null, true, "/spese"), "unavailable");
  assert.equal(await run(null, true, "/api/summary"), "unavailable");
  assert.equal(await run(null, null, "/spese"), "unavailable"); // nobody can say: closed
  assert.equal(await run(null, false, "/spese"), "allow"); // off, and told so by the API
});

test("a state that is not an object, or lacks the switch, is not trusted", async () => {
  for (const state of ["x", 7, [], { authenticated: true }, { dashboard_protected: "no" }]) {
    assert.equal(await run(state, true), "unavailable", JSON.stringify(state));
  }
});

test("the settings area, its proxy and the static files keep their own rules", () => {
  for (const path of ["/settings", "/settings/connectors", "/settings/connectors/callback", "/api/control/state",
    "/api/control/settings", "/_next/static/chunks/a.js", "/favicon.ico", "/icon.svg", "/providers/revolut.svg"]) {
    assert.equal(isExempt(path, "GET"), true, path);
  }
  assert.equal(isExempt("/api/alpian/estratto", "POST"), true); // has its own token
});

test("a look-alike is not exempt", () => {
  for (const path of ["/settingsx", "/settings-x/api", "/api/controlx", "/api/control", "/_next/data/x/spese.json",
    "/_next/image", "/Settings", "/api/alpian/estratto/x", "/api/alpian"]) {
    assert.equal(isExempt(path, "GET"), false, path);
  }
  assert.equal(isExempt("/api/alpian/estratto", "GET"), false);
});

test("a path that climbs out of an exempt folder is not exempt", () => {
  for (const path of ["/settings/../api/summary", "/settings/%2e%2e/api/summary", "/settings/%2E%2E/api/summary",
    "/api/control/../summary", "/api/control/%2e%2e%2fsummary", "/settings//../api/summary",
    "/settings/..%2fapi/summary", "/settings/%5c..%5capi", "/_next/static/../data/x", "/settings/%zz", "/providers/..%2f..%2fapi/summary",
    "/api/control/\\..\\summary"]) {
    assert.equal(isExempt(path, "GET"), false, path);
  }
});

test("the exempt paths are not asked about at all", async () => {
  let asked = 0;
  const gate = createGate({ state: async () => (asked++, closedOut), api: async () => null, now: () => 0 });
  assert.equal(await gate("/settings/connectors", "GET"), "allow");
  assert.equal(await gate("/api/control/state", "GET"), "allow");
  assert.equal(asked, 0);
});

test("the answer 'not protected' is kept for a moment, the others never", async () => {
  let asked = 0;
  let now = 0;
  let state = open;
  const gate = createGate({ state: async () => (asked++, state), api: async () => null, now: () => now });
  await gate("/a", "GET");
  await gate("/b", "GET");
  assert.equal(asked, 1);
  now = 10_000;
  state = closedOut;
  assert.equal(await gate("/c", "GET"), "login"); // the switch was turned on: seen within seconds
  assert.equal(await gate("/c", "GET"), "login");
  assert.equal(asked, 3);
});

test("the way back after the login is a path of this site only", () => {
  assert.equal(safeNext("/spese?range=1A"), "/spese?range=1A");
  assert.equal(safeNext("/"), "/");
  for (const bad of ["//evil.example", "https://evil.example", "/\\evil.example", "evil", "", null, undefined,
    "/settings/connectors", "/api/summary", "/spese\n", "/%2f%2fevil.example", "/a\\b"]) {
    assert.equal(safeNext(bad), null, String(bad));
  }
});
