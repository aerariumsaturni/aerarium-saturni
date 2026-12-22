// Screenshot di ogni schermata delle impostazioni, in en e it, chiaro e scuro, a 1440 e 390 px.
// Uso: node tests/mock/screenshot-settings.mjs <web-url> <control-mock-url> <cartella-out> [larghezze]
//   es.: node tests/mock/screenshot-settings.mjs http://127.0.0.1:3011 http://127.0.0.1:8201 /cartella/assoluta
//   misure opzionali, es. 1100x800,900x800,360x740; il default e' "1440x900,390x844".
//   SCENE=login,connettori limita le scene; LINGUE=en limita le lingue.
// SOLO con control-mock.mjs e api-mock.mjs: dati inventati, mai dati reali.
import { mkdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { avviaChrome, client } from "./screenshot.mjs";

const [base, mock, out, misure = "1440x900,390x844"] = process.argv.slice(2);
if (!/^https?:\/\/[^/]+$/.test(base ?? "") || !/^https?:\/\/[^/]+$/.test(mock ?? "") || !out?.startsWith("/")) {
  console.error("uso: node tests/mock/screenshot-settings.mjs http://127.0.0.1:3011 http://127.0.0.1:8201 /cartella/assoluta [1440x900,390x844]");
  process.exit(2);
}
mkdirSync(out, { recursive: true });
const SOLO = process.env.SCENE?.split(",");
const LINGUE = process.env.LINGUE?.split(",") ?? ["en", "it"];
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

// Ogni scena: stato del servizio finto, percorso, e che cosa fare sulla pagina dopo il caricamento.
// Le pagine dei connettori si fotografano per intero (lo schermo si allunga quanto il contenuto).
const C = "/settings/connectors";
const R = `${C}/callback?state=mock-state-1&code=mock-code`;
const riga = (id, azione) => `[data-connector="${id}"] [data-action=${azione}]`;
const RINNOVA = ["clic", riga("bank:revolut", "renew")];
const REMOTO = "/settings/remote";
const RETE = "aerarium.example-net" + ".ts.net";
const INCOLLA = ["campo", "[name=address]", "https://localhost:8443/callback?state=mock-state-1&code=mock-code"];
const A = "/settings/alerts";
const O = "/settings/schedule";
const I = "/settings/ai";
const B = "/settings/backup";
const G = "/settings/general";
const S = "/settings/status";
const SCENE = [
  { nome: "setup", stato: "unconfigured" },
  { nome: "setup-errore", stato: "unconfigured", agisci: [["campo", "input[name=code]", "k7m2"], ["campo", "input[name=password]", "corta"], ["invia"]] },
  { nome: "login", stato: "login" },
  { nome: "login-password-visibile", stato: "login", agisci: [["campo", "input[name=password]", "mock-password-1"], ["clic", "form button[aria-pressed]"]] },
  { nome: "login-errore", stato: "login", agisci: [["campo", "input[name=password]", "sbagliata-sbagliata"], ["invia"]] },
  { nome: "login-attesa", stato: "throttled", agisci: [["campo", "input[name=password]", "sbagliata-sbagliata"], ["invia"]] },
  { nome: "login-dimenticata", stato: "login", agisci: [["clic", "summary"]] },
  { nome: "connettori", stato: "in", percorso: C },
  { nome: "conti-lasciati", stato: "in", percorso: C, flow: { left: true } },
  { nome: "connettori-vuoto", stato: "in", percorso: C, flow: { rows: "nobank" } },
  { nome: "connettori-errore", stato: "in", percorso: C, flow: { rows: "database" } },
  { nome: "aggiorna-in-corso", stato: "in", percorso: C, flow: { updateMs: 60000 }, agisci: [["clic", riga("ibkr", "update")]] },
  { nome: "aggiorna-fallito", stato: "in", percorso: C, flow: { updateMs: 100, update: "failed" }, agisci: [["clic", riga("ibkr", "update")], ["aspetta", 3500]] },
  { nome: "rinnova-automatico", stato: "in", percorso: C, flow: { start: "automatic" }, agisci: [RINNOVA] },
  { nome: "rinnova-incolla", stato: "in", percorso: C, flow: { start: "suggested" }, agisci: [RINNOVA, ["campo", "[name=address]", "code=1"], ["invia", "[data-panel] form"]] },
  { nome: "rinnova-attesa", stato: "in", percorso: C, flow: { completeMs: 60000 }, agisci: [RINNOVA, INCOLLA, ["invia", "[data-panel] form"]] },
  { nome: "rinnova-fatto", stato: "in", percorso: C, agisci: [RINNOVA, INCOLLA, ["invia", "[data-panel] form"], ["aspetta", 800]] },
  { nome: "rinnova-negato", stato: "in", percorso: C, flow: { complete: ["denied"] }, agisci: [RINNOVA, INCOLLA, ["invia", "[data-panel] form"], ["aspetta", 800]] },
  { nome: "nome-lungo", stato: "in", percorso: C, flow: { long: true }, agisci: [["clic", riga("bank:cassa-di-risparmio-di-esempio-s-dtiroler-beispielkasse", "renew")], ["aspetta", 400]] },
  { nome: "rinnova-scaduto", stato: "in", percorso: C, flow: { complete: ["timeout"] }, agisci: [RINNOVA, INCOLLA, ["invia", "[data-panel] form"], ["aspetta", 800]] },
  { nome: "ritorno-tempo", stato: "login", percorso: R, flow: { complete: ["timeout"] } },
  { nome: "aggiungi-chiave-https", stato: "in", percorso: C, flow: { rows: "nokeys", base: "https://demo.example.com" }, agisci: [["clic", riga("enablebanking", "connect")], ["aspetta", 400], ["clic", "[data-panel] summary"]] },
  { nome: "rinnova-non-registrato", stato: "in", percorso: C, flow: { start: "unregistered_own", checks: 9 }, agisci: [RINNOVA, ["clic", "[data-panel] summary"]] },
  { nome: "aggiungi-chiave", stato: "in", percorso: C, flow: { rows: "nokeys" }, agisci: [["clic", riga("enablebanking", "connect")], ["invia", "[data-panel] form"]] },
  { nome: "aggiungi-banca", stato: "in", percorso: C, agisci: [["clic", "[data-action=add]"], ["scegli", "[data-panel] select", "IT"], ["aspetta", 600]] },
  { nome: "gestisci-broker", stato: "in", percorso: C, agisci: [["clic", riga("ibkr", "manage")], ["aspetta", 400], ["clic", "[data-panel] summary"], ["clic", "[data-field=replace]"]] },
  { nome: "gestisci-banca", stato: "in", percorso: C, agisci: [["clic", riga("bank:buddy-bank", "manage")], ["aspetta", 400], ["clic", "[data-panel] summary"]] },
  { nome: "gestisci-rimuovi", stato: "in", percorso: C, agisci: [["clic", riga("ibkr", "manage")], ["aspetta", 400], ["clic", "[data-field=remove]"]] },
  { nome: "spegni", stato: "in", percorso: C, agisci: [["clic", riga("ibkr", "manage")], ["aspetta", 400], ["clic", "[data-panel] [data-action=turn_off]"]] },
  { nome: "carica", stato: "in", percorso: C, agisci: [["clic", riga("alpiancsv", "upload")], ["file", "[data-panel] input[type=file]"], ["invia", "[data-panel] form"], ["aspetta", 600]] },
  { nome: "carica-errore", stato: "in", percorso: C, agisci: [["clic", riga("alpiancsv", "upload")], ["invia", "[data-panel] form"]] },
  { nome: "ritorno-attesa", stato: "login", percorso: R, flow: { completeMs: 60000 } },
  { nome: "ritorno-fatto", stato: "login", percorso: R },
  { nome: "ritorno-occupato", stato: "login", percorso: R, flow: { complete: ["busy"] } },
  { nome: "ritorno-negato", stato: "login", percorso: R, flow: { complete: ["denied"] } },
  { nome: "ritorno-scaduto", stato: "login", percorso: R, flow: { complete: ["expired_state"] } },
  { nome: "ritorno-altra-banca", stato: "login", percorso: R, flow: { complete: ["wrong_bank"] } },
  { nome: "ritorno-servizio", stato: "login", percorso: R, flow: { complete: ["service"] } },
  { nome: "ritorno-ricaricato", stato: "login", percorso: "/settings/connectors/callback" },
  { nome: "remoto-spento", stato: "in", percorso: REMOTO, flow: { remote: "off" } },
  { nome: "remoto-noto", stato: "in", percorso: REMOTO, flow: { remote: "known" } },
  { nome: "remoto-accendi", stato: "in", percorso: REMOTO, flow: { remote: "off" }, agisci: [["clic", "[data-action=turn_on]"]] },
  { nome: "remoto-accendi-errore", stato: "in", percorso: REMOTO, flow: { remote: "off" }, agisci: [["clic", "[data-action=turn_on]"], ["clic", "[data-panel] summary"], ["campo", "[name=name]", " Casa Mia"], ["campo", "[name=auth_key]", "abc"], ["invia", "[data-panel] form"]] },
  { nome: "remoto-collegamento", stato: "in", percorso: REMOTO, flow: { remote: "starting" } },
  { nome: "remoto-senza-risposta", stato: "in", percorso: REMOTO, flow: { remote: "starting", remoteError: "no_answer" } },
  { nome: "remoto-accesso", stato: "in", percorso: REMOTO, flow: { remote: "login" } },
  { nome: "remoto-chiave-rifiutata", stato: "in", percorso: REMOTO, flow: { remote: "login", remoteError: "auth_key" } },
  { nome: "remoto-approvazione", stato: "in", percorso: REMOTO, flow: { remote: "approval" } },
  { nome: "remoto-https", stato: "in", percorso: REMOTO, flow: { remote: "https" } },
  { nome: "remoto-attivo", stato: "in", percorso: REMOTO, flow: { remote: "active" } },
  { nome: "remoto-usa", stato: "in", percorso: REMOTO, flow: { remote: "active" }, agisci: [["clic", "[data-action=use]"]] },
  { nome: "remoto-spegni", stato: "in", percorso: REMOTO, flow: { remote: "active", base: `https://${RETE}` }, agisci: [["clic", "[data-action=turn_off]"]] },
  { nome: "remoto-spegnimento", stato: "in", percorso: REMOTO, flow: { remote: "active", remoteMs: 60000 }, agisci: [["clic", "[data-action=turn_off]"], ["clic", "[data-action=confirm]"]] },
  { nome: "remoto-esci", stato: "in", percorso: REMOTO, flow: { remote: "known" }, agisci: [["clic", "[data-action=leave]"]] },
  { nome: "remoto-manca", stato: "in", percorso: REMOTO, flow: { remote: "not_running" } },
  { nome: "remoto-fuori", stato: "in", percorso: REMOTO, flow: { remote: "outside" } },
  { nome: "file-illeggibile", stato: "in_settings_unreadable", percorso: "/settings/connectors" },
  { nome: "password-illeggibile", stato: "unreadable" },
  { nome: "non-risponde", stato: "down" },
  // --- 4b: avvisi, orari, AI, backup, generali, stato
  { nome: "avvisi", stato: "in", percorso: A },
  { nome: "avvisi-prova-ok", stato: "in", percorso: A, agisci: [["clic", "[data-action=test-email]"], ["aspetta", 2400]] },
  { nome: "avvisi-prova-errore", stato: "in", percorso: A, flow: { test: "auth" }, agisci: [["clic", "[data-action=test-email]"], ["aspetta", 2400], ["clic", "[data-panel-none], main details summary"]] },
  { nome: "avvisi-da-salvare", stato: "in", percorso: A, agisci: [["campo", "[name=NOTIFY_EMAIL_TO]", "mario@example.com"]] },
  { nome: "avvisi-errore-campo", stato: "in", percorso: A, agisci: [["campo", "[name=NOTIFY_EMAIL_TO]", "non-un-indirizzo"], ["invia", "form"], ["aspetta", 500]] },
  { nome: "orari", stato: "in", percorso: O },
  { nome: "orari-modifica", stato: "in", percorso: O, agisci: [["scegli", "[data-job=backup] select", "weekly"], ["clic", "[data-job=backup] input[name=backup-day-3]"], ["scegli", "[data-job=report] select", "custom"], ["clic", "[data-job=gate-paypal] input[name=on-gate-paypal]"]] },
  { nome: "orari-salvato", stato: "in", percorso: O, agisci: [["scegli", "[data-job=ingest] select", "weekly"], ["invia", "form"], ["aspetta", 800]] },
  { nome: "ai", stato: "in", percorso: I },
  { nome: "ai-claude", stato: "in", percorso: I, agisci: [["clic", "input[value=claude]"]] },
  { nome: "ai-api", stato: "in", percorso: I, agisci: [["clic", "input[value=anthropic-api]"]] },
  { nome: "backup", stato: "in", percorso: B },
  { nome: "backup-in-corso", stato: "in", percorso: B, flow: { backupMs: 60000 }, agisci: [["clic", "[data-action=backup]"], ["aspetta", 500]] },
  { nome: "backup-fatto", stato: "in", percorso: B, flow: { backupMs: 300 }, agisci: [["clic", "[data-action=backup]"], ["aspetta", 4500]] },
  { nome: "backup-fallito", stato: "in", percorso: B, flow: { backupMs: 300, backup: "failed", lastBackup: "failed" }, agisci: [["clic", "[data-action=backup]"], ["aspetta", 4500]] },
  { nome: "backup-vuoto", stato: "in", percorso: B, flow: { nodumps: true, lastBackup: "never" } },
  { nome: "generali", stato: "in", percorso: G },
  { nome: "generali-protezione", stato: "in", percorso: G, agisci: [["clic", "input[name=DASHBOARD_LOGIN_REQUIRED]"]] },
  { nome: "generali-errore", stato: "in", percorso: G, agisci: [["campo", "[name=APP_TIMEZONE]", "!!"], ["invia", "form"], ["aspetta", 500]] },
  { nome: "stato", stato: "in", percorso: S },
  { nome: "stato-problemi", stato: "in", percorso: S, flow: { checks: "problems" } },
  { nome: "stato-aggiorna", stato: "in", percorso: S, flow: { checks: "problems" }, agisci: [["clic", "[data-action=update-database]"]] },
  { nome: "stato-importa", stato: "in", percorso: S, agisci: [["file", "[data-import=revolutcsv] input[type=file]"], ["invia", "[data-import=revolutcsv]"], ["aspetta", 500]] },
  { nome: "stato-importa-errore", stato: "in", percorso: S, agisci: [["invia", "[data-import=buddybankpdf]"]] },
  // Una pagina del cruscotto, per vedere l'ingranaggio accanto al selettore valuta (non e' una schermata
  // delle impostazioni: SCENE=cassa).
  { nome: "cassa", stato: "login", percorso: "/", fuori: true },
];

async function valuta(c, espressione) {
  const r = await c.send("Runtime.evaluate", { expression: espressione, returnByValue: true, awaitPromise: true });
  return r.result?.value;
}

async function agisci(c, passi) {
  for (const [tipo, sel, testo] of passi) {
    if (tipo === "campo") {
      await valuta(c, `document.querySelector(${JSON.stringify(sel)}).focus()`);
      await c.send("Input.insertText", { text: testo });
    } else if (tipo === "clic") {
      await valuta(c, `document.querySelector(${JSON.stringify(sel)}).click()`);
    } else if (tipo === "invia") {
      await valuta(c, `document.querySelector(${JSON.stringify(sel ?? "form")}).requestSubmit()`);
    } else if (tipo === "aspetta") {
      await sleep(sel);
    } else if (tipo === "scegli") {
      await valuta(c, `(s=>{Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype,"value").set.call(s,${JSON.stringify(testo)});s.dispatchEvent(new Event("change",{bubbles:true}))})(document.querySelector(${JSON.stringify(sel)}))`);
    } else if (tipo === "file") {
      await valuta(c, `(i=>{const d=new DataTransfer();d.items.add(new File(["date,amount\\n"],"statement.csv",{type:"text/csv"}));i.files=d.files;i.dispatchEvent(new Event("change",{bubbles:true}))})(document.querySelector(${JSON.stringify(sel)}))`);
    }
    await sleep(sel?.includes?.("renew") ? 700 : 250);
  }
  await sleep(900);
}

const { proc, ws } = await avviaChrome();
const c = client(ws);
await c.send("Page.enable");
await c.send("Runtime.enable");
try {
  for (const lingua of LINGUE) {
    for (const s of SCENE.filter((x) => (SOLO ? SOLO.includes(x.nome) : !x.fuori))) {
      for (const misura of misure.split(",")) {
        const [w, h] = misura.split("x").map(Number);
        const mobile = w < 600;
        for (const tema of ["light", "dark"]) {
          await fetch(`${mock}/__mock`, { method: "POST", body: JSON.stringify({ state: s.stato, language: lingua, flow: s.flow }) });
          await c.send("Emulation.setDeviceMetricsOverride", { width: w, height: h, deviceScaleFactor: 1, mobile });
          await c.send("Emulation.setEmulatedMedia", { features: [{ name: "prefers-reduced-motion", value: "reduce" }] });
          await c.send("Network.enable");
          // Con il servizio giu' la lingua e' quella del browser: la si imposta come la scena.
          await c.send("Emulation.setUserAgentOverride", { userAgent: await valuta(c, "navigator.userAgent"), acceptLanguage: lingua });
          await c.send("Network.clearBrowserCookies");
          await c.send("Page.navigate", { url: `${base}${s.percorso ?? "/settings"}` });
          await sleep(s.percorso?.startsWith("/settings/") ? 1300 : 2200);
          await valuta(c, `localStorage.setItem("vault.tema","${tema}");document.documentElement.setAttribute("data-theme","${tema}")`);
          if (s.agisci) await agisci(c, s.agisci);
          await sleep(300);
          if (s.percorso?.startsWith("/settings/")) {
            const alto = await valuta(c, "Math.ceil(document.querySelector('main').getBoundingClientRect().bottom + scrollY) + (innerWidth < 900 ? 70 : 0)");
            await c.send("Emulation.setDeviceMetricsOverride", { width: w, height: Math.max(h, alto), deviceScaleFactor: 1, mobile });
            await valuta(c, "scrollTo(0,0)");
            await sleep(200);
          }
          const img = await c.send("Page.captureScreenshot", { format: "png" });
          const f = join(out, `${lingua}-${s.nome}-${w}-${tema}.png`);
          writeFileSync(f, Buffer.from(img.data, "base64"));
          console.log(f);
        }
      }
    }
  }
} finally {
  c.close();
  proc.kill();
}
