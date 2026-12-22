// The dashboard speaks the language of APP_LANGUAGE (stream C): catalogs complete in both
// languages, every key used exists, no Italian text left in the code, numbers and dates that
// follow the language, and the rule that picks the language.
import { fileURLToPath } from "node:url";
import { test } from "node:test";
import assert from "node:assert/strict";
import { readdirSync, readFileSync, statSync } from "node:fs";
import { basename, join, relative } from "node:path";

import { chooseLang } from "../lib/lang.ts";
import { fmt } from "../lib/format.ts";
import { categoryLabel, CATEGORY_KEYS } from "../lib/categorie.ts";
import { tn } from "../lib/i18n.ts";
import { makeUi } from "../lib/ui.ts";

const root = fileURLToPath(new URL("..", import.meta.url));
const load = (l) => JSON.parse(readFileSync(join(root, `messages/dashboard.${l}.json`), "utf8"));
const en = load("en");
const it = load("it");
const holes = (s) => [...s.matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort();

// ---------------------------------------------------------------------------- catalogs

test("dashboard catalogs: same keys, same placeholders, no empty text", () => {
  assert.ok(Object.keys(en).length > 100, "the dashboard catalog is filled");
  assert.deepEqual(Object.keys(it).sort(), Object.keys(en).sort());
  for (const k of Object.keys(en)) {
    assert.deepEqual(holes(it[k]), holes(en[k]), k);
    for (const [name, cat] of [["en", en], ["it", it]]) {
      assert.equal(typeof cat[k], "string", `${name}:${k}`);
      assert.ok(cat[k].length > 0, `${name}:${k} is empty`);
      assert.equal(cat[k], cat[k].trim(), `${name}:${k} has outer space`);
      assert.doesNotMatch(cat[k], /\p{Extended_Pictographic}/u, `${name}:${k} has an emoji`);
    }
  }
});

test("dashboard catalogs: English is not Italian and the other way round", () => {
  const same = Object.keys(en).filter((k) => en[k] === it[k] && /[a-z]{4}/i.test(en[k]));
  // a few words are the same in both ("NAV", "ISIN", "Base"): never more than a handful
  assert.ok(same.length <= 25, `same in both: ${same.join(", ")}`);
});

test("the plural pairs are complete: key and key_one, in both languages", () => {
  for (const cat of [en, it]) {
    for (const k of Object.keys(cat)) {
      if (k.endsWith("_one")) assert.ok(k.slice(0, -4) in cat, `${k} has no plural form`);
    }
  }
  assert.equal(tn("en", "cassa.accounts", 1), "1 account");
  assert.equal(tn("en", "cassa.accounts", 3), "3 accounts");
  assert.equal(tn("it", "cassa.accounts", 1), "1 conto");
  assert.equal(tn("it", "cassa.accounts", 0), "0 conti");
});

// ---------------------------------------------------------------------------- keys used

function sources(dir, skip = []) {
  return readdirSync(dir).flatMap((n) => {
    const p = join(dir, n);
    if (skip.includes(n)) return [];
    return statSync(p).isDirectory() ? sources(p, skip) : /\.tsx?$/.test(n) ? [p] : [];
  });
}
// The settings area belongs to another stream: its code and its lib files are not scanned here.
const SETTINGS_LIB = new Set(["control.ts", "connectors.ts", "approval.ts", "settingsAccess.ts", "manage.ts", "alpian.ts", "when.ts", "i18n.ts", "jobs.ts", "ai.ts", "alerts.ts", "schedule.ts", "remote.ts"]);
function dashboardFiles() {
  return [
    ...sources(join(root, "components"), ["settings"]),
    ...sources(join(root, "app"), ["settings"]),
    ...sources(join(root, "lib")).filter((f) => !SETTINGS_LIB.has(basename(f))),
  ];
}

test("every key used by the dashboard code is in the catalog, in both languages", () => {
  const exact = new Set();
  const prefixes = new Set();
  const files = dashboardFiles();
  assert.ok(files.length > 20);
  for (const f of files) {
    const src = readFileSync(f, "utf8");
    // t("key"), t(lang, "key"), ui.t("key"), tn(...), tk("key") (a key kept in a table)
    for (const m of src.matchAll(/\b(?:tn?|tk)\(\s*(?:[A-Za-z_.]+\s*,\s*)?["']([a-z][\w.]*)["']/g)) exact.add(m[1]);
    for (const m of src.matchAll(/`([a-z][a-z0-9_]*(?:\.[a-z0-9_]+)*\.)\$\{/g)) prefixes.add(m[1]);
  }
  assert.ok(exact.size > 80, `the scan finds the keys (${exact.size})`);
  for (const k of exact) {
    assert.ok(k in en, `missing in en: ${k}`);
    assert.ok(k in it, `missing in it: ${k}`);
  }
  for (const p of prefixes) assert.ok(Object.keys(en).some((k) => k.startsWith(p)), `no key under ${p}`);
});

test("no key sits in the catalog without being used", () => {
  const exact = new Set();
  const prefixes = new Set();
  for (const f of dashboardFiles()) {
    const src = readFileSync(f, "utf8");
    for (const m of src.matchAll(/\b(?:tn?|tk)\(\s*(?:[A-Za-z_.]+\s*,\s*)?["']([a-z][\w.]*)["']/g)) exact.add(m[1]);
    for (const m of src.matchAll(/`([a-z][a-z0-9_]*(?:\.[a-z0-9_]+)*\.)\$\{/g)) prefixes.add(m[1]);
  }
  const orphans = Object.keys(en).filter((k) => {
    const base = k.endsWith("_one") ? k.slice(0, -4) : k;
    return !exact.has(base) && ![...prefixes].some((p) => k.startsWith(p));
  });
  assert.deepEqual(orphans, []);
});

// ---------------------------------------------------------------------------- Italian left in code

// Words that are Italian and not English; a string with two of them, or an accented vowel
// typical of Italian, is Italian text.
const ITALIAN = /\b(?:il|lo|la|le|gli|di|del|della|che|non|per|sono|è|conti|conto|spese|spesa|mese|mesi|nel|nella|sul|sulla|dei|delle|tuoi|tuo|ai|alla|dal|dalla|una|un|più|vecchi|dati|aggiornato|nessun|nessuna|movimenti|movimento|saldo|categoria|ricarica|chiudi|salva|annulla|cerca|valuta|impostazioni|passa|torna|cambia)\b/gi;
const ACCENT = /[àèéìòù]/i;
const STRING = /"(?:[^"\\\n]|\\.)*"|'(?:[^'\\\n]|\\.)*'|`(?:[^`\\]|\\.)*`/g;
const JSX_TEXT = />([^<>{}=\n][^<>{}=]*)</g;

function stripComments(src) {
  return src.replace(/\/\*[\s\S]*?\*\//g, "").replace(/(^|[^:"'`\\])\/\/[^\n]*/g, "$1");
}
function italianLiterals(src) {
  const code = stripComments(src);
  const found = [];
  for (const lit of [...(code.match(STRING) ?? []), ...[...code.matchAll(JSX_TEXT)].map((m) => m[1])]) {
    if (/^(?:["'`])?[\w./:@#-]+(?:["'`])?$/.test(lit) && !ACCENT.test(lit)) continue; // identifiers, paths, classes
    if (/^["'`]?(?:\$\{[\w.]+\})?\/[\w/${}]/.test(lit)) continue; // URL paths: they stay as they are
    const hits = lit.match(ITALIAN) ?? [];
    if (hits.length >= 2 || ACCENT.test(lit) || (hits.length === 1 && /\s/.test(lit.trim()) && lit.length < 40 && /^["'`]?[A-Za-zÀ-ù ]+["'`]?$/.test(lit))) found.push(lit.trim());
  }
  return found;
}

// File -> substrings that may stay Italian, with the reason.
const ALLOW = {
  // The stored category names are Italian keys of the database: they are mapped for display only.
  "lib/categorie.ts": ["Spesa alimentare", "Ristoranti e bar", "Trasporti", "Abbonamenti e digitale", "Salute e benessere", "Casa e utenze", "Commissioni bancarie", "Trasferimenti e giroconti", "Contanti", "Assicurazioni", "Donazioni", "Non categorizzato"],
  // The API's own Italian wording of old notes is still recognised to be cleaned (internal ids).
  "lib/format.ts": ["stesso default di", "vedi"],
};

test("no Italian text left in components, app and lib outside the catalogs", () => {
  const left = [];
  for (const f of dashboardFiles()) {
    const rel = relative(root, f).replaceAll("\\", "/");
    const allowed = ALLOW[rel] ?? [];
    for (const lit of italianLiterals(readFileSync(f, "utf8"))) {
      if (allowed.some((a) => lit.includes(a))) continue;
      left.push(`${rel}: ${lit.slice(0, 80)}`);
    }
  }
  assert.deepEqual(left, []);
});

test("the Italian detector sees Italian and ignores English", () => {
  assert.equal(italianLiterals(`const a = "nessun movimento nel mese";`).length, 1);
  assert.equal(italianLiterals(`const a = <p>Liquidità totale</p>;`).length, 1);
  assert.equal(italianLiterals(`const a = "no transactions this month";`).length, 0);
  assert.equal(italianLiterals(`const a = "flex items-center gap-2 text-[12px]";`).length, 0);
});

// ---------------------------------------------------------------------------- the language rule

test("chooseLang: the settings through the API, then the remembered one, then the browser, then English", () => {
  assert.equal(chooseLang("it", "en", "en-US"), "it");
  assert.equal(chooseLang("en", "it", "it-IT"), "en");
  assert.equal(chooseLang(null, "it", "en-US"), "it"); // the API is down: the cookie
  assert.equal(chooseLang(undefined, undefined, "it-IT,it;q=0.9"), "it"); // nothing remembered: the browser
  assert.equal(chooseLang(undefined, undefined, undefined), "en");
  assert.equal(chooseLang("de", "fr", "pt-BR"), "en"); // none of ours
  assert.equal(chooseLang("IT-ch", undefined, undefined), "it");
});

// ---------------------------------------------------------------------------- numbers, dates

test("numbers follow the language", () => {
  const e = fmt("en", "Europe/Zurich");
  const i = fmt("it", "Europe/Zurich");
  assert.equal(e.num(124905.1), "124,905.10");
  assert.equal(i.num(124905.1), "124.905,10");
  assert.equal(e.num(1234.5), "1,234.50");
  assert.equal(i.num(1234.5), "1.234,50"); // four digits are grouped too
  assert.equal(e.num(-1500), "−1,500.00");
  assert.equal(i.num(-1500), "−1.500,00");
  assert.equal(e.num(-0.004), "0.00");
  assert.equal(e.num(Number.NaN), "-");
  assert.equal(e.num(12.3456, 4), "12.3456");
  assert.equal(i.num(12.3456, 4), "12,3456");
  assert.equal(e.numSigned(1295), "+1,295.00");
  assert.equal(i.numSigned(-420), "−420,00");
  assert.equal(e.numSigned(0), "0.00");
});

test("percentages and compact axes follow the language", () => {
  const e = fmt("en", "UTC");
  const i = fmt("it", "UTC");
  assert.equal(e.pct(8.123), "+8.12%");
  assert.equal(i.pct(8.123), "+8,12%");
  assert.equal(e.pct(-0.5, 1), "−0.5%");
  assert.equal(i.pct(12.5, 1, false), "12,5%");
  assert.equal(e.pct(0.001), "0.00%");
  assert.equal(e.axis(48250), "48k");
  assert.equal(e.axis(1250000), "1.3M");
  assert.equal(i.axis(1250000), "1,3M");
  assert.equal(e.axis(-850), "−850");
  assert.equal(e.axisSmall(2200), "2.2k");
  assert.equal(i.axisSmall(2200), "2,2k");
  assert.equal(e.axisSmall(850), "850");
});

test("dates and months follow the language, and the time zone is the application's", () => {
  const e = fmt("en", "Europe/Zurich");
  const i = fmt("it", "Europe/Zurich");
  assert.equal(e.date("2026-10-09"), "Oct 9");
  assert.equal(i.date("2026-10-09"), "09/10");
  // an instant is written in the zone: 00:01 UTC on 10 Oct is 02:01 in Zurich (summer time)
  assert.equal(e.dateTime("2026-10-10T00:01:00Z"), "Oct 10, 02:01");
  assert.equal(i.dateTime("2026-10-10T00:01:00Z"), "10/10 02:01");
  assert.equal(fmt("en", "UTC").dateTime("2026-10-10T00:01:00Z"), "Oct 10, 00:01");
  assert.equal(e.dateTime("2026-10-09"), "Oct 9"); // a day alone has no zone
  assert.equal(e.dateFull("2026-10-09"), "Oct 9, 2026");
  assert.equal(i.dateFull("2026-10-09"), "09/10/2026");
  assert.equal(e.monthTitle("2026-10"), "OCTOBER 2026");
  assert.equal(i.monthTitle("2026-10"), "OTTOBRE 2026");
  assert.equal(e.monthName("2026-03"), "MARCH");
  assert.equal(i.monthName("2026-03"), "MARZO");
  assert.equal(e.monthShort("2026-12"), "DEC");
  assert.equal(i.monthShort("2026-12"), "DIC");
  assert.equal(e.monthAbbr(0), "Jan");
  assert.equal(i.monthAbbr(0), "gen");
  assert.equal(e.date("not a date"), "not a date");
  // a month as a word inside a sentence: capital in English, small in Italian
  assert.equal(e.monthWord("2026-12"), "December");
  assert.equal(i.monthWord("2026-12"), "dicembre");
});

test("the month in a sentence: 'A MARZO' / 'AD APRILE' (as before) and 'IN OCTOBER'", () => {
  const i = makeUi("it");
  const e = makeUi("en");
  assert.equal(i.t("cassa.spent_in", { when: i.inMonth("MARZO") }), "SPESO A MARZO");
  assert.equal(i.t("cassa.spent_in", { when: i.inMonth("OTTOBRE") }), "SPESO AD OTTOBRE");
  assert.equal(i.t("cassa.spent_in", { when: i.inMonth("APRILE") }), "SPESO AD APRILE");
  assert.equal(i.t("cassa.spent_in", { when: i.inMonth("AGOSTO") }), "SPESO AD AGOSTO");
  assert.equal(e.t("cassa.spent_in", { when: e.inMonth("OCTOBER") }), "SPENT IN OCTOBER");
  assert.equal(e.t("cassa.spent_in", { when: e.inMonth("APRIL") }), "SPENT IN APRIL");
});

// ---------------------------------------------------------------------------- categories

test("stored category names are Italian keys, shown in the language in use", () => {
  assert.equal(categoryLabel("it", "Spesa alimentare"), "Spesa alimentare");
  assert.equal(categoryLabel("en", "Spesa alimentare"), "Groceries");
  assert.equal(categoryLabel("en", "Non categorizzato"), "Uncategorized");
  assert.equal(categoryLabel("it", "Non categorizzato"), "Non categorizzato");
  assert.equal(categoryLabel("en", "Una categoria nuova"), "Una categoria nuova"); // unknown: as stored
  for (const stored of CATEGORY_KEYS) {
    assert.notEqual(categoryLabel("en", stored), "", stored);
    assert.equal(categoryLabel("it", stored), stored, stored);
  }
});

test("the API and the dashboard name the categories the same way in English", () => {
  const api = JSON.parse(readFileSync(join(root, "..", "api/locales/en.json"), "utf8"));
  const names = Object.keys(en).filter((k) => k.startsWith("cat."));
  assert.ok(names.length >= 18, "every category has an English name");
  for (const k of names) assert.equal(api[k], en[k], `api/locales/en.json ${k}`);
});

test("wording: words an English reader knows, no host named, accents in place", () => {
  for (const [k, v] of Object.entries(en)) assert.doesNotMatch(v, /\bincidence\b|\bincid\.|\boperations?\b|\bops\b/i, k);
  for (const cat of [en, it]) for (const [k, v] of Object.entries(cat)) assert.doesNotMatch(v, /\bPi\b/, k);
  assert.equal(it["chat.key.liquidita"], "LIQUIDITÀ");
});

test("the page of a category names it in the language in use when it has no spending", () => {
  const page = readFileSync(join(root, "app/spese/page.tsx"), "utf8");
  assert.match(page, /no_spending_for", \{ category: ui\.category\(categoria\) \}/);
});
