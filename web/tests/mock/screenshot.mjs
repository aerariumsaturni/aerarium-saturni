// Screenshot e lettura del DOM via Chrome headless (CDP), senza dipendenze.
// Uso: node tests/mock/screenshot.mjs <base-url> <cartella-out> <percorso>[,<percorso>...] [nome-prefisso]
// Produce <prefisso>-<pagina>-{desk,mob}-{light,dark}.png (1440x900 e 390x844).
// SOLO con l'API finta (tests/mock/api-mock.mjs): mai con dati reali.
import { spawn } from "node:child_process";
import { mkdirSync, writeFileSync, mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { isAbsolute, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
// Il blocco principale gira SOLO se questo file e' il programma lanciato: importato
// dagli script verifica-*.mjs non deve leggere i LORO argomenti (cosi' erano nati PNG
// spazzatura dentro web/http:/, web/online/, web/offline/).
const PRINCIPALE = process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url);

// Argomenti validati: URL http(s), cartella ASSOLUTA (non un URL), percorsi che iniziano con «/».
export function argomentiValidi(base, out, percorsi) {
  if (!/^https?:\/\/[^/]+$/.test(base ?? "")) return "base: atteso http(s)://host:porta senza percorso";
  if (!out || !isAbsolute(out) || /^https?:/.test(out) || out.includes(":/")) return "cartella: attesa un percorso assoluto";
  if (!percorsi || !percorsi.split(",").every((p) => p.startsWith("/"))) return "percorsi: attesi /x,/y";
  return null;
}
// Two checks at once (two worktrees) must not share one browser: CDP_PORT picks another port.
const PORTA = Number(process.env.CDP_PORT ?? 9333);

export async function avviaChrome(argomenti = []) {
  const dir = mkdtempSync(join(tmpdir(), "cdp-"));
  const p = spawn(CHROME, ["--headless=new", `--remote-debugging-port=${PORTA}`, `--user-data-dir=${dir}`, "--no-first-run", "--hide-scrollbars", ...argomenti, "about:blank"], { stdio: "ignore" });
  for (let i = 0; i < 50; i++) {
    try {
      const r = await fetch(`http://127.0.0.1:${PORTA}/json/list`);
      const pagine = await r.json();
      const pg = pagine.find((x) => x.type === "page");
      if (pg) return { proc: p, ws: pg.webSocketDebuggerUrl };
    } catch {}
    await new Promise((r) => setTimeout(r, 200));
  }
  throw new Error("Chrome non risponde");
}

export function client(wsUrl) {
  const ws = new WebSocket(wsUrl);
  let id = 0;
  const attese = new Map();
  const ascolti = new Map(); // evento CDP -> funzione
  ws.onmessage = (e) => {
    const m = JSON.parse(e.data);
    if (m.id && attese.has(m.id)) {
      const { ok, ko } = attese.get(m.id);
      attese.delete(m.id);
      m.error ? ko(new Error(JSON.stringify(m.error))) : ok(m.result);
    } else if (m.method) ascolti.get(m.method)?.(m.params);
  };
  const pronto = new Promise((r) => (ws.onopen = r));
  const send = async (method, params = {}) => {
    await pronto;
    return new Promise((ok, ko) => {
      const i = ++id;
      attese.set(i, { ok, ko });
      ws.send(JSON.stringify({ id: i, method, params }));
    });
  };
  return { send, on: (evento, fn) => ascolti.set(evento, fn), close: () => ws.close() };
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

export async function apri(c, url, { w, h, mobile, tema }) {
  await c.send("Emulation.setDeviceMetricsOverride", { width: w, height: h, deviceScaleFactor: 1, mobile });
  await c.send("Page.navigate", { url });
  await sleep(1800);
  await c.send("Runtime.evaluate", { expression: `localStorage.setItem("vault.tema","${tema}");document.documentElement.setAttribute("data-theme","${tema}")` });
  await sleep(300);
}

if (PRINCIPALE) {
  const [base, out, percorsi, prefisso = "ui"] = process.argv.slice(2);
  const errore = argomentiValidi(base, out, percorsi);
  if (errore) {
    console.error(`uso: node tests/mock/screenshot.mjs http://127.0.0.1:3011 /cartella/assoluta /,/spese [prefisso]\n${errore}`);
    process.exit(2);
  }
  mkdirSync(out, { recursive: true });
  const { proc, ws } = await avviaChrome();
  const c = client(ws);
  await c.send("Page.enable");
  await c.send("Runtime.enable");
  try {
    for (const p of percorsi.split(",")) {
      const nome = p === "/" ? "cassa" : p.replace(/^\//, "").replace(/[/?=&]/g, "-");
      for (const [lay, w, h, mobile] of [["desk", 1440, 900, false], ["mob", 390, 844, true]]) {
        for (const tema of ["light", "dark"]) {
          await apri(c, `${base}${p}`, { w, h, mobile, tema });
          const img = await c.send("Page.captureScreenshot", { format: "png" });
          const f = join(out, `${prefisso}-${nome}-${lay}-${tema}.png`);
          writeFileSync(f, Buffer.from(img.data, "base64"));
          console.log(f);
        }
      }
    }
  } finally {
    c.close();
    proc.kill();
  }
}
