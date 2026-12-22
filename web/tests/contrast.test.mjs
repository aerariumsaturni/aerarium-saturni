// Contrasto WCAG 2.x dei token dei temi.
// Legge app/theme.css (unica fonte dei colori) e verifica, per ognuno dei due
// temi, ogni coppia primo piano / sfondo che la UI usa davvero:
//   - TESTO: >= 4.5:1 (WCAG 1.4.3, AA testo normale);
//   - INDICATORI non testuali (barre, puntini, linee dei grafici, sottolineatura
//     del tab attivo, focus, glifi decorativi «/» e «>»): >= 3:1 (WCAG 1.4.11).
// Eseguire con: node --test tests/  (o npm test).
import { test } from "node:test";
import assert from "node:assert/strict";
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, dirname, relative } from "node:path";
import { fileURLToPath } from "node:url";
import { leggiTemi, contrasto, deltaE } from "./helpers/tema.mjs";

const WEB = join(dirname(fileURLToPath(import.meta.url)), "..");
const THEME_CSS = join(WEB, "app", "theme.css");

// --- lettura dei token ------------------------------------------------------
// --- coppie usate dalla UI --------------------------------------------------
const SFONDI_TESTO = ["bg", "bar", "surface2", "btn", "input", "console", "tab-on", "tab-off"];
const TESTO = [
  ...["text", "text2", "strong"].flatMap((f) => SFONDI_TESTO.map((b) => [f, b])),
  ["value", "bg"],
  ["value", "surface2"],
  ...["bg", "bar", "surface2", "console"].map((b) => ["attn-text", b]),
  ...["pos-text", "neg-text"].flatMap((f) => ["bg", "bar", "surface2"].map((b) => [f, b])),
  ["hdr-fg", "hdr-bg"],
];
const INDICATORI = [
  ...["bg", "bar", "surface2", "input", "console", "tab-on"].map((b) => ["accent", b]),
  ...["bg", "bar", "surface2", "track", "console"].map((b) => ["attn", b]),
  ...["bg", "bar", "surface2", "track"].map((b) => ["pos", b]),
  ...["bg", "bar", "surface2"].map((b) => ["neg", b]),
  ...["bg", "bar", "surface2", "track", "console"].map((b) => ["series1", b]),
  ["series2", "bg"],
  ["series2", "surface2"],
  ["marker", "track"],
];

const temi = leggiTemi(readFileSync(THEME_CSS, "utf8"));

test("theme.css definisce i due temi con gli stessi token", () => {
  assert.deepEqual(Object.keys(temi).sort(), ["dark", "light"]);
  const chiavi = Object.keys(temi.light).sort();
  assert.ok(chiavi.length >= 24, `troppo pochi token: ${chiavi.length}`);
  assert.deepEqual(Object.keys(temi.dark).sort(), chiavi, "dark");
});

test("valori dei temi = spec Aerarium Saturni (campione)", () => {
  // Valori di riferimento della palette del marchio.
  assert.equal(temi.light.bg, "#f2ede3");
  assert.equal(temi.light.text, "#221e19");
  assert.equal(temi.light.accent, "#a63a2b");
  assert.equal(temi.dark.bg, "#16181c");
  assert.equal(temi.dark.text, "#e9e4da");
  assert.equal(temi.dark.accent, "#c08a4a");
});

// Guadagni e perdite non devono leggersi come l'accento (rosso pompeiano / bronzo):
// CIE76 DeltaE (Lab, D65) tra --accent e --neg, --neg-text, --pos, --pos-text sopra 25.
// DeltaE ~ 2.3 e' la differenza appena percepibile; sotto ~20 due rossi si scambiano a
// colpo d'occhio, da 25 in su sono colori distinti. Percettivo, non RGB: pesa la
// luminosita' oltre alla tinta.
const SOGLIA_DELTA_E = 25;
test("accent and neg are distinct", () => {
  for (const [nome, t] of Object.entries(temi)) {
    for (const k of ["neg", "neg-text", "pos", "pos-text"]) {
      const d = deltaE(t.accent, t[k]);
      assert.ok(d >= SOGLIA_DELTA_E, `${nome}: DeltaE accent/${k} = ${d.toFixed(1)}`);
    }
  }
});

test("series1 non si legge come una perdita (light: DeltaE >= 25 contro neg e neg-text)", () => {
  for (const k of ["neg", "neg-text"]) {
    const d = deltaE(temi.light.series1, temi.light[k]);
    assert.ok(d >= SOGLIA_DELTA_E, `light: DeltaE series1/${k} = ${d.toFixed(1)}`);
  }
});

for (const [nome, t] of Object.entries(temi)) {
  test(`${nome}: ogni testo >= 4.5:1 sul suo sfondo`, () => {
    const sotto = TESTO.map(([f, b]) => [f, b, contrasto(t[f], t[b])])
      .filter(([, , c]) => !(c >= 4.5))
      .map(([f, b, c]) => `${f} su ${b}: ${c.toFixed(2)}`);
    assert.deepEqual(sotto, []);
  });
  test(`${nome}: ogni indicatore non testuale >= 3:1`, () => {
    const sotto = INDICATORI.map(([f, b]) => [f, b, contrasto(t[f], t[b])])
      .filter(([, , c]) => !(c >= 3))
      .map(([f, b, c]) => `${f} su ${b}: ${c.toFixed(2)}`);
    assert.deepEqual(sotto, []);
  });
}

// --- nessun colore esadecimale fuori da theme.css ---------------------------
// I colori si cambiano in UN posto: un #rrggbb in un componente sfuggirebbe ai
// temi e a questo controllo di contrasto. Si scansionano i sorgenti di app/,
// components/ e lib/ (gli asset statici come app/icon.svg non sono codice UI).
function sorgenti(dir) {
  const out = [];
  for (const n of readdirSync(dir)) {
    const p = join(dir, n);
    if (statSync(p).isDirectory()) out.push(...sorgenti(p));
    else if (/\.(tsx?|css|mjs|js)$/.test(n)) out.push(p);
  }
  return out;
}

test("nessun esadecimale nei componenti, nelle pagine e in lib (fuori da theme.css)", () => {
  const trovati = [];
  for (const d of ["app", "components", "lib"]) {
    for (const f of sorgenti(join(WEB, d))) {
      if (f === THEME_CSS) continue;
      const righe = readFileSync(f, "utf8").split("\n");
      righe.forEach((r, i) => {
        if (/#[0-9a-fA-F]{3}(?:[0-9a-fA-F]{3}(?:[0-9a-fA-F]{2})?)?\b/.test(r)) {
          trovati.push(`${relative(WEB, f)}:${i + 1}`);
        }
      });
    }
  }
  assert.deepEqual(trovati, []);
});

// --- accent NON e' un colore di testo -----------------------------------------
// `accent` regge solo come indicatore (>= 3:1; 3:1 su bg): ogni elemento con
// `text-accent` dev'essere un glifo decorativo con aria-hidden="true". Per il testo
// informativo in teal si usa `text-value` (>= 4.5:1, controllato sopra).
test("text-accent solo su glifi decorativi (aria-hidden)", () => {
  const abusi = [];
  for (const d of ["app", "components"]) {
    for (const f of sorgenti(join(WEB, d))) {
      if (!f.endsWith(".tsx")) continue;
      const src = readFileSync(f, "utf8");
      for (const m of src.matchAll(/<[a-zA-Z][^<>]*?\btext-accent\b[^<>]*?>/g)) {
        if (!/aria-hidden="true"/.test(m[0])) {
          const riga = src.slice(0, m.index).split("\n").length;
          abusi.push(`${relative(WEB, f)}:${riga}`);
        }
      }
    }
  }
  assert.deepEqual(abusi, []);
});

test("accent come testo: la regola resta (solo glifi aria-hidden), value regge il testo", () => {
  // Con la palette Aerarium Saturni l'accento puo' superare 4.5:1; la regola resta
  // comunque: il testo informativo usa `value`, `text-accent` solo su glifi decorativi
  // (verificato dal test precedente). Qui: ogni tema ha `value` >= 4.5:1.
  for (const [nome, t] of Object.entries(temi)) {
    assert.ok(contrasto(t.value, t.bg) >= 4.5 && contrasto(t.value, t.surface2) >= 4.5, `value in ${nome}`);
  }
});
