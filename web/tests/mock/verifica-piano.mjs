// PIANO e' caricato dal client: i valori si leggono dal DOM via CDP dopo il fetch.
// Uso: node tests/mock/verifica-piano.mjs http://127.0.0.1:3011 http://127.0.0.1:8799
import { avviaChrome, client, apri } from "./screenshot.mjs";
import { f as fm, t } from "./lingua.mjs";
const numCH = (n, d) => fm.num(n, d);
const pctCH = (n, d, s) => fm.pct(n, d, s);

const [web, api] = process.argv.slice(2);
const j = (p) => fetch(api + p).then((r) => r.json());
const { proc, ws } = await avviaChrome();
const c = client(ws);
let ko = 0, ok = 0;
try {
  await c.send("Page.enable");
  await apri(c, `${web}/piano?ccy=CHF`, { w: 1440, h: 900, mobile: false, tema: "light" });
  await new Promise((r) => setTimeout(r, 1500));
  const { result } = await c.send("Runtime.evaluate", { expression: "document.body.innerText" });
  const t = result.value;
  const f = await j("/api/fire?ccy=CHF");
  const m = await j("/api/montecarlo?ccy=CHF");
  const attesi = [
    numCH(f.fire_number, 0), pctCH(f.progress * 100, 1, false), numCH(f.patrimonio, 0), numCH(f.contributo_mensile, 0),
    ...f.scenarios.map((s) => (fm.lang === "en" ? `${fm.monthAbbr(+s.data_fi.slice(5, 7) - 1)} ${s.data_fi.slice(0, 4)}` : `${s.data_fi.slice(5, 7)}/${s.data_fi.slice(0, 4)}`)),
    ...m.orizzonti.flatMap((o) => [numCH(o.p10, 0), numCH(o.p50, 0), numCH(o.p90, 0)]),
    ...m.prob_fire.map((p) => pctCH(p.probabilita * 100, 1, false)),
  ];
  for (const a of attesi) t.includes(a) ? ok++ : (ko++, console.log("MANCA", a));
  for (const vietato of ["ADR-", "T2.6", "T2.5", " — "]) if (t.includes(vietato)) (ko++, console.log("VIETATO", vietato));
} finally {
  c.close();
  proc.kill();
}
console.log(`piano: trovati ${ok}, problemi ${ko}`);
process.exit(ko ? 1 : 0);
