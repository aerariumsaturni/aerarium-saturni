// Il percorso dell'accesso da remoto contro control-mock.mjs: accendi, accesso, indirizzo, usa,
// spegni, esci. Lo lancia verifica-impostazioni.mjs (SOLO=remoto per questo soltanto).
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

export async function provaRemoto({ c, ev, base, mock, imposta, verifica }) {
  const manda = (x) => fetch(`${mock}/__mock`, { method: "POST", body: JSON.stringify(x) });
  const inviate = async (rotta) => (await (await fetch(`${mock}/__mock/log`)).json()).filter((r) => `${r.method} ${r.path}` === rotta).map((r) => JSON.parse(r.body || "null"));
  const attendi = async (espressione, nome) => {
    const fine = Date.now() + 12000;
    while (Date.now() < fine && !(await ev(`!!(${espressione})`))) await sleep(80);
    verifica(await ev(`!!(${espressione})`), nome, await ev("document.querySelector('main').innerText.slice(0,400)"));
  };
  const schermo = (quale, nome) => attendi(`document.querySelector('[data-remote="${quale}"]')`, nome);
  const clic = async (sel) => (await ev(`document.querySelector(${JSON.stringify(sel)}).click()`), sleep(250));
  const invia = async () => (await ev(`document.querySelector("[data-panel] form").requestSubmit()`), sleep(250));
  const scrivi = async (sel, text) => {
    await ev(`(e=>{e.focus();e.select()})(document.querySelector(${JSON.stringify(sel)}))`);
    await c.send("Input.insertText", { text });
  };
  const nuova = async (flow) => {
    await imposta("in", "en");
    await manda({ flow });
    await c.send("Page.navigate", { url: `${base}/settings/remote` });
    await sleep(500);
  };

  await nuova({ remote: "off" });
  await schermo("off", "remoto: spento");
  await clic("[data-action=turn_on]");
  verifica(await ev(`document.activeElement.closest("[data-panel]") !== null`), "remoto: il fuoco entra nel pannello");
  verifica(await ev(`(p=>p.innerText.includes("without a password") && p.querySelector('a[href="/settings/general"]') !== null)(document.querySelector("[data-panel]"))`), "remoto: senza password lo dice e porta all'interruttore");
  await scrivi("[name=name]", "Casa Mia");
  await invia();
  verifica((await inviate("PUT /remote")).length === 0 && (await ev(`document.querySelector("[name=name]").getAttribute("aria-invalid")`)) === "true", "remoto: un nome sbagliato non parte");
  await scrivi("[name=name]", "casa");
  await invia();
  verifica(JSON.stringify(await inviate("PUT /remote")) === '[{"on":true,"name":"casa"}]', "remoto: accendi manda nome e nient'altro", JSON.stringify(await inviate("PUT /remote")));
  await schermo("login", "remoto: arriva il link da solo");
  verifica(await ev(`(a=>a.href.startsWith("https://login.tailscale.com/") && a.target==="_blank" && a.rel.includes("noopener") && a.rel.includes("noreferrer"))(document.querySelector("[data-remote] a"))`), "remoto: il link si apre a parte, senza riferimenti");
  await schermo("active", "remoto: dopo l'accesso la pagina prosegue da sola");
  await clic("[data-action=use]");
  await attendi(`document.querySelector("[data-remote]").innerText.includes("/settings/connectors/callback")`, "remoto: usa l'indirizzo, poi dice che cosa registrare");
  verifica(/^https:/.test((await inviate("PUT /settings?group=core"))[0]?.set.APP_BASE_URL ?? ""), "remoto: salva APP_BASE_URL");
  await clic("[data-action=turn_off]");
  verifica((await inviate("PUT /remote")).length === 1 && (await ev(`document.querySelector("[data-panel]").innerText.includes("will not open")`)), "remoto: spegnere chiede conferma e dice che l'indirizzo e' in uso");
  await clic("[data-action=confirm]");
  await schermo("off", "remoto: spento di nuovo");
  verifica(JSON.stringify((await inviate("PUT /remote")).at(-1)) === '{"on":false}', "remoto: spegni manda solo on=false");
  await clic("[data-action=leave]");
  await clic("[data-action=confirm]");
  await attendi(`document.querySelector('[data-remote="off"]') && !document.querySelector("[data-action=leave]")`, "remoto: uscito dall'account");
  verifica((await inviate("POST /remote/logout")).length === 1, "remoto: una sola uscita");

  await nuova({ remote: "off", remoteProtected: true });
  await schermo("off", "remoto: spento, dashboard con password");
  await clic("[data-action=turn_on]");
  verifica(await ev(`(p=>p.innerText.includes("asks for the settings password") && !p.innerText.includes("without a password") && !p.querySelector('a[href="/settings/general"]'))(document.querySelector("[data-panel]"))`), "remoto: con la password accesa il testo cambia");

  await nuova({ remote: "outside" });
  await schermo("outside", "remoto: gestito fuori");
  verifica(await ev(`document.querySelectorAll("[data-remote] button, [data-remote] a").length === 0`), "remoto: gestito fuori, nessun pulsante");
}
