// I percorsi della pagina dei connettori, tutti da tastiera (Tab, Invio, testo), contro
// control-mock.mjs. Lo lancia verifica-impostazioni.mjs. La «banca» e' un indirizzo inventato:
// la richiesta del browser e' intercettata e risponde con il rinvio alla pagina di ritorno.
import { mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

export async function provaConnettori({ c, ev, base, mock, imposta, verifica }) {
  const manda = (x) => fetch(`${mock}/__mock`, { method: "POST", body: JSON.stringify(x) });
  const registro = async () => (await fetch(`${mock}/__mock/log`)).json();
  const inviate = async (rotta) => (await registro()).filter((r) => `${r.method} ${r.path}` === rotta);
  const attendi = async (espressione, nome, ms = 9000) => {
    const fine = Date.now() + ms;
    let ultimo;
    while (Date.now() < fine) {
      ultimo = await ev(`!!(${espressione})`);
      if (ultimo) break;
      await sleep(80);
    }
    verifica(ultimo, nome, `${espressione} | ${await ev("(document.querySelector('[data-panel]') ?? document.querySelector('main')).innerText.slice(0,500)")}`);
  };
  const TASTI = { Tab: [9, ""], Enter: [13, "\r"], Escape: [27, ""] };
  const tasto = async (key) => {
    const [windowsVirtualKeyCode, text] = TASTI[key];
    await c.send("Input.dispatchKeyEvent", { type: "keyDown", key, code: key, windowsVirtualKeyCode, text });
    await c.send("Input.dispatchKeyEvent", { type: "keyUp", key, code: key, windowsVirtualKeyCode });
  };
  // Va con Tab fino all'elemento che soddisfa la condizione (su `e`); vero se ci arriva.
  const fino = async (condizione) => {
    for (let i = 0; i < 160; i++) {
      if (await ev(`((e)=>!!(${condizione}))(document.activeElement)`)) return true;
      await tasto("Tab");
    }
    return false;
  };
  const premi = async (condizione, nome) => {
    const c1 = await fino(condizione);
    verifica(c1, `da tastiera: ${nome}`, condizione);
    if (c1) await tasto("Enter");
  };
  const scrivi = async (condizione, testo, nome) => {
    if (condizione.includes("address")) await attendi(`document.querySelector("[name=address]")`, "il campo c'e'");
    verifica(await fino(condizione), `da tastiera: ${nome}`);
    await ev("document.activeElement.select?.()");
    await c.send("Input.insertText", { text: testo });
  };
  const azione = (riga, quale) => `e.dataset.action==="${quale}" && e.closest('[data-connector="${riga}"]') && !e.closest("[data-panel]")`;
  const nelPannello = (testo) => `e.closest("[data-panel]") && e.matches("button, a, summary") && e.innerText.replace(/\\u00a0/g," ").replace(/^[+−\\s]+/,"").startsWith(${JSON.stringify(testo)})`;
  const riga = (id) => `document.querySelector('[data-connector="${id}"]')`;
  const dice = (dove, testo) => `${dove}?.innerText.replace(/\\u00a0/g," ").includes(${JSON.stringify(testo)})`;
  const PANNELLO = `document.querySelector("[data-panel]")`;
  const nuova = async (flow = {}, lingua = "en", stato = "in") => {
    await imposta(stato, lingua);
    await manda({ flow });
    await c.send("Page.navigate", { url: `${base}/settings/connectors` });
    await attendi(`document.querySelector("[data-connector]") && document.readyState==="complete"`, `pagina pronta (${JSON.stringify(flow)})`);
    await sleep(300);
  };

  // La banca: rimanda alla pagina di ritorno, con il codice o con il rifiuto.
  let esitoBanca = "code=mock-code";
  await c.send("Fetch.enable", { patterns: [{ urlPattern: "https://bank.example.com/*" }] });
  c.on("Fetch.requestPaused", ({ requestId, request }) => {
    const state = new URL(request.url).searchParams.get("state");
    void c.send("Fetch.fulfillRequest", { requestId, responseCode: 302, responseHeaders: [{ name: "Location", value: `${base}/settings/connectors/callback?state=${state}&${esitoBanca}` }] });
  });
  const RITORNO = `document.querySelector("[data-return]")`;
  const ritorno = (v) => `${RITORNO}?.dataset.return===${JSON.stringify(v)}`;

  // --- l'elenco ------------------------------------------------------------------------------
  await nuova();
  const ordine = await ev(`[...document.querySelectorAll("[data-connector]")].map(e=>e.dataset.connector)`);
  verifica(ordine[0] === "bank:revolut" && ordine[1] === "bank:demo-bank" && ordine.indexOf("bank:unassigned") > ordine.indexOf("bank:buddy-bank"), "prima chi ha bisogno di attenzione", ordine.join(" "));
  verifica(await ev(dice(riga("bank:revolut"), "Press Renew and approve")), "la riga in attenzione dice che cosa fare");
  verifica(await ev(`[...document.querySelectorAll("[data-connector]")].every(r=>[...r.querySelectorAll("button")].filter(b=>b.className.includes("bg-hdr-bg")).length<=1)`), "al massimo un pulsante pieno per riga");
  verifica(await ev(`[...document.querySelectorAll("[data-connector] img")].every(i=>i.alt==="" && i.naturalWidth>0)`), "loghi caricati, senza alt perche' il nome e' accanto");
  verifica(await ev(`!${riga("bank:demo-bank")}.querySelector("details").open`), "dettagli tecnici chiusi");
  verifica(!(await ev(`document.querySelector("main").innerText`)).includes("HTTP"), "nessun codice HTTP in vista");
  verifica(await ev(dice(riga("bank:example-bank"), "Available again")), "oltre il limite: dice da quando");
  verifica(await ev(`${riga("bank:example-bank")}.querySelector("[data-action=update]").getAttribute("aria-disabled")==="true"`), "oltre il limite: pulsante spento ma raggiungibile");
  await premi(azione("bank:example-bank", "update"), "Aggiorna ora di una banca oltre il limite");
  await sleep(300);
  verifica((await inviate("POST /connectors/bank:example-bank/update")).length === 0, "oltre il limite: nulla parte");

  // --- rinnovo con ritorno automatico ----------------------------------------------------------
  esitoBanca = "code=mock-code";
  await nuova({ start: "automatic", completeMs: 1500 });
  await premi(azione("bank:revolut", "renew"), "Rinnova");
  await attendi(`document.activeElement?.tagName==="H3" && document.activeElement.innerText==="Renew Revolut"`, "si apre il rinnovo e il fuoco va al titolo");
  await attendi(`document.querySelector("a[data-open-bank]")`, "il collegamento alla banca e' pronto");
  verifica(await ev(`(a=>a.target==="" && a.protocol==="https:")(document.querySelector("a[data-open-bank]"))`), "ritorno automatico: stessa scheda, https");
  await premi(`e.matches("a[data-open-bank]")`, "Open Revolut");
  await attendi(`${ritorno("waiting")} && location.search===""`, "pagina di ritorno: in attesa, e l'indirizzo e' ripulito prima della risposta", 1400);
  verifica(await ev(dice(RITORNO, "keep this page open")), "dice che puo' richiedere tempo");
  verifica(await ev(`!document.querySelector("nav[aria-label='Settings sections']")`), "nessun'altra parte delle impostazioni");
  await attendi(ritorno("done"), "pagina di ritorno: finito");
  verifica(await ev(dice(RITORNO, "Revolut is connected")) && (await ev(dice(RITORNO, "5 accounts connected until"))), "dice banca, conti e scadenza", await ev(`${RITORNO}?.innerText`));
  verifica((await inviate("POST /banks/complete")).length === 1, "l'indirizzo e' inviato una volta sola");
  verifica(JSON.parse((await inviate("POST /banks/complete"))[0].body).url.includes("code=mock-code"), "ed e' quello intero");
  await sleep(700);
  verifica((await ev("location.search")) === "", "l'indirizzo resta pulito");
  await premi(`e.innerText==="Go to the connectors"`, "torna ai connettori");
  await attendi(dice(riga("bank:revolut"), "Works"), "Revolut ora funziona");
  await c.send("Page.navigate", { url: `${base}/settings/connectors/callback` });
  await attendi(ritorno("empty"), "pagina di ritorno ricaricata: spiega e non invia");
  verifica((await inviate("POST /banks/complete")).length === 1, "ricaricata: nessun altro invio");

  // --- la pagina di ritorno senza accesso, e ogni altro esito ----------------------------------
  const torna = async (complete, query = "state=mock-state-1&code=mock-code") => {
    await imposta("login");
    await manda({ flow: { complete, completeMs: 200 } });
    await c.send("Network.clearBrowserCookies");
    await c.send("Page.navigate", { url: `${base}/settings/connectors/callback?${query}` });
  };
  await torna(["ok"]);
  await attendi(ritorno("done"), "senza accesso la pagina di ritorno finisce lo stesso");
  await torna(["ok"], "state=mock-state-1&error=access_denied");
  await attendi(ritorno("denied"), "rifiutato alla banca");
  verifica(await ev(dice(RITORNO, "Nothing has changed")) && (await ev(`!!document.querySelector("a[href='/settings/connectors']")`)), "rifiutato: dice che non e' cambiato nulla e fa ricominciare");
  for (const [codice, vista] of [["expired_state", "expired"], ["wrong_bank", "wrong_bank"], ["no_accounts", "no_accounts"], ["service", "service"], ["session_file", "failed"]]) {
    await torna([codice]);
    await attendi(ritorno(vista), `esito ${codice}`);
    verifica(await ev(`[...document.querySelectorAll("main a")].some(a=>a.innerText==="Start again")`), `esito ${codice}: si puo' ricominciare`);
  }
  await torna(["busy", "too_many_attempts", "ok"]);
  await attendi(ritorno("retry"), "servizio occupato");
  await premi(`e.innerText==="Try again"`, "Riprova dopo occupato");
  await attendi(`${ritorno("retry")} && ${dice(RITORNO, "Too many")}`, "poi troppi tentativi");
  await premi(`e.innerText==="Try again"`, "Riprova dopo troppi tentativi");
  await attendi(ritorno("done"), "riprovando con lo stesso indirizzo riesce");
  const tre = (await inviate("POST /banks/complete")).map((r) => JSON.parse(r.body).url);
  verifica(tre.length === 3 && new Set(tre).size === 1 && (await ev("location.search")) === "", "tre invii dello stesso indirizzo, mai nella barra");
  await torna(["timeout", "ok"]);
  await attendi(ritorno("timeout"), "tempo scaduto: esito a parte");
  verifica(await ev(dice(RITORNO, "The check took too long. Open the connectors page")), "tempo scaduto: manda ai connettori");
  verifica(!(await ev(`[...document.querySelectorAll("main button")].some(b=>b.innerText==="Try again")`)) && (await inviate("POST /banks/complete")).length === 1, "tempo scaduto: nessun nuovo invio");
  await imposta("down");
  await c.send("Page.navigate", { url: `${base}/settings/connectors/callback?state=s&code=c` });
  await attendi(ritorno("timeout"), "collegamento caduto: come il tempo scaduto");
  const h = await fetch(`${base}/settings/connectors/callback`);
  verifica(h.headers.get("referrer-policy") === "no-referrer" && h.headers.get("x-frame-options") === "DENY", "pagina di ritorno: no-referrer e nessun frame");

  // --- rinnovo incollando l'indirizzo ------------------------------------------------------------
  const incollato = "https://localhost:8443/callback?state=mock-state-1&code=mock-code";
  await nuova({ start: "paste", complete: ["busy", "ok"] });
  await premi(azione("bank:revolut", "renew"), "Rinnova (incollando)");
  await attendi(`document.querySelector("a[data-open-bank]")`, "collegamento pronto");
  verifica(await ev(`(a=>a.target==="_blank" && a.rel==="noopener noreferrer")(document.querySelector("a[data-open-bank]"))`), "si apre in una nuova scheda, senza opener ne' referrer");
  await scrivi(`e.name==="address"`, "code=mock-code", "campo dell'indirizzo");
  await tasto("Enter");
  await attendi(dice(PANNELLO, "This is not the whole address"), "indirizzo incompleto: lo dice");
  verifica((await inviate("POST /banks/complete")).length === 0, "e non lo invia");
  await scrivi(`e.name==="address"`, incollato, "campo dell'indirizzo, di nuovo");
  await premi(nelPannello("Finish"), "Finish");
  await attendi(dice(PANNELLO, "The service is busy"), "occupato: lo dice accanto al campo");
  verifica((await ev(`document.querySelector("[name=address]").value`)) === incollato, "l'indirizzo resta nel campo");
  await premi(nelPannello("Try again"), "Riprova");
  await attendi(dice(PANNELLO, "5 accounts connected until"), "collegata, con conti e scadenza");
  await attendi(dice(riga("bank:revolut"), "Works"), "la riga e' aggiornata");
  verifica(await ev(`!!document.activeElement.closest("[data-panel]")`), "il fuoco resta nel pannello");
  await premi(nelPannello("Close"), "Chiudi");
  await sleep(300);
  verifica(await ev(`!${PANNELLO} && !!document.activeElement.closest('[data-connector="bank:revolut"]')`), "chiuso: il fuoco torna alla riga", await ev("document.activeElement.outerHTML.slice(0,120)"));
  await nuova({ start: "paste", complete: ["denied"] });
  await premi(azione("bank:revolut", "renew"), "Rinnova (rifiutato)");
  await scrivi(`e.name==="address"`, incollato, "campo dell'indirizzo");
  await tasto("Enter");
  await attendi(dice(PANNELLO, "was not approved at the bank"), "rifiutato: lo dice");
  await premi(nelPannello("Start again"), "Ricomincia");
  await attendi(`document.querySelector("[name=address]")?.value==="" && document.querySelector("a[data-open-bank]")`, "ricomincia con un collegamento nuovo");
  verifica((await inviate("POST /banks/start")).length === 2, "una richiesta nuova");
  await nuova({ start: "paste", complete: ["timeout"] });
  await premi(azione("bank:revolut", "renew"), "Rinnova (tempo scaduto)");
  await scrivi(`e.name==="address"`, incollato, "campo dell'indirizzo");
  await tasto("Enter");
  await attendi(dice(PANNELLO, "The check took too long"), "incollando, tempo scaduto: lo dice");
  verifica(await ev(`!document.querySelector("[name=address]") && !${dice(PANNELLO, "Try again")} && ${dice(PANNELLO, "Start again")}`), "incollando, tempo scaduto: si ricomincia, non si riprova");
  await nuova({ start: "suggested" });
  await premi(azione("bank:revolut", "renew"), "Rinnova (ritorno automatico possibile)");
  await attendi(dice(PANNELLO, "Return here automatically next time"), "propone il ritorno automatico");
  await premi(nelPannello("Return here automatically"), "apre la proposta");
  await premi(nelPannello("Check again"), "Controlla di nuovo");
  await attendi(dice(PANNELLO, "is not registered yet"), "ancora mancante: lo dice anche qui");
  await nuova({ start: "bad_url" });
  await premi(azione("bank:revolut", "renew"), "Rinnova (indirizzo non https)");
  await attendi(dice(PANNELLO, "Try again"), "un indirizzo che non e' https non si offre");
  verifica(!(await ev(`!!document.querySelector("a[data-open-bank]")`)), "nessun collegamento da aprire");

  // --- indirizzo di ritorno non registrato ---------------------------------------------------------
  await nuova({ start: "unregistered_own", checks: 2 });
  await premi(azione("bank:revolut", "renew"), "Rinnova (indirizzo non registrato)");
  await attendi(dice(PANNELLO, "/settings/connectors/callback"), "mostra l'indirizzo esatto da registrare");
  await premi(nelPannello("Prefer to paste"), "alternativa");
  await attendi(`[...document.querySelectorAll("[data-panel] code")].some(e=>e.innerText==="https://localhost:8443/callback" && e.offsetHeight>0)`, "offre anche l'indirizzo da incollare a mano");
  await c.send("Browser.grantPermissions", { origin: base, permissions: ["clipboardReadWrite", "clipboardSanitizedWrite"] });
  await premi(nelPannello("Check again"), "Controlla di nuovo");
  await attendi(dice(PANNELLO, "is not registered yet"), "ancora mancante: lo dice");
  await ev(`document.querySelector("[data-panel] h3").focus()`);
  await premi(nelPannello("Copy"), "Copia");
  await attendi(dice(PANNELLO, "Copied"), "copiato");
  await premi(nelPannello("Check again"), "Controlla di nuovo, registrato");
  await attendi(`document.querySelector("a[data-open-bank]")`, "registrato: compaiono i tre passi");
  verifica(await ev(`!!document.activeElement.closest("[data-panel]")`), "il fuoco resta nel pannello dopo il controllo");

  // --- aggiungere una banca, dalla chiave ------------------------------------------------------------
  const cartella = mkdtempSync(join(tmpdir(), "connettori-"));
  const file = (nome, testo) => (writeFileSync(join(cartella, nome), testo), join(cartella, nome));
  const scegli = async (percorso) => {
    const { root } = await c.send("DOM.getDocument");
    const { nodeId } = await c.send("DOM.querySelector", { nodeId: root.nodeId, selector: "[data-panel] input[type=file]" });
    await c.send("DOM.setFileInputFiles", { nodeId, files: [percorso] });
  };
  const PEM = ["-----BEGIN", "PRIVATE KEY-----\ninvented\n-----END", "PRIVATE KEY-----\n"].join(" ");
  await nuova({ rows: "nokeys", base: "https://demo.example.com" });
  await premi(azione("enablebanking", "connect"), "Collega (pagina con indirizzo https)");
  await attendi(`document.querySelector("[data-panel] code")?.innerText==="https://demo.example.com/settings/connectors/callback"`, "prima l'indirizzo della pagina");
  await premi(nelPannello("Prefer to paste"), "alternativa");
  await attendi(`[...document.querySelectorAll("[data-panel] code")].some(e=>e.innerText==="https://localhost:8443/callback" && e.offsetHeight>0)`, "poi quello da incollare a mano");
  await nuova({ rows: "nokeys", start: "paste" });
  verifica(await ev(`!document.querySelector("[data-action=add]")`), "nessuna banca: un solo modo di collegare");
  await premi(azione("enablebanking", "connect"), "Collega");
  await attendi(dice(PANNELLO, "First, your Enable Banking application"), "prima la chiave dell'applicazione");
  await attendi(`document.querySelector("[data-panel] code")?.innerText==="https://localhost:8443/callback"`, "senza un indirizzo https della pagina: quello da incollare");
  await premi(nelPannello("Save and continue"), "salva senza compilare");
  await attendi(dice(PANNELLO, "Enter this value.") + " && " + dice(PANNELLO, "Choose a file first."), "dice che cosa manca, accanto ai campi");
  await ev(`document.querySelector("[data-panel] h3").focus()`);
  await scrivi(`e.name==="ENABLEBANKING_APP_ID"`, "22222222-aaaa-bbbb-cccc-000000000000", "id dell'applicazione");
  await scegli(file("certificato.pem", "not a key"));
  await premi(nelPannello("Save and continue"), "salva con la chiave sbagliata");
  await attendi(dice(PANNELLO, "This is not a private key"), "chiave sbagliata: accanto al file");
  verifica(!(await ev(`!!document.querySelector("[name=ENABLEBANKING_APP_ID]")`)), "l'id gia' salvato non si richiede");
  await scegli(file("chiave.pem", PEM));
  await premi(nelPannello("Save and continue"), "salva con la chiave giusta");
  await attendi(dice(PANNELLO, "Add a bank"), "poi si sceglie la banca");
  verifica((await ev(`document.querySelector("[data-panel] select").value`)) === "", "in inglese nessun paese gia' scelto");
  verifica(await fino(`e.matches("[data-panel] select")`), "da tastiera: paese");
  await c.send("Input.insertText", { text: "" });
  await ev(`(s=>{Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype,"value").set.call(s,"IT");s.dispatchEvent(new Event("change",{bubbles:true}))})(document.querySelector("[data-panel] select"))`);
  await attendi(dice(PANNELLO, "banks found"), "elenco delle banche");
  await scrivi(`e.type==="search"`, "nuova", "cerca la banca");
  await attendi(dice(PANNELLO, "1 bank found"), "trovata una banca");
  await premi(`e.dataset.bank==="Nuova Banca Demo"`, "scegli la banca");
  await attendi(dice(PANNELLO, "Connect Nuova Banca Demo"), "gli stessi tre passi");
  await scrivi(`e.name==="address"`, incollato, "indirizzo");
  await tasto("Enter");
  await attendi(dice(PANNELLO, "2 accounts connected until"), "nuova banca collegata");
  await attendi(riga("bank:nuova-banca-demo"), "e ha la sua riga");
  await nuova({}, "it");
  await premi(`e.dataset.action==="add"`, "Aggiungi una banca");
  await attendi(`document.querySelector("[data-panel] select")?.value==="IT"`, "in italiano: Italia gia' scelta");

  await tasto("Tab"); // il primo comando del pannello e' Chiudi
  await premi(nelPannello("Chiudi"), "Chiudi l'aggiunta");
  await attendi(`!${PANNELLO} && document.activeElement?.dataset.action==="add"`, "chiusa l'aggiunta: il fuoco torna ad Aggiungi una banca");

  // --- aggiorna ora -------------------------------------------------------------------------------------
  await nuova({ updateMs: 5000 });
  await premi(azione("ibkr", "update"), "Aggiorna ora");
  await attendi(dice(riga("ibkr"), "Updating…"), "parte subito, senza conferma");
  await c.send("Page.reload");
  await sleep(1200);
  await attendi(dice(riga("ibkr"), "Updating…"), "dopo una ricarica l'avanzamento c'e' ancora", 3000);
  await attendi(dice(riga("ibkr"), "Update finished."), "finito: lo dice a parole", 12000);
  await nuova({ updateMs: 500 });
  await premi(azione("bank:buddy-bank", "update"), "Aggiorna ora una banca");
  await attendi(dice(riga("bank:buddy-bank"), "Update finished.") + " && " + dice(riga("bank:buddy-bank"), "Available again"), "finito, e il pulsante dice da quando si puo' rifare", 8000);
  await nuova({ updateMs: 500, update: "failed" });
  await premi(azione("ibkr", "update"), "Aggiorna ora (fallisce)");
  await attendi(dice(riga("ibkr"), "The update did not work"), "fallito: a parole", 8000);
  verifica(await ev(`!${riga("ibkr")}.innerText.includes("exit code") && ${riga("ibkr")}.textContent.includes("exit code")`), "il codice sta nei dettagli tecnici chiusi");
  await nuova({ quota: true });
  await premi(azione("bank:buddy-bank", "update"), "Aggiorna ora (limite raggiunto nel frattempo)");
  await attendi(dice(riga("bank:buddy-bank"), "Banks allow only a few updates a day"), "limite raggiunto: accanto alla riga");
  verifica(await ev(`${riga("bank:buddy-bank")}.querySelector("[role=alert]").innerText.length>0`), "ed e' annunciato");
  // scheda nascosta: non chiede; visibile: chiede subito
  await nuova({ updateMs: 60000 });
  await premi(azione("ibkr", "update"), "Aggiorna ora (scheda nascosta)");
  await attendi(dice(riga("ibkr"), "Updating…"), "in corso");
  const nascondi = (si) => ev(`Object.defineProperty(document,"hidden",{configurable:true,get:()=>${si}});document.dispatchEvent(new Event("visibilitychange"))`);
  await nascondi(true);
  await sleep(300);
  const prima = (await registro()).length;
  await sleep(4000);
  verifica((await registro()).length === prima, "scheda nascosta: nessuna richiesta");
  await nascondi(false);
  await sleep(500);
  const dopo = (await registro()).slice(prima).map((r) => r.path);
  verifica(dopo.includes("/requests/1") && dopo.includes("/connectors"), "scheda visibile: riprende subito e rilegge l'elenco", dopo.join(" "));

  const letture = async () => (await inviate("GET /connectors")).length;
  await sleep(1200);
  const l1 = await letture();
  await ev(`window.dispatchEvent(new Event("focus"));document.dispatchEvent(new Event("visibilitychange"))`);
  await sleep(500);
  verifica((await letture()) === l1 + 1, "tornando alla finestra l'elenco si rilegge, una volta sola");
  // una richiesta in attesa ferma solo la sua riga
  await nuova({ onoffMs: 2500 });
  await premi(azione("bank:paypal", "turn_on"), "Accendi (risposta lenta)");
  await premi(azione("ibkr", "update"), "Aggiorna ora un'altra riga nel frattempo");
  await attendi(dice(riga("ibkr"), "Updating…"), "l'altra riga parte senza aspettare", 1500);
  verifica(!(await ev(dice(riga("bank:paypal"), "Turned on."))), "mentre la prima aspetta ancora");
  await attendi(dice(riga("bank:paypal"), "Turned on."), "e poi finisce anche la prima");

  // --- spegnere e riaccendere -------------------------------------------------------------------------------
  await nuova();
  await premi(azione("ibkr", "manage"), "Gestisci");
  await attendi(dice(PANNELLO, "Manage Interactive Brokers"), "pannello Gestisci");
  await premi(nelPannello("Turn off"), "Spegni");
  await attendi(dice(PANNELLO, "The history already stored stays"), "chiede conferma e dice che cosa resta");
  verifica((await inviate("POST /connectors/ibkr/enabled")).length === 0, "nulla e' cambiato prima della conferma");
  await premi(nelPannello("Cancel"), "Annulla");
  await sleep(300);
  verifica(await ev(`document.activeElement.dataset.action==="manage"`), "annullato: il fuoco torna a Gestisci");
  await tasto("Enter");
  await premi(nelPannello("Turn off"), "Spegni di nuovo");
  await attendi(dice(PANNELLO, "Turn off Interactive Brokers?"), "conferma");
  await premi(nelPannello("Turn off"), "conferma lo spegnimento");
  await attendi(dice(riga("ibkr"), "Turned off. The history stays."), "spento");
  await premi(azione("ibkr", "turn_on"), "Accendi");
  await attendi(dice(riga("ibkr"), "Turned on."), "acceso, senza conferma");
  await sleep(300);
  verifica(await ev(`!!document.activeElement.closest('[data-connector="ibkr"]')`), "il fuoco resta sulla riga");

  // --- impostazioni: segreto, errori, valore di .env -----------------------------------------------------------
  const campo = (k, cosa) => `e.closest('[data-setting="${k}"]') && (${cosa})`;
  await premi(azione("ibkr", "manage"), "Gestisci (segreto)");
  await attendi(dice(PANNELLO, "Set · …ab"), "il segreto mostra solo le ultime due lettere");
  verifica(!(await ev(`document.documentElement.outerHTML.includes("invented-token")`)), "il segreto non e' nella pagina");
  await premi(campo("IBKR_FLEX_TOKEN", `e.dataset.field==="replace"`), "Sostituisci");
  await scrivi(campo("IBKR_FLEX_TOKEN", `e.type==="password"`), "brand-new-token-xy", "nuovo segreto");
  await tasto("Enter");
  await attendi(dice(PANNELLO, "Set · …xy"), "sostituito");
  verifica(!(await ev(`document.documentElement.outerHTML.includes("brand-new-token") || [...document.querySelectorAll("input")].some(i=>i.value.includes("brand-new"))`)), "dopo il salvataggio il segreto non e' piu' nella pagina");
  verifica(await ev(dice(PANNELLO, "Changed on this page.")), "dice da dove viene il valore");
  await premi(campo("IBKR_FLEX_TOKEN", `e.dataset.field==="remove"`), "Rimuovi");
  await premi(campo("IBKR_FLEX_TOKEN", `e.dataset.field==="remove-confirm"`), "conferma la rimozione");
  await attendi(dice(PANNELLO, "Not set"), "rimosso");
  await attendi(dice(riga("ibkr"), "Still missing: Flex token."), "e la riga dice che manca");
  await premi(campo("IBKR_FLEX_TOKEN", `e.innerText==="Undo the change made here"`), "Annulla la modifica");
  await attendi(dice(PANNELLO, "Set · …ab"), "torna il valore di .env");
  await premi(nelPannello("Advanced"), "Avanzate");
  await scrivi(`e.name==="PROVIDER_IBKR_FRESHNESS_DAYS"`, "many", "limite numerico");
  await ev(`document.querySelector("[data-panel] h3").focus()`);
  await premi(nelPannello("Advanced"), "chiude Avanzate prima di salvare");
  await premi(nelPannello("Save"), "Salva");
  await attendi(`document.querySelector("[name=PROVIDER_IBKR_FRESHNESS_DAYS]").offsetHeight>0`, "Avanzate si riapre se dentro c'e' un errore");
  await attendi(`document.querySelector("[name=PROVIDER_IBKR_FRESHNESS_DAYS]").getAttribute("aria-invalid")==="true" && ${dice(PANNELLO, "Enter a whole number")}`, "errore accanto al campo");
  verifica((await ev(`document.querySelector("[name=PROVIDER_IBKR_FRESHNESS_DAYS]").value`)) === "many", "quello che era scritto resta");

  // --- estratto conto Alpian ------------------------------------------------------------------------------------
  await nuova();
  await premi(azione("alpiancsv", "upload"), "Carica CSV");
  await attendi(dice(PANNELLO, "Upload a statement"), "pannello del caricamento");
  await scegli(file("estratto.pdf", "x"));
  await attendi(dice(PANNELLO, "ends in .csv"), "file non CSV: lo dice subito");
  await scegli(file("grande.csv", "a,b\n".repeat(140000)));
  await attendi(dice(PANNELLO, "at most 512 KB"), "file troppo grande: lo dice subito");
  await premi(nelPannello("Upload"), "Carica un file troppo grande");
  verifica((await inviate("POST /uploads/alpian")).length === 0, "e non lo invia");
  await scegli(file("altro.csv", "nothing here"));
  await premi(nelPannello("Upload"), "Carica un file che non e' un estratto");
  await attendi(dice(PANNELLO, "This is not an Alpian statement"), "rifiutato dal servizio: lo dice");
  await scegli(file("estratto.csv", "date,amount\n2026-12-21,1.00\n"));
  await premi(nelPannello("Upload"), "Carica un file buono");
  await attendi(dice(PANNELLO, "9 new movements. The last one is of"), "dice quanti sono nuovi e l'ultimo");

  // --- l'elenco non arriva ------------------------------------------------------------------------------------------
  await imposta("in");
  await manda({ flow: { rows: "database" } });
  await c.send("Page.navigate", { url: `${base}/settings/connectors` });
  await attendi(dice(`document.querySelector("main")`, "The database does not answer"), "database fermo: lo dice, con che cosa fare");
  await fino(`e.innerText==="Try again"`); // il primo Tab da' il fuoco alla finestra, che da solo rilegge l'elenco
  await sleep(500);
  await manda({ flow: { rows: "full" } });
  await premi(`e.innerText==="Try again"`, "Riprova");
  await attendi(riga("ibkr"), "e l'elenco torna");

  // --- misure ----------------------------------------------------------------------------------------------------------
  await c.send("Emulation.setDeviceMetricsOverride", { width: 390, height: 844, deviceScaleFactor: 1, mobile: true });
  await nuova({ start: "paste" }, "it");
  verifica(await ev("document.documentElement.scrollWidth<=390"), "a 390 px nessuno scorrimento orizzontale");
  verifica(await ev(`[...document.querySelectorAll("main button, main summary")].filter(b=>b.offsetHeight).every(b=>b.offsetHeight>=40)`), "a 390 px ogni pulsante e' alto almeno 40 px");
  await premi(azione("bank:revolut", "renew"), "Rinnova (telefono)");
  await attendi(`document.querySelector("a[data-open-bank]")`, "tre passi sul telefono");
  verifica(await ev(`document.documentElement.scrollWidth<=390 && [...document.querySelectorAll("[data-panel] button, [data-panel] a")].filter(b=>b.offsetHeight).every(b=>b.offsetHeight>=40)`), "anche nel pannello");
  // un nome molto lungo: nulla esce dal suo riquadro, sul telefono e nella colonna del desktop
  const LUNGA = "bank:cassa-di-risparmio-di-esempio-s-dtiroler-beispielkasse";
  for (const [width, height, mobile] of [[390, 844, true], [1440, 900, false]]) {
    await c.send("Emulation.setDeviceMetricsOverride", { width, height, deviceScaleFactor: 1, mobile });
    await nuova({ start: "paste", long: true });
    await premi(azione(LUNGA, "renew"), `Rinnova una banca dal nome lungo (${width})`);
    await attendi(`document.querySelector("a[data-open-bank]")`, `collegamento pronto (${width})`);
    const fuori = await ev(`(()=>{const out=[];const row=${riga(LUNGA)};for(const e of row.querySelectorAll("a,button,h3,h4,p")){if(!e.offsetHeight||e.closest(".sr-only"))continue;const p=(e.closest("li")??row);const s=getComputedStyle(p);const r=e.getBoundingClientRect(),q=p.getBoundingClientRect();if(r.right>q.right-parseFloat(s.paddingRight)+1||r.left<q.left-1||e.scrollWidth>e.clientWidth+1&&s.display!=="inline")out.push(e.innerText.slice(0,40)+" "+r.right+">"+q.right)}return out.join(" | ")})()`);
    verifica(fuori === "" && (await ev(`document.documentElement.scrollWidth<=innerWidth`)), `nome lungo: tutto dentro (${width})`, fuori);
  }
  await c.send("Emulation.setDeviceMetricsOverride", { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false });
  await c.send("Fetch.disable");
}
