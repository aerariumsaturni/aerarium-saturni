// Approval at the bank: the address that is opened, the page the bank sends the browser back to,
// the address pasted by hand, the list of banks. Invented data only.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

import {
  CALLBACK_PATH,
  COUNTRIES,
  countryNames,
  createReturn,
  defaultCountry,
  findBanks,
  httpsOnly,
  ownCallback,
  pastedProblem,
  returnText,
  returnView,
} from "../lib/approval.ts";
import { LANGS, t } from "../lib/i18n.ts";

test("httpsOnly: any other scheme is not opened", () => {
  assert.equal(httpsOnly("https://bank.example.com/auth?x=1"), "https://bank.example.com/auth?x=1");
  for (const bad of ["http://bank.example.com", "javascript:alert(1)", " javascript:alert(1)", "data:text/html,x", "//bank.example.com", "", null, undefined, 3, "https://"]) {
    assert.equal(httpsOnly(bad), null, String(bad));
  }
});

test("pastedProblem: the whole address, with what the bank added", () => {
  assert.equal(pastedProblem("  https://localhost:8443/callback?state=s&code=c "), null);
  assert.equal(pastedProblem("https://localhost:8443/callback?state=s&error=access_denied"), null);
  assert.equal(pastedProblem(""), "paste.empty");
  for (const bad of ["code=c&state=s", "https://localhost:8443/callback", "javascript:1?state=s"]) assert.equal(pastedProblem(bad), "paste.incomplete", bad);
});

// ------------------------------------------------------------------ the page of return
const fakeWindow = (href) => {
  const seen = [];
  const location = { href, pathname: new URL(href).pathname, search: new URL(href).search };
  const history = { state: { kept: true }, replaceState: (s, _t, url) => { seen.push([s, url]); location.href = new URL(url, location.href).href; location.search = ""; } };
  return { location, history, seen };
};
const HREF = `http://localhost:3001${CALLBACK_PATH}?state=s1&code=c1`;

test("createReturn: sends the address once, also when the effect runs twice, and cleans it before the answer", async () => {
  const w = fakeWindow(HREF);
  const sent = [];
  let answer;
  const back = createReturn((url) => { sent.push(url); return new Promise((ok) => (answer = ok)); });
  const a = back.begin(w.location, w.history);
  assert.deepEqual(w.seen, [[{ kept: true }, CALLBACK_PATH]], "the query is gone before any answer");
  const b = back.begin(w.location, w.history);
  assert.deepEqual(sent, [HREF]);
  assert.equal(a, b);
  answer({ ok: true, body: { bank: "Example Bank" } });
  assert.equal((await a).ok, true);
  assert.equal(back.canRetry(), false, "the address is forgotten once it was used");
});

test("createReturn: after busy or too many attempts the same address goes again, after a refusal it does not", async () => {
  const w = fakeWindow(HREF);
  const sent = [];
  const answers = [{ ok: false, body: { error: "busy" } }, { ok: false, body: { error: "too_many_attempts" } }, { ok: false, body: { error: "denied" } }];
  const back = createReturn(async (url) => { sent.push(url); return answers.shift(); });
  await back.begin(w.location, w.history);
  assert.equal(back.canRetry(), true);
  await back.retry();
  assert.equal(back.canRetry(), true);
  await back.retry();
  assert.deepEqual(sent, [HREF, HREF, HREF]);
  assert.equal(back.canRetry(), false);
  assert.equal(back.retry(), null);
});

test("createReturn: after a timeout or a dropped connection nothing is sent again: the approval is already spent", async () => {
  for (const error of ["timeout", "unavailable"]) {
    const w = fakeWindow(HREF);
    let sent = 0;
    const back = createReturn(async () => { sent++; return { ok: false, body: { error } }; });
    await back.begin(w.location, w.history);
    assert.equal(back.canRetry(), false, error);
    assert.equal(back.retry(), null);
    assert.equal(sent, 1);
  }
});

test("returnText: our own text when the outcome is not known, else the one of control", () => {
  const en = "The check took too long. Open the connectors page: if the bank does not show as connected, start again.";
  const it = "La verifica ha richiesto troppo tempo. Apri la pagina dei connettori: se la banca non risulta collegata, ricomincia.";
  assert.equal(returnText({ error: "timeout", message: "Try again in a few minutes." }, "en"), en);
  assert.equal(returnText({ error: "unavailable" }, "it"), it);
  assert.equal(returnText({ error: "denied", message: "No." }, "en"), "No.");
});

test("ownCallback: the page's own address, written as control writes it, only on https", () => {
  assert.equal(ownCallback("https://demo.example.com"), `https://demo.example.com${CALLBACK_PATH}`);
  assert.equal(ownCallback("https://demo.example.com:443/some/"), `https://demo.example.com:443${CALLBACK_PATH}`);
  assert.equal(ownCallback("https://user@Demo.example.com?x"), `https://Demo.example.com${CALLBACK_PATH}`);
  for (const bad of ["http://127.0.0.1:3001", "", null, undefined, "https://", "https://demo.example.com:port"]) assert.equal(ownCallback(bad), null, String(bad));
});

test("createReturn: opened without the bank's answer, or reloaded, it sends nothing", () => {
  for (const q of ["", "?utm=1", "?code=c"]) {
    const w = fakeWindow(`http://localhost:3001${CALLBACK_PATH}${q}`);
    let sent = 0;
    const back = createReturn(async () => { sent++; return { ok: true, body: {} }; });
    assert.equal(back.begin(w.location, w.history), null);
    assert.equal(sent, 0);
    assert.ok(!w.location.href.includes("?"), "whatever was there is removed");
  }
});

test("returnView: what the user reads and does for each code", () => {
  const cases = { busy: "retry", timeout: "timeout", unavailable: "timeout", too_many_attempts: "retry", denied: "denied", expired_state: "expired", wrong_bank: "wrong_bank", no_accounts: "no_accounts", service: "service", no_answer: "service", session_file: "failed", not_recorded: "failed", database_unavailable: "failed", internal: "failed", anything: "failed" };
  for (const [code, view] of Object.entries(cases)) {
    assert.equal(returnView(code), view, code);
    for (const lang of LANGS) assert.notEqual(t(lang, `return.${view}.title`), `return.${view}.title`);
  }
});

test("the page of return is outside the login and tells no other site where it was", async () => {
  const shell = readFileSync(new URL("../components/settings/SettingsShell.tsx", import.meta.url), "utf8");
  assert.match(shell, /CALLBACK_PATH/);
  const rules = await (await import("../next.config.mjs")).default.headers();
  const rule = rules.find((r) => r.source === CALLBACK_PATH);
  assert.deepEqual(rule.headers, [{ key: "Referrer-Policy", value: "no-referrer" }]);
});

// ------------------------------------------------------------------ banks
test("defaultCountry: Italy for Italian, no choice otherwise", () => {
  assert.equal(defaultCountry("it"), "IT");
  assert.equal(defaultCountry("en"), "");
});

test("countryNames: every country with its name, in order, in the language of the page", () => {
  const it = countryNames("it");
  assert.equal(it.length, COUNTRIES.length);
  assert.ok(it.some((c) => c.code === "DE" && c.name === "Germania"));
  assert.deepEqual(it.map((c) => c.name), it.map((c) => c.name).sort(new Intl.Collator("it").compare));
  assert.ok(countryNames("en").some((c) => c.code === "DE" && c.name === "Germany"));
});

test("findBanks: ignores accents and capitals, names that start with the text come first", () => {
  const list = ["Banca Esempio", "Crédit Démo", "Demo Bank", "Example Bank"].map((name) => ({ name, country: "FR" }));
  assert.deepEqual(findBanks(list, "DEMO").map((b) => b.name), ["Demo Bank", "Crédit Démo"]);
  assert.deepEqual(findBanks(list, " credit ").map((b) => b.name), ["Crédit Démo"]);
  assert.equal(findBanks(list, "").length, 4);
  assert.deepEqual(findBanks(list, "zzz"), []);
});
