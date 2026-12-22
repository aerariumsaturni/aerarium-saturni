// Correzione della categoria: tassonomia allineata all'API, validazione del
// corpo, inoltro SOLO in POST sul percorso della categoria, aggiornamento ottimistico.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync, existsSync, readdirSync } from "node:fs";
import { join, dirname, sep } from "node:path";
import { fileURLToPath } from "node:url";
import {
  CATEGORIE,
  applicaCorrezione,
  costruisciInoltro,
  erroreDaStatus,
  etichettaFonte,
  validaCorpo,
  validaId,
} from "../lib/correzione.ts";
import { makeUi } from "../lib/ui.ts";

const it = makeUi("it");
const en = makeUi("en");

const WEB = join(dirname(fileURLToPath(import.meta.url)), "..");

test("tassonomia = analytics/categorie.CATEGORIE (stesso ordine)", (t) => {
  const py = join(WEB, "..", "analytics", "categorie.py");
  if (!existsSync(py)) return t.skip("analytics/ non presente");
  const src = readFileSync(py, "utf8");
  const blocco = src.slice(src.indexOf("CATEGORIE: tuple"), src.indexOf(")\n", src.indexOf("CATEGORIE: tuple")));
  const voci = [...blocco.matchAll(/^\s+"([^"]+)",/gm)].map((m) => m[1]);
  assert.deepEqual([...CATEGORIE], voci);
  assert.ok(CATEGORIE.includes("Affitto") && CATEGORIE.includes("Assicurazioni"));
});

test("corpo: solo categoria + crea_regola, categoria della tassonomia", () => {
  assert.deepEqual(validaCorpo({ categoria: "Affitto" }), { ok: true, corpo: { categoria: "Affitto", crea_regola: false } });
  assert.deepEqual(validaCorpo({ categoria: "Affitto", crea_regola: true }).corpo, { categoria: "Affitto", crea_regola: true });
  assert.equal(validaCorpo({ categoria: "Inventata" }).ok, false);
  assert.equal(validaCorpo({ categoria: "affitto" }).ok, false);
  assert.equal(validaCorpo({ categoria: "Affitto", amount: 0 }).errore, "fields_not_allowed");
  assert.deepEqual(validaCorpo({ categoria: "Affitto", amount: 0 }).campi, ["amount"]);
  assert.equal(validaCorpo({ categoria: "Affitto", crea_regola: "si" }).ok, false);
  for (const x of [null, [], "Affitto", 3]) assert.equal(validaCorpo(x).ok, false);
});

test("id: solo cifre", () => {
  assert.equal(validaId("123"), 123);
  for (const s of ["", "12a", "../summary", "1?x=2", "-1"]) assert.equal(validaId(s), null, s);
});

test("inoltro: POST sul solo percorso della categoria, valuta in query", () => {
  const { url, init } = costruisciInoltro("http://api:8000", 42, { categoria: "Affitto", crea_regola: true }, "CHF");
  assert.equal(url, "http://api:8000/api/movimenti/42/categoria?ccy=CHF");
  assert.equal(init.method, "POST");
  assert.deepEqual(JSON.parse(init.body), { categoria: "Affitto", crea_regola: true });
  assert.equal(costruisciInoltro("http://a", 1, { categoria: "Altro", crea_regola: false }, null).url, "http://a/api/movimenti/1/categoria");
});

test("nessun altro route handler del proxy esporta metodi di scrittura", () => {
  const scrittura = [];
  const giro = (d) => {
    for (const n of readdirSync(d, { withFileTypes: true })) {
      const p = join(d, n.name);
      if (n.isDirectory()) giro(p);
      else if (n.name === "route.ts" && /export async function (POST|PUT|PATCH|DELETE)\b/.test(readFileSync(p, "utf8")))
        scrittura.push(p.slice(WEB.length + 1).split(sep).join("/"));
    }
  };
  giro(join(WEB, "app", "api"));
  // L'upload dell'estratto Alpian e' una route di scrittura: ogni nuova route di scrittura passa da qui.
  // Il proxy verso il servizio impostazioni (control) scrive per costruzione: allow-list,
  // Origin e sessione li controlla control; le regole sono in lib/control.ts (tests/control.test.mjs).
  assert.deepEqual(scrittura.sort(), [
    "app/api/alpian/estratto/route.ts",
    "app/api/chat/route.ts",
    "app/api/control/[...path]/route.ts",
    "app/api/movimenti/[id]/categoria/route.ts",
  ]);
});

test("fonte ed errori leggibili, aggiornamento ottimistico", () => {
  assert.equal(etichettaFonte("manuale", it), "MANUALE");
  assert.equal(etichettaFonte("regola", it), "REGOLA");
  assert.equal(etichettaFonte("ai", it), "AI");
  assert.equal(etichettaFonte(null, it), "NESSUNA");
  assert.equal(etichettaFonte("manuale", en), "MANUAL");
  assert.equal(erroreDaStatus(404, undefined, it), "movimento non trovato");
  assert.equal(erroreDaStatus(404, undefined, en), "transaction not found");
  assert.equal(erroreDaStatus(400, "movimento senza controparte", it), "movimento senza controparte");
  assert.equal(erroreDaStatus(502, undefined, it), "API non raggiungibile");
  assert.equal(erroreDaStatus(500, undefined, en), "error 500");
  const m = [{ id: 1, category: "Non categorizzato", category_source: null }, { id: 2, category: "Svago", category_source: "ai" }];
  const out = applicaCorrezione(m, { 1: { category: "Affitto", category_source: "manuale" } });
  assert.equal(out[0].category, "Affitto");
  assert.equal(out[0].category_source, "manuale");
  assert.equal(out[1], m[1]);
});
