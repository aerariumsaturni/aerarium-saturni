// Test della formattazione. Eseguire con: node --test tests/
// Node >= 22.18 importa i .ts togliendo i tipi (nessuna dipendenza in piu').
// Lanciato anche da pytest (api/tests/test_web_format.py) per stare nella suite.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import { join, dirname } from "node:path";
import { fileURLToPath } from "node:url";

import { cleanDescription, fmt, parseAmount } from "../lib/format.ts";
import { makeUi } from "../lib/ui.ts";

const en = fmt("en", "Europe/Zurich");
const it = fmt("it", "Europe/Zurich");

test("descrizioni grezze ripulite dai riferimenti tecnici", () => {
  assert.equal(cleanDescription("To EUR MB:3f2a-11"), "");
  assert.equal(cleanDescription("Exchanged to EUR MB:ab12"), "");
  assert.equal(cleanDescription("Example  Grocer"), "Example Grocer");
});

// Rete anti-regressione: un solo formato numerico. Nessun componente
// formatta da se' con il locale it-IT o con toFixed sulle percentuali a schermo.
test("nessun formato numerico fuori da lib/format.ts", () => {
  const radice = join(dirname(fileURLToPath(import.meta.url)), "..");
  const violazioni = [];
  const giro = (d) => {
    for (const n of readdirSync(join(radice, d), { withFileTypes: true })) {
      const rel = join(d, n.name);
      if (n.isDirectory()) giro(rel);
      else if (/\.tsx$/.test(n.name)) {
        const src = readFileSync(join(radice, rel), "utf8");
        if (/it-IT|toLocaleString\(/.test(src)) violazioni.push(rel);
      }
    }
  };
  giro("components");
  giro("app");
  assert.deepEqual(violazioni, []);
  assert.equal(en.num(1234.5), "1,234.50");
});

test("percentages and compact axes in the format of the language", () => {
  assert.equal(en.pct(8.123), "+8.12%");
  assert.equal(it.pct(8.123), "+8,12%");
  assert.equal(en.pct(-0.5, 1), "−0.5%");
  assert.equal(en.pct(0.001), "0.00%");
  assert.equal(en.pct(12.5, 1, false), "12.5%");
  assert.equal(en.axis(48250), "48k");
  assert.equal(en.axis(1250000), "1.3M");
  assert.equal(it.axis(1250000), "1,3M");
  assert.equal(en.axis(-850), "−850");
});

test("API notes: no internal ids, numbers and dates in the language, no long dashes", () => {
  assert.equal(
    it.note("Rendimenti costanti: le traiettorie arrivano col Monte Carlo (T2.6)."),
    "Rendimenti costanti: le traiettorie arrivano col Monte Carlo.",
  );
  assert.equal(
    en.note("Constant returns: the paths come with the Monte Carlo (T2.6)."),
    "Constant returns: the paths come with the Monte Carlo.",
  );
  assert.equal(
    it.note("Rendimento 5% (media geometrica; default = scenario «base» della card FIRE, ADR-017)."),
    "Rendimento 5% (media geometrica; default = scenario «base» della card FIRE).",
  );
  assert.equal(it.note("W(0) = 48920.65 CHF al 2026-11-06."), "W(0) = 48.920,65 CHF al 06/11/2026.");
  assert.equal(en.note("W(0) = 48920.65 CHF on 2026-11-06."), "W(0) = 48,920.65 CHF on Nov 6, 2026.");
  assert.equal(it.note("Numero FIRE = 1000.00 € (stesso default di T2.5); ok"), "Numero FIRE = 1.000,00 EUR; ok");
  assert.equal(en.note("FIRE number = 1000.00 € (same default as T2.5); ok"), "FIRE number = 1,000.00 EUR; ok");
  assert.equal(it.note("rendimento atteso 5.0% REALE"), "rendimento atteso 5,0% REALE");
  assert.equal(it.note("campione corto — code sottostimate (p10–p90)"), "campione corto: code sottostimate (p10-p90)");
  for (const s of ["ADR-017", "T2.6", "T2.5b"]) assert.ok(!en.note(`x ${s} y`).includes(s));
});

import { etichettaChiave, valoreChat } from "../lib/chatFormat.ts";

test("chat result: readable keys, values in the format of the language", () => {
  const e = makeUi("en");
  const i = makeUi("it");
  assert.equal(etichettaChiave("importo_totale"), "IMPORTO TOTALE");
  assert.equal(etichettaChiave("categoriaAi"), "CATEGORIA AI");
  assert.equal(etichettaChiave("totale_spese_eur", i), "TOTALE SPESE EUR");
  assert.equal(etichettaChiave("totale_spese_eur", e), "TOTAL SPENDING (EUR)");
  assert.equal(etichettaChiave("some_new_key", e), "SOME NEW KEY");
  assert.equal(valoreChat(812.35, e), "812.35");
  assert.equal(valoreChat(812.35, i), "812,35");
  assert.equal(valoreChat(12500, e), "12,500");
  assert.equal(valoreChat(12500, i), "12.500");
  assert.equal(valoreChat(2026, e), "2026");
  assert.equal(valoreChat(null, e), "-");
  assert.equal(valoreChat(true, i), "sì");
  assert.equal(valoreChat(true, e), "yes");
  assert.equal(valoreChat("2026-10-09", i), "09/10/2026");
  assert.equal(valoreChat("2026-10-09", e), "Oct 9, 2026");
  assert.equal(valoreChat("Spesa alimentare", e), "Groceries");
  assert.equal(valoreChat("Spesa alimentare", i), "Spesa alimentare");
});

test("typed amounts: the separators of the language, and nothing guessed", () => {
  const cases = {
    en: {
      ok: { "40,000": 40000, "1,234,567.89": 1234567.89, "1,234.5": 1234.5, "40000": 40000, "12.5": 12.5,
        "40 000": 40000, "40\u202f000": 40000, "1'234.50": 1234.5, "1’234": 1234, "0": 0, " 300 ": 300, "-48": -48, "−48": -48 },
      no: ["40.000", "1.234,50", "1.234.567", "12,5", "1,23", "40,00", "0,500", "1234,567", "1,234'567", "1.2.3", "12 34", ",5", "5.", "abc", "1e5", "40k", "--4"],
    },
    it: {
      ok: { "40.000": 40000, "1.234.567,89": 1234567.89, "1.234,5": 1234.5, "40000": 40000, "12,5": 12.5,
        "40 000": 40000, "1'234,50": 1234.5, "0": 0 },
      no: ["40,000", "1,234.50", "1,234,567", "12.5", "1.23", "40.00", "0.500", "1234.567", "1.234'567", "1,2,3", "12 34", ".5", "5,", "abc"],
    },
  };
  for (const [lang, { ok, no }] of Object.entries(cases)) {
    for (const [text, n] of Object.entries(ok)) assert.equal(parseAmount(text, lang), n, `${lang}: ${text}`);
    for (const text of no) assert.equal(parseAmount(text, lang), undefined, `${lang}: ${text}`);
    assert.equal(parseAmount("  ", lang), null);
    // what the dashboard writes, it reads back
    const f = fmt(lang);
    for (const n of [0, 12.5, 40000, 1234567.89]) assert.equal(parseAmount(f.num(n), lang), n);
  }
});
