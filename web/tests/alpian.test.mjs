// Upload estratto Alpian: inoltro SOLO in POST sul percorso dell'estratto,
// token passato solo se presente, errori con `messaggio` per la notifica.
import { test } from "node:test";
import assert from "node:assert/strict";
import { MAX_BYTES_ESTRATTO, costruisciInoltroAlpian, rispostaErrore } from "../lib/alpian.ts";

test("inoltro: POST sul solo percorso dell'estratto, corpo grezzo, token come header", () => {
  const dati = new TextEncoder().encode("Currency,...").buffer;
  const { url, init } = costruisciInoltroAlpian("http://api:8000", dati, "t0k");
  assert.equal(url, "http://api:8000/api/alpian/estratto");
  assert.equal(init.method, "POST");
  assert.equal(init.body, dati);
  assert.deepEqual(init.headers, { "content-type": "text/csv", "x-vault-token": "t0k" });
});

test("inoltro: senza token nessun header inventato (l'API risponde 401)", () => {
  const { init } = costruisciInoltroAlpian("http://api:8000", new ArrayBuffer(0), null);
  assert.equal("x-vault-token" in init.headers, false);
});

test("errori del proxy con la stessa forma dell'API", () => {
  assert.deepEqual(rispostaErrore("x"), { messaggio: "x", detail: "x" });
  assert.equal(MAX_BYTES_ESTRATTO, 512 * 1024);
});
