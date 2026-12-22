// Helpers of the UI v3 shell: months, preferences. Numbers and dates: dashboard-i18n.test.mjs.
// Eseguire con: npm test
import { test } from "node:test";
import assert from "node:assert/strict";

import { fmt } from "../lib/format.ts";
import {
  giorniNelMese,
  meseCorrente,
  normMese,
  oggiCH,
  spostaMese,
} from "../lib/mese.ts";
import {
  etichettaInterruttore,
  LARGHEZZA_MIN_DESK,
  layoutAmmesso,
  layoutDopoClic,
  layoutIniziale,
  normLayout,
  normTema,
  scriptAntiFlash,
  temaSuccessivo,
} from "../lib/preferenze.ts";

test("numbers and dates are written in the zone and language of the application", () => {
  const f = fmt("it", "Europe/Zurich");
  assert.equal(f.num(124905.1), "124.905,10");
  assert.equal(f.date("2026-10-09"), "09/10");
  // 00:01 UTC on 10.10 is 02:01 in Zurich (summer time)
  assert.equal(f.dateTime("2026-10-10T00:01:00Z"), "10/10 02:01");
  // 23:30 UTC on 31.12 is 00:30 on 01.01 in Zurich (winter time)
  assert.equal(f.date("2026-12-31T23:30:00Z"), "01/01");
  assert.equal(f.dateTime("2026-10-09"), "09/10");
});

test("mesi: validazione, spostamento, giorni", () => {
  assert.equal(normMese("2026-10"), "2026-10");
  for (const x of ["2026-13", "2026-1", "x", "", null, undefined, "2026-10-01"]) {
    assert.equal(normMese(x), null, String(x));
  }
  assert.equal(spostaMese("2026-01", -1), "2025-12");
  assert.equal(spostaMese("2026-12", 1), "2027-01");
  assert.equal(spostaMese("2026-10", -13), "2025-09");
  assert.equal(giorniNelMese("2026-02"), 28);
  assert.equal(giorniNelMese("2028-02"), 29);
  assert.equal(giorniNelMese("2026-10"), 31);
  // 23:30 UTC on 31.10 is already November in Zurich
  const t = new Date("2026-10-31T23:30:00Z");
  assert.equal(oggiCH(t, "Europe/Zurich"), "2026-11-01");
  assert.equal(meseCorrente(t, "Europe/Zurich"), "2026-11");
  assert.equal(meseCorrente(t), "2026-10"); // no zone: UTC, the default of APP_TIMEZONE
});

test("preferenze: tema e layout normalizzati, default sicuri", () => {
  assert.equal(normTema("dark"), "dark");
  assert.equal(normTema("rosa"), "light");
  assert.equal(normTema("classic"), "light");
  assert.equal(normTema(null), "light");
  assert.equal(temaSuccessivo("light"), "dark");
  assert.equal(temaSuccessivo("dark"), "light");
  assert.equal(normLayout("desk"), "desk");
  assert.equal(normLayout("mob"), "mob");
  assert.equal(normLayout("tablet"), "auto");
});

test("interruttore DESK/MOB: forza l'altro layout, torna ad auto se coincide", () => {
  // schermo largo (auto = desk): dal desk si forza mob, dal mob si torna ad auto
  assert.equal(layoutDopoClic("desk", true), "mob");
  assert.equal(layoutDopoClic("mob", true), "auto");
  // schermo stretto (auto = mob): dal mob si forza desk, dal desk si torna ad auto
  assert.equal(layoutDopoClic("mob", false), "desk");
  assert.equal(layoutDopoClic("desk", false), "auto");
});

// Casi condivisi fra la funzione pura e lo script anti-flash (stessa regola, due copie:
// lo script e' una stringa inline nel <head>, quindi il test ne verifica la parita').
// [salvato, ?layout=, larghezza] -> [data-layout, cosa resta in localStorage]
const CASI_LAYOUT = [
  [null, null, 390, "auto", null],
  ["mob", null, 390, "mob", "mob"],
  // A1: desk forzato su un telefono NON si applica e la forzatura si cancella
  ["desk", null, 390, "auto", null],
  ["desk", null, 599, "auto", null],
  ["desk", null, 600, "desk", "desk"],
  ["desk", null, 1440, "desk", "desk"],
  ["tablet", null, 1440, "auto", "tablet"], // valore ignoto: non si tocca, vale auto
  // uscita via URL: ?layout=auto azzera la preferenza salvata
  ["desk", "auto", 1440, "auto", null],
  ["mob", "auto", 1440, "auto", null],
  [null, "mob", 1440, "mob", "mob"],
  [null, "desk", 1440, "desk", "desk"],
  [null, "desk", 390, "auto", null], // anche dall'URL: niente desk sotto 600 px
  ["mob", "x", 1440, "mob", "mob"], // parametro non valido: ignorato
];

test("A1: desk mai sotto 600 px, ?layout=auto azzera la preferenza", () => {
  assert.equal(LARGHEZZA_MIN_DESK, 600);
  assert.equal(layoutAmmesso("desk", 390), "auto");
  assert.equal(layoutAmmesso("desk", 600), "desk");
  assert.equal(layoutAmmesso("mob", 390), "mob");
  assert.equal(layoutAmmesso("auto", 390), "auto");
  assert.equal(layoutAmmesso("desk", 0), "desk"); // larghezza ignota: nessun blocco
  for (const [salvato, url, w, atteso, resta] of CASI_LAYOUT) {
    const r = layoutIniziale(salvato, url, w);
    const tag = JSON.stringify([salvato, url, w]);
    assert.equal(r.layout, atteso, tag);
    // memorizza: null = non toccare lo storage; "auto" = cancellare; altro = scrivere
    const dopo = r.memorizza === null ? salvato : r.memorizza === "auto" ? null : r.memorizza;
    assert.equal(dopo, resta, tag);
  }
});

test("interruttore: l'etichetta dice l'AZIONE, non lo stato", () => {
  assert.deepEqual(etichettaInterruttore("desk"), { testo: "→ MOB", ariaKey: "shell.to_mobile" });
  assert.deepEqual(etichettaInterruttore("mob"), { testo: "→ DESK", ariaKey: "shell.to_desktop" });
});

test("script anti-flash: valido, applica tema e layout, mai un'eccezione", () => {
  const attrs = {};
  const doc = { documentElement: { setAttribute: (k, v) => (attrs[k] = v) } };
  const run = (storage, win) => {
    for (const k of Object.keys(attrs)) delete attrs[k];
    new Function("document", "localStorage", "window", scriptAntiFlash())(doc, storage, win);
    return { ...attrs };
  };
  const mem = (o) => ({
    getItem: (k) => (k in o ? o[k] : null),
    setItem: (k, v) => (o[k] = String(v)),
    removeItem: (k) => delete o[k],
  });
  const largo = { innerWidth: 1440, location: { search: "" } };
  assert.deepEqual(run(mem({}), largo), { "data-theme": "light", "data-layout": "auto" });
  assert.deepEqual(run(mem({ "vault.tema": "light", "vault.layout": "mob" }), largo), {
    "data-theme": "light",
    "data-layout": "mob",
  });
  // valore del vecchio tema "classic": ricade sul default
  assert.deepEqual(run(mem({ "vault.tema": "classic" }), largo), { "data-theme": "light", "data-layout": "auto" });
  assert.deepEqual(run(mem({ "vault.tema": "<script>", "vault.layout": "x" }), largo), {
    "data-theme": "light",
    "data-layout": "auto",
  });
  // storage che lancia (navigazione privata / negato): default, nessun errore
  const rotto = { getItem: () => { throw new Error("negato"); }, removeItem: () => { throw new Error("negato"); } };
  assert.deepEqual(run(rotto, largo), { "data-theme": "light", "data-layout": "auto" });
  // window assente o rotto: nessun errore, nessun blocco
  assert.deepEqual(run(mem({ "vault.layout": "desk" }), undefined), { "data-theme": "light", "data-layout": "desk" });
  // parita' con layoutIniziale su tutti i casi
  for (const [salvato, url, w, atteso, resta] of CASI_LAYOUT) {
    const o = salvato === null ? {} : { "vault.layout": salvato };
    const search = url === null ? "" : `?layout=${url}&month=2026-10`;
    const a = run(mem(o), { innerWidth: w, location: { search } });
    const tag = JSON.stringify([salvato, url, w]);
    assert.equal(a["data-layout"], atteso, tag);
    assert.equal(o["vault.layout"] ?? null, resta, tag);
  }
});

import { eCtrlK, eSlashCerca, staScrivendo } from "../lib/tasti.ts";

test("scorciatoie: CTRL+K apre la console, «/» cerca solo fuori dai campi", () => {
  assert.equal(eCtrlK({ key: "k", ctrlKey: true, metaKey: false }), true);
  assert.equal(eCtrlK({ key: "K", ctrlKey: false, metaKey: true }), true);
  assert.equal(eCtrlK({ key: "k", ctrlKey: false, metaKey: false }), false);
  assert.equal(eSlashCerca({ key: "/", ctrlKey: false, metaKey: false, target: { tagName: "BODY" } }), true);
  assert.equal(eSlashCerca({ key: "/", ctrlKey: false, metaKey: false, target: { tagName: "INPUT" } }), false);
  assert.equal(staScrivendo({ tagName: "DIV", isContentEditable: true }), true);
  assert.equal(staScrivendo(null), false);
});

import { argomentiValidi } from "./mock/screenshot.mjs";

test("script screenshot: rifiuta argomenti scambiati (niente PNG dentro web/)", () => {
  assert.equal(argomentiValidi("http://127.0.0.1:3011", "/tmp/out", "/,/spese"), null);
  assert.notEqual(argomentiValidi("http://127.0.0.1:3011", "online", "/x.png"), null);
  assert.notEqual(argomentiValidi("http://127.0.0.1:3011", "http://127.0.0.1:8799", "/"), null);
  assert.notEqual(argomentiValidi("/tmp", "/tmp/out", "/"), null);
  assert.notEqual(argomentiValidi("http://127.0.0.1:3011", "/tmp/out", "spese"), null);
});
