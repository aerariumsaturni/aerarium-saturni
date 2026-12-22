// Genera i loghi di Aerarium Saturni in brand/logo/*.svg e brand/tokens.css (da eseguire dalla radice del repo).
//
//   node brand/build.mjs
//
// Segni (mark*.svg): marchioSvg() di web/lib/marchio.ts. Wordmark e lockup: i
// contorni dei glifi stanno in brand/wordmark-paths.json (già committato), quindi
// la build normale non usa rete né font. Per rigenerare i contorni da Cinzel Bold
// (OFL, Google Fonts) fuori dal repo, in una cartella temporanea:
//
//   T=$(mktemp -d) && (cd "$T" && npm init -y >/dev/null && npm i opentype.js) && \
//   curl -sL -o "$T/Cinzel.ttf" 'https://github.com/google/fonts/raw/main/ofl/cinzel/Cinzel%5Bwght%5D.ttf' && \
//   python3 -m fontTools varLib.instancer "$T/Cinzel.ttf" wght=700 -o "$T/CinzelBold.ttf" && \
//   OPENTYPE_DIR="$T" CINZEL_BOLD_TTF="$T/CinzelBold.ttf" node brand/build.mjs
//
// (Cinzel[wght].ttf è variabile: l'istanza statica wght=700 la ricava fontTools.)
// Con OPENTYPE_DIR e CINZEL_BOLD_TTF impostati la build riscrive prima il JSON dei contorni.
//
// PNG (favicon-{16,32,180,512}.png e social-preview.png): passo a parte, solo con --raster.
// Servono Google Chrome (il percorso in web/tests/mock/screenshot.mjs) e la rete (il motto
// dell'anteprima usa IBM Plex Sans da Google Fonts). Senza --raster la build non usa né l'uno
// né l'altra, e i PNG già committati restano com'erano. Comando, dalla radice del repo:
//
//   node brand/build.mjs --raster
//
// Il 16 px usa il segno a 4 colonne, da 32 px in su quello a 8 (la regola di BRAND.md).
// favicon.svg è il segno a 4 colonne, come web/app/icon.svg.

import { mkdirSync, readFileSync, writeFileSync, existsSync, rmSync } from "node:fs";
import { createRequire } from "node:module";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

import { avviaChrome, client } from "../web/tests/mock/screenshot.mjs";
import { marchioGruppo, marchioSvg } from "../web/lib/marchio.ts";

const QUI = dirname(fileURLToPath(import.meta.url));
const LOGO = join(QUI, "logo");
const TEMA_CSS = join(QUI, "..", "web", "app", "theme.css");
const PATHS_JSON = join(QUI, "wordmark-paths.json");
const ICONA = join(QUI, "..", "web", "app", "icon.svg");
const FAVICON = join(QUI, "favicon");

export const INCHIOSTRO = "#221E19";
export const AVORIO = "#E9E4DA";
export const TRAVERTINO = "#F2EDE3";
export const VARIANTI = [
  ["light", INCHIOSTRO],
  ["dark", AVORIO],
];

const GRIGIO_SVG = (viewBox, w, h, corpo) =>
  `<svg xmlns="http://www.w3.org/2000/svg" viewBox="${viewBox}" width="${w}" height="${h}">${corpo}</svg>\n`;

// ---- contorni del wordmark (solo con font e opentype.js disponibili) ----
async function generaContorni() {
  const require = createRequire(join(process.env.OPENTYPE_DIR, "package.json"));
  const opentype = require("opentype.js");
  const font = opentype.parse(
    readFileSync(process.env.CINZEL_BOLD_TTF).buffer.slice(0),
  );
  const riga = (testo, size, tracking) => {
    let x = 0;
    const path = new opentype.Path();
    for (const ch of testo) {
      const g = font.charToGlyph(ch);
      const p = g.getPath(x, 0, size);
      path.extend(p);
      x += (g.advanceWidth * size) / font.unitsPerEm + tracking;
    }
    return path;
  };
  const SIZE1 = 100;
  const r1 = riga("AERARIVM", SIZE1, SIZE1 * 0.12);
  const b1 = r1.getBoundingBox();
  const W = b1.x2 - b1.x1;
  // Seconda riga più piccola, con spaziatura tale da avere la stessa larghezza.
  const SIZE2 = SIZE1 * 0.56;
  const nat = riga("SATVRNI", SIZE2, 0).getBoundingBox();
  const tracking2 = (W - (nat.x2 - nat.x1)) / ("SATVRNI".length - 1);
  const r2 = riga("SATVRNI", SIZE2, tracking2);
  const b2 = r2.getBoundingBox();
  const GAP = SIZE1 * 0.22;
  // Normalizza: riga 1 con il bordo alto a y=0, riga 2 sotto, entrambe da x=0.
  const sposta = (path, dx, dy) => {
    for (const c of path.commands) {
      for (const k of ["x", "x1", "x2"]) if (k in c) c[k] += dx;
      for (const k of ["y", "y1", "y2"]) if (k in c) c[k] += dy;
    }
    return path;
  };
  sposta(r1, -b1.x1, -b1.y1);
  const h1 = b1.y2 - b1.y1;
  sposta(r2, -b2.x1, h1 + GAP - b2.y1);
  const H = h1 + GAP + (b2.y2 - b2.y1);
  const out = {
    font: "Cinzel Bold (wght 700), SIL OFL",
    w: +W.toFixed(2),
    h: +H.toFixed(2),
    righe: [r1.toPathData(2), r2.toPathData(2)],
  };
  writeFileSync(PATHS_JSON, JSON.stringify(out, null, 1) + "\n");
}

function leggiContorni() {
  return JSON.parse(readFileSync(PATHS_JSON, "utf8"));
}

// ---- file SVG ----
function scrivi(nome, contenuto) {
  writeFileSync(join(LOGO, nome), contenuto);
}

function scriviSegni() {
  scrivi("mark.svg", marchioSvg(8, "currentColor"));
  scrivi("mark-small.svg", marchioSvg(4, "currentColor"));
  for (const [v, c] of VARIANTI) {
    scrivi(`mark-${v}.svg`, marchioSvg(8, c));
    scrivi(`mark-small-${v}.svg`, marchioSvg(4, c));
  }
}

const gruppoWordmark = (wm, colore, dx = 0, dy = 0, scala = 1) =>
  `<g fill="${colore}" transform="translate(${dx} ${dy}) scale(${scala})">` +
  wm.righe.map((d) => `<path d="${d}"/>`).join("") +
  `</g>`;

function scriviWordmark(wm) {
  const vb = `0 0 ${wm.w} ${wm.h}`;
  scrivi("wordmark.svg", GRIGIO_SVG(vb, wm.w, wm.h, gruppoWordmark(wm, "currentColor")));
  for (const [v, c] of VARIANTI) {
    scrivi(`wordmark-${v}.svg`, GRIGIO_SVG(vb, wm.w, wm.h, gruppoWordmark(wm, c)));
  }
}

function scriviLockup(wm) {
  // Segno 64x64, poi il wordmark alto 44, centrato in verticale, a 16 di distanza.
  const hWm = 44;
  const s = hWm / wm.h;
  const W = 64 + 16 + wm.w * s;
  const corpo = (c) =>
    marchioGruppo(8, c) + gruppoWordmark(wm, c, 80, (64 - hWm) / 2, +s.toFixed(5));
  const vb = `0 0 ${+W.toFixed(2)} 64`;
  scrivi("lockup.svg", GRIGIO_SVG(vb, +W.toFixed(2), 64, corpo("currentColor")));
  for (const [v, c] of VARIANTI) {
    scrivi(`lockup-${v}.svg`, GRIGIO_SVG(vb, +W.toFixed(2), 64, corpo(c)));
  }
}

// Icona del sito (favicon di Next): segno a 4 colonne, inchiostro su travertino.
function scriviIcona() {
  writeFileSync(ICONA, marchioSvg(4, INCHIOSTRO, TRAVERTINO) + "");
  mkdirSync(FAVICON, { recursive: true });
  writeFileSync(join(FAVICON, "favicon.svg"), marchioSvg(4, INCHIOSTRO, TRAVERTINO));
}

// ---- PNG (solo con --raster) ----
const MOTTO = "The treasury of your accounts, kept by you.";

const paginaSocial = () => {
  const lockup = readFileSync(join(LOGO, "lockup-light.svg"), "utf8").replace(
    /width="[\d.]+" height="64"/,
    'width="620" height="auto"',
  );
  return `<!doctype html><meta charset="utf-8">
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=IBM+Plex+Sans:wght@400&display=swap">
<style>
  html,body{margin:0;width:1280px;height:640px;background:${TRAVERTINO};overflow:hidden}
  .l{position:absolute;left:96px;top:236px;width:620px}
  .l svg{width:620px;height:auto;display:block}
  p{margin:36px 0 0;font:400 30px/1.3 "IBM Plex Sans",sans-serif;color:${INCHIOSTRO}}
  .t{position:absolute;left:812px;top:120px;width:372px;height:372px}
</style>
<div class="l">${lockup}<p>${MOTTO}</p></div>
<div class="t">${marchioSvg(8, INCHIOSTRO).replace('width="64" height="64"', 'width="372" height="372"')}</div>`;
};

const paginaFavicon = (n) =>
  `<!doctype html><style>html,body{margin:0;width:${n}px;height:${n}px;overflow:hidden}svg{display:block;width:${n}px;height:${n}px}</style>` +
  marchioSvg(n < 32 ? 4 : 8, INCHIOSTRO, TRAVERTINO);

async function rasterizza() {
  const { proc, ws } = await avviaChrome();
  const c = client(ws);
  await c.send("Page.enable");
  await c.send("Runtime.enable");
  const foto = async (html, w, h, file) => {
    const f = join(QUI, "raster.tmp.html");
    writeFileSync(f, html);
    await c.send("Emulation.setDeviceMetricsOverride", { width: w, height: h, deviceScaleFactor: 1, mobile: false });
    await c.send("Page.navigate", { url: "file://" + f });
    await new Promise((r) => setTimeout(r, 800));
    await c.send("Runtime.evaluate", { expression: "document.fonts.ready", awaitPromise: true });
    const img = await c.send("Page.captureScreenshot", {
      format: "png",
      clip: { x: 0, y: 0, width: w, height: h, scale: 1 },
    });
    writeFileSync(file, Buffer.from(img.data, "base64"));
  };
  try {
    for (const n of [16, 32, 180, 512]) await foto(paginaFavicon(n), n, n, join(FAVICON, `favicon-${n}.png`));
    await foto(paginaSocial(), 1280, 640, join(QUI, "social-preview.png"));
  } finally {
    c.close();
    proc.kill();
    rmSync(join(QUI, "raster.tmp.html"), { force: true });
  }
}

// ---- tokens.css: copia dei due blocchi tema di web/app/theme.css ----
function scriviTokens() {
  const css = readFileSync(TEMA_CSS, "utf8");
  const da = css.indexOf("/* LIGHT");
  if (da < 0) throw new Error("web/app/theme.css: blocco «/* LIGHT» non trovato");
  const intestazione =
    "/* Generato da brand/build.mjs: copia dei blocchi tema di web/app/theme.css.\n" +
    " * Non modificare a mano; web/tests/brand.test.mjs verifica che coincidano. */\n\n";
  writeFileSync(join(QUI, "tokens.css"), intestazione + css.slice(da));
}

async function main() {
  mkdirSync(LOGO, { recursive: true });
  if (process.env.OPENTYPE_DIR && process.env.CINZEL_BOLD_TTF) await generaContorni();
  if (!existsSync(PATHS_JSON)) throw new Error("brand/wordmark-paths.json mancante: vedi l'intestazione");
  const wm = leggiContorni();
  scriviSegni();
  scriviWordmark(wm);
  scriviLockup(wm);
  scriviIcona();
  scriviTokens();
  if (process.argv.includes("--raster")) await rasterizza();
}

await main();
