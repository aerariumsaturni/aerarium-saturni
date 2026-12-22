// Console chat: CTRL+K apre e mette il focus, una domanda percorre lo
// stream SSE fino alla spiegazione; con il servizio giu' compare AI OFFLINE.
// Uso: node tests/mock/verifica-chat.mjs <base-url> online|offline [png]
import { writeFileSync } from "node:fs";
import { avviaChrome, client, apri } from "./screenshot.mjs";
import { f, t } from "./lingua.mjs";

const [web, atteso, png] = process.argv.slice(2);
const { proc, ws } = await avviaChrome();
const c = client(ws);
const ev = async (expr) => (await c.send("Runtime.evaluate", { expression: expr, awaitPromise: true })).result.value;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
let ko = 0;
const verifica = (cond, cosa) => { console.log((cond ? "OK   " : "KO   ") + cosa); if (!cond) ko++; };
try {
  await c.send("Page.enable");
  await apri(c, `${web}/`, { w: 1440, h: 900, mobile: false, tema: "light" });
  await sleep(800);
  const badge = await ev(`document.body.innerText.includes(${JSON.stringify(t("chat.offline"))})`);
  verifica(atteso === "offline" ? badge : !badge, `badge AI OFFLINE ${atteso === "offline" ? "presente" : "assente"}`);
  await c.send("Input.dispatchKeyEvent", { type: "keyDown", key: "k", code: "KeyK", modifiers: 2, windowsVirtualKeyCode: 75 });
  await c.send("Input.dispatchKeyEvent", { type: "keyUp", key: "k", code: "KeyK", modifiers: 2, windowsVirtualKeyCode: 75 });
  await sleep(300);
  verifica(await ev(`document.activeElement?.getAttribute("aria-label") === ${JSON.stringify(t("chat.input_label"))}`), "CTRL+K apre la console e mette il focus");
  await c.send("Input.insertText", { text: "quanto ho speso questo mese?" });
  await c.send("Input.dispatchKeyEvent", { type: "keyDown", key: "Enter", code: "Enter", text: "\r", windowsVirtualKeyCode: 13 });
  await c.send("Input.dispatchKeyEvent", { type: "keyUp", key: "Enter", code: "Enter", windowsVirtualKeyCode: 13 });
  await sleep(1500);
  const testo = await ev(`document.querySelector('[aria-label=${JSON.stringify(t("chat.console"))}]')?.innerText ?? ""`);
  if (atteso === "online") {
    verifica(testo.includes(t("chat.key.spese_per_categoria")) && /dato sintetico|synthetic data/.test(testo), "risposta in streaming: strumento, dati e spiegazione");
    verifica(testo.includes(f.num(389.4)), "numeri del risultato nel formato della lingua");
  } else {
    verifica(testo.includes(t("chat.error.chat_unreachable")) || testo.includes(t("chat.error.chat_error")) || testo.includes(t("chat.error.network")), "errore dichiarato nella conversazione");
  }
  if (png) writeFileSync(png, Buffer.from((await c.send("Page.captureScreenshot", { format: "png" })).data, "base64"));
  await c.send("Input.dispatchKeyEvent", { type: "keyDown", key: "Escape", code: "Escape", windowsVirtualKeyCode: 27 });
  await sleep(200);
  verifica(await ev(`!document.querySelector('[aria-label=${JSON.stringify(t("chat.console"))}]')`), "Esc chiude la console");
} finally {
  c.close();
  proc.kill();
}
process.exit(ko ? 1 : 0);
