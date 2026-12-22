// Prova nel browser (Chrome headless, CDP) dei percorsi delle impostazioni contro i finti.
// Uso: node tests/mock/verifica-impostazioni.mjs <web-url> <control-mock-url> [<api-mock-url>]
//   (senza l'API finta si salta la parte sulla password per tutta la dashboard)
//   es.: node tests/mock/verifica-impostazioni.mjs http://127.0.0.1:3011 http://127.0.0.1:8201
// Esce con 1 se una verifica fallisce. SOLO con api-mock.mjs e control-mock.mjs (dati inventati).
import { avviaChrome, client } from "./screenshot.mjs";
import { provaConnettori } from "./percorsi-connettori.mjs";
import { prova4b } from "./percorsi-4b.mjs";
import { provaRemoto } from "./percorsi-remoto.mjs";

const [base, mock, api] = process.argv.slice(2);
if (!/^https?:\/\/[^/]+$/.test(base ?? "") || !/^https?:\/\/[^/]+$/.test(mock ?? "") || (api && !/^https?:\/\/[^/]+$/.test(api))) {
  console.error("uso: node tests/mock/verifica-impostazioni.mjs http://127.0.0.1:3011 http://127.0.0.1:8201 [http://127.0.0.1:8011]");
  process.exit(2);
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
let falliti = 0;
const verifica = (ok, nome, dettaglio = "") => {
  console.log(`${ok ? "OK  " : "FAIL"} ${nome}${ok ? "" : ` ${dettaglio}`}`);
  if (!ok) falliti++;
};

const { proc, ws } = await avviaChrome(["--host-resolver-rules=MAP *.example.com ~NOTFOUND"]);
const c = client(ws);
await c.send("Page.enable");
await c.send("Runtime.enable");
await c.send("Network.enable");
await c.send("Emulation.setDeviceMetricsOverride", { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false });

const ev = async (e) => (await c.send("Runtime.evaluate", { expression: e, returnByValue: true, awaitPromise: true })).result?.value;
// I servizi finti chiudono le connessioni inattive dopo 5 s: senza «close», una richiesta che ne riusa una puo' cadere.
const imposta = (state, language = "en") => fetch(`${mock}/__mock`, { method: "POST", headers: { connection: "close" }, body: JSON.stringify({ state, language }) });
const apri = async (percorso) => {
  await c.send("Network.clearBrowserCookies");
  await c.send("Page.navigate", { url: `${base}${percorso}` });
  await sleep(1800);
};
const scrivi = async (sel, testo) => {
  await ev(`(()=>{const e=document.querySelector(${JSON.stringify(sel)});e.focus();e.select&&e.select()})()`);
  await c.send("Input.insertText", { text: testo });
};
const invia = () => ev(`document.querySelector("form").requestSubmit()`);
const testo = (sel) => ev(`document.querySelector(${JSON.stringify(sel)})?.innerText ?? null`);
const percorso = () => ev("location.pathname + location.search");

const SOLO = process.env.SOLO; // connettori | 4b | remoto: salta il resto

try {
  if (!SOLO) {
  // --- login: errore, poi riuscito; l'indirizzo non porta mai la password ------------------
  await imposta("login");
  await apri("/settings");
  verifica((await percorso()) === "/settings/connectors", "/settings porta a /settings/connectors", await percorso());
  verifica((await ev("document.documentElement.lang")) === "en", "html lang e' la lingua dell'installazione, come il login");
  verifica((await ev("document.querySelector('header').innerText")).toLowerCase().includes("spending"), "anche l'intestazione e' in quella lingua", await ev("document.querySelector('header').innerText"));
  verifica(!(await ev(`performance.getEntriesByType("resource").some(r=>r.name.includes("/api/chat"))`)), "prima del login nessuna chiamata alla chat");
  verifica((await ev("document.querySelector('main [lang]').lang")) === "en", "l'area impostazioni dichiara lang=en");
  verifica((await ev("document.querySelectorAll('h1').length")) === 1, "un solo h1");
  verifica(
    await ev(`[...document.querySelectorAll("input")].every(i=>i.labels.length===1 && i.labels[0].innerText.trim()!=="")`),
    "ogni campo ha la sua etichetta",
  );
  verifica((await ev(`document.querySelector("input[name=password]").autocomplete`)) === "current-password", "autocomplete current-password");
  verifica((await ev(`document.querySelector("input[name=password]").type`)) === "password", "password nascosta");
  await ev(`document.querySelector("form button[aria-pressed]").click()`);
  await sleep(300);
  verifica((await ev(`document.querySelector("input[name=password]").type`)) === "text", "il pulsante mostra la password");
  verifica((await ev(`document.querySelector("form button[aria-pressed]").getAttribute("aria-pressed")`)) === "true", "aria-pressed segue lo stato");
  await ev(`document.querySelector("form button[aria-pressed]").click()`);
  await sleep(300);
  verifica((await ev(`document.querySelector("input[name=password]").type`)) === "password", "e la nasconde di nuovo");

  await invia();
  await sleep(300);
  verifica((await testo("[id$='-error']")) === "Enter the password.", "password vuota: lo dice senza inviare", await testo("[id$='-error']"));
  await scrivi("input[name=password]", "sbagliata-sbagliata");
  await invia();
  await sleep(800);
  verifica((await testo("[id$='-error']")) === "The password is not correct.", "password sbagliata: messaggio", await testo("[id$='-error']"));
  verifica((await ev(`document.querySelector("input[name=password]").getAttribute("aria-invalid")`)) === "true", "campo marcato non valido");
  verifica(((await ev(`document.querySelector("input[name=password]").getAttribute("aria-describedby")`)) ?? "").includes("-error"), "errore collegato al campo");
  verifica((await ev(`document.querySelector("[id$='-error']").getAttribute("role")`)) === "alert", "errore annunciato (role=alert)");
  await scrivi("input[name=password]", "mock-password-1");
  await invia();
  await sleep(1200);
  verifica((await percorso()) === "/settings/connectors", "dopo il login resta sulla stessa pagina", await percorso());
  verifica((await ev(`document.querySelectorAll("[data-connector]").length`)) === 9, "elenco dei 9 connettori", String(await ev(`document.body.innerText.slice(0,300)`)));
  verifica(
    (await ev(`JSON.stringify([localStorage, sessionStorage])`)).indexOf("mock-password") < 0 && !(await ev("document.cookie")).includes("mock"),
    "nessuna password in storage, il cookie di sessione non si legge da script",
  );
  verifica(!(await ev("location.href")).includes("password"), "nessuna password nell'indirizzo");

  // --- uscita ------------------------------------------------------------------------------
  await ev(`[...document.querySelectorAll("nav button")].find(b=>b.innerText.trim()==="Log out").click()`);
  await sleep(800);
  verifica((await testo("h2"))?.toLowerCase() === "log in", "Log out riporta al login", await testo("h2"));

  // --- sessione scaduta mentre si usa la pagina: login, poi la stessa pagina ----------------
  await imposta("in_expired");
  await apri("/settings/connectors");
  verifica((await testo("h2"))?.toLowerCase() === "log in", "sessione scaduta: torna il login", await testo("h2"));
  verifica((await percorso()) === "/settings/connectors", "e l'indirizzo e' lo stesso", await percorso());
  await scrivi("input[name=password]", "mock-password-1");
  await invia();
  await sleep(1200);
  verifica((await ev(`document.querySelectorAll("[data-connector]").length`)) === 9, "dopo il login torna la stessa pagina con i dati");

  // --- primo accesso -----------------------------------------------------------------------
  await imposta("unconfigured");
  await apri("/settings");
  verifica((await ev(`document.querySelector("input[name=password]").autocomplete`)) === "new-password", "setup: autocomplete new-password");
  verifica((await ev(`document.querySelector("input[name=code]").autocomplete`)) === "one-time-code", "setup: autocomplete one-time-code");
  verifica((await ev(`document.body.innerText.includes("docker compose logs control")`)), "setup: dice dove trovare il codice");
  verifica((await ev(`document.body.innerText.includes("At least 10 characters.")`)), "setup: dice la lunghezza prima di inviare");
  await scrivi("input[name=code]", "ZZZZ-ZZZZ");
  await scrivi("input[name=password]", "corta");
  await fetch(`${mock}/__mock/last`).then((r) => r.json());
  const prima = (await (await fetch(`${mock}/__mock/last`)).json())?.path;
  await invia();
  await sleep(500);
  verifica((await testo("[id$='-error']:not(:empty)"))?.includes("at least 10"), "password corta: rifiutata nel browser", await testo("[id$='-error']:not(:empty)"));
  verifica((await (await fetch(`${mock}/__mock/last`)).json())?.path === prima, "password corta: nulla e' partito verso il servizio");
  await scrivi("input[name=password]", "una-password-lunga");
  await invia();
  await sleep(800);
  verifica((await testo("[id$='-error']:not(:empty)")) === "The setup code is not correct. Read the last one in the log.", "codice sbagliato: messaggio sul campo del codice", await testo("[id$='-error']:not(:empty)"));
  await scrivi("input[name=code]", "k7m2 qx9p");
  await invia();
  await sleep(1200);
  verifica((await ev(`document.querySelectorAll("[data-connector]").length`)) === 9, "codice giusto (minuscolo, con spazio): entra");

  // --- troppi tentativi: conto alla rovescia -----------------------------------------------
  await imposta("throttled");
  await apri("/settings");
  await scrivi("input[name=password]", "sbagliata-sbagliata");
  await invia();
  await sleep(1500);
  verifica((await ev(`document.querySelector("button[type=submit]").disabled`)) === true, "429: il pulsante si disattiva");
  const s1 = await ev(`document.querySelector("p[aria-hidden=true]")?.innerText`);
  await sleep(2200);
  const s2 = await ev(`document.querySelector("p[aria-hidden=true]")?.innerText`);
  verifica(s1 && s2 && s1 !== s2 && /\d+ seconds/.test(s2), "429: il conto scende", `${s1} -> ${s2}`);
  verifica((await ev(`document.querySelector("p.sr-only[role=alert]").innerText`)).startsWith("Too many wrong attempts"), "429: annunciato una volta ai lettori di schermo");

  // --- italiano ----------------------------------------------------------------------------
  await imposta("login", "it");
  await apri("/settings");
  verifica((await ev(`document.querySelector("main [lang]").lang`)) === "it", "lingua del servizio it: lang=it");
  verifica((await ev("document.documentElement.lang")) === "it", "e tutta la pagina e' in italiano, con un browser in inglese");
  verifica((await ev(`document.body.innerText.includes("Hai dimenticato la password?")`)), "testi in italiano dal primo paint");

  // --- il servizio non risponde ------------------------------------------------------------
  await imposta("down", "en");
  await apri("/settings");
  verifica((await ev(`document.body.innerText.toLowerCase().includes("the settings service does not answer")`)), "servizio giu': lo dice");
  verifica((await ev(`[...document.querySelectorAll("button")].some(b=>b.innerText.trim()==="Try again")`)), "servizio giu': pulsante Riprova");
  await imposta("login", "en");
  await ev(`[...document.querySelectorAll("button")].find(b=>b.innerText.trim()==="Try again").click()`);
  await sleep(1200);
  verifica((await testo("h2"))?.toLowerCase() === "log in", "Riprova: appena il servizio risponde compare il login", await testo("h2"));

  // --- si esce dalle impostazioni e si torna: il router non deve riusare lo stato vecchio -----
  await imposta("login");
  await apri("/settings");
  await scrivi("input[name=password]", "mock-password-1");
  await invia();
  await sleep(1200);
  await ev(`document.querySelector('header a[href="/spese"]').click()`);
  await sleep(2500);
  verifica((await percorso()) === "/spese", "dal menu si va a Spese", await percorso());
  verifica(await ev(`!!document.querySelector('[role=radiogroup][aria-label=Valuta], [role=radiogroup][aria-label=Currency]')`), "uscendo dalle impostazioni il selettore valuta compare senza ricaricare");
  await ev(`document.querySelector('header a[href="/settings"]').click()`);
  await sleep(2000);
  verifica((await percorso()) === "/settings/connectors", "l'ingranaggio riporta alle impostazioni", await percorso());
  verifica((await ev(`document.querySelectorAll("[data-connector]").length`)) === 9, "e si e' ancora dentro: niente login", String(await testo("h2")));

  // --- uscita che fallisce: non finge di riuscire ----------------------------------------------
  await fetch(`${mock}/__mock`, { method: "POST", body: JSON.stringify({ logoutFails: true }) });
  await ev(`[...document.querySelectorAll("nav button")].find(b=>b.innerText.trim()==="Log out").click()`);
  await sleep(800);
  verifica((await ev(`document.querySelectorAll("[data-connector]").length`)) === 9, "uscita fallita: si resta dentro");
  verifica((await ev(`document.body.innerText.includes("Could not log out")`)), "uscita fallita: lo dice");
  await fetch(`${mock}/__mock`, { method: "POST", body: JSON.stringify({ logoutFails: false }) });
  await ev(`[...document.querySelectorAll("nav button")].find(b=>b.innerText.trim()==="Log out").click()`);
  await sleep(1000);
  verifica((await testo("h2"))?.toLowerCase() === "log in", "riprovando l'uscita riesce", await testo("h2"));
  verifica(!(await ev(`document.body.innerText.includes("session has ended")`)), "uscita voluta: nessun avviso di sessione finita");

  // --- sessione scaduta: il login lo spiega -----------------------------------------------------
  await imposta("in_expired");
  await apri("/settings/connectors");
  verifica((await ev(`document.body.innerText.includes("Your session has ended. Log in again.")`)), "sessione scaduta: il login dice perche'");

  // --- intestazioni contro i frame ----------------------------------------------------------------
  for (const p of ["/settings/connectors", "/api/control/state"]) {
    const r = await fetch(`${base}${p}`);
    verifica(r.headers.get("x-frame-options") === "DENY" && /frame-ancestors 'none'/.test(r.headers.get("content-security-policy") ?? ""), `${p}: nessun frame`);
  }

  // --- servizio giu': la lingua e' quella dell'ultima risposta, non quella del browser ------------
  await imposta("login", "it");
  await apri("/settings");
  await sleep(500);
  await imposta("down", "it");
  await c.send("Page.navigate", { url: `${base}/settings` }); // senza cancellare i cookie
  await sleep(1800);
  verifica((await ev(`document.body.innerText.toLowerCase().includes("il servizio delle impostazioni non risponde")`)), "servizio giu': in italiano come l'ultima volta (il browser chiede inglese)");

  // --- tastiera: il fuoco si vede -----------------------------------------------------------
  await imposta("login", "en");
  await apri("/settings");
  await ev(`document.querySelector("input[name=password]").focus()`);
  await c.send("Input.dispatchKeyEvent", { type: "keyDown", key: "Tab", code: "Tab", windowsVirtualKeyCode: 9 });
  await c.send("Input.dispatchKeyEvent", { type: "keyUp", key: "Tab", code: "Tab", windowsVirtualKeyCode: 9 });
  const fuoco = await ev(`(()=>{const a=document.activeElement;const s=getComputedStyle(a);return [a.getAttribute("aria-label"), s.outlineStyle, s.outlineWidth]})()`);
  verifica(fuoco[0] === "Show password" && fuoco[1] !== "none" && fuoco[2] !== "0px", "Tab arriva al pulsante mostra/nascondi con il fuoco visibile", JSON.stringify(fuoco));
  }

  // --- la pagina dei connettori: ogni percorso, da tastiera -----------------------------------
  if (!SOLO || SOLO === "connettori") await provaConnettori({ c, ev, base, mock, imposta, verifica });
  if (!SOLO || SOLO === "4b") await prova4b({ c, ev, base, mock, api, imposta, verifica });
  if (!SOLO || SOLO === "remoto") await provaRemoto({ c, ev, base, mock, imposta, verifica });
} finally {
  c.close();
  proc.kill();
}
console.log(falliti ? `${falliti} verifiche fallite` : "tutte le verifiche passate");
process.exit(falliti ? 1 : 0);
