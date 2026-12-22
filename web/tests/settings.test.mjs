// Settings area: which screen for which /state, password rules, sections, and the rules of the
// markup that a test can check without a browser.
import { test } from "node:test";
import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";

import {
  LOGS_COMMAND,
  RESET_COMMAND,
  SECTIONS,
  errorKey,
  passwordProblem,
  secondsToWait,
  viewOf,
} from "../lib/settingsAccess.ts";
import { negotiate } from "../lib/i18n.ts";
import { ccyAlCaricamento } from "../lib/valuta.ts";

const src = (p) => readFileSync(new URL(`../${p}`, import.meta.url), "utf8");
const en = JSON.parse(src("messages/en.json"));

const state = (o) => ({ configured: true, unreadable: false, authenticated: false, language: "en", ...o });

test("viewOf: one screen for every state of /state", () => {
  assert.equal(viewOf(null), "unavailable");
  assert.equal(viewOf(state({ configured: false })), "setup");
  assert.equal(viewOf(state({})), "login");
  assert.equal(viewOf(state({ authenticated: true })), "in");
  // a damaged password file counts as configured: it must not offer the setup
  assert.equal(viewOf(state({ configured: true, unreadable: true })), "unreadable");
  // a session never opens a damaged file's page
  assert.equal(viewOf(state({ unreadable: true, authenticated: true })), "unreadable");
  assert.equal(viewOf(state({ configured: false, unreadable: true })), "unreadable");
});

test("viewOf: an answer that is not a state is unavailable", () => {
  for (const x of [undefined, {}, { error: "unavailable" }, "x", 3, { configured: "yes" }]) {
    assert.equal(viewOf(x), "unavailable");
  }
});

test("passwordProblem: 10 to 1024 characters, counted as people count them", () => {
  assert.equal(passwordProblem(""), "short");
  assert.equal(passwordProblem("123456789"), "short");
  assert.equal(passwordProblem("1234567890"), null);
  assert.equal(passwordProblem("é".repeat(10)), null);
  assert.equal(passwordProblem("😀".repeat(9)), "short"); // 9 characters, 18 UTF-16 units
  assert.equal(passwordProblem("😀".repeat(10)), null);
  assert.equal(passwordProblem("a".repeat(1024)), null);
  assert.equal(passwordProblem("a".repeat(1025)), "long");
  assert.equal(passwordProblem("          "), null); // spaces count: it is what the user chose
});

test("secondsToWait: from the body, else from the header, never negative or absurd", () => {
  assert.equal(secondsToWait({ retry_after: 42 }, "7"), 42);
  assert.equal(secondsToWait({}, "7"), 7);
  assert.equal(secondsToWait({}, null), 5);
  assert.equal(secondsToWait({ retry_after: -3 }, null), 5);
  assert.equal(secondsToWait({ retry_after: "x" }, null), 5);
  assert.equal(secondsToWait({ retry_after: 99999 }, null), 3600);
  assert.equal(secondsToWait({ retry_after: 12.7 }, null), 13);
});

test("errorKey: a code with a text of ours gets its key, any other gets none", () => {
  for (const code of ["wrong_password", "wrong_code", "bad_password_length", "already_configured", "unavailable", "timeout", "unreadable"]) {
    assert.ok(errorKey(code) && errorKey(code) in en, code);
  }
  assert.equal(errorKey("some_new_code"), null);
  assert.equal(errorKey(undefined), null);
  assert.equal(errorKey("__proto__"), null);
});

test("commands are the ones the docs give, on one line each", () => {
  assert.equal(LOGS_COMMAND, "docker compose logs control");
  assert.equal(RESET_COMMAND, "docker compose run --rm cli reset-password");
});

test("sections: only those that exist, each with a page", () => {
  const names = ["connectors", "alerts", "schedule", "remote", "ai", "backup", "general", "status"];
  assert.deepEqual(SECTIONS.map((s) => s.href), names.map((n) => `/settings/${n}`));
  for (const s of SECTIONS) {
    assert.ok(existsSync(new URL(`../app${s.href}/page.tsx`, import.meta.url)), `${s.href} has no page`);
    assert.ok(s.labelKey in en, s.labelKey);
  }
});

test("/settings redirects (307, before rendering) to the first section", () => {
  const config = src("next.config.mjs");
  assert.match(config, /source:\s*"\/settings"/);
  assert.match(config, new RegExp(`destination:\\s*"${SECTIONS[0].href}"`));
  assert.match(config, /permanent:\s*false/);
});

test("the access forms: POST, correct autocomplete, no password in the address", () => {
  const access = src("components/settings/Access.tsx");
  const fields = src("components/settings/Fields.tsx");
  assert.match(access, /method="post"/); // without JS the browser must never put it in the URL
  assert.doesNotMatch(access, /method="get"/i);
  assert.match(access + fields, /autoComplete=\{[^}]*"current-password"/);
  assert.match(access + fields, /autoComplete=\{[^}]*"new-password"/);
  assert.match(access, /autoComplete="one-time-code"/);
  for (const bad of ["localStorage", "sessionStorage", "document.cookie", "console.", "router.push", "router.replace", "URLSearchParams"]) {
    assert.ok(!access.includes(bad) && !fields.includes(bad), `Access/Fields use ${bad}`);
  }
});

test("the password field has a show/hide button that says its state", () => {
  const fields = src("components/settings/Fields.tsx");
  assert.match(fields, /aria-pressed=/);
  assert.match(fields, /password\.show/);
  assert.doesNotMatch(fields, /password\.hide/); // one constant name; the state is aria-pressed
  assert.match(fields, /aria-describedby=/);
});

test("errors are announced", () => {
  assert.match(src("components/settings/Fields.tsx") + src("components/settings/Access.tsx"), /role="alert"/);
});

test("the gear link is in both headers, labelled, and points to /settings", () => {
  for (const f of ["HeaderDesk", "HeaderMob"]) {
    const s = src(`components/shell/${f}.tsx`);
    assert.match(s, /href="\/settings"/, f);
    assert.match(s, /aria-label=\{t\("shell\.settings"\)\}/, f);
  }
});

test("the settings area sets its own lang and does not touch the root layout", () => {
  assert.match(src("components/settings/SettingsShell.tsx"), /lang=\{/);
  assert.match(src("app/layout.tsx"), /lang=\{ui\.lang\}/); // the dashboard's language, from the API
});

test("the settings layout does not call the money API", () => {
  const layout = src("app/settings/layout.tsx");
  assert.doesNotMatch(layout, /@\/lib\/api|valuteOpzionali|fetchValute/);
  // and the root layout skips its currency lookup there
  assert.match(src("app/layout.tsx"), /settings/);
});

test("a state the server cannot read still gets a language: from the browser's preference", () => {
  assert.equal(negotiate("it-IT,it;q=0.9"), "it");
});

test("the frames of /settings and /api/control are refused", async () => {
  const config = (await import("../next.config.mjs")).default;
  const rules = await config.headers();
  for (const path of ["/settings", "/settings/:path*", "/api/control/:path*"]) {
    const rule = rules.find((r) => r.source === path);
    assert.ok(rule, path);
    const h = Object.fromEntries(rule.headers.map((x) => [x.key.toLowerCase(), x.value]));
    assert.equal(h["x-frame-options"], "DENY");
    assert.match(h["content-security-policy"], /frame-ancestors 'none'/);
  }
});

test("the settings-file banner is a status", () => {
  assert.match(src("components/settings/SettingsShell.tsx"), /role="status"[^>]*>\s*\{t\("banner\.settings_unreadable"\)/);
});

test("the shell refreshes its state on mount and after a login, setup or logout", () => {
  const shell = src("components/settings/SettingsShell.tsx");
  const access = src("components/settings/Access.tsx");
  assert.match(shell, /useEffect\(\(\) => \{\s*void call\("\/state"\)/);
  assert.match(shell, /router\.refresh\(\)/);
  assert.match(access, /changed\(\)/);
});

test("logout changes the state only on 200 or 401", () => {
  const shell = src("components/settings/SettingsShell.tsx");
  assert.match(shell, /r\.ok \|\| r\.status === 401/);
});

test("currencies chosen when the dashboard is reached from the settings: cookie if allowed, else default", () => {
  const v = { default: "CHF", allowed: ["CHF", "EUR"] };
  assert.equal(ccyAlCaricamento("EUR", v), "EUR");
  assert.equal(ccyAlCaricamento("eur", v), "EUR");
  assert.equal(ccyAlCaricamento("USD", v), "CHF");
  assert.equal(ccyAlCaricamento(null, v), "CHF");
  assert.equal(ccyAlCaricamento("EUR", { default: "CHF", allowed: [] }), "CHF");
});

test("the root layout does not drop the currency selector for good after the settings", () => {
  const shell = src("components/shell/Shell.tsx");
  assert.match(shell, /\/api\/valute/);
  assert.ok(existsSync(new URL("../app/api/valute/route.ts", import.meta.url)));
});
