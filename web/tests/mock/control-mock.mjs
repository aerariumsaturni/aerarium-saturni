// SERVIZIO IMPOSTAZIONI FINTO (control) con dati inventati, per screenshot e prove a mano.
// Avvio:  node tests/mock/control-mock.mjs [porta=8201]
// Poi:    CONTROL_INTERNAL_URL=http://127.0.0.1:8201 npm start
//
//   MOCK_CONTROL_STATE   unconfigured | login | in | in_expired | in_settings_unreadable | unreadable | throttled | down
//                        (in_expired: /state dice «dentro», ma la prima chiamata a /connectors risponde 401
//                        come a sessione scaduta; poi il servizio torna a «login»)
//                        (default login). Si puo' cambiare a runtime: POST /__mock {"state": "...", "language": "it"}
//   MOCK_CONTROL_LANG    en | it (default en): lingua dichiarata da /state e dei messaggi
//
// Dati inventati: codice di configurazione K7M2-QX9P, password valida «mock-password-1».
// Come il vero control controlla Host e Origin: una scrittura senza X-Forwarded-Host o con un
// Origin diverso riceve 403, cosi' l'inoltro di web si prova davvero. GET /__mock/last mostra gli
// ultimi header ricevuti (solo per le verifiche).

//
// Pagina dei connettori: righe in ogni stato (nomi veri dei fornitori e banche inventate, dati
// inventati). POST /__mock {"flow": {...}} cambia l'esito dei percorsi; {"state": ...} riporta tutto
// all'inizio. Chiavi di `flow`:
//   rows      full | nobank | nokeys | session | database (default full)
//   start     automatic | paste | suggested | unregistered | unregistered_own | <codice di errore>
//             (unregistered*: dopo `checks` controlli risulta registrato, come «automatic»/«paste»)
//   checks    quante volte «Controlla di nuovo» trova l'indirizzo ancora mancante (default 1)
//   complete  lista di esiti in ordine, l'ultimo si ripete: ok | <codice di errore>
//   update    ok | partial | failed | refused     updateMs: durata (default 4000)
//   completeMs, startMs, uploadMs: ritardi
//   remote    accesso da remoto: not_running | off | known | starting | login | approval | https | active |
//             outside (default off). Dopo «Accendi» passa da solo: starting, login, active
//   remoteError  auth_key | no_answer | serve | not_removed | wanted     remoteMs: durata di un passo (default 1500)
//   remoteProtected  true: tutta la dashboard chiede la password (default: il valore salvato in Generali)
//   upload    ok | none | <codice di errore>      key: ok | <codice di errore>
//   left      true: una banca con due conti che l'accesso non comprende piu'
//   long      true: una banca con un nome molto lungo, da rinnovare
//   base      APP_BASE_URL dell'installazione (default nessuno)     onoffMs: ritardo di accendi e spegni
//   onoff     ok | <codice di errore>
// GET /__mock/log: le richieste ricevute (metodo, percorso, corpo) dall'ultimo {"state"}.
// I testi degli errori e delle righe sono quelli veri di control/locales.

import { createServer } from "node:http";
import { readFileSync } from "node:fs";
import { creaImpostazioni4b } from "./impostazioni-4b.mjs";

const PORTA = Number(process.argv[2] ?? 8201);
const CODICE = "K7M2QX9P";
const PASSWORD = "mock-password-1";
const COOKIE = "aerarium_session";

let modo = process.env.MOCK_CONTROL_STATE ?? "login";
let lingua = process.env.MOCK_CONTROL_LANG ?? "en";
let sessione = false; // login fatto dal browser
let configurata = modo !== "unconfigured";
let ultimi = null;
let logoutFallisce = false; // POST /__mock {"logoutFails": true}: /logout risponde 500

const TESTI = {
  en: { wrong_password: "The password is not correct.", wrong_code: "The setup code is not correct.", login_required: "Log in to continue.",
    forbidden_origin: "The request came from another page and was refused.", forbidden_host: "The settings cannot be used from this address.",
    too_many_attempts: "Too many wrong attempts. Try again in {s} seconds.", not_found: "This address does not exist.", bad_request: "The request is not valid." },
  it: { wrong_password: "La password non è corretta.", wrong_code: "Il codice non è corretto.", login_required: "Accedi per continuare.",
    forbidden_origin: "La richiesta arrivava da un'altra pagina ed è stata rifiutata.", forbidden_host: "Le impostazioni non si possono usare da questo indirizzo.",
    too_many_attempts: "Troppi tentativi sbagliati. Riprova fra {s} secondi.", not_found: "Questo indirizzo non esiste.", bad_request: "La richiesta non è valida." },
};

// --- connettori --------------------------------------------------------------------------------
const leggi = (p) => JSON.parse(readFileSync(new URL(`../../../${p}`, import.meta.url), "utf8"));
const CATALOGHI = Object.fromEntries(["en", "it"].map((l) => [l, Object.assign({}, ...["core", "control", "scheduler", "connectors/enablebanking", "connectors/ibkr", "connectors/alpiancsv", "connectors/benchmark"].map((d) => leggi(`${d}/locales/${l}.json`)))]));
const tr = (k, p = {}) => (CATALOGHI[lingua][k] ?? k).replace(/\{(\w+)\}/g, (_, n) => p[n] ?? `{${n}}`);
const riga = (k, p) => tr(`control.connector.${k}`, p);
const GIORNO = 86_400_000;
const fra = (giorni, ore = 0) => new Date(Date.now() + giorni * GIORNO + ore * 3_600_000).toISOString().replace("Z", "+00:00");
const soloGiorno = (giorni) => fra(giorni).slice(0, 10);
const data = (iso) => new Intl.DateTimeFormat(lingua === "it" ? "it-IT" : "en-US", { timeZone: "Europe/Rome", ...(lingua === "it" ? { day: "2-digit", month: "2-digit" } : { day: "numeric", month: "short" }), year: "numeric" }).format(new Date(iso));

let remoto; // {on, name, da, known, chiave}
let flow, spente, scadenze, richiesta, prossima, valori, visti, controlli, esiti, accesi, chiave, quota, pendenti, chiusi;
function azzera() {
  flow = {};
  spente = new Set(["bank:paypal"]);
  scadenze = { "Revolut": fra(3, 1), "Buddy Bank": fra(92), "Example Bank": fra(60) };
  accesi = { "Revolut": 3, "Buddy Bank": 2, "Example Bank": 2, "PayPal": 1 };
  richiesta = null; // {id, riga, fine, esito}
  prossima = 1;
  remoto = null;
  visti = [];
  controlli = 0;
  esiti = null;
  chiave = true;
  quota = new Set(["bank:example-bank"]);
  pendenti = new Set();
  chiusi = new Set();
  valori = {
    ENABLEBANKING_APP_ID: { v: "11111111-2222-3333-4444-555555555555", s: "env" }, ENABLEBANKING_TX_HISTORY_DAYS: { v: "89", s: "default" },
    ENABLEBANKING_REDIRECT_URL: { v: "https://localhost:8443/callback", s: "default" }, PROVIDER_ENABLEBANKING_ACCOUNT_STALE_DAYS: { v: "3", s: "default" },
    IBKR_FLEX_TOKEN: { v: "invented-token-ab", s: "env" }, IBKR_FLEX_QUERY_ID: { v: "100200", s: "page" }, PROVIDER_IBKR_FRESHNESS_DAYS: { v: "4", s: "default" },
    ALPIAN_UPLOAD_TOKEN: { v: "", s: "default" }, PROVIDER_BENCHMARK_FRESHNESS_DAYS: { v: "7", s: "default" },
  };
}
azzera();

const etichetta = (k) => (k.endsWith("_FRESHNESS_DAYS") ? "setting.provider_freshness" : `setting.${k}`);
const voce = (k, o = {}) => ({ key: k, type: "str", label: tr(`${etichetta(k)}.label`), help: tr(`${etichetta(k)}.help`, { provider: "Interactive Brokers" }),
  set: !!valori[k]?.v, secret: false, source: valori[k]?.s ?? "default", env_only: false, allow_empty: false, optional: k.startsWith("IBKR_FLEX_") || k === "ENABLEBANKING_APP_ID", error: null, value: valori[k]?.v ?? "", ...o });
const segreto = (k) => { const { value, ...resto } = voce(k, { secret: true, masked: valori[k].v ? `…${valori[k].v.slice(-2)}` : null }); return resto; };
const acceso = (p) => ({ key: `PROVIDER_${p}_ENABLED`, type: "bool", label: tr("setting.provider_enabled.label", { provider: p }), help: "", set: true, secret: false, source: "env", env_only: false, error: null, value: "true" });
const GRUPPI = {
  core: () => [{ ...voce("APP_LANGUAGE"), value: lingua }, { ...voce("APP_TIMEZONE"), value: "Europe/Rome", set: true }, { ...voce("APP_BASE_URL"), value: flow.base ?? "" }],
  "provider:enablebanking": () => [voce("ENABLEBANKING_APP_ID"), voce("ENABLEBANKING_PRIVATE_KEY_PATH", { type: "path", env_only: true, value: "secrets/enablebanking_private.pem", set: true }),
    voce("ENABLEBANKING_TX_HISTORY_DAYS", { type: "int" }), voce("ENABLEBANKING_SESSION_FILE", { type: "path", env_only: true, value: "secrets/eb_session.json", set: true }),
    voce("ENABLEBANKING_REDIRECT_URL", { type: "url" }), voce("ENABLEBANKING_BANKS_OFF", { type: "list", value: "paypal" }), voce("PROVIDER_ENABLEBANKING_ACCOUNT_STALE_DAYS", { type: "int" }), acceso("ENABLEBANKING")],
  "provider:ibkr": () => [segreto("IBKR_FLEX_TOKEN"), voce("IBKR_FLEX_QUERY_ID"), acceso("IBKR"), voce("PROVIDER_IBKR_FRESHNESS_DAYS", { type: "int" })],
  "provider:alpiancsv": () => [segreto("ALPIAN_UPLOAD_TOKEN"), acceso("ALPIANCSV")],
  "provider:benchmark": () => [acceso("BENCHMARK"), voce("PROVIDER_BENCHMARK_FRESHNESS_DAYS", { type: "int" })],
};
const DEFAULT_ENV = { IBKR_FLEX_QUERY_ID: { v: "100100", s: "env" }, IBKR_FLEX_TOKEN: { v: "invented-token-ab", s: "env" } };

const manca = (k, o) => ({ key: k, label: tr(`setting.${k}.label`), help: tr(`setting.${k}.help`), secret: false, upload: false, ...o });
const chiaviMancanti = () => [
  ...(valori.ENABLEBANKING_APP_ID.v ? [] : [manca("ENABLEBANKING_APP_ID")]),
  ...(chiave ? [] : [manca("ENABLEBANKING_PRIVATE_KEY_PATH", { upload: true })]),
];
const base = (o) => ({ bank: null, country: null, logo: null, kind: "automatic", state: "works", summary: riga("works.summary"), detail: null, fix_steps: null, technical: null,
  last_update: null, consent_from: null, consent_until: null, left_out: [], accounts: null, actions: [], missing: [], update_available_at: null, request_id: null, ...o });
const spenta = { state: "off", get summary() { return riga("off.summary"); }, get detail() { return riga("off.detail"); }, fix_steps: null, technical: null };
const condizioni = (id) => (CATALOGHI[lingua][`${id}.terms`] ? { fix_steps: tr(`${id}.terms`) } : {});

const LUNGA = "Cassa di Risparmio di Esempio - Südtiroler Beispielkasse";
function banca(nome, logo, extra = {}) {
  const id = `bank:${nome.toLowerCase().replace(/\W+/g, "-")}`;
  const giorni = Math.floor((new Date(scadenze[nome] ?? fra(80)) - Date.now()) / GIORNO);
  const vicina = giorni <= 7;
  const r = base({ id, provider: "enablebanking", bank: nome, country: "IT", name: nome, logo, accounts: accesi[nome] ?? 2, last_update: fra(0, -3),
    consent_from: new Date(new Date(scadenze[nome] ?? fra(80)) - (nome === "PayPal" || nome === "Buddy Bank" ? 180 : 90) * GIORNO).toISOString(), consent_until: scadenze[nome] ?? fra(80), actions: vicina ? ["renew", "update", "manage", "turn_off"] : ["update", "renew", "manage", "turn_off"], missing: chiaviMancanti(),
    update_available_at: quota.has(id) ? fra(0, 19) : null, ...(vicina ? { state: "attention", summary: riga(giorni === 1 ? "expiring.days_one" : "expiring.days", { count: giorni }),
      detail: riga("expiring.detail", { date: data(scadenze[nome]) }), fix_steps: riga("expiring.fix") } : {}), ...extra });
  return r;
}
function righe() {
  if (flow.rows === "nobank" || flow.rows === "nokeys" || flow.rows === "session") {
    const m = chiaviMancanti();
    const s = flow.rows === "session" ? { state: "attention", summary: riga("session.summary"), detail: riga("session.detail"), fix_steps: riga("session.fix"), actions: ["manage", "turn_off"] }
      : m.length ? { state: "setup", summary: riga("setup.summary"), detail: riga("setup.detail", { names: m.map((x) => x.label).join(", ") }), fix_steps: tr("enablebanking.setup_help"), actions: ["connect", "manage", "turn_off"] }
      : { state: "setup", summary: riga("no_bank.summary"), detail: riga("no_bank.detail"), actions: ["connect", "manage", "turn_off"] };
    if (!Object.keys(scadenze).some((n) => n.startsWith("Nuova"))) return [base({ id: "enablebanking", provider: "enablebanking", name: tr("enablebanking.name"), missing: m, ...s }), ...altre()];
    return [...Object.keys(scadenze).filter((n) => n.startsWith("Nuova")).map((n) => banca(n, null)), ...altre()];
  }
  const nuove = Object.keys(scadenze).filter((n) => !["Revolut", "Buddy Bank", "Example Bank", "PayPal"].includes(n)).map((n) => banca(n, null));
  if (flow.long) nuove.push(banca(LUNGA, null, { state: "attention", summary: riga("expiring.today"), detail: null, actions: ["renew", "update", "manage", "turn_off"] }));
  return [banca("Buddy Bank", "buddy-bank"), banca("Revolut", "revolut"), banca("Example Bank", null),
    banca("Demo Bank", null, { state: "attention", accounts: 3, actions: ["update", "renew", "manage", "turn_off"], consent_until: fra(40), last_update: soloGiorno(-9), technical: "skipped=2 total=3, HTTP 500 x1",
      summary: riga("partial.summary", { count: 2 }), detail: riga("partial.detail"), fix_steps: riga("partial.fix") }),
    ...lasciati(), ...nuove, banca("PayPal", "paypal"),
    base({ id: "bank:unassigned", provider: "enablebanking", name: riga("unassigned.name"), accounts: 1, last_update: fra(-1), detail: riga("unassigned.detail"), actions: ["update", "turn_off"] }), ...altre()];
}
// flow.left: una banca rinnovata con meno conti di prima.
function lasciati() {
  if (!flow.left) return [];
  const left_out = [{ id: 11, currency: "USD", balance: 12.5, date: soloGiorno(-70) }, { id: 13, currency: "MXN", balance: 180, date: soloGiorno(-200) }].filter((c) => !chiusi.has(c.id));
  return [banca("Sample Savings", null, { consent_from: fra(-1), consent_until: fra(89), left_out, ...(left_out.length ? { state: "attention", summary: riga(left_out.length === 1 ? "outside.summary_one" : "outside.summary", { count: left_out.length }), detail: riga("outside.detail"), fix_steps: riga("outside.fix") } : {}) })];
}
function altre() {
  const lacking = valori.IBKR_FLEX_TOKEN.v ? [] : [manca("IBKR_FLEX_TOKEN", { secret: true })];
  return [
    base({ id: "ibkr", provider: "ibkr", name: tr("ibkr.name"), logo: "interactive-brokers", accounts: 1, last_update: fra(0, -3), actions: ["update", "manage", "turn_off"],
      ...(lacking.length ? { missing: lacking, state: "setup", summary: riga("setup.summary"), detail: riga("setup.detail", { names: lacking[0].label }), fix_steps: tr("ibkr.setup_help"), actions: ["manage", "turn_off"] } : {}) }),
    base({ id: "alpiancsv", provider: "alpiancsv", kind: "manual", name: tr("alpiancsv.name"), logo: "alpian", accounts: 1, last_update: fra(-4), detail: riga("statement.detail", { date: data(fra(-6)) }), actions: ["upload", "manage", "turn_off"] }),
    base({ id: "benchmark", provider: "benchmark", name: tr("benchmark.name"), logo: "msci", last_update: fra(0, -3), actions: ["update", "manage", "turn_off"] }),
  ];
}
const elenco = () => righe().map((r) => {
  const a = spente.has(r.id) ? { ...r, ...spenta, ...condizioni(r.id), state: "off", actions: r.id === "enablebanking" ? ["turn_on", "connect", "manage"] : r.actions.includes("manage") ? ["turn_on", "manage"] : ["turn_on"], update_available_at: null } : r;
  return { ...a, request_id: richiesta && richiesta.riga === r.id && Date.now() < richiesta.fine ? richiesta.id : null };
});
const BANCHE = [LUNGA, "Banca Esempio", "Banca Inventata", "Banco di Prova", "Buddy Bank", "Cassa di Esempio", "Crédit Démo", "Credito Finto", "Demo Bank", "Example Bank", "Istituto Campione", "Nuova Banca Demo", "PayPal", "Revolut", "Sample Savings"];
const pausa = (ms) => new Promise((ok) => setTimeout(ok, ms ?? 0));
// 4b: avvisi, orari, AI, backup, generali, stato (impostazioni-4b.mjs). `json` e `rifiuta` sono dichiarate piu' sotto.
const b4 = creaImpostazioni4b({
  tr: (k, p) => tr(k, p), json: (...a) => json(...a), rifiuta: (...a) => rifiuta(...a), fra, pausa,
  lingua: () => lingua, base: () => flow.base ?? "", impostaLingua: (l) => { lingua = l; },
});

// Le risposte delle rotte dei connettori; null = rotta sconosciuta.
async function connettori(req, res, url, grezzo, dati) {
  const p = decodeURIComponent(url.pathname);
  const rotta = `${req.method} ${p}`;
  if (/ \/remote(\/logout)?$/.test(rotta)) return accessoRemoto(res, rotta, dati);
  if (rotta === "GET /connectors") return flow.rows === "database" ? rifiuta(res, 503, "database_unavailable") : json(res, 200, elenco());
  if (rotta === "GET /settings") return json(res, 200, GRUPPI[url.searchParams.get("group")]?.() ?? []);
  if (rotta === "PUT /settings") {
    const errori = {};
    for (const [k, v] of Object.entries(dati.set ?? {})) {
      if (!v.trim()) errori[k] = tr("control.invalid.empty");
      else if (/_DAYS$/.test(k) && !/^\d+$/.test(v)) errori[k] = tr("control.invalid.int_range", { minimum: 1, maximum: 89 });
    }
    if (Object.keys(errori).length) return rifiuta(res, 422, "invalid_settings", { fields: errori });
    for (const [k, v] of Object.entries(dati.set ?? {})) valori[k] = { v, s: "page" };
    for (const k of dati.remove ?? []) valori[k] = { v: "", s: "page" };
    for (const k of dati.reset ?? []) valori[k] = DEFAULT_ENV[k] ?? { v: "", s: "default" };
    return json(res, 200, GRUPPI[url.searchParams.get("group")]?.() ?? []);
  }
  const m = p.match(/^\/connectors\/(.+)\/(enabled|update|closed)$/);
  if (m && req.method === "POST") {
    const r = elenco().find((x) => x.id === m[1]);
    if (!r) return rifiuta(res, 404, "unknown_connector");
    if (m[2] === "closed") {
      for (const id of dati.accounts) chiusi.add(id);
      return json(res, 200, { id: r.id, closed: dati.accounts });
    }
    if (m[2] === "enabled") {
      await pausa(flow.onoffMs);
      if (flow.onoff && flow.onoff !== "ok") return rifiuta(res, 500, flow.onoff);
      if (dati.enabled) spente.delete(r.id); else spente.add(r.id);
      return json(res, 200, { id: r.id, enabled: dati.enabled });
    }
    if (r.update_available_at || flow.quota) {
      quota.add(r.id);
      return rifiuta(res, 409, "over_quota", { update_available_at: fra(0, 19) }, { when: data(fra(0, 19)) });
    }
    if (!r.request_id) richiesta = { id: prossima++, riga: r.id, fine: Date.now() + (flow.updateMs ?? 4000), esito: flow.update ?? "ok" };
    return json(res, 202, { request_id: richiesta.id });
  }
  const q = p.match(/^\/requests\/(\d+)$/);
  if (q && req.method === "GET") {
    if (!richiesta || richiesta.id !== +q[1]) return rifiuta(res, 404, "not_found");
    if (Date.now() < richiesta.fine) return json(res, 200, { status: "running", detail: null });
    const detail = { failed: tr("scheduler.request.exit", { code: 1 }), partial: tr("scheduler.request.partial"), refused: tr("scheduler.request.source_off") }[richiesta.esito] ?? null;
    if (richiesta.esito === "ok") quota.add(richiesta.riga);
    return json(res, 200, { status: richiesta.esito, detail });
  }
  if (rotta === "GET /banks") {
    if (chiaviMancanti().length) return rifiuta(res, 409, "not_set_up", { missing: chiaviMancanti() });
    return json(res, 200, BANCHE.map((name) => ({ name, country: url.searchParams.get("country") })));
  }
  if (rotta === "POST /banks/start") {
    await pausa(flow.startMs ?? 200);
    const s = flow.start ?? "paste";
    const proprio = `http${"s"}://demo.example.com/settings/connectors/callback`;
    const incolla = "https://localhost:8443/callback";
    const risposta = (o) => json(res, 200, { url: `https://bank.example.com/approve?state=${stato1()}&bank=${encodeURIComponent(dati.bank)}`, return: "paste", redirect_url: incolla, redirect_registered: true, suggested_redirect_url: null, ...o });
    const stato1 = () => { const st = `mock-state-${pendenti.size + 1}`; pendenti.add(st); banca_scelta = dati.bank; return st; };
    if (s.startsWith("unregistered") && controlli++ < (flow.checks ?? 1)) return json(res, 200, { url: null, return: "paste", redirect_url: incolla, redirect_registered: false, suggested_redirect_url: s === "unregistered_own" ? proprio : null });
    if (s === "automatic" || s === "unregistered_own") return risposta({ return: "automatic", redirect_url: proprio });
    if (s === "suggested") return risposta({ suggested_redirect_url: proprio });
    if (s === "bad_url") return risposta({ url: "javascript:alert(1)" });
    if (s === "paste" || s === "unregistered") return risposta({});
    return rifiuta(res, 502, s);
  }
  if (rotta === "POST /banks/complete") {
    await pausa(flow.completeMs ?? 300);
    let indirizzo;
    try { indirizzo = new URL(dati.url); } catch { return rifiuta(res, 422, "need_full_address"); }
    if (!indirizzo.searchParams.get("state")) return rifiuta(res, 422, "need_full_address");
    esiti ??= [...(flow.complete ?? ["ok"])];
    const esito = indirizzo.searchParams.has("error") ? "denied" : esiti.length > 1 ? esiti.shift() : esiti[0];
    if (esito !== "ok") return rifiuta(res, { busy: 503, timeout: 504, service: 502, session_file: 503, too_many_attempts: 429 }[esito] ?? 409, esito, esito === "too_many_attempts" ? { retry_after: 20 } : {}, { seconds: 20 });
    const nome = banca_scelta ?? "Revolut";
    scadenze[nome] = fra(89);
    accesi[nome] ??= 2;
    return json(res, 200, { bank: nome, accounts: accesi[nome], consent_until: scadenze[nome] });
  }
  if (rotta === "POST /uploads/alpian") {
    await pausa(flow.uploadMs ?? 300);
    if (req.headers["content-type"] !== "text/csv") return rifiuta(res, 415, "not_csv");
    if (flow.upload && !["ok", "none"].includes(flow.upload)) return rifiuta(res, 422, flow.upload);
    if (!grezzo.includes(",")) return rifiuta(res, 422, "not_a_statement");
    return json(res, 200, { rows: 9, new_rows: flow.upload === "none" ? 0 : 9, last_movement: soloGiorno(-1) });
  }
  if (rotta === "POST /uploads/enablebanking-key") {
    await pausa(flow.uploadMs ?? 300);
    if ((flow.key && flow.key !== "ok") || !grezzo.includes("PRIVATE KEY")) return rifiuta(res, 422, flow.key ?? "not_a_key");
    chiave = true;
    return json(res, 200, { ok: true });
  }
  return null;
}
// Accesso da remoto: indirizzi inventati (in due pezzi: il controllo delle fughe cerca quelli veri).
const RETE = "aerarium.example-net" + ".ts.net";
function accessoRemoto(res, rotta, dati) {
  remoto ??= { on: !["off", "known", "not_running", "outside", undefined].includes(flow.remote), name: "aerarium", known: ["known", "active", "https"].includes(flow.remote), fisso: flow.remote ?? "off" };
  if (rotta !== "GET /remote") {
    if (remoto.fisso === "not_running" && dati.on !== false) return rifiuta(res, 409, "remote_not_running");
    if (dati.on && !/^(?!-)[a-z0-9-]{1,63}$/.test(dati.name ?? "aerarium")) return rifiuta(res, 422, "bad_machine_name");
    if (rotta.endsWith("logout")) remoto.known = false;
    remoto = { ...remoto, on: dati.on === true, name: dati.name ?? remoto.name, da: Date.now(), fisso: null };
    flow.remoteError = undefined;
  }
  const passi = Math.floor((Date.now() - (remoto.da ?? 0)) / (flow.remoteMs ?? 1500));
  let state = remoto.fisso;
  if (state === "known" || state === "outside") state = "off";
  if (state === null) state = remoto.on ? (passi < 1 ? "starting" : passi < 3 && !remoto.known ? "login" : "active") : passi < 1 ? "stopping" : "off";
  if (state === "active") remoto.known = true;
  return json(res, 200, { state, on: remoto.on, name: remoto.name, error: flow.remoteError ?? null, known: remoto.known,
    address: state === "active" ? RETE : null, login_url: state === "login" ? "https://login.tailscale.com/a/invented0001" : null,
    managed_outside: remoto.fisso === "outside", base_url: valori.APP_BASE_URL?.v ?? flow.base ?? "",
    dashboard_protected: flow.remoteProtected ?? b4.protetta() });
}

let banca_scelta = null;
const rifiuta = (res, status, codice, extra = {}, params = {}) => json(res, status, { error: codice, message: tr(`control.error.${codice}`, params), ...extra });

function stato() {
  const inSessione = ["in", "in_expired", "in_settings_unreadable"].includes(modo) || sessione;
  const s = {
    configured: configurata || modo === "unreadable",
    unreadable: modo === "unreadable",
    authenticated: modo !== "unreadable" && modo !== "unconfigured" && modo !== "down" && inSessione,
    language: lingua,
    dashboard_protected: b4.protetta(),
  };
  if (s.authenticated) s.settings_unreadable = modo === "in_settings_unreadable";
  return s;
}

const json = (res, status, body, extra = []) => {
  res.writeHead(status, ["content-type", "application/json", ...extra]);
  res.end(JSON.stringify(body));
  return true;
};
const errore = (res, status, codice, extra = {}, headers = []) =>
  json(res, status, { error: codice, message: (TESTI[lingua][codice] ?? codice).replace("{s}", extra.retry_after ?? ""), ...extra }, headers);

createServer((req, res) => {
  const chunks = [];
  req.on("data", (c) => chunks.push(c));
  req.on("end", async () => {
    const url = new URL(req.url, "http://x");
    const corpo = Buffer.concat(chunks).toString();
    let dati = {};
    try { dati = corpo ? JSON.parse(corpo) : {}; } catch {}

    if (url.pathname === "/__mock/log") return json(res, 200, visti);
    if (url.pathname === "/__mock/last") return json(res, 200, ultimi);
    if (url.pathname === "/__mock" && req.method === "POST") {
      if (dati.state) { modo = dati.state; configurata = modo !== "unconfigured"; sessione = false; azzera(); b4.azzera(); banca_scelta = null; }
      if (dati.flow) {
        b4.flow(dati.flow);
        flow = { ...flow, ...dati.flow };
        if ("complete" in dati.flow) esiti = null;
        if ("start" in dati.flow) controlli = 0;
        if (dati.flow.rows === "nokeys") { valori.ENABLEBANKING_APP_ID = { v: "", s: "default" }; chiave = false; }
        if (dati.flow.noQuota) quota.clear();
      }
      if (dati.language) lingua = dati.language;
      if ("logoutFails" in dati) logoutFallisce = !!dati.logoutFails;
      return json(res, 200, { state: modo, language: lingua });
    }
    ultimi = { method: req.method, path: url.pathname, headers: req.headers };
    if (url.pathname !== "/state") visti.push({ method: req.method, path: decodeURIComponent(url.pathname) + url.search, body: /password/.test(corpo) ? null : corpo.slice(0, 2000), at: Date.now() });

    if (modo === "down") { res.writeHead(503, { "content-type": "text/plain" }); return res.end("Service Unavailable"); }

    // Come Guard di control: Host (X-Forwarded-Host) e, per le scritture, Origin uguale.
    const host = req.headers["x-forwarded-host"] ?? req.headers.host ?? "";
    if (!/^(localhost|127\.0\.0\.1|\[::1\])(:\d+)?$|\.ts\.net(:\d+)?$/.test(host)) return errore(res, 403, "forbidden_host");
    if (req.method !== "GET") {
      const proto = req.headers["x-forwarded-proto"] ?? "http";
      const origin = (req.headers.origin ?? "").replace(/^https?:\/\//, "");
      const norm = (h, p) => (/:\d+$/.test(h) ? h : `${h}:${p === "https" ? 443 : 80}`);
      if (!req.headers.origin || norm(origin, proto) !== norm(host, proto)) return errore(res, 403, "forbidden_origin");
    }

    const aperta = stato().authenticated;
    const cookie = `${COOKIE}=mock-session; Max-Age=43200; Path=/; HttpOnly; SameSite=Strict`;

    if (url.pathname === "/state" && req.method === "GET") return json(res, 200, stato());
    if (url.pathname === "/setup" && req.method === "POST") {
      if (modo === "throttled") return errore(res, 429, "too_many_attempts", { retry_after: 42 }, ["retry-after", "42"]);
      if (configurata) return errore(res, 409, "already_configured");
      if (String(dati.code ?? "").replace(/[-\s]/g, "").toUpperCase() !== CODICE) return errore(res, 401, "wrong_code");
      if ([...String(dati.password ?? "")].length < 10) return errore(res, 422, "bad_password_length");
      configurata = true; sessione = true; modo = "login";
      return json(res, 200, stato(), ["set-cookie", cookie]);
    }
    if (url.pathname === "/login" && req.method === "POST") {
      if (modo === "throttled") return errore(res, 429, "too_many_attempts", { retry_after: 42 }, ["retry-after", "42"]);
      if (!configurata) return errore(res, 409, "not_configured");
      if (dati.password !== PASSWORD) return errore(res, 401, "wrong_password");
      sessione = true;
      return json(res, 200, stato(), ["set-cookie", cookie]);
    }
    if (url.pathname === "/logout" && req.method === "POST") {
      if (logoutFallisce) return errore(res, 500, "internal");
      sessione = false;
      if (modo === "in" || modo === "in_settings_unreadable") modo = "login";
      return json(res, 200, { authenticated: false }, ["set-cookie", `${COOKIE}=; Max-Age=0; Path=/; HttpOnly; SameSite=Strict`]);
    }
    if (url.pathname === "/connectors" && modo === "in_expired") {
      modo = "login"; sessione = false; // la sessione e' scaduta nel frattempo
      return errore(res, 401, "login_required");
    }
    if (!aperta && url.pathname !== "/banks/complete") return errore(res, 401, "login_required");
    if ((await b4.rotta(req, res, url, corpo, dati)) !== null) return;
    if ((await connettori(req, res, url, corpo, dati)) !== null) return;
    return errore(res, 404, "not_found");
  });
}).listen(PORTA, "127.0.0.1", () => console.log(`control finto su 127.0.0.1:${PORTA} (${modo}, ${lingua})`));
