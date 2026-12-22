// Correzione categoria dal browser contro l'API finta: pannello, salvataggio
// con regola, aggiornamento, errori del proxy. Screenshot desktop e mobile (tema chiaro).
// Uso: node tests/mock/verifica-correzione.mjs <web> <api> <cartella-png>
import { writeFileSync } from "node:fs";
import { join } from "node:path";
import { avviaChrome, client, apri } from "./screenshot.mjs";
import { t } from "./lingua.mjs";

const [web, api, out] = process.argv.slice(2);
const { proc, ws } = await avviaChrome();
const c = client(ws);
const ev = async (e) => (await c.send("Runtime.evaluate", { expression: e, awaitPromise: true })).result.value;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const shot = async (n) => writeFileSync(join(out, n), Buffer.from((await c.send("Page.captureScreenshot", { format: "png" })).data, "base64"));
let ko = 0;
const v = (cond, cosa) => { console.log((cond ? "OK   " : "KO   ") + cosa); if (!cond) ko++; };
try {
  await c.send("Page.enable");
  // --- desktop: SPESE, dettaglio Spesa alimentare
  await apri(c, `${web}/spese?categoria=${encodeURIComponent("Spesa alimentare")}`, { w: 1440, h: 900, mobile: false, tema: "light" });
  const desk = `[...document.querySelectorAll('tr[tabindex="0"]')].find((r) => r.offsetParent)`;
  const cp = await ev(`${desk}?.querySelector('td:nth-child(3)').innerText`);
  await ev(`${desk}.focus()`);
  await c.send("Input.dispatchKeyEvent", { type: "keyDown", key: "Enter", code: "Enter", text: "\r", windowsVirtualKeyCode: 13 });
  await sleep(300);
  v(await ev(`!!document.querySelector('[role="dialog"]')`), "Invio su un movimento apre il pannello");
  v(await ev(`document.activeElement?.name === "categoria" && document.activeElement.checked`), "focus sulla categoria attuale");
  v(await ev(`document.querySelector('[role="dialog"]').innerText.includes("AI")`), "fonte attuale mostrata (AI)");
  await ev(`document.querySelector('input[value="Ristoranti e bar"]').click()`);
  await ev(`document.querySelector('[role="dialog"] input[type="checkbox"]').click()`);
  await shot("ui10-correzione-desk-light.png");
  await ev(`[...document.querySelectorAll('[role="dialog"] button')].find((b) => b.innerText === ${JSON.stringify(t("correction.save"))}).click()`);
  await sleep(1500);
  v(await ev(`!document.querySelector('[role="dialog"]')`), "salvataggio chiude il pannello");
  const cassa = await (await fetch(`${api}/api/cassa`)).json();
  const stessi = cassa.movements.filter((m) => m.counterparty === cp);
  v(stessi.some((m) => m.category_source === "manuale" && m.category === "Ristoranti e bar"), `movimento «${cp}» corretto (manuale)`);
  v(stessi.length < 2 || stessi.some((m) => m.category_source === "regola"), "regola applicata agli altri movimenti dello stesso negozio");
  // il dettaglio dopo il refresh non contiene piu' quel movimento sotto Spesa alimentare
  v(!(await ev(`document.body.innerText.includes(${JSON.stringify(cp)})`)) || stessi.length === 0, "dati riletti dal server dopo il salvataggio");
  // --- errori dal proxy (solo POST, solo questo percorso, corpo validato)
  const st = async (path, body, method = "POST") =>
    ev(`fetch(${JSON.stringify(path)}, {method: "${method}", headers: {"content-type": "application/json"}, body: ${method === "GET" ? "undefined" : JSON.stringify(JSON.stringify(body))}}).then((r) => r.status)`);
  v((await st("/api/movimenti/abc/categoria", { categoria: "Altro" })) === 404, "id non numerico -> 404");
  v((await st("/api/movimenti/202610001/categoria", { categoria: "Altro", amount: 1 })) === 422, "campo extra -> 422 (bloccato dal proxy)");
  v((await st("/api/movimenti/202610001/categoria", { categoria: "Inventata" })) === 422, "categoria fuori tassonomia -> 422");
  v((await st("/api/movimenti/999999/categoria", { categoria: "Altro" })) === 404, "movimento sconosciuto -> 404 dall'API");
  v((await st("/api/summary", { x: 1 })) === 405, "POST su un'altra route proxy -> 405");
  // --- mobile: CASSA, foglio dal basso
  await apri(c, `${web}/`, { w: 390, h: 844, mobile: true, tema: "light" });
  await ev(`[...document.querySelectorAll('button[aria-label*=${JSON.stringify(t("tx.fix_aria", { description: "", amount: "" }).split(": ")[1])}]')].find((b) => b.offsetParent).click()`);
  await sleep(300);
  const alt = await ev(`Math.min(...[...document.querySelectorAll('[role="dialog"] label')].map((l) => l.getBoundingClientRect().height))`);
  v(alt >= 44, `righe del foglio >= 44 px (${alt})`);
  await shot("ui10-correzione-mob-light.png");
} finally {
  c.close();
  proc.kill();
}
process.exit(ko ? 1 : 0);
