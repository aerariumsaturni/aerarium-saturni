// API FINTA con dati SINTETICI (nessun dato reale) per screenshot e controlli
// della UI v3. Imita il contratto di api/main.py (cassa, spese, summary, ...).
// Avvio:  node tests/mock/api-mock.mjs [porta=8799] [porta-chat=8798]
//   MOCK_SOLO_NC=1  -> gli ultimi 3 mesi hanno tutta la spesa «Non categorizzato»
//                      (categorie AI ferme)
//   MOCK_CHAT=0     -> nessun servizio chat (la UI deve mostrare AI OFFLINE)
//   MOCK_HOST       -> indirizzo di ascolto (default 127.0.0.1; 0.0.0.0 nel container della demo,
//                      compose.demo.yml)
//   MOCK_LANG=en|it -> APP_LANGUAGE dichiarata da /api/valute e lingua delle note (default en);
//                      a runtime: POST /__mock {"language": "it"}
//   POST /__mock {"realized": "full"|"gaps"|"refused"|"sections"|"trades"} -> guadagni realizzati completi o con dati mancanti
// Poi:  API_INTERNAL_URL=http://127.0.0.1:8799 CHAT_INTERNAL_URL=http://127.0.0.1:8798 npm start

import { createServer } from "node:http";

const PORTA = Number(process.argv[2] ?? 8799);
const PORTA_CHAT = Number(process.argv[3] ?? 8798);
const SOLO_NC = process.env.MOCK_SOLO_NC === "1";
const HOST = process.env.MOCK_HOST ?? "127.0.0.1";
let LINGUA = process.env.MOCK_LANG === "it" ? "it" : "en";
const L = (it, en) => (LINGUA === "it" ? it : en);
let accesso = process.env.MOCK_ACCESS === "1"; // la dashboard chiede la password? (GET /__mock/access?on=1|0)

// --- utilita' -----------------------------------------------------------------
function oggiCH() {
  const p = Object.fromEntries(
    new Intl.DateTimeFormat("en-CA", { timeZone: "Europe/Zurich", year: "numeric", month: "2-digit", day: "2-digit" })
      .formatToParts(new Date())
      .map((x) => [x.type, x.value]),
  );
  return `${p.year}-${p.month}-${p.day}`;
}
const OGGI = process.env.MOCK_OGGI ?? oggiCH();
const MESE_CORR = OGGI.slice(0, 7);
const r2 = (n) => Math.round(n * 100) / 100;
const giorni = (ym) => new Date(Date.UTC(+ym.slice(0, 4), +ym.slice(5, 7), 0)).getUTCDate();
const sposta = (ym, k) => {
  const t = +ym.slice(0, 4) * 12 + (+ym.slice(5, 7) - 1) + k;
  return `${Math.floor(t / 12)}-${String((t % 12) + 1).padStart(2, "0")}`;
};
const iso = (ym, d) => `${ym}-${String(d).padStart(2, "0")}`;
function rnd(seed) {
  let s = 0;
  for (const c of seed) s = (s * 31 + c.charCodeAt(0)) >>> 0;
  return () => {
    s = (s * 1664525 + 1013904223) >>> 0;
    return s / 2 ** 32;
  };
}
const EUR_CHF = 0.92; // 1 EUR = 0.92 CHF (sintetico)
const fattore = (ccy) => (ccy === "EUR" ? 1 / EUR_CHF : 1);
// OGGI meno n giorni; l'ultimo giorno feriale fino a OGGI (la data del cambio BCE)
const giorniFa = (n) => new Date(Date.parse(`${OGGI}T00:00:00Z`) - n * 86400000).toISOString().slice(0, 10);
const FERIALE = giorniFa({ 0: 2, 6: 1 }[new Date(`${OGGI}T00:00:00Z`).getUTCDay()] ?? 0);
const meta = (ccy) => ({ currency: ccy, fx_stale: false, fx_fixing_date: ccy === "EUR" ? null : FERIALE });

// --- conti e movimenti sintetici --------------------------------------------
const CONTI = [
  { id: 11, name: "Example CHF", bank: "Example Bank", currency: "CHF", balance: 3185.6, rate: 1, updated: OGGI, stale: false },
  { id: 12, name: "Example EUR", bank: "Example Bank", currency: "EUR", balance: 1720.35, rate: EUR_CHF, updated: OGGI, stale: false },
  { id: 13, name: "Demo Bank EUR", bank: "Demo Bank", currency: "EUR", balance: 860.9, rate: EUR_CHF, updated: OGGI, stale: false },
  { id: 14, name: "Example GBP", bank: "Example Bank", currency: "GBP", balance: 95.0, rate: 1.12, updated: giorniFa(18), stale: true },
  { id: 15, name: "Example USD", bank: "Example Bank", currency: "USD", balance: 0, rate: 0.78, updated: giorniFa(53), stale: true },
  { id: 16, name: "Demo Bank EUR #2", bank: "Demo Bank", currency: "EUR", balance: 0, rate: EUR_CHF, updated: giorniFa(106), stale: true },
];

// Categorie = tassonomia chiusa dell'API (analytics/categorie.CATEGORIE).
const NEGOZI = {
  "Spesa alimentare": ["Example Grocer Central", "Example Grocer Express", "Sample Discount North", "Sample Discount South"],
  "Ristoranti e bar": ["Sample Café Central", "Sample Bistro Lake", "Sample Coffee Station", "Sample Tavern"],
  Trasporti: ["Demo Rail Mobile", "Demo Transit Ticket", "Demo Bike Share"],
  Viaggi: ["Example Airline", "Example Hotel", "Example Hostel"],
  Shopping: ["Example Electronics", "Example Department Store", "Example Furniture"],
  "Salute e benessere": ["Placeholder Pharmacy", "Placeholder Dental Clinic"],
};
const PESI = { "Spesa alimentare": 6, "Ristoranti e bar": 5, Trasporti: 3, Viaggi: 2, Shopping: 2, "Salute e benessere": 1 };
const IMPORTI = { "Spesa alimentare": 41, "Ristoranti e bar": 33, Trasporti: 19, Viaggi: 26, Shopping: 72, "Salute e benessere": 52 };
const TASSONOMIA = ["Spesa alimentare", "Ristoranti e bar", "Trasporti", "Viaggi", "Shopping", "Abbonamenti e digitale",
  "Salute e benessere", "Casa e utenze", "Affitto", "Assicurazioni", "Contanti", "Commissioni bancarie",
  "Trasferimenti e giroconti", "Investimenti", "Donazioni", "Entrate", "Altro"];
const FISSE = new Set(["Affitto", "Assicurazioni", "Casa e utenze", "Abbonamenti e digitale"]);
// Correzioni manuali e regole create dalla UI (in memoria, si perdono al riavvio).
const MANUALI = new Map(); // id -> categoria
const REGOLE = new Map(); // controparte -> categoria

function conCategoria(m) {
  let category = m.category, fonte = m.category === "Non categorizzato" ? null : "ai";
  if (MANUALI.has(m.id)) [category, fonte] = [MANUALI.get(m.id), "manuale"];
  else if (m.counterparty && REGOLE.has(m.counterparty)) [category, fonte] = [REGOLE.get(m.counterparty), "regola"];
  if (fonte === "manuale" || fonte === "regola") {
    if (m.bucket === "spending") m = { ...m, tipo: FISSE.has(category) ? "fissa" : "variabile" };
  }
  return { ...m, category, category_source: fonte };
}
const INIZIO_DATI = "2025-01";

function movimentiMese(ym) {
  if (ym < INIZIO_DATI || ym > MESE_CORR) return [];
  const R = rnd(ym);
  const ultimo = ym === MESE_CORR ? +OGGI.slice(8, 10) : giorni(ym);
  const nc = SOLO_NC && ym > sposta(MESE_CORR, -3);
  const out = [];
  let id = +ym.replace("-", "") * 100;
  const add = (d, conto, amount, extra) => {
    if (d > ultimo) return;
    const c = CONTI.find((x) => x.id === conto);
    out.push({
      id: id++, date: iso(ym, d), account_id: c.id, account: c.name, bank: c.bank,
      amount: r2(amount / c.rate), currency: c.currency, amount_chf: r2(amount),
      counterparty: null, description: null, category_tech: "CARD_PAYMENT", tipo: null, ...extra,
    });
  };
  const spesa = (d, conto, chf, categoria, cp, tipo = "variabile") =>
    add(d, conto, -chf, { counterparty: cp, category: nc ? "Non categorizzato" : categoria, bucket: "spending", tipo: nc ? "variabile" : tipo });
  spesa(2, 11, 1720, "Affitto", "Example Landlord", "fissa");
  spesa(3, 11, 342, "Assicurazioni", "Example Health Insurer", "fissa");
  spesa(9, 12, 11.9, "Abbonamenti e digitale", "Example Streaming", "fissa");
  spesa(17, 11, 58, "Casa e utenze", "Example Utility", "fissa");
  add(9, 11, -1200, { counterparty: "Example Broker", category: "Non categorizzato", category_tech: "TRANSFER", bucket: "invested" });
  add(6, 11, -250, { description: "To EUR MB:0000-00", category: "Non categorizzato", category_tech: "EXCHANGE", bucket: "internal" });
  add(4, 11, 5400, { counterparty: "Example Employer AG", description: "Salario", category: "Non categorizzato", category_tech: "TRANSFER", bucket: "income" });
  const cats = Object.keys(PESI);
  const tot = Object.values(PESI).reduce((a, b) => a + b, 0);
  const n = 18 + Math.floor(R() * 8);
  for (let i = 0; i < n; i++) {
    let x = R() * tot;
    let cat = cats[0];
    for (const c of cats) {
      x -= PESI[c];
      if (x <= 0) { cat = c; break; }
    }
    const neg = NEGOZI[cat][Math.floor(R() * NEGOZI[cat].length)];
    const d = 1 + Math.floor(R() * giorni(ym));
    spesa(d, R() < 0.75 ? 11 : 12, r2(IMPORTI[cat] * (0.4 + R() * 1.3)), cat, neg);
  }
  return out.map(conCategoria).sort((a, b) => (a.date < b.date ? 1 : a.date > b.date ? -1 : b.id - a.id));
}

// POST /api/movimenti/{id}/categoria (contratto): 400/404/422 come l'API vera.
function correggi(id, corpo, ccy) {
  if (typeof corpo !== "object" || corpo === null || Array.isArray(corpo)) return [422, { detail: "corpo" }];
  if (Object.keys(corpo).some((k) => k !== "categoria" && k !== "crea_regola") || typeof corpo.categoria !== "string")
    return [422, { detail: "campi non ammessi" }];
  if (!TASSONOMIA.includes(corpo.categoria)) return [400, { detail: `Categoria fuori tassonomia: ${corpo.categoria}` }];
  const ym = `${String(id).slice(0, 4)}-${String(id).slice(4, 6)}`;
  const m = /^\d{4}-\d{2}$/.test(ym) ? movimentiMese(ym).find((x) => x.id === id) : null;
  if (!m) return [404, { detail: `Movimento sconosciuto: ${id}` }];
  if (corpo.crea_regola) {
    if (!m.counterparty) return [400, { detail: "movimento senza controparte: impossibile creare una regola" }];
    REGOLE.set(m.counterparty, corpo.categoria);
  }
  MANUALI.set(id, corpo.categoria);
  const [agg] = conv(movimentiMese(ym).filter((x) => x.id === id), ccy);
  return [200, agg];
}

function conv(movs, ccy) {
  const f = fattore(ccy);
  return movs.map(({ amount_chf, ...m }) => ({ ...m, amount_value: r2(amount_chf * f) }));
}

function totaliMese(ym, f) {
  const ms = movimentiMese(ym);
  let fisse = 0, variabili = 0, entrate = 0;
  const cat = {};
  for (const m of ms) {
    if (m.bucket === "spending") {
      const v = -m.amount_chf * f;
      if (m.tipo === "fissa") fisse += v;
      else variabili += v;
      cat[m.category] = (cat[m.category] ?? 0) + v;
    } else if (m.bucket === "income") entrate += m.amount_chf * f;
  }
  return { fisse: r2(fisse), variabili: r2(variabili), totale: r2(fisse + variabili), entrate: r2(entrate), cat, coperto: ms.length > 0 };
}

function cumulata(ym, f, finoA) {
  const ms = movimentiMese(ym).filter((m) => m.bucket === "spending" && m.tipo === "variabile");
  const n = giorni(ym);
  const out = [];
  let s = 0;
  for (let d = 1; d <= n; d++) {
    for (const m of ms) if (+m.date.slice(8, 10) === d) s += -m.amount_chf * f;
    out.push(finoA != null && d > finoA ? null : r2(s));
  }
  return out;
}

function categorieMese(ym, f) {
  const cur = totaliMese(ym, f);
  const prec = Array.from({ length: 6 }, (_, i) => sposta(ym, -6 + i)).filter((m) => totaliMese(m, f).coperto);
  const nomi = new Set(Object.keys(cur.cat));
  const somme = {};
  for (const m of prec) for (const [k, v] of Object.entries(totaliMese(m, f).cat)) { nomi.add(k); somme[k] = (somme[k] ?? 0) + v; }
  const cats = [...nomi].map((k) => {
    const amount = r2(cur.cat[k] ?? 0);
    const avg = prec.length ? r2((somme[k] ?? 0) / prec.length) : null;
    const delta = avg ? (amount - avg) / avg : null;
    const fisse = movimentiMese(ym).filter((m) => m.bucket === "spending" && m.category === k && m.tipo === "fissa").reduce((s, m) => s - m.amount_chf * f, 0);
    return { category: k, amount, amount_fisse: r2(fisse), avg, delta_pct: delta == null ? null : Math.round(delta * 10000) / 10000, sopra_media: delta != null && delta > 0 };
  });
  cats.sort((a, b) => b.amount - a.amount || (b.avg ?? 0) - (a.avg ?? 0));
  return { cur, prec, cats };
}

function cassa(q) {
  const ym = q.get("month") || MESE_CORR;
  if (!/^\d{4}-(0[1-9]|1[0-2])$/.test(ym) || ym > MESE_CORR) return [400, { detail: "mese non valido" }];
  const ccy = q.get("ccy") || "EUR";
  const f = fattore(ccy);
  const partial = ym === MESE_CORR;
  const n = giorni(ym);
  const day = partial ? +OGGI.slice(8, 10) : n;
  const { cur, prec, cats } = categorieMese(ym, f);
  const avgVar = prec.length ? r2(prec.reduce((s, m) => s + totaliMese(m, f).variabili, 0) / prec.length) : null;
  const curve = prec.map((m) => cumulata(m, f));
  const avgCurve = prec.length
    ? Array.from({ length: n }, (_, i) => r2(curve.reduce((s, c) => s + (c[Math.min(i, c.length - 1)] ?? 0), 0) / curve.length))
    : null;
  const accounts = CONTI.map((c) => {
    const bv = r2(c.balance * c.rate * f);
    return {
      id: c.id, name: c.name, bank: c.bank, currency: c.currency, balance: c.balance, balance_value: bv,
      balance_date: c.updated, updated: c.updated, stale: c.stale,
      history: Array.from({ length: 90 }, (_, i) => r2(c.balance * (0.85 + 0.15 * Math.sin(i / 9)))),
    };
  }).sort((a, b) => b.balance_value - a.balance_value);
  const total = r2(accounts.reduce((s, a) => s + a.balance_value, 0));
  const fine = new Date(`${OGGI}T00:00:00Z`);
  const liq = Array.from({ length: 90 }, (_, i) => {
    const d = new Date(fine.getTime() - (89 - i) * 86400000).toISOString().slice(0, 10);
    // si scende dallo stipendio (il 4) al successivo; l'ultimo punto e' il totale di oggi
    const ciclo = (x) => ((+x.slice(8, 10) + 26) % 30) / 30;
    return { date: d, value: r2(total + (2600 * (ciclo(OGGI) - ciclo(d)) + 400 * (Math.sin(i / 13) - Math.sin(89 / 13))) * f) };
  });
  let movs = conv(movimentiMese(ym), ccy);
  const nTot = movs.length;
  const testo = (q.get("q") || "").trim().toLowerCase();
  if (testo) movs = movs.filter((m) => `${m.counterparty ?? ""} ${m.description ?? ""}`.toLowerCase().includes(testo) || Math.abs(m.amount_value).toFixed(2).includes(testo));
  const cm = cumulata(ym, f, partial ? day : null);
  return [200, {
    month: ym, partial, day, days_in_month: n, month_progress: partial ? Math.round((day / n) * 10000) / 10000 : 1,
    accounts, total, n_accounts: accounts.length, liquidity_90d: liq,
    spent: { fisse: cur.fisse, variabili: cur.variabili, totale: cur.totale }, income: cur.entrate,
    variabili_vs_avg: {
      amount: cur.variabili, avg: avgVar, pct: avgVar ? Math.round((cur.variabili / avgVar) * 10000) / 10000 : null,
      avg_to_day: avgCurve ? avgCurve[day - 1] : null, month_progress: partial ? Math.round((day / n) * 10000) / 10000 : 1,
      avg_months: prec,
    },
    categories: cats,
    categories_tech: [{ category: "CARD_PAYMENT", amount: cur.totale }],
    cumulative: { month: cm, avg: avgCurve, avg_months: prec },
    movements: movs, n_movements: nTot, q: testo || null, fx_incomplete: [], ...meta(ccy),
  }];
}

function spese(q) {
  const ym = q.get("month") || MESE_CORR;
  if (!/^\d{4}-(0[1-9]|1[0-2])$/.test(ym) || ym > MESE_CORR) return [400, { detail: "mese non valido" }];
  const ccy = q.get("ccy") || "EUR";
  const f = fattore(ccy);
  const { cur, prec, cats } = categorieMese(ym, f);
  const nome = q.get("categoria");
  let detail = null;
  if (nome != null) {
    const c = cats.find((x) => x.category === nome);
    if (!c) return [404, { detail: "categoria sconosciuta" }];
    const months = Array.from({ length: 6 }, (_, i) => sposta(ym, -5 + i)).map((m) => {
      const t = totaliMese(m, f);
      return { month: m, amount: t.coperto ? r2(t.cat[nome] ?? 0) : null, partial: m === MESE_CORR };
    });
    const movements = conv(movimentiMese(ym), ccy).filter((m) => m.bucket === "spending" && m.category === nome);
    detail = { category: nome, amount: c.amount, avg: c.avg, delta_pct: c.delta_pct, months, movements, n_movements: movements.length };
  } else {
    // tutte le spese del mese (come l'API: category null, barre = totale del mese)
    const months = Array.from({ length: 6 }, (_, i) => sposta(ym, -5 + i)).map((m) => {
      const t = totaliMese(m, f);
      return { month: m, amount: t.coperto ? r2(t.totale) : null, partial: m === MESE_CORR };
    });
    const movements = conv(movimentiMese(ym), ccy).filter((m) => m.bucket === "spending");
    const noti = prec.map((m) => totaliMese(m, f)).filter((t) => t.coperto).map((t) => t.totale);
    const avg = noti.length ? r2(noti.reduce((a, b) => a + b, 0) / noti.length) : null;
    detail = {
      category: null, amount: cur.totale, avg, delta_pct: avg ? (cur.totale - avg) / avg : null,
      months, movements, n_movements: movements.length,
    };
  }
  return [200, {
    month: ym, partial: ym === MESE_CORR, spent: { fisse: cur.fisse, variabili: cur.variabili, totale: cur.totale },
    categories: cats, avg_months: prec, detail, fx_incomplete: [], ...meta(ccy),
  }];
}

// --- investimenti e piano ---------------------------------------------------
// Un solo modello per tutte le pagine: indici giornalieri inventati, versamenti mensili uguali al
// bonifico «Example Broker» della cassa, NAV = versamenti che seguono l'indice del portafoglio. Così
// rendimento, confronto con gli indici, posizioni e patrimonio del piano dicono gli stessi numeri.
const INIZI = { "1M": 30, "6M": 182, YTD: null, "1A": 365, MAX: 500 };
function dateRange(range) {
  const fine = new Date(`${OGGI}T00:00:00Z`);
  const g = range === "YTD" ? Math.round((fine - new Date(`${OGGI.slice(0, 4)}-01-01T00:00:00Z`)) / 86400000) : INIZI[range] ?? 182;
  return Array.from({ length: g + 1 }, (_, i) => new Date(fine.getTime() - (g - i) * 86400000).toISOString().slice(0, 10));
}
const TITOLI = [
  { symbol: "EXWD", sub_category: "ETF", currency: "EUR", isin: "XS0000000001", quantity: 260, avg_cost: 104.9, current_price: 118.4 },
  { symbol: "EXUS", sub_category: "ETF", currency: "USD", isin: "XS0000000002", quantity: 14, avg_cost: 512.3, current_price: 561.8 },
  { symbol: "EXCH", sub_category: "ETF", currency: "CHF", isin: "XS0000000003", quantity: 60, avg_cost: 124.6, current_price: 131.2 },
  { symbol: "EXFD", sub_category: "COMMON", currency: "CHF", isin: "XS0000000004", quantity: 15, avg_cost: 83.1, current_price: 79.4 },
  { symbol: "EXTK", sub_category: "COMMON", currency: "USD", isin: "XS0000000005", quantity: 10, avg_cost: 171.0, current_price: 196.3 },
  { symbol: "EXEN", sub_category: "COMMON", currency: "USD", isin: "XS0000000006", quantity: 6, avg_cost: 139.8, current_price: 133.1 },
];
const FX = { EUR: EUR_CHF, USD: 0.78, CHF: 1 };
const POSIZIONI_CHF = TITOLI.reduce((s, t) => s + t.quantity * t.current_price * FX[t.currency], 0);
const CASSA_BROKER = 1480;
const N = 500; // giorni di storia: l'indice 0 e' OGGI - 500
const VERSAMENTO = 1200; // CHF, il giorno dopo il bonifico del 9
const INDICI = (() => {
  const caso = rnd("indici");
  const mercato = [100], portafoglio = [100], usa = [100];
  for (let i = 1; i <= N; i++) {
    const feriale = ![0, 6].includes(new Date(`${giorniFa(N - i)}T00:00:00Z`).getUTCDay());
    const [a, b, c] = [caso() - 0.5, caso() - 0.5, caso() - 0.5]; // sempre estratti: stessa serie ogni giorno
    const m = feriale ? 0.00034 + 0.0125 * a + 0.0011 * Math.sin(i / 23) : 0;
    mercato.push(mercato[i - 1] * (1 + m));
    portafoglio.push(portafoglio[i - 1] * (1 + (feriale ? 0.9 * m + 0.004 * b + 0.00002 : 0)));
    usa.push(usa[i - 1] * (1 + (feriale ? 1.08 * m + 0.005 * c : 0)));
  }
  return { mercato, portafoglio, usa };
})();
const versamentoDel = (i) => (i > 0 && giorniFa(N - i).endsWith("-10") ? VERSAMENTO : 0);
// CHF. Il valore iniziale e' quello che porta, oggi, alle posizioni piu' la cassa del broker.
const NAV = (() => {
  const P = INDICI.portafoglio;
  let versamenti = 0;
  for (let i = 1; i <= N; i++) versamenti += (versamentoDel(i) * P[N]) / P[i];
  const nav = [((POSIZIONI_CHF + CASSA_BROKER - versamenti) * P[0]) / P[N]];
  for (let i = 1; i <= N; i++) nav.push((nav[i - 1] * P[i]) / P[i - 1] + versamentoDel(i));
  return nav;
})();
const LIQUIDITA_CHF = CONTI.reduce((s, c) => s + c.balance * c.rate, 0);
const PATRIMONIO_CHF = NAV[N] + LIQUIDITA_CHF;

function timeseries(q) {
  const range = q.get("range") || "YTD";
  const f = fattore(q.get("ccy") || "EUR");
  const ds = dateRange(range);
  const off = N + 1 - ds.length;
  let contr = 0;
  const points = ds.map((d, i) => {
    if (i > 0) contr += versamentoDel(off + i);
    return { date: d, value: r2(NAV[off + i] * f), contributions: r2(contr * f) };
  });
  const P = INDICI.portafoglio;
  const twr = ds.map((d, i) => ({ date: d, pct: r2((P[off + i] / P[off] - 1) * 100) }));
  return { range, points, twr, ...meta(q.get("ccy") || "EUR") };
}
// Rendimento annuo che riporta a zero i flussi del periodo (bisezione).
function xirr(points) {
  const g = points.length - 1;
  const flussi = points.map((p, i) => (i === 0 ? -p.value : -(p.contributions - points[i - 1].contributions)));
  flussi[g] += points[g].value;
  const vf = (r) => flussi.reduce((s, x, i) => s + x * (1 + r) ** ((g - i) / 365), 0);
  let [a, b] = [-0.99, 10];
  for (let k = 0; k < 80; k++) {
    const m = (a + b) / 2;
    if (vf(m) > 0) a = m;
    else b = m;
  }
  return Math.round(a * 1e6) / 1e6;
}
function summary(q) {
  const ts = timeseries(q);
  const p = ts.points;
  const nav = p.at(-1).value;
  const versato = p.at(-1).contributions;
  return {
    range: ts.range, nav, versato_netto: versato, guadagno: r2(nav - p[0].value - versato),
    twr: ts.twr.at(-1).pct / 100, xirr: xirr(p), delta_30g: r2(nav - p[Math.max(0, p.length - 31)].value), ...meta(ts.currency),
  };
}
function allocation(q) {
  const ccy = q.get("ccy") || "EUR";
  const f = fattore(ccy);
  const holdings = TITOLI.map((t) => {
    const mv = r2(t.quantity * t.current_price);
    const cb = r2(t.quantity * t.avg_cost);
    const value = r2(mv * FX[t.currency] * f);
    return {
      ...t, asset_class: "STK", cost_basis: cb, market_value: mv, value_base: r2(mv * FX[t.currency] / EUR_CHF), value,
      fx_rate: t.currency === "EUR" ? null : r2(FX[t.currency] / EUR_CHF * 10000) / 10000,
      pnl: r2(mv - cb), pnl_pct: r2(((mv - cb) / cb) * 100), multiple: Math.round((mv / cb) * 1000) / 1000, pct: 0,
    };
  });
  const total = r2(holdings.reduce((s, h) => s + h.value, 0));
  holdings.forEach((h) => (h.pct = r2((h.value / total) * 100)));
  holdings.sort((a, b) => b.value - a.value);
  return { total, holdings, ...meta(ccy) };
}
function benchmark(q) {
  const range = q.get("range") || "YTD";
  const ds = dateRange(range);
  const off = N + 1 - ds.length;
  const s = (serie) => ds.map((d, i) => ({ date: d, value: r2((serie[off + i] / serie[off]) * 100) }));
  return {
    range, fx_incomplete: false, ...meta(q.get("ccy") || "EUR"),
    series: [
      { key: "portfolio", label: L("Portafoglio (TWR)", "Portfolio (TWR)"), points: s(INDICI.portafoglio) },
      { key: "MSCI_ACWI_NR_EUR", label: "MSCI ACWI Net Return EUR", points: s(INDICI.mercato) },
      { key: "MSCI_USA_NR_EUR", label: "MSCI USA Net Return EUR", points: s(INDICI.usa) },
    ],
  };
}
function dividends(q) {
  const range = q.get("range") || "YTD";
  const f = fattore(q.get("ccy") || "EUR");
  const ds = dateRange(range);
  // il giorno 15 di marzo, giugno, settembre e dicembre: lo stesso mese vale uguale in ogni periodo
  const mesi = ds.filter((d) => /-(03|06|09|12)-15$/.test(d)).map((d) => d.slice(0, 7));
  const months = mesi.map((m) => {
    const trimestri = (+m.slice(0, 4) - ANNO) * 4 + +m.slice(5, 7) / 3;
    const gross = r2((21 + trimestri * 1.6) * f);
    const tax = r2(-gross * 0.15);
    return { month: m, gross, tax, net: r2(gross + tax) };
  });
  const cum = r2(months.reduce((s, m) => s + m.net, 0));
  return {
    range, months, cumulato_net: cum, fx_note: null, ...meta(q.get("ccy") || "EUR"),
    by_symbol: months.length ? [{ symbol: "EXEN", net: r2(cum * 0.5) }, { symbol: "EXTK", net: r2(cum * 0.32) }, { symbol: "EXFD", net: r2(cum * 0.18) }] : [],
  };
}
// Operazioni per anno e rotta (CHF): il totale e' sempre la somma delle righe mostrate.
const ANNO = +OGGI.slice(0, 4);
const ROTTE_COSTI = [
  { rotta: "Piano di accumulo (ETF)", tipo: "proporzionale", anni: { [ANNO]: [12, 13400, -40.2], [ANNO - 1]: [5, 5600, -16.8] } },
  { rotta: "SIX Swiss Exchange", tipo: "fisso", anni: { [ANNO]: [2, 2600, -11], [ANNO - 1]: [2, 2700, -11] } },
  { rotta: "NASDAQ", tipo: "fisso", anni: { [ANNO]: [1, 1500, -2], [ANNO - 1]: [1, 1200, -2] } },
];
const FEE_ANNO = { [ANNO]: -6, [ANNO - 1]: -3 };
function costi(q) {
  const anno = q.get("anno") ? +q.get("anno") : null;
  const f = fattore(q.get("ccy") || "EUR");
  const incidenza = (costo, volume) => (volume ? Math.round((-costo / volume) * 100000) / 1000 : null);
  const somma = (righe, k) => righe.reduce((s, x) => s + x[k], 0);
  const perAnni = (anni) => {
    const rotte = ROTTE_COSTI.map(({ rotta, tipo, anni: a }) => {
      const righe = anni.map((x) => a[x] ?? [0, 0, 0]);
      const [volume, commissioni] = [r2(somma(righe, 1) * f), r2(somma(righe, 2) * f)];
      return { rotta, operazioni: somma(righe, 0), volume, commissioni, incidenza_pct: incidenza(commissioni, volume), tipo };
    }).filter((x) => x.operazioni);
    const fee = r2(anni.reduce((s, x) => s + (FEE_ANNO[x] ?? 0), 0) * f);
    const [volume, commissioni] = [r2(somma(rotte, "volume")), r2(somma(rotte, "commissioni"))];
    const totale = r2(commissioni + fee);
    return { operazioni: somma(rotte, "operazioni"), volume, commissioni, fee, totale, incidenza_pct: incidenza(totale, volume), rotte };
  };
  const anni = [ANNO, ANNO - 1];
  const { rotte, ...tutto } = perAnni(anno ? [anno] : anni);
  return {
    anno, ...tutto, per_rotta: rotte,
    per_anno: anni.map((a) => { const { rotte: _, ...x } = perAnni([a]); return { anno: a, ...x }; }),
    ...meta(q.get("ccy") || "EUR"),
  };
}
// Guadagni realizzati: vendite inventate [data, tipo, quantita', prezzo, commissione, risultato] nella
// valuta del titolo. A runtime, POST /__mock {"realized": ...}: "gaps" = due anni non ancora letti;
// "refused" = IBKR non fornisce due anni; "sections" = anno prima del conto, niente Corporate Actions,
// due righe dello stesso titolo; "trades" = niente sezione Trades; "full" = tutto letto.
let GAPS = "full";
const VENDITE = [
  { id: "9001", symbol: "EXTK", former: [], isin: "XS0000000005", currency: "USD", righe: [[`${ANNO}-03-17`, "sale", 4, 188.4, -1, 68.6], [`${ANNO - 1}-11-06`, "sale", 2.5, 179.2, -1, 19.5]] },
  { id: "9002", symbol: "EXNW", former: ["EXOL"], isin: "XS0000000012", currency: "USD", righe: [[`${ANNO}-06-10`, "sale", 12, 41.3, -1.2, 96.4], [`${ANNO - 1}-09-18`, "sale", 90, 4.1, -1, -38.7]] },
  { id: "9003", symbol: "EXAQ", former: [], isin: "XS0000000013", currency: "CHF", righe: [[`${ANNO - 1}-05-21`, "corporate_action", 25, null, null, 212.5]] },
  { id: "9004", symbol: "EXFD", former: [], isin: "XS0000000004", currency: "CHF", righe: [[`${ANNO}-02-04`, "sale", 10, 77.9, -5.5, -57.5]] },
];
function realized(q) {
  const anno = q.get("anno") ? +q.get("anno") : null;
  const ccy = q.get("ccy") || "EUR";
  const f = fattore(ccy);
  const somma = (xs) => ({ realized: r2(xs.reduce((s, x) => s + x.realized, 0)), sales_count: xs.length, unconverted: [], without_pnl: 0 });
  const tutti = VENDITE.map(({ righe, former, currency, ...t }) => ({
    ...t, former_symbols: former, closed: !TITOLI.some((x) => x.symbol === t.symbol),
    sales: righe.map(([date, kind, quantity, price, commission, pnl]) => ({
      date, kind, quantity, price, currency, commission, commission_currency: currency,
      realized: r2(pnl * FX[currency] * f), realized_native: pnl,
    })),
  }));
  const vendite = (a) => tutti.flatMap((t) => t.sales).filter((x) => a == null || x.date.startsWith(String(a)));
  const letti = [ANNO, ANNO - 1].map((a) => ({
    anno: a, ...somma(vendite(a)), complete: true, status: "ok", first_day: `${a}-01-01`,
    last_day: a === ANNO ? giorniFa(1) : `${a}-12-31`, missing_field: [], missing_section: GAPS === "sections" ? ["corporate_actions"] : [], unavailable: false,
  }));
  const vuoto = { realized: null, sales_count: 0, unconverted: [], without_pnl: 0 };
  const senza = { ...vuoto, complete: false, first_day: null, last_day: null, missing_field: [], missing_section: [] };
  if (GAPS === "trades") {
    return {
      anno, ...vuoto, securities: [], per_anno: [{ anno: ANNO, ...senza, status: "no_section", missing_section: ["trades"], unavailable: false }],
      positions: [], coverage: { complete: false, complete_from: null, missing: [ANNO], missing_section: ["trades"] }, ...meta(ccy),
    };
  }
  const mancanti = { full: [], sections: [ANNO - 2] }[GAPS] ?? [ANNO - 2, ANNO - 3];
  const nonLetti = mancanti.map((a) => ({ anno: a, ...senza, status: GAPS === "sections" ? "before_account" : "refused", unavailable: GAPS !== "gaps" }));
  const scelti = tutti.map((t) => ({ ...t, sales: t.sales.filter((x) => anno == null || x.date.startsWith(String(anno))) })).filter((t) => t.sales.length)
    .map((t) => ({ ...t, ...somma(t.sales) })).sort((a, b) => b.realized - a.realized);
  const manca = mancanti.includes(anno);
  return {
    anno, ...somma(vendite(anno)), ...(manca ? { realized: null } : {}), securities: scelti, per_anno: [...letti, ...nonLetti],
    positions: allocation(q).holdings.map((h) => {
      const r = somma(tutti.find((t) => t.symbol === h.symbol)?.sales ?? []).realized;
      const u = r2((h.pnl * h.value) / h.market_value);
      const altre = GAPS === "sections" && h.symbol === "EXTK" ? ["EXTK.L"] : [];
      return { symbol: h.symbol, realized: r, unrealized: u, total: altre.length ? null : r2(r + u), shared_with: altre };
    }),
    coverage: {
      complete: GAPS === "full", complete_from: ANNO - 1, missing: GAPS === "sections" ? [] : mancanti,
      missing_section: GAPS === "sections" ? ["corporate_actions"] : [],
    },
    ...meta(ccy),
  };
}
const SPESE_ANNUE_CHF = 36800;
function fire(q) {
  const ccy = q.get("ccy") || "EUR";
  const f = fattore(ccy);
  const spese = q.get("spese_annue") ? +q.get("spese_annue") : r2(SPESE_ANNUE_CHF * f);
  const contr = q.get("contributo_mensile") ? +q.get("contributo_mensile") : r2(VERSAMENTO * f);
  const patrimonio = r2(PATRIMONIO_CHF * f);
  const fn = r2(spese * 25);
  // il primo mese in cui il patrimonio, con il versamento a fine mese, arriva al numero FIRE
  const scenario = (nome, r) => {
    const k = (1 + r) ** (1 / 12);
    let mesi = 0;
    for (let w = patrimonio; w < fn && mesi < 1200; mesi++) w = w * k + contr;
    return { nome, rendimento_annuo: r, data_fi: sposta(MESE_CORR, mesi), anni: Math.round((mesi / 12) * 10) / 10 };
  };
  return {
    fire_number: fn, patrimonio, progress: patrimonio / fn, spese_annue: spese, contributo_mensile: contr, multiplo: 25,
    scenarios: [
      scenario("prudente", 0.02), scenario("base", 0.05), scenario("ottimista", 0.08),
    ],
    assumptions: [
      L(`Spese annue = burn rate bancario × 12 = ${spese.toFixed(2)} ${ccy} (dato sintetico).`, `Annual spending = bank burn rate × 12 = ${spese.toFixed(2)} ${ccy} (synthetic data).`),
      L("Numero FIRE = spese annue × 25 (≈ prelievo del 4.0% annuo, regola del SWR).", "FIRE number = annual spending × 25 (≈ a 4.0% yearly withdrawal, the safe withdrawal rate rule)."),
      L("Rendimenti costanti per scenario (2% / 5% / 8% reali annui): le traiettorie probabilistiche arrivano col Monte Carlo.", "Constant returns per scenario (2% / 5% / 8% real per year): probabilistic paths come with the Monte Carlo."),
      L("Proiezione deterministica mese per mese — la data FI è il primo mese con W ≥ numero FIRE.", "Deterministic projection month by month — the FI date is the first month with W ≥ FIRE number."),
    ],
    ...meta(ccy),
  };
}
function montecarlo(q) {
  const ccy = q.get("ccy") || "EUR";
  const f = fattore(ccy);
  const contr = q.get("contributo_mensile") ? +q.get("contributo_mensile") : r2(VERSAMENTO * f);
  const w0 = r2(PATRIMONIO_CHF * f);
  const anni = Array.from({ length: 20 }, (_, i) => i + 1);
  const curva = (r) => anni.map((a) => ({ anno: a, valore: r2(w0 * (1 + r) ** a + contr * 12 * (((1 + r) ** a - 1) / r)) }));
  const p10 = curva(0.01), p50 = curva(0.05), p90 = curva(0.085);
  const fn = r2(SPESE_ANNUE_CHF * 25 * f);
  // probabilita' coerente con la banda: log-normale fra p50 (z = 0) e p90 (z = 1.2816)
  const prob = (a) => {
    const z = (Math.log(fn / p50[a - 1].valore) / Math.log(p90[a - 1].valore / p50[a - 1].valore)) * 1.2816;
    return Math.round((1 / (1 + Math.exp(1.702 * z))) * 1000) / 1000; // approssimazione logistica
  };
  const o = (a) => ({ anni: a, p10: p10[a - 1].valore, p50: p50[a - 1].valore, p90: p90[a - 1].valore });
  return {
    percentili: { p10, p50, p90 }, orizzonti: [o(5), o(10), o(20)],
    prob_fire: [5, 10, 20].map((anni) => ({ anni, probabilita: prob(anni) })),
    fire_number: fn, patrimonio: w0, contributo_mensile: contr, traiettorie: 10000, rendimento_atteso_reale: 0.05,
    assumptions: [
      L("Rendimento atteso DICHIARATO: 5.0% REALE annuo (media geometrica; default = scenario «base» della card FIRE).", "DECLARED expected return: 5.0% REAL per year (geometric mean; default = the \"base\" scenario of the FIRE card)."),
      L(`Patrimonio iniziale W(0) = ${w0.toFixed(2)} ${ccy} al ${OGGI} (dato sintetico).`, `Starting net worth W(0) = ${w0.toFixed(2)} ${ccy} on ${OGGI} (synthetic data).`),
      L("LIMITE dichiarato: campione storico corto — le code sono sottostimate (p10–p90).", "Declared LIMIT: short historical sample — the tails are underestimated (p10–p90)."),
    ],
    elapsed_ms: 388, ...meta(ccy),
  };
}
function liquidity(q) {
  const [, c] = cassa(new URLSearchParams({ ccy: q.get("ccy") || "EUR" }));
  return {
    range: q.get("range") || "YTD", total: c.total, total_eur: r2(c.total / EUR_CHF), fx_incomplete: [], ...meta(c.currency),
    by_currency: [], by_bank: [{ bank: "Example Bank", balance_eur: 0, balance_value: r2(c.total * 0.7) }, { bank: "Demo Bank", balance_eur: 0, balance_value: r2(c.total * 0.3) }],
    cashflow: [], categories: [], recent: [],
  };
}
function savings(q) {
  return { range: q.get("range") || "YTD", months: [], burn_rate: null, avg_saving_rate: null, rules_notes: [], ...meta(q.get("ccy") || "EUR") };
}

const ROTTE = {
  "/api/valute": () => [200, { default: "EUR", allowed: ["EUR", "CHF"], language: LINGUA, timezone: "Europe/Zurich" }],
  // Se la dashboard chiede la password (MOCK_ACCESS=1), come risponde l'API quando control non c'e'.
  "/api/access": () => [200, { login_required: accesso }],
  "/__mock/access": (q) => ((accesso = q.get("on") === "1"), [200, { login_required: accesso }]),
  "/api/cassa": cassa,
  "/api/spese": spese,
  "/api/ready": () => [200, { bank: true, spending: true, nav_days: 500 }],
  "/api/summary": (q) => [200, summary(q)],
  "/api/timeseries": (q) => [200, timeseries(q)],
  "/api/allocation": (q) => [200, allocation(q)],
  "/api/benchmark": (q) => [200, benchmark(q)],
  "/api/dividends": (q) => [200, dividends(q)],
  "/api/costi": (q) => [200, costi(q)],
  "/api/realized": (q) => [200, realized(q)],
  "/api/fire": (q) => [200, fire(q)],
  "/api/montecarlo": (q) => [200, montecarlo(q)],
  "/api/liquidity": (q) => [200, liquidity(q)],
  "/api/savings": (q) => [200, savings(q)],
};

createServer((req, res) => {
  const u = new URL(req.url, "http://x");
  const rispondi = ([st, body]) => {
    res.writeHead(st, { "content-type": "application/json" });
    res.end(JSON.stringify(body));
  };
  const post = /^\/api\/movimenti\/(\d+)\/categoria$/.exec(u.pathname);
  if (req.method === "POST" && post) {
    let dati = "";
    req.on("data", (c) => (dati += c));
    req.on("end", () => {
      let corpo;
      try {
        corpo = JSON.parse(dati);
      } catch {
        return rispondi([422, { detail: "JSON" }]);
      }
      rispondi(correggi(Number(post[1]), corpo, u.searchParams.get("ccy") || "EUR"));
    });
    return;
  }
  if (req.method === "POST" && u.pathname === "/__mock") {
    let dati = "";
    req.on("data", (c) => (dati += c));
    req.on("end", () => {
      try {
        const { language: l, realized: g } = JSON.parse(dati);
        if (g !== undefined) GAPS = g;
        if (l === "it" || l === "en") LINGUA = l;
      } catch {}
      rispondi([200, { language: LINGUA }]);
    });
    return;
  }
  if (req.method !== "GET") return rispondi([405, { detail: "method not allowed" }]);
  const h = ROTTE[u.pathname];
  rispondi(h ? h(u.searchParams) : [404, { detail: "not found" }]);
}).listen(PORTA, HOST, () => console.log(`mock API su ${HOST}:${PORTA} (oggi ${OGGI}, solo NC ${SOLO_NC})`));

// --- servizio chat finto ------------------------------------------------------
if (process.env.MOCK_CHAT !== "0") {
  createServer((req, res) => {
    if (req.url === "/health") {
      res.writeHead(200, { "content-type": "application/json" });
      return res.end(JSON.stringify({ status: "ok" }));
    }
    if (req.url === "/chat" && req.method === "POST") {
      res.writeHead(200, { "content-type": "text/event-stream" });
      const ev = (e, d) => res.write(`event: ${e}\ndata: ${JSON.stringify(d)}\n\n`);
      ev("instradato", { strumento: "spese_per_categoria", parametri: { mese: MESE_CORR } });
      setTimeout(() => {
        const t = totaliMese(MESE_CORR, fattore("EUR"));
        const prime = Object.entries(t.cat).filter(([k]) => !FISSE.has(k)).sort((a, b) => b[1] - a[1]).slice(0, 2);
        ev("dati", { risultato: { totale: t.variabili, categorie: prime.map(([categoria, importo]) => ({ categoria, importo: r2(importo) })) } });
        setTimeout(() => {
          ev("spiegazione", { spiegazione: L(`Questo mese hai speso ${t.variabili.toFixed(2)} EUR in variabili (dato sintetico).`, `This month you spent ${t.variabili.toFixed(2)} EUR on variable spending (synthetic data).`) });
          ev("fine", {});
          res.end();
        }, 200);
      }, 200);
      return;
    }
    res.writeHead(404);
    res.end();
  }).listen(PORTA_CHAT, HOST, () => console.log(`mock chat su ${HOST}:${PORTA_CHAT}`));
}
