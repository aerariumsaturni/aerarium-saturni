// Marchio (Aerarium Saturni): geometria e SVG generati da brand/build.mjs.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";

import { leggiTemi } from "./helpers/tema.mjs";
import { COLONNE_4, COLONNE_8, marchioSvg } from "../lib/marchio.ts";

const LOGO = join(import.meta.dirname, "..", "..", "brand", "logo");

const colonne = (rr) => rr.filter((r) => r.h > r.w);
const trave = (rr) => rr.reduce((a, r) => (r.w > a.w ? r : a), rr[0]);

function rettDa(svg) {
  return [...svg.matchAll(/<rect\b([^>]*)\/>/g)]
    .map((m) => {
      const a = Object.fromEntries(
        [...m[1].matchAll(/(\w+)="([^"]*)"/g)].map((x) => [x[1], x[2]]),
      );
      return { x: +a.x, y: +a.y, w: +a.width, h: +a.height };
    })
    .filter((r) => !(r.w === 64 && r.h === 64));
}

test("COLONNE_8 has 8 columns, COLONNE_4 has 4", () => {
  assert.equal(colonne(COLONNE_8).length, 8);
  assert.equal(colonne(COLONNE_4).length, 4);
});

test("no pediment: nothing above the entablature", () => {
  for (const rr of [COLONNE_8, COLONNE_4]) {
    const t = trave(rr);
    assert.ok(t.w >= 0.85 * 64, `entablature too narrow: ${t.w}`);
    assert.ok(t.h <= 10, `entablature too tall: ${t.h}`);
    for (const r of rr) assert.ok(r.y >= t.y, `rect above entablature: ${JSON.stringify(r)}`);
  }
});

test("4-column mark keeps gaps of at least 1 px at 16 px", () => {
  const c = colonne(COLONNE_4).sort((a, b) => a.x - b.x);
  for (let i = 1; i < c.length; i++) {
    assert.ok((c[i].x - (c[i - 1].x + c[i - 1].w)) * (16 / 64) >= 1);
  }
});

test("marchioSvg: standalone, optional background rect", () => {
  const s = marchioSvg(8, "#123456");
  assert.match(s, /^<svg [^>]*xmlns="http:\/\/www\.w3\.org\/2000\/svg"/);
  assert.equal(rettDa(s).length, COLONNE_8.length);
  assert.ok(!/width="64" height="64" fill/.test(s.replace(/<svg[^>]*>/, "")));
  const b = marchioSvg(4, "#123456", "#abcdef");
  assert.match(b, /<rect x="0" y="0" width="64" height="64" fill="#abcdef"\/>/);
});

test("brand SVGs match the geometry", () => {
  const files = readdirSync(LOGO).filter((f) => /^mark(-small)?(-light|-dark)?\.svg$/.test(f));
  assert.equal(files.length, 6);
  for (const f of files) {
    const atteso = f.startsWith("mark-small") ? COLONNE_4 : COLONNE_8;
    assert.deepEqual(rettDa(readFileSync(join(LOGO, f), "utf8")), atteso, f);
  }
});

test("brand SVGs carry no <text> and no font reference", () => {
  const files = readdirSync(LOGO).filter((f) => f.endsWith(".svg"));
  assert.equal(files.length, 12);
  for (const f of files) {
    const s = readFileSync(join(LOGO, f), "utf8");
    assert.ok(!s.includes("<text") && !s.includes("font-family"), f);
  }
});

test("brand/tokens.css equals the theme blocks of web/app/theme.css", () => {
  const radice = join(import.meta.dirname, "..", "..");
  const tema = leggiTemi(readFileSync(join(radice, "web", "app", "theme.css"), "utf8"));
  const copia = leggiTemi(readFileSync(join(radice, "brand", "tokens.css"), "utf8"));
  assert.deepEqual(Object.keys(copia).sort(), ["dark", "light"]);
  assert.deepEqual(copia, tema);
});

// ---- Marchio nel cruscotto ----
test("app/icon.svg is the 4-column mark", () => {
  const svg = readFileSync(join(import.meta.dirname, "..", "app", "icon.svg"), "utf8");
  const trovati = rettDa(svg);
  assert.equal(trovati.length, COLONNE_4.length);
  for (const r of COLONNE_4) {
    assert.ok(trovati.some((t) => t.x === r.x && t.y === r.y && t.w === r.w && t.h === r.h), JSON.stringify(r));
  }
});

// ---- Favicon, anteprima social, guida di marca ----
const MARCA = join(import.meta.dirname, "..", "..", "brand");
const TAGLINE = {
  "BRAND.md": "The treasury of your accounts, kept by you.",
  "BRAND.it.md": "Il tesoro dei tuoi conti, custodito da te.",
};
const DESCRIZIONE = "Self-hosted dashboard for your net worth across banks, brokers and manual accounts.";
const dimPng = (f) => {
  const b = readFileSync(f);
  assert.equal(b.subarray(1, 4).toString(), "PNG", f);
  return { w: b.readUInt32BE(16), h: b.readUInt32BE(20) };
};

test("favicon PNGs exist and their width/height match the file name", () => {
  const dir = join(MARCA, "favicon");
  const png = readdirSync(dir).filter((f) => f.endsWith(".png")).sort();
  assert.deepEqual(png, ["favicon-16.png", "favicon-180.png", "favicon-32.png", "favicon-512.png"].sort());
  for (const f of png) {
    const n = +f.match(/favicon-(\d+)\.png/)[1];
    assert.deepEqual(dimPng(join(dir, f)), { w: n, h: n }, f);
  }
  assert.match(readFileSync(join(dir, "favicon.svg"), "utf8"), /^<svg /);
});

test("social-preview.png is 1280x640", () => {
  assert.deepEqual(dimPng(join(MARCA, "social-preview.png")), { w: 1280, h: 640 });
});

test("BRAND.md and BRAND.it.md mirror each other", () => {
  const testo = {};
  for (const f of Object.keys(TAGLINE)) testo[f] = readFileSync(join(MARCA, f), "utf8");
  const sez = (t) => (t.match(/^## /gm) ?? []).length;
  assert.ok(sez(testo["BRAND.md"]) >= 8);
  assert.equal(sez(testo["BRAND.md"]), sez(testo["BRAND.it.md"]));
  for (const [f, t] of Object.entries(TAGLINE)) {
    assert.ok(testo[f].includes(t), `${f}: tagline`);
    assert.ok(testo[f].includes(DESCRIZIONE), `${f}: GitHub description`);
    assert.ok(!/revolutionize|seamless|30 apps|rivoluziona/i.test(testo[f]), `${f}: banned words`);
  }
});
