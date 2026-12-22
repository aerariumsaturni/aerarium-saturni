// I percorsi delle pagine di 4b (avvisi, orari, AI, backup, generali, stato) e della password per
// tutta la dashboard, da tastiera, contro control-mock.mjs e api-mock.mjs. Lo lancia
// verifica-impostazioni.mjs (SOLO=4b per questo soltanto). Dati inventati.
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

export async function prova4b({ c, ev, base, mock, api, imposta, verifica }) {
  // Il servizio finto chiude le connessioni inattive dopo 5 s: una richiesta che le riusa puo' fallire.
  const ripeti = async (fai) => {
    for (let i = 0; ; i++) {
      try {
        return await fai();
      } catch (e) {
        if (i >= 3) throw e;
        await sleep(100);
      }
    }
  };
  const manda = (x) => ripeti(() => fetch(`${mock}/__mock`, { method: "POST", body: JSON.stringify(x) }));
  const registro = async () => (await ripeti(() => fetch(`${mock}/__mock/log`))).json();
  // La rotta senza query (`PUT /settings`) vale per ogni gruppo: `PUT /settings?group=ai` e' una di loro.
  const inviate = async (rotta) =>
    (await registro())
      .filter((r) => (rotta.includes("?") ? `${r.method} ${r.path}` === rotta : `${r.method} ${r.path.split("?")[0]}` === rotta))
      .map((r) => (r.body ? JSON.parse(r.body) : null));
  const richieste = async (prefisso) => (await registro()).filter((r) => r.method !== "GET" && r.path.startsWith(prefisso));
  const attendi = async (espressione, nome, ms = 9000) => {
    const fine = Date.now() + ms;
    let ultimo;
    while (Date.now() < fine) {
      ultimo = await ev(`!!(${espressione})`);
      if (ultimo) break;
      await sleep(80);
    }
    verifica(ultimo, nome, `${espressione} | ${await ev("document.querySelector('main').innerText.slice(0,400)")}`);
  };
  const TASTI = { Tab: [9, ""], Enter: [13, "\r"], Escape: [27, ""], " ": [32, " "], ArrowDown: [40, ""], ArrowUp: [38, ""] };
  const tasto = async (key) => {
    const [windowsVirtualKeyCode, text] = TASTI[key];
    await c.send("Input.dispatchKeyEvent", { type: "keyDown", key, code: key === " " ? "Space" : key, windowsVirtualKeyCode, text });
    await c.send("Input.dispatchKeyEvent", { type: "keyUp", key, code: key === " " ? "Space" : key, windowsVirtualKeyCode });
  };
  const fino = async (condizione) => {
    for (let i = 0; i < 200; i++) {
      if (await ev(`((e)=>!!(${condizione}))(document.activeElement)`)) return true;
      await tasto("Tab");
    }
    return false;
  };
  const raggiungi = async (condizione, nome) => {
    const ok = await fino(condizione);
    verifica(ok, `da tastiera: ${nome}`, condizione);
    return ok;
  };
  const premi = async (condizione, nome, tastoDa = "Enter") => {
    if (await raggiungi(condizione, nome)) await tasto(tastoDa);
  };
  const scrivi = async (condizione, testo, nome) => {
    if (!(await raggiungi(condizione, nome))) return;
    await ev("document.activeElement.select?.()");
    await c.send("Input.insertText", { text: testo });
  };
  // Un elenco a discesa nativo non si pilota con le frecce in Chrome senza schermo: ci si arriva
  // con Tab (provato) e il valore si sceglie come farebbe il browser, con un evento change.
  const scegli = (valore) =>
    ev(`(s=>{Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype,"value").set.call(s,${JSON.stringify(valore)});s.dispatchEvent(new Event("change",{bubbles:true}))})(document.activeElement)`);
  const nome = (n) => `e.name===${JSON.stringify(n)}`;
  const pulsante = (testo) => `e.tagName==="BUTTON" && e.innerText.replace(/\\u00a0/g," ").trim().startsWith(${JSON.stringify(testo)})`;
  const dice = (testo, dove = "main") => `document.querySelector(${JSON.stringify(dove)}).innerText.replace(/\\u00a0/g," ").includes(${JSON.stringify(testo)})`;
  const nuova = async (percorso, flow = {}, lingua = "en", stato = "in") => {
    await imposta(stato, lingua);
    await manda({ flow });
    await c.send("Page.navigate", { url: `${base}${percorso}` });
    await attendi(`document.querySelector("main h2") && document.readyState==="complete"`, `pagina pronta ${percorso}`);
    await sleep(500);
  };

  // --- le sezioni si raggiungono da tastiera e restano in vista ---------------------------------
  await nuova("/settings/connectors");
  for (const [testo, percorso] of [["Alerts", "alerts"], ["Schedule", "schedule"], ["AI", "ai"], ["Backup", "backup"], ["General", "general"], ["Status", "status"]]) {
    await ev("document.querySelector('nav[aria-label] a')?.focus()");
    await premi(`e.tagName==="A" && e.innerText.trim()===${JSON.stringify(testo)}`, `sezione ${testo}`);
    await attendi(`location.pathname==="/settings/${percorso}"`, `sezione ${testo}: si apre /settings/${percorso}`);
    await sleep(600);
  }

  // --- avvisi -----------------------------------------------------------------------------------
  await nuova("/settings/alerts");
  verifica(await ev(`document.querySelectorAll("[data-alert]").length`) === 7, "avvisi: sette tipi");
  verifica(await ev(`[...document.querySelectorAll("input")].every(i=>i.labels.length>=1)`), "avvisi: ogni campo ha la sua etichetta");
  await ev("document.querySelector('h2').focus()");
  await premi(`e.name==="NOTIFY_SOURCE_BROKEN_CHANNELS:webhook"`, "spunta Webhook per «una fonte non funziona»", " ");
  await scrivi(nome("NOTIFY_EMAIL_TO"), "mario@example.com", "scrive il destinatario");
  await sleep(200);
  verifica(await ev(`document.querySelector("[data-action=test-email]").getAttribute("aria-disabled")==="true"`), "avvisi: con modifiche non salvate la prova e' ferma");
  verifica(await ev(dice("Save your changes first")), "avvisi: dice di salvare prima");
  await premi(pulsante("Save"), "Salva gli avvisi");
  await attendi(dice("Saved."), "avvisi: salvato");
  const salvato = (await inviate("PUT /settings")).at(-1)?.set ?? {};
  verifica(salvato.NOTIFY_EMAIL_TO === "mario@example.com" && salvato.NOTIFY_SOURCE_BROKEN_CHANNELS === "email,webhook" && Object.keys(salvato).length === 2, "avvisi: manda solo cio' che e' cambiato", JSON.stringify(salvato));
  await premi(`e.dataset.action==="test-email"`, "Invia una prova (email)");
  await attendi(dice("Sending the test message"), "avvisi: dice che sta inviando");
  await attendi(dice("The server accepted the message"), "avvisi: l'esito reale della prova");
  verifica((await inviate("POST /jobs/notify-test")).at(-1)?.channel === "email", "avvisi: la prova nomina il canale");
  await manda({ flow: { test: "auth", testMs: 300 } });
  await premi(`e.dataset.action==="test-email"`, "Invia una prova che fallisce");
  await attendi(dice("refused the user name or the password"), "avvisi: la prova dice perche' e' fallita");
  verifica(await ev(`[...document.querySelectorAll("main details")].some(d=>d.textContent.includes("SMTPAuthenticationError 535"))`), "avvisi: il tipo di errore e' nei dettagli tecnici");
  verifica(!(await ev("document.body.innerText")).includes("invented-pw"), "avvisi: nessuna password in vista");
  // errore di un campo: sul campo, non perso
  await scrivi(nome("NOTIFY_EMAIL_FROM"), "non-un-indirizzo", "scrive un mittente sbagliato");
  await premi(pulsante("Save"), "Salva il mittente sbagliato");
  await attendi(`document.querySelector("[data-setting=NOTIFY_EMAIL_FROM] [role=alert]")?.innerText.includes("email address")`, "avvisi: l'errore sta sul campo");
  await manda({ flow: { test: "ok" } });

  // --- orari -----------------------------------------------------------------------------------
  await nuova("/settings/schedule");
  verifica(await ev(`document.querySelectorAll("[data-job]").length`) === 6, "orari: sei lavori");
  verifica(await ev(dice("Every day at 07:00")), "orari: l'orario in parole");
  if (await raggiungi(`e.closest("[data-job=backup]") && e.tagName==="SELECT"`, "orari: il tipo di ripetizione del backup")) await scegli("weekly");
  await attendi(`document.querySelector("[data-job=backup] fieldset")`, "orari: «Ogni settimana» mostra i giorni");
  await premi(`e.name==="backup-day-3"`, "orari: spunta mercoledi'", " ");
  await premi(`e.name==="on-gate-paypal"`, "orari: spegne il controllo PayPal", " ");
  verifica(await ev(dice("after you save")), "orari: dice che vale dopo il salvataggio");
  const prima = (await richieste("/jobs")).length;
  await premi(pulsante("Save"), "orari: Salva");
  await attendi(dice("Saved. The new times count from now."), "orari: salvato");
  const orari = (await inviate("PUT /settings")).at(-1)?.set ?? {};
  verifica(orari.SCHEDULE_BACKUP === "30 7 * * 1,3" && orari.SCHEDULE_GATE_PAYPAL === "" && Object.keys(orari).length === 2, "orari: salva solo i due cambiati, spento = vuoto", JSON.stringify(orari));
  verifica((await richieste("/jobs")).length === prima, "orari: cambiare un orario non chiede nessun lavoro");
  verifica(await ev(dice("Every Monday and Wednesday at 07:30")), "orari: dopo il salvataggio l'orario e' in parole");

  // --- AI --------------------------------------------------------------------------------------
  await nuova("/settings/ai");
  verifica(await ev(`document.querySelector("input[value=none]").checked`), "AI: «nessuno» e' scelto in partenza");
  verifica(await ev(dice("Nothing leaves this machine")), "AI: dice che nulla esce");
  verifica(await ev(`document.querySelectorAll("[data-setting]").length`) === 0, "AI: senza servizio nessun campo");
  await premi(`e.type==="radio"`, "AI: raggiunge la scelta", "ArrowDown");
  await attendi(`document.querySelector("input[value=claude]").checked`, "AI: con la freccia sceglie Claude");
  verifica(await ev(`document.querySelectorAll("[data-setting]").length`) === 3 && await ev(dice("sends descriptions of your movements")), "AI: solo i campi di Claude e che cosa esce");
  await tasto("ArrowDown");
  await attendi(`document.querySelector("input[value=anthropic-api]").checked`, "AI: poi l'API di Anthropic");
  verifica(await ev(`[...document.querySelectorAll("[data-setting]")].map(e=>e.dataset.setting).includes("ANTHROPIC_API_KEY")`), "AI: compare la chiave, segreta");
  verifica(!(await ev(`document.querySelector("main").innerText`)).includes("AI_CLAUDE_BIN"), "AI: i campi di Claude spariscono");
  await tasto("ArrowUp");
  await premi(pulsante("Save"), "AI: Salva");
  await attendi(dice("Saved."), "AI: salvato");
  const ai = (await inviate("PUT /settings")).at(-1)?.set ?? {};
  verifica(JSON.stringify(ai) === '{"AI_LLM_PROVIDER":"claude"}', "AI: salva solo il servizio scelto", JSON.stringify(ai));

  // --- backup ------------------------------------------------------------------------------------
  await nuova("/settings/backup", { backupMs: 800 });
  verifica(await ev(`document.querySelectorAll("[data-dump]").length`) === 12, "backup: l'elenco delle copie");
  verifica(await ev(dice("restored and compared: it works")), "backup: l'esito dell'ultimo e della prova di ripristino");
  await premi(`e.dataset.action==="backup"`, "backup: «Fai un backup adesso»");
  await attendi(dice("The backup is running"), "backup: dice che e' in corso");
  verifica(await ev(`document.querySelector("[data-action=backup]").getAttribute("aria-disabled")==="true"`), "backup: nel frattempo il pulsante e' fermo");
  await attendi(dice("Backup done."), "backup: l'esito");
  verifica((await inviate("POST /jobs/backup")).length === 1, "backup: una sola richiesta");
  await manda({ flow: { backup: "failed", backupMs: 300 } });
  await premi(`e.dataset.action==="backup"`, "backup: di nuovo, ora fallisce");
  await attendi(dice("did not finish, or its restore test failed"), "backup: l'errore in parole");
  verifica(await ev(`document.querySelector("a[href*=getting-started]").href.endsWith("#backups-and-restore") && document.querySelector("a[href*=getting-started]").rel.includes("noopener")`), "backup: il link alla procedura di ripristino");
  await scrivi(nome("BACKUP_RETENTION_DAYS"), "30", "backup: cambia i giorni");
  await premi(pulsante("Save"), "backup: Salva");
  await attendi(dice("Saved."), "backup: salvato");
  await attendi(dice("Copies are deleted after 30 days"), "backup: l'elenco si aggiorna con i giorni nuovi");

  // --- generali ----------------------------------------------------------------------------------
  await nuova("/settings/general");
  verifica(await ev(`document.querySelector("select[name=APP_LANGUAGE]").value==="en"`), "generali: lingua scelta");
  verifica(await ev(`!document.querySelector("input[name=DASHBOARD_LOGIN_REQUIRED]").checked`), "generali: la password per la dashboard e' spenta in partenza");
  await premi(`e.name==="DASHBOARD_LOGIN_REQUIRED"`, "generali: accende la password per la dashboard", " ");
  await attendi(dice("every page of the dashboard asks for the settings password"), "generali: dice che cosa succede");
  await scrivi(nome("APP_TIMEZONE"), "!!", "generali: scrive un fuso sbagliato");
  await premi(pulsante("Save"), "generali: Salva con un errore");
  await attendi(`document.querySelector("[data-setting=APP_TIMEZONE] [role=alert]")?.innerText.includes("time zone")`, "generali: l'errore sta sul campo");
  await scrivi(nome("APP_TIMEZONE"), "Europe/Zurich", "generali: lo corregge");
  await ev(`(e=>{Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,"value").set.call(e,"");e.dispatchEvent(new Event("input",{bubbles:true}))})(document.querySelector("input[name=TOPUP_OWNER_NAMES]"))`);
  if (await raggiungi(`e.name==="APP_LANGUAGE"`, "generali: raggiunge la lingua")) await scegli("it");
  await premi(pulsante("Save"), "generali: Salva");
  await attendi(`document.querySelector("h2").innerText==="Generali"`, "generali: la pagina passa all'italiano subito dopo il salvataggio");
  await attendi(`document.documentElement.lang==="it"`, "generali: e con lei tutto il documento");
  const inviato = (await inviate("PUT /settings")).at(-1) ?? {};
  const gen = inviato.set ?? {};
  verifica(JSON.stringify(inviato.remove) === '["TOPUP_OWNER_NAMES"]' && !("TOPUP_OWNER_NAMES" in gen), "generali: un campo facoltativo svuotato si toglie", JSON.stringify(inviato));
  verifica(gen.DASHBOARD_LOGIN_REQUIRED === "true" && gen.APP_LANGUAGE === "it" && gen.APP_TIMEZONE === "Europe/Zurich", "generali: salva i tre cambi", JSON.stringify(gen));
  await manda({ flow: { protect: false }, language: "en" });

  // --- stato -------------------------------------------------------------------------------------
  await nuova("/settings/status", { checks: "problems", migrateMs: 500 });
  verifica(await ev(`document.querySelector("[data-summary]").dataset.summary==="fail"`), "stato: dice che qualcosa non funziona");
  verifica(await ev(dice("Press Update the database below.")), "stato: la correzione e' nelle parole della pagina");
  verifica(await ev(dice("In Connectors, press Manage on Interactive Brokers")), "stato: dice dove andare");
  verifica(!(await ev("document.querySelector('main').innerText")).includes("docker compose run"), "stato: nessun comando da terminale nelle correzioni");
  await premi(`e.dataset.action==="update-database"`, "stato: «Aggiorna il database»");
  verifica(await ev(dice("applied whole or not at all")), "stato: chiede conferma e dice che cosa e' garantito");
  verifica(await ev(`document.activeElement.dataset.action==="update-database-confirm"`), "stato: il fuoco passa alla conferma");
  await tasto("Enter");
  await attendi(dice("1 update of the database was applied."), "stato: l'esito dell'aggiornamento");
  await attendi(dice("Everything works.") + " || " + dice("with something to look at"), "stato: si ricontrolla da solo");
  verifica((await inviate("POST /jobs/migrate")).length === 1, "stato: una sola richiesta di aggiornamento");
  // l'importazione di un estratto vecchio
  const carica = (provider, nomeFile, tipo) =>
    ev(`(i=>{const d=new DataTransfer();d.items.add(new File(["a,b\\n1,2\\n"],${JSON.stringify(nomeFile)},{type:${JSON.stringify(tipo)}}));i.files=d.files;i.dispatchEvent(new Event("change",{bubbles:true}))})(document.querySelector("[data-import=${provider}] input[type=file]"))`);
  await carica("revolutcsv", "statement.pdf", "application/pdf");
  await sleep(200);
  verifica(await ev(`document.querySelector("[data-import=revolutcsv]").innerText.includes("ends in .csv")`), "stato: un file del tipo sbagliato e' rifiutato nel browser");
  await ev(`document.querySelector("[data-import=revolutcsv]").requestSubmit()`);
  await sleep(300);
  verifica((await inviate("POST /uploads/statement/revolutcsv")).length === 0, "stato: e non parte");
  await carica("revolutcsv", "account-statement.csv", "text/csv");
  await ev(`document.querySelector("[data-import=revolutcsv]").requestSubmit()`);
  await attendi(dice("The file was received and is being imported"), "stato: dice che il file e' arrivato");
  await attendi(dice("12 new movements were added."), "stato: l'importazione dice quanti movimenti sono nuovi");
  await manda({ flow: { import: "failed", importMs: 300 } });
  await carica("buddybankpdf", "movements.pdf", "application/pdf");
  await ev(`document.querySelector("[data-import=buddybankpdf]").requestSubmit()`);
  await attendi(dice("The file could not be imported"), "stato: se l'importazione fallisce lo dice");

  // --- la password per tutta la dashboard -------------------------------------------------------
  if (!api) return;
  const prendi = async (percorso, init) => {
    try {
      const r = await fetch(`${base}${percorso}`, { redirect: "manual", ...init });
      return { status: r.status, luogo: r.headers.get("location"), testo: r.status >= 400 ? await r.text() : "" };
    } catch (e) {
      return { status: 0, luogo: null, testo: String(e.cause ?? e) };
    }
  };
  const accesso = (on) => ripeti(() => fetch(`${api}/__mock/access?on=${on}`));
  await accesso(0);
  await imposta("login");
  await manda({ flow: { protect: false } });
  verifica((await prendi("/spese")).status === 200 && (await prendi("/api/summary")).status === 200, "dashboard: senza l'interruttore tutto e' aperto, come prima");
  await manda({ flow: { protect: true } });
  await sleep(3300); // "non protetta" si ricorda 3 secondi (lib/dashboardGate.ts): l'interruttore vale entro pochi secondi
  const pagina = await prendi("/spese?range=1A");
  verifica(pagina.status === 307 && /\/settings\/connectors\?next=%2Fspese%3Frange%3D1A$/.test(pagina.luogo ?? ""), "dashboard: con l'interruttore, una pagina rimanda al login", JSON.stringify(pagina));
  for (const p of ["/api/summary", "/api/timeseries", "/api/cassa", "/api/spese", "/api/valute", "/api/chat/health", "/api/qualcosa-di-nuovo"]) {
    const r = await prendi(p);
    verifica(r.status === 401, `dashboard: ${p} chiude con 401`, JSON.stringify(r));
  }
  verifica((await prendi("/api/summary", { method: "POST" })).status === 401, "dashboard: anche un POST");
  verifica((await prendi("/settings/connectors")).status === 200, "dashboard: la pagina di accesso resta raggiungibile");
  verifica((await prendi("/api/control/state")).status === 200, "dashboard: e il proxy di control (che controlla da se' la sessione)");
  const sfuggito = await fetch(`${base}/settings/%2e%2e/api/summary`, { redirect: "manual" });
  verifica(sfuggito.status !== 200, "dashboard: %2e%2e non apre l'API", String(sfuggito.status));
  // il login riporta alla pagina chiesta
  await c.send("Network.clearBrowserCookies");
  await c.send("Page.navigate", { url: `${base}/spese?range=1A` });
  await attendi(`location.pathname==="/settings/connectors" && document.querySelector("input[name=password]")`, "dashboard: il browser arriva al login");
  verifica((await ev("location.search")).includes("next=%2Fspese"), "dashboard: l'indirizzo porta la pagina chiesta");
  await ev("document.querySelector('input[name=password]').focus()");
  await c.send("Input.insertText", { text: "mock-password-1" });
  await tasto("Enter");
  await attendi(`location.pathname==="/spese" && location.search==="?range=1A"`, "dashboard: dopo il login torna alla pagina chiesta");
  // l'indirizzo di ritorno non porta fuori dal sito
  await imposta("login");
  await manda({ flow: { protect: true } });
  await c.send("Network.clearBrowserCookies");
  await c.send("Page.navigate", { url: `${base}/settings/connectors?next=${encodeURIComponent("//evil.example/x")}` });
  await attendi(`document.querySelector("input[name=password]")`, "dashboard: login con un ritorno strano");
  await ev("document.querySelector('input[name=password]').focus()");
  await c.send("Input.insertText", { text: "mock-password-1" });
  await tasto("Enter");
  await sleep(1500);
  verifica((await ev("location.hostname")) === "127.0.0.1", "dashboard: un ritorno su un altro sito e' ignorato", await ev("location.href"));
  // control giu': chiuso se l'API dice che l'interruttore e' acceso, aperto se dice che e' spento
  await imposta("down");
  await accesso(1);
  const chiusa = await prendi("/spese");
  verifica(chiusa.status === 503 && chiusa.testo.includes("closed for now"), "dashboard: control giu' e interruttore acceso: chiusa, con un messaggio chiaro", `${chiusa.status}`);
  verifica((await prendi("/api/summary")).status === 503, "dashboard: anche l'API di dati resta chiusa");
  await accesso(0);
  await sleep(3500);
  verifica((await prendi("/spese")).status === 200, "dashboard: control giu' e interruttore spento: aperta, come prima");
  await imposta("login");
  await manda({ flow: { protect: false } });
}
