// Connectors page: what a row shows, what an update tells, which files are sent, which settings
// Manage shows. Invented data only.
import { test } from "node:test";
import assert from "node:assert/strict";
import { existsSync, readdirSync, readFileSync } from "node:fs";

import {
  STATEMENT_MAX,
  KEY_MAX,
  accessOf,
  buttonsOf,
  factsOf,
  fileProblem,
  isRunning,
  canAddBank,
  keepOrder,
  leftOutText,
  orderRows,
  outcomeOf,
  pollDelay,
  problemText,
  quotaTime,
  uploadText,
} from "../lib/connectors.ts";
import { moment, whenText } from "../lib/when.ts";
import { changesOf, emptied, sections } from "../lib/manage.ts";
import { LANGS, t, tn } from "../lib/i18n.ts";

const NOW = new Date("2026-12-22T12:00:00Z");
const row = (o = {}) => ({
  id: "ibkr", provider: "ibkr", bank: null, country: null, name: "Interactive Brokers", logo: "interactive-brokers",
  kind: "automatic", state: "works", summary: "Works", detail: null, fix_steps: null, technical: null,
  last_update: null, consent_from: null, consent_until: null, left_out: [], accounts: null, actions: ["update", "manage", "turn_off"], missing: [],
  update_available_at: null, request_id: null, ...o,
});
const bank = (id, o = {}) => row({ id: `bank:${id}`, provider: "enablebanking", bank: id, name: id, actions: ["update", "renew", "manage", "turn_off"], ...o });

// ------------------------------------------------------------------ order
test("orderRows: attention first, then what is not set up, what works, what is off; stable inside", () => {
  const rows = [row({ id: "a", state: "off" }), row({ id: "b" }), row({ id: "c", state: "setup" }), row({ id: "d", state: "attention" }), row({ id: "e" }), row({ id: "f", state: "attention" })];
  assert.deepEqual(orderRows(rows).map((r) => r.id), ["d", "f", "c", "b", "e", "a"]);
  assert.equal(rows[0].id, "a", "the list given is not changed");
});

test("orderRows: the old connections stay under every bank, because their text says «listed above»", () => {
  const rows = [bank("one"), bank("two", { state: "off" }), row({ id: "bank:unassigned", provider: "enablebanking", state: "attention" }), row({ id: "ibkr" })];
  const ids = orderRows(rows).map((r) => r.id);
  assert.ok(ids.indexOf("bank:unassigned") > ids.indexOf("bank:one"));
  assert.ok(ids.indexOf("bank:unassigned") > ids.indexOf("bank:two"));
  assert.equal(ids.length, 4);
});

test("keepOrder: while a panel is open its row stays where it was; new rows go where they belong", () => {
  const before = [bank("a", { state: "attention" }), row({ id: "b" }), row({ id: "c" })].map((r) => r.id);
  const after = [row({ id: "new", state: "attention" }), row({ id: "c" }), row({ id: "b" }), bank("a")];
  assert.deepEqual(keepOrder(orderRows(after), before).map((r) => r.id), ["new", "bank:a", "b", "c"]);
  assert.deepEqual(keepOrder(orderRows([row({ id: "c" })]), before).map((r) => r.id), ["c"]);
});

// ------------------------------------------------------------------ actions
const names = (r, now = NOW) => buttonsOf(r, now).map((b) => b.action);
const filled = (r, now = NOW) => buttonsOf(r, now).filter((b) => b.primary).map((b) => b.action);

test("buttonsOf: a bank that needs a renewal has Renew filled, and Manage", () => {
  const r = bank("x", { state: "attention", actions: ["renew", "update", "manage", "turn_off"] });
  assert.deepEqual(names(r), ["renew", "update", "manage"]);
  assert.deepEqual(filled(r), ["renew"]);
});

test("buttonsOf: a row that works has no filled button; a bank can always be renewed, turning off is inside Manage", () => {
  assert.deepEqual(names(bank("x")), ["update", "renew", "manage"]);
  assert.deepEqual(filled(bank("x")), []);
});

test("buttonsOf: nothing is filled while the row asks about accounts left out", () => {
  const left_out = [{ id: 1, currency: "USD", balance: 1, date: "2026-12-01" }];
  assert.deepEqual(filled(bank("x", { state: "attention", left_out })), []);
});

test("buttonsOf: one filled button at most, for every state and set of actions", () => {
  const sets = [["renew", "update", "manage", "turn_off"], ["update", "turn_off"], ["turn_on"], ["turn_on", "connect", "manage"], ["connect", "manage", "turn_off"], ["upload", "manage", "turn_off"], ["manage", "turn_off"], []];
  for (const state of ["attention", "setup", "works", "off", "new_state"])
    for (const actions of sets) assert.ok(filled(row({ state, actions })).length <= 1);
});

test("buttonsOf: without Manage every action is on the row", () => {
  assert.deepEqual(names(row({ id: "bank:unassigned", actions: ["update", "turn_off"] })), ["update", "turn_off"]);
});

test("buttonsOf: setup leads to Manage or Connect", () => {
  assert.deepEqual(filled(row({ state: "setup", actions: ["manage", "turn_off"] })), ["manage"]);
  assert.deepEqual(filled(row({ state: "setup", actions: ["connect", "manage", "turn_off"] })), ["connect"]);
  assert.deepEqual(filled(row({ state: "setup", actions: ["upload", "manage", "turn_off"] })), ["upload"]);
});

test("buttonsOf: an update that cannot start now is never the filled one", () => {
  const late = { update_available_at: "2026-12-23T07:00:00+00:00", state: "attention" };
  assert.deepEqual(filled(bank("x", { ...late, actions: ["update", "renew", "manage", "turn_off"] })), ["renew"]);
  assert.deepEqual(filled(row({ ...late, actions: ["update", "manage", "turn_off"] })), []);
});

test("buttonsOf: an action this version does not know is not shown", () => {
  assert.deepEqual(names(row({ actions: ["dance", "update", "manage"] })), ["update", "manage"]);
});

test("canAddBank: only when no row of Enable Banking itself is there", () => {
  assert.equal(canAddBank([bank("x"), row()]), true);
  assert.equal(canAddBank([row({ id: "enablebanking", provider: "enablebanking" })]), false);
});

test("quotaTime: the time while it is in the future, else null", () => {
  assert.equal(quotaTime(row({ update_available_at: "2026-12-23T07:00:00+00:00" }), NOW), "2026-12-23T07:00:00+00:00");
  assert.equal(quotaTime(row({ update_available_at: "2026-12-22T11:59:00+00:00" }), NOW), null);
  assert.equal(quotaTime(row(), NOW), null);
});

// ------------------------------------------------------------------ dates
test("moment: day and time in the zone of the application, not of the test", () => {
  assert.deepEqual(moment("2026-12-22T07:02:00+00:00", "en", "Europe/Rome", NOW), { rel: "today", date: "Dec 22, 2026", time: "08:02" });
  assert.deepEqual(moment("2026-12-22T23:30:00+00:00", "it", "Europe/Rome", NOW), { rel: "tomorrow", date: "23/12/2026", time: "00:30" });
  assert.equal(moment("2026-12-22T23:30:00+00:00", "it", "UTC", NOW).rel, "today");
  assert.deepEqual(moment("2026-12-21", "it", "America/New_York", NOW), { rel: "yesterday", date: "21/12/2026", time: null });
  assert.equal(moment("2026-12-01", "en", "UTC", NOW).rel, null);
});

test("moment: nothing for a date that is not one, the browser's zone for a zone that is not one", () => {
  assert.equal(moment("soon", "en", "UTC", NOW), null);
  assert.equal(moment(null, "en", "UTC", NOW), null);
  assert.ok(moment("2026-12-22T07:02:00+00:00", "en", "Mars/Olympus", NOW));
  assert.ok(moment("2026-12-22T07:02:00+00:00", "en", null, NOW));
});

test("whenText: words in both languages", () => {
  assert.equal(whenText("2026-12-23T07:00:00+00:00", "en", "Europe/Rome", NOW), "tomorrow at 08:00");
  assert.equal(whenText("2026-12-23T07:00:00+00:00", "it", "Europe/Rome", NOW), "domani alle 08:00");
  assert.equal(whenText("2026-12-01", "en", "UTC", NOW), "on Dec 1, 2026");
  assert.equal(whenText("2026-12-01T10:05:00Z", "it", "UTC", NOW), "il 01/12/2026 alle 10:05");
});

// ------------------------------------------------------------------ the line of facts
test("factsOf: accounts and last update; the access has its own bar", () => {
  const r = bank("x", { accounts: 5, last_update: "2026-12-22T07:02:00+00:00", consent_until: "2027-03-24T12:00:00+00:00" });
  assert.equal(factsOf(r, "en", "Europe/Rome", NOW), "5 accounts · last update today at 08:02");
  assert.equal(factsOf(r, "it", "Europe/Rome", NOW), "5 conti · ultimo aggiornamento oggi alle 08:02");
});

test("factsOf: singular, only what is known, a statement is uploaded and not updated", () => {
  assert.equal(factsOf(row({ accounts: 1 }), "en", "UTC", NOW), "1 account");
  assert.equal(factsOf(row({ accounts: 1 }), "it", "UTC", NOW), "1 conto");
  assert.equal(factsOf(row(), "en", "UTC", NOW), "");
  assert.equal(factsOf(row({ kind: "manual", last_update: "2026-12-18" }), "it", "UTC", NOW), "Ultimo estratto caricato il 18/12/2026");
});

test("factsOf: an off row says nothing", () => {
  const r = bank("x", { state: "attention", accounts: 2, consent_until: "2026-12-25T12:00:00+00:00" });
  assert.equal(factsOf(r, "en", "UTC", NOW), "2 accounts");
  assert.equal(factsOf({ ...r, state: "off" }, "en", "UTC", NOW), "");
});

// ------------------------------------------------------------------ the access
const access = (from, until, o = {}) => accessOf(bank("x", { consent_from: from, consent_until: until, ...o }), "en", "UTC", NOW);

test("accessOf: how much has passed, the days left, the two dates", () => {
  assert.deepEqual(access("2026-12-12T12:00:00+00:00", "2027-01-21T12:00:00+00:00"), {
    used: 25, tone: "ok", text: "30 days left", from: "Dec 12, 2026", until: "Jan 21, 2027" });
  assert.equal(access("2026-12-12T12:00:00+00:00", "2026-12-23T18:00:00+00:00").text, "1 day left");
  assert.equal(accessOf(bank("x", { consent_from: "2026-12-12", consent_until: "2027-01-21" }), "it", "UTC", NOW).text, "restano 29 giorni");
});

test("accessOf: near the end, on the last day, after it", () => {
  assert.equal(access("2026-09-25T12:00:00Z", "2026-12-25T12:00:00Z").tone, "soon");
  assert.equal(access("2026-12-12T12:00:00Z", "2027-01-21T12:00:00Z", { state: "attention", actions: ["renew"] }).tone, "soon");
  assert.equal(access("2026-09-25T12:00:00Z", "2026-12-22T20:00:00Z").text, "ends within a day");
  const over = access("2026-09-25T12:00:00Z", "2026-12-20T12:00:00Z");
  assert.deepEqual([over.used, over.tone, over.text], [100, "over", "ended"]);
});

test("accessOf: no bar without both dates, or for a source that is off", () => {
  assert.equal(access(null, "2027-01-21T12:00:00Z"), null);
  assert.equal(access("2026-12-12T12:00:00Z", null), null);
  assert.equal(access("2027-02-01T12:00:00Z", "2027-01-21T12:00:00Z"), null);
  assert.equal(access("2026-12-12T12:00:00Z", "2027-01-21T12:00:00Z", { state: "off" }), null);
});

test("leftOutText: currency, last balance and its day", () => {
  assert.equal(leftOutText({ id: 1, currency: "USD", balance: 1234.5, date: "2026-12-01" }, "en"), "1,234.50 USD, last balance on Dec 1, 2026");
  assert.equal(leftOutText({ id: 1, currency: "EUR", balance: 0, date: "2026-12-01" }, "it"), "0,00 EUR, ultimo saldo del 01/12/2026");
  assert.equal(leftOutText({ id: 1, currency: null, balance: null, date: null }, "en"), "No balance stored");
});

// ------------------------------------------------------------------ the update
test("pollDelay: every 3 s, slower after two minutes", () => {
  assert.equal(pollDelay(0), 3000);
  assert.equal(pollDelay(119_000), 3000);
  assert.equal(pollDelay(120_000), 10_000);
});

test("isRunning: only queued and running go on", () => {
  assert.deepEqual(["queued", "running", "ok", "partial", "failed", "refused", undefined].map(isRunning), [true, true, false, false, false, false, false]);
});

test("outcomeOf: words for every end; what the job says goes in the technical details", () => {
  for (const lang of LANGS) {
    const say = (status, detail) => outcomeOf(status, detail, lang);
    assert.deepEqual(say("ok", null), { tone: "ok", text: t(lang, "update.ok") });
    assert.deepEqual(say("partial", "part of it"), { tone: "bad", text: t(lang, "update.partial") });
    assert.deepEqual(say("failed", "The run failed (exit code 1)."), { tone: "bad", text: t(lang, "update.failed"), technical: "The run failed (exit code 1)." });
    assert.deepEqual(say("refused", "Banks allow only a few."), { tone: "bad", text: "Banks allow only a few." });
    assert.deepEqual(say("refused", null), { tone: "bad", text: t(lang, "update.refused") });
    assert.equal(say("something", null).tone, "bad");
  }
});

// ------------------------------------------------------------------ errors
test("problemText: the message of control, else a text of ours, never a code", () => {
  assert.equal(problemText({ error: "over_quota", message: "Later." }, "en"), "Later.");
  assert.equal(problemText({ error: "timeout" }, "it"), t("it", "error.timeout"));
  assert.equal(problemText({ error: "unavailable" }, "en"), t("en", "error.unavailable"));
  assert.equal(problemText({ error: "zzz_9" }, "en"), t("en", "error.generic"));
  assert.equal(problemText(null, "it"), t("it", "error.generic"));
});

const root = (p) => new URL(`../../${p}`, import.meta.url);
test("every code of control has a message in both languages, without HTTP codes", (ctx) => {
  if (!existsSync(root("control/errors.py"))) return ctx.skip("control/ is not here");
  const codes = [...readFileSync(root("control/errors.py"), "utf8").matchAll(/"([a-z_]+)": \d{3}/g)].map((m) => m[1]);
  assert.ok(codes.length > 20);
  for (const lang of LANGS) {
    const texts = JSON.parse(readFileSync(root(`control/locales/${lang}.json`), "utf8"));
    for (const code of codes) {
      const message = texts[`control.error.${code}`];
      assert.ok(message, `${lang}: ${code}`);
      assert.equal(problemText({ error: code, message }, lang), message);
      assert.doesNotMatch(message, /\b[45]\d\d\b/);
    }
  }
});

test("the page's buttons have the names that the texts of control use", (ctx) => {
  if (!existsSync(root("control/locales/en.json"))) return ctx.skip("control/ is not here");
  for (const lang of LANGS) {
    const all = Object.values(JSON.parse(readFileSync(root(`control/locales/${lang}.json`), "utf8"))).join("\n");
    for (const action of ["renew", "update", "manage", "connect"]) assert.ok(all.includes(t(lang, `action.${action}`)), `${lang} ${action}`);
  }
});

// ------------------------------------------------------------------ files
test("fileProblem: a statement is a .csv of at most 512 KB", () => {
  assert.equal(fileProblem({ name: "a.csv", size: 10 }, "statement"), null);
  assert.equal(fileProblem({ name: "A.CSV", size: STATEMENT_MAX }, "statement"), null);
  assert.equal(fileProblem({ name: "a.pdf", size: 10 }, "statement"), "file.not_csv");
  assert.equal(fileProblem({ name: "a.csv", size: STATEMENT_MAX + 1 }, "statement"), "file.too_large");
  assert.equal(fileProblem({ name: "a.csv", size: 0 }, "statement"), "file.empty");
  assert.equal(fileProblem(null, "statement"), "file.choose");
});

test("fileProblem: a key has any name and at most 16 KB", () => {
  assert.equal(fileProblem({ name: "app-id.pem", size: 1700 }, "key"), null);
  assert.equal(fileProblem({ name: "key", size: KEY_MAX + 1 }, "key"), "file.too_large");
});

test("uploadText: how many were new, and the last movement", () => {
  const say = (o, lang) => uploadText({ rows: 9, new_rows: 9, last_movement: "2026-10-16", ...o }, lang);
  assert.equal(say({}, "en"), "9 new movements. The last one is of Oct 16, 2026.");
  assert.equal(say({ new_rows: 1 }, "en"), "1 new movement. The last one is of Oct 16, 2026.");
  assert.equal(say({ new_rows: 1 }, "it"), "1 movimento nuovo. L'ultimo è del 16/10/2026.");
  assert.equal(say({ new_rows: 0 }, "en"), "Nothing new: these movements were already stored. The last one is of Oct 16, 2026.");
  assert.equal(say({ last_movement: null }, "en"), "9 new movements.");
});

test("tn: singular and plural", () => {
  assert.equal(tn("en", "row.accounts", 1), "1 account");
  assert.equal(tn("it", "row.accounts", 3), "3 conti");
  assert.equal(tn("it", "row.accounts", 0), "0 conti");
});

// ------------------------------------------------------------------ manage
const setting = (key, o = {}) => ({ key, group: "provider:x", type: "str", label: key, help: "", set: true, secret: false, source: "env", env_only: false, allow_empty: false, error: null, value: "v", ...o });
test("sections: paths, limits and what is only in .env go under Advanced; on and off have their own button", () => {
  const { main, advanced } = sections([
    setting("ENABLEBANKING_APP_ID"),
    setting("ENABLEBANKING_PRIVATE_KEY_PATH", { type: "path", env_only: true }),
    setting("ENABLEBANKING_TX_HISTORY_DAYS", { type: "int" }),
    setting("ENABLEBANKING_REDIRECT_URL", { type: "url" }),
    setting("ENABLEBANKING_BANKS_OFF", { type: "list" }),
    setting("PROVIDER_ENABLEBANKING_ENABLED", { type: "bool" }),
    setting("IBKR_FLEX_TOKEN", { secret: true, value: undefined, masked: "…ab" }),
  ]);
  assert.deepEqual(main.map((s) => s.key), ["ENABLEBANKING_APP_ID", "IBKR_FLEX_TOKEN"]);
  assert.deepEqual(advanced.map((s) => s.key), ["ENABLEBANKING_PRIVATE_KEY_PATH", "ENABLEBANKING_TX_HISTORY_DAYS", "ENABLEBANKING_REDIRECT_URL"]);
});

test("changesOf: only what differs; a secret only when something was typed", () => {
  const list = [setting("A", { value: "1" }), setting("B", { value: "2" }), setting("S", { secret: true, value: undefined }), setting("R", { env_only: true, value: "x" })];
  assert.deepEqual(changesOf(list, { A: "1", B: "3", S: "", R: "y" }), { B: "3" });
  assert.deepEqual(changesOf(list, { S: "new-value" }), { S: "new-value" });
  assert.deepEqual(changesOf(list, {}), {});
});

test("emptied: a field left empty is removed when the setting may be absent, and only then", () => {
  const list = [setting("OPT", { optional: true, value: "x" }), setting("STD", { value: "14" }), setting("CRON", { optional: true, allow_empty: true }), setting("KEEP", { optional: true })];
  assert.deepEqual(emptied(list, { set: { OPT: "  ", STD: "", CRON: "", KEEP: "v" }, reset: ["Z"] }), {
    set: { STD: "", CRON: "", KEEP: "v" }, // the service says why STD cannot be empty
    remove: ["OPT"],
    reset: ["Z"],
  });
  assert.deepEqual(emptied(list, { remove: ["OPT"] }), { remove: ["OPT"] });
});

// ------------------------------------------------------------------ files and rules of the markup
test("the logos served by the page are those of brand/providers", () => {
  const dir = root("brand/providers");
  const svg = (d) => readdirSync(d).filter((f) => f.endsWith(".svg")).sort();
  const served = new URL("../public/providers", import.meta.url);
  assert.deepEqual(svg(served), svg(dir));
  for (const f of svg(dir)) assert.deepEqual(readFileSync(new URL(`${served}/${f}`)), readFileSync(new URL(`${dir}/${f}`)), f);
});

test("nothing typed on the page is logged or kept in the browser, and no system dialog is used", () => {
  const dir = new URL("../components/settings/", import.meta.url);
  for (const f of readdirSync(dir).filter((x) => !["SettingsShell.tsx"].includes(x))) {
    const s = readFileSync(new URL(f, dir), "utf8");
    for (const bad of ["console.", "localStorage", "sessionStorage", "document.cookie", "window.confirm", "alert(", "dangerouslySetInnerHTML"]) assert.ok(!s.includes(bad), `${f}: ${bad}`);
  }
});
