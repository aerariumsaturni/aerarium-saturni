// Controllo «numeri = API» (UI v3): per gli stessi parametri, ogni valore della
// risposta API deve comparire nell'HTML servito, nel formato della lingua (MOCK_LANG).
// Uso (con api-mock + next start avviati): node tests/mock/verifica-valori.mjs http://127.0.0.1:3011 http://127.0.0.1:8799
import { f, t } from "./lingua.mjs";
const numCH = (n, d) => f.num(n, d);
const pctCH = (n, d, s) => f.pct(n, d, s);

const [web, api] = process.argv.slice(2);
const j = (p) => fetch(api + p).then((r) => r.json());
const h = (p) => fetch(web + p).then((r) => r.text()).then((t) => t.replace(/<!-- -->/g, "").replace(/&#x27;/g, "'"));
let ko = 0, ok = 0;
function c(html, atteso, cosa) {
  if (html.includes(atteso)) ok++;
  else {
    ko++;
    console.log(`MANCA ${cosa}: ${atteso}`);
  }
}

// CASSA
{
  const d = await j("/api/cassa?ccy=CHF");
  const html = await h("/?ccy=CHF");
  c(html, numCH(d.total), "liquidità totale");
  c(html, numCH(d.spent.totale), "speso");
  c(html, numCH(d.spent.fisse), "fisse");
  c(html, numCH(d.spent.variabili), "variabili");
  c(html, numCH(d.income), "entrate");
  for (const a of d.accounts) c(html, numCH(a.balance_value), `saldo ${a.name}`);
  for (const k of d.categories.filter((x) => x.amount > 0)) c(html, numCH(k.amount), `categoria ${k.category}`);
  for (const m of d.movements) c(html, numCH(m.amount_value), `movimento ${m.id}`);
}
// SPESE
{
  const d = await j("/api/spese?ccy=CHF&categoria=Assicurazioni");
  const html = await h("/spese?ccy=CHF&categoria=Assicurazioni");
  c(html, numCH(d.detail.amount), "dettaglio");
  for (const m of d.detail.months) if (m.amount != null) c(html, numCH(m.amount, 0), `mese ${m.month}`);
  for (const m of d.detail.movements) c(html, numCH(m.amount_value), `movimento ${m.id}`);
}
// SPESE senza categoria = tutte le spese del mese (barre del totale, ogni movimento)
{
  const d = await j("/api/spese?ccy=CHF");
  const html = await h("/spese?ccy=CHF");
  c(html, t("spese.all_spending"), "titolo tutte");
  c(html, numCH(d.detail.amount), "tutte: totale");
  for (const m of d.detail.months) if (m.amount != null) c(html, numCH(m.amount, 0), `tutte: mese ${m.month}`);
  for (const m of d.detail.movements) c(html, numCH(m.amount_value), `tutte: movimento ${m.id}`);
  if (d.detail.category !== null || new Set(d.detail.movements.map((m) => m.category)).size < 2) {
    ko++;
    console.log("tutte: il dettaglio non copre piu' categorie");
  }
}
// INVESTIMENTI, per ogni periodo
for (const r of ["1M", "YTD", "MAX"]) {
  const html = await h(`/investimenti?range=${r}&ccy=CHF`);
  const s = await j(`/api/summary?range=${r}&ccy=CHF`);
  c(html, numCH(s.nav), `${r} NAV`);
  c(html, pctCH(s.twr * 100), `${r} TWR`);
  c(html, pctCH(s.xirr * 100), `${r} XIRR`);
  c(html, numCH(s.versato_netto), `${r} versato`);
  c(html, numCH(s.guadagno), `${r} guadagno`);
  c(html, numCH(s.delta_30g), `${r} delta 30g`);
  const a = await j("/api/allocation?ccy=CHF");
  for (const x of a.holdings) c(html, numCH(x.value), `${r} posizione ${x.symbol}`);
  c(html, numCH(s.nav - a.total), `${r} cassa IBKR`);
  const dv = await j(`/api/dividends?range=${r}&ccy=CHF`);
  if (dv.months.length) c(html, numCH(dv.cumulato_net), `${r} dividendi netti`);
  for (const x of dv.by_symbol) c(html, numCH(x.net), `${r} dividendo ${x.symbol}`);
  const co = await j("/api/costi?ccy=CHF");
  c(html, numCH(co.totale), `${r} costi totale`);
  for (const x of co.per_rotta) c(html, numCH(x.commissioni), `${r} rotta ${x.rotta}`);
  const rg = await j("/api/realized?ccy=CHF");
  c(html, numCH(rg.realized), `${r} realizzato totale`);
  for (const x of rg.securities) c(html, numCH(x.realized), `${r} realizzato ${x.symbol}`);
}
console.log(`valori trovati ${ok}, mancanti ${ko}`);
process.exit(ko ? 1 : 0);
