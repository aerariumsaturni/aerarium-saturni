// Logica di mappatura di CASSA/SPESE (lib/cassa.ts): cosa si disegna dalla risposta API.
import { test } from "node:test";
import assert from "node:assert/strict";

import {
  NON_CATEGORIZZATO,
  categoriaMovimento,
  deltaTesto,
  descrizioneMovimento,
  divideConti,
  freschezzaConti,
  importoMovimento,
  massimoTondo,
  pctTesto,
  polilinea,
  righeCategorie,
  soloNonCategorizzato,
  sopraRitmo,
  tacchineMesi,
  toneMovimento,
} from "../lib/cassa.ts";
import { makeUi } from "../lib/ui.ts";

const it = makeUi("it", "Europe/Zurich");
const en = makeUi("en", "Europe/Zurich");

const cat = (category, amount, avg, extra = {}) => ({
  category,
  amount,
  amount_fisse: 0,
  avg,
  delta_pct: avg ? (amount - avg) / avg : null,
  sopra_media: avg != null && amount > avg,
  ...extra,
});

test("categorie: scala comune, marcatore della media, colore sopra media", () => {
  const r = righeCategorie([cat("Spesa alimentare", 400, 200), cat("Svago", 50, 100), cat("Nuova", 30, null)], it);
  assert.equal(righeCategorie([cat("Spesa alimentare", 4, 2)], en)[0].label, "GROCERIES");
  assert.equal(r.length, 3);
  assert.equal(r[0].label, "SPESA ALIMENTARE");
  assert.equal(r[0].fill, 1); // 400 = massimo
  assert.equal(r[0].marker, 0.5);
  assert.equal(r[0].sopra, true);
  assert.equal(r[0].delta, "+100%");
  assert.equal(r[1].fill, 0.125);
  assert.equal(r[1].delta, "−50%");
  assert.equal(r[1].sopra, false);
  assert.equal(r[2].marker, null);
  assert.equal(r[2].delta, "-");
  assert.ok(r.every((x) => x.barra));
});

test("categorie AI ferme: una sola riga «Non categorizzato», niente ripartizione finta", () => {
  const cats = [cat(NON_CATEGORIZZATO, 812, 120), cat("Spesa alimentare", 0, 400), cat("Svago", 0, 90)];
  assert.equal(soloNonCategorizzato(cats), true);
  const r = righeCategorie(cats, it);
  assert.deepEqual(r.map((x) => x.category), [NON_CATEGORIZZATO]);
  assert.equal(r[0].barra, false);
  assert.equal(r[0].marker, null);
  assert.equal(r[0].delta, "-");
  // con almeno una categoria vera si torna alla vista normale
  assert.equal(soloNonCategorizzato([cat(NON_CATEGORIZZATO, 100, 50), cat("Svago", 10, 5)]), false);
  // mese vuoto: niente modalita' speciale, nessuna riga inventata
  assert.equal(soloNonCategorizzato([cat("Svago", 0, 20)]), false);
  assert.deepEqual(righeCategorie([], it), []);
});

test("testi di percentuale e delta", () => {
  assert.equal(deltaTesto(0.444), "+44%");
  assert.equal(deltaTesto(-0.06), "−6%");
  assert.equal(deltaTesto(0.001), "0%");
  assert.equal(deltaTesto(null), "-");
  assert.equal(pctTesto(0.38), "38%");
  assert.equal(pctTesto(null), "-");
});

test("ritmo delle variabili: sopra la media allo stesso giorno", () => {
  assert.equal(sopraRitmo({ amount: 811, avg_to_day: 690 }), true);
  assert.equal(sopraRitmo({ amount: 600, avg_to_day: 690 }), false);
  assert.equal(sopraRitmo({ amount: 600, avg_to_day: null }), false);
});

test("movimenti: etichetta, descrizione, colore, importo", () => {
  assert.equal(categoriaMovimento({ bucket: "spending", category: "Ristoranti e bar" }, it), "RISTORANTI E BAR");
  assert.equal(categoriaMovimento({ bucket: "spending", category: "Ristoranti e bar" }, en), "EATING OUT");
  assert.equal(categoriaMovimento({ bucket: "invested", category: NON_CATEGORIZZATO }, it), "INVESTIMENTO");
  assert.equal(categoriaMovimento({ bucket: "internal", category: NON_CATEGORIZZATO }, it), "GIROCONTO");
  assert.equal(categoriaMovimento({ bucket: "internal", category: NON_CATEGORIZZATO }, en), "TRANSFER");
  assert.equal(descrizioneMovimento({ counterparty: " Example Grocer ", description: "x", category_tech: null }, it), "Example Grocer");
  assert.equal(descrizioneMovimento({ counterparty: null, description: "To EUR MB:3f2a-11", category_tech: "EXCHANGE" }, it), "Cambio valuta");
  assert.equal(descrizioneMovimento({ counterparty: null, description: "To EUR MB:3f2a-11", category_tech: "EXCHANGE" }, en), "Currency exchange");
  assert.equal(descrizioneMovimento({ counterparty: null, description: null, category_tech: null }, it), "Movimento");
  assert.equal(toneMovimento({ bucket: "income" }), "text-pos-text");
  assert.equal(toneMovimento({ bucket: "invested" }), "text-text2");
  assert.equal(toneMovimento({ bucket: "spending" }), "text-text");
  assert.equal(importoMovimento({ amount: -50, amount_value: -48.35, currency: "EUR" }, en.f), "−48.35");
  assert.equal(importoMovimento({ amount: -50, amount_value: -48.35, currency: "EUR" }, it.f), "−48,35");
  assert.equal(importoMovimento({ amount: -50, amount_value: null, currency: "GBP" }, en.f), "GBP −50.00");
});

test("polilinea: scala, interruzione ai giorni futuri", () => {
  assert.equal(polilinea([0, 50, 100], 200, 100, 0, 100), "0,100 100,50 200,0");
  assert.equal(polilinea([0, 10, null, null], 300, 100, 0, 10), "0,100 100,0");
  assert.equal(polilinea([], 10, 10, 0, 1), "");
});

test("assi: massimo tondo ed etichette compatte", () => {
  assert.equal(massimoTondo(2150), 2500);
  assert.equal(massimoTondo(811), 1000);
  assert.equal(massimoTondo(0), 1);
  assert.equal(en.f.axisSmall(2200), "2.2k");
  assert.equal(en.f.axisSmall(2000), "2k");
  assert.equal(en.f.axisSmall(850), "850");
});

test("tacche dei mesi sulla serie 90 giorni", () => {
  const t = tacchineMesi(["2026-07-13", "2026-07-31", "2026-08-01", "2026-09-01", "2026-10-11"], it.f);
  assert.deepEqual(t.map((x) => x.label), ["LUG", "AGO", "SET"]);
  assert.deepEqual(tacchineMesi(["2026-07-13", "2026-08-01"], en.f).map((x) => x.label), ["JUL", "AUG"]);
  assert.equal(t[1].x, 0.5);
});

test("conti: freschezza = dato piu' recente, conti a zero raccolti", () => {
  assert.equal(freschezzaConti([{ updated: "2026-09-01" }, { updated: "2026-10-10" }, { updated: null }]), "2026-10-10");
  assert.equal(freschezzaConti([]), null);
  const { attivi, zero } = divideConti([{ balance: 10 }, { balance: 0 }, { balance: -5 }, { balance: 0.001 }]);
  assert.equal(attivi.length, 2);
  assert.equal(zero.length, 2);
});

// --- freschezza per fonte -----------------
import { descrizionePuntinoConto, statoConto, tonoPuntinoConto } from "../lib/cassa.ts";

test("conto manuale: etichetta «manuale · GG.MM», puntino neutro entro 35 giorni", () => {
  const c = { updated: "2026-10-11", manual: true, stale: false };
  assert.equal(statoConto(c, it), "manuale · 11/10");
  assert.equal(statoConto(c, en), "manual · Oct 11");
  assert.equal(tonoPuntinoConto(c), "neutro");
  assert.match(descrizionePuntinoConto(c, it), /manuale/i);
});

test("conto manuale oltre 35 giorni: puntino attn, etichetta sempre «manuale»", () => {
  const c = { updated: "2026-08-01", manual: true, stale: true };
  assert.equal(statoConto(c, it), "manuale · 01/08");
  assert.equal(tonoPuntinoConto(c), "attn");
  assert.match(descrizionePuntinoConto(c, it), /35 giorni/);
  assert.match(descrizionePuntinoConto(c, en), /35 days/);
});

test("conto automatico: 48 h invariate (verde / lilla), nessuna etichetta manuale", () => {
  assert.equal(statoConto({ updated: "2026-10-10", stale: false }, it), "aggiornato 10/10");
  assert.equal(statoConto({ updated: "2026-10-10", stale: false }, en), "updated Oct 10");
  assert.equal(tonoPuntinoConto({ stale: false }), "pos");
  assert.equal(tonoPuntinoConto({ stale: true, manual: false }), "attn");
  assert.equal(descrizionePuntinoConto({ stale: true }, it), "Dati del conto più vecchi di 48 ore");
  assert.equal(statoConto({ updated: null, manual: false }, it), "mai aggiornato");
  assert.equal(statoConto({ updated: null, manual: true }, it), "manuale · mai importato");
  assert.equal(statoConto({ updated: null, manual: true }, en), "manual · never imported");
});
