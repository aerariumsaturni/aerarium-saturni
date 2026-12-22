// Remote access: screens, polling, checks, catalogs.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

import { routeFor } from "../lib/control.ts";
import { t } from "../lib/i18n.ts";
import {
  START_COMMAND, TAILSCALE_APP, TAILSCALE_DNS, TAILSCALE_KEYS, TAILSCALE_MACHINES,
  addressOf, askAgain, inUse, keyProblem, loginLink, nameProblem, problemKey, screenOf,
} from "../lib/remote.ts";

const src = (p) => readFileSync(new URL(`../${p}`, import.meta.url), "utf8");
const [en, it] = ["en", "it"].map((l) => JSON.parse(src(`messages/remote.${l}.json`)));
const HOST = "aerarium.example-net" + ".ts.net"; // in two pieces: the leak check looks for real ones
const LOGIN = "https://login.tailscale.com/a/invented0001";
const view = (o) => ({ state: "off", on: false, name: "aerarium", error: null, address: null, login_url: null, known: false, managed_outside: false, base_url: "", dashboard_protected: false, ...o });

test("one screen for every state of control", () => {
  for (const state of ["not_running", "off", "starting", "stopping", "approval", "https"]) assert.equal(screenOf(view({ state })), state);
  assert.equal(screenOf(view({ state: "login", login_url: LOGIN })), "login");
  assert.equal(screenOf(view({ state: "active", address: HOST })), "active");
  assert.equal(screenOf(view({ managed_outside: true })), "outside");
  assert.equal(screenOf(view({ state: "not_running", managed_outside: true })), "outside");
});

test("a state without what it needs, or one never heard of, offers no link and no address", () => {
  assert.equal(screenOf(view({ state: "login" })), "starting");
  assert.equal(screenOf(view({ state: "login", login_url: "javascript:alert(1)" })), "starting");
  assert.equal(screenOf(view({ state: "active" })), "starting");
  assert.equal(screenOf(view({ state: "active", address: "evil.example" })), "starting");
  assert.equal(screenOf(view({ state: "new_one" })), "starting");
});

test("only a Tailscale login address becomes a link", () => {
  assert.equal(loginLink(LOGIN), LOGIN);
  for (const bad of ["http://login.tailscale.com/a/x", "https://login.tailscale.com.evil.example/a/x", "https://login.tailscale.com" + "@evil.example/", "https://login.tailscale.com/", LOGIN + "?next=x", LOGIN + "\n", null, 3]) {
    assert.equal(loginLink(bad), null, String(bad));
  }
  assert.equal(addressOf({ address: HOST }), `https://${HOST}`);
  for (const bad of [null, "", "a.b.c" + ".ts.net", HOST + "/x", HOST + "\n", "A" + HOST]) assert.equal(addressOf({ address: bad }), null);
});

test("the page asks again only while something can change by itself", () => {
  for (const s of ["off", "outside", "not_running"]) assert.equal(askAgain(s), null);
  for (const s of ["starting", "stopping", "login", "approval", "https"]) assert.equal(askAgain(s), 3000);
  assert.ok(askAgain("active") > 10_000);
});

test("name and key: the same rules as control", () => {
  for (const good of ["aerarium", "casa-2", "a", "a".repeat(63)]) assert.equal(nameProblem(good), null, good);
  for (const bad of ["", "-a", "a-", "Casa", "a b", "a.b", "à", "a\n", "a".repeat(64)]) assert.ok(nameProblem(bad) in en, bad);
  assert.equal(keyProblem(""), null); // the link is the normal way
  assert.equal(keyProblem("tskey-auth-" + "kInvented-invented"), null);
  for (const bad of ["tskey-api-x", "tskey-auth-", "x", "tskey-auth-a b"]) assert.ok(keyProblem(bad) in en, bad);
  const control = src("../control/remote.py");
  assert.match(control, /\(\?!-\)\[a-z0-9-\]\{1,63\}/);
  assert.match(control, /tskey-auth-\[A-Za-z0-9_-\]\{1,200\}/);
});

test("the address in use", () => {
  assert.ok(inUse(`https://${HOST}/`, `https://${HOST}`));
  assert.ok(!inUse("", `https://${HOST}`));
  assert.ok(!inUse(`http://${HOST}`, `https://${HOST}`));
});

test("every error of control has a text, an unknown one has none", () => {
  const codes = /_ERRORS = \{([^}]+)\}/.exec(src("../control/remote.py"))[1].match(/\w+/g);
  assert.ok(codes.length >= 5);
  for (const c of codes) assert.ok(problemKey(c) in en, c);
  assert.equal(problemKey("__proto__"), null);
  assert.equal(problemKey(null), null);
});

test("the consent says who will see the balances, and where to ask for the password", () => {
  const page = src("components/settings/Remote.tsx");
  const [open, submit] = [page.indexOf('t("remote.on.open")'), page.indexOf('"remote.on.working"')];
  const link = page.indexOf('href="/settings/general"');
  assert.ok(open > 0 && open < link && link < submit); // before "Turn on"
  for (const c of [en, it]) assert.match(c["remote.on.open"], /password/);
});

test("the proxy knows the three calls, and no other", () => {
  assert.equal(routeFor("GET", ["remote"]).path, "/remote");
  assert.equal(routeFor("PUT", ["remote"]).path, "/remote");
  assert.equal(routeFor("POST", ["remote", "logout"]).path, "/remote/logout");
  assert.equal(routeFor("POST", ["remote"]), null);
  assert.equal(routeFor("GET", ["remote", "wanted.json"]), null);
});

test("catalogs: same keys, same placeholders, no dash used as a pause, all of it used", () => {
  assert.deepEqual(Object.keys(it), Object.keys(en));
  const holes = (s) => [...s.matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort();
  const code = src("components/settings/Remote.tsx") + src("lib/remote.ts");
  for (const k of Object.keys(en)) {
    assert.deepEqual(holes(it[k]), holes(en[k]), k);
    assert.notEqual(it[k], en[k], k);
    assert.doesNotMatch(en[k] + it[k], /[—–]|HTTP \d/, k);
    const byState = /^remote\.(\w+)\.state$/.test(k) || k.startsWith("remote.problem.");
    assert.ok(byState || code.includes(`"${k}"`), `${k} is not used`);
  }
  for (const m of code.matchAll(/"(remote\.[\w.]+)"/g)) assert.ok(m[1] in en || m[1].endsWith("."), m[1]);
  for (const s of ["outside", "not_running", "off", "starting", "stopping", "login", "approval", "https", "active"]) assert.notEqual(t("it", `remote.${s}.state`), `remote.${s}.state`);
});

test("links go to Tailscale over https, and the command is the one of the docs", () => {
  for (const url of [TAILSCALE_APP, TAILSCALE_DNS, TAILSCALE_KEYS, TAILSCALE_MACHINES]) assert.match(new URL(url).host, /(^|\.)tailscale\.com$/);
  assert.equal(START_COMMAND, "docker compose up -d tailscale");
  const page = src("components/settings/Remote.tsx");
  assert.doesNotMatch(page, /localStorage|console\.|funnel/i);
  assert.match(page, /rel="noopener noreferrer"/);
});
