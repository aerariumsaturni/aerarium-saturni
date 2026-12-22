// Every page and panel of the dashboard, in both languages, both themes, at 1440 and 390 px, with an
// audit of the page for overflow: a page wider than the window, a text cut by its box, a text that
// spills out of it. Needs the mock API (api-mock.mjs) and the web app started on it.
// Usage: node tests/mock/screenshot-dashboard.mjs <web-url> <mock-api-url> <output-folder> [en,it]
// Files: <lang>-<state>-<desk|mob>-<light|dark>.png, and <output-folder>/audit.json.
// The mock API says the language (POST /__mock): the page follows it at the next load.
import { mkdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { avviaChrome, client, apri } from "./screenshot.mjs";

const [web, api, out, langs = "en,it"] = process.argv.slice(2);
if (!web || !api || !out) {
  console.error("usage: node tests/mock/screenshot-dashboard.mjs <web-url> <mock-api-url> <output-folder> [en,it]");
  process.exit(2);
}
mkdirSync(out, { recursive: true });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

// open the n-th security of the realized gains and bring the section to the top
const REALIZED = (n) => `{ const s = [...document.querySelectorAll("section")].find((x) => /realized|realizzati/i.test(x.querySelector("h2").textContent)); s.querySelectorAll("tbody tr button")[${n}].click(); s.scrollIntoView(); }`;

// name, path, layouts it applies to, actions run after the load (a page expression)
const STATI = [
  { nome: "cash", path: "/" },
  { nome: "cash-zero-accounts", path: "/", layouts: ["desk", "mob"], azione: `document.querySelectorAll("details summary").forEach((s) => s.click())` },
  { nome: "cash-search", path: "/?q=grocer" },
  { nome: "spending", path: "/spese" },
  { nome: "spending-category", path: "/spese?categoria=Spesa%20alimentare" },
  { nome: "spending-all-mobile", path: "/spese?tutte=1", layouts: ["mob"] },
  { nome: "investments", path: "/investimenti" },
  { nome: "investments-max", path: "/investimenti?range=MAX" },
  { nome: "investments-notes", path: "/investimenti", azione: `document.querySelectorAll("details summary").forEach((s) => s.click())` },
  { nome: "position-detail", path: "/investimenti", azione: `(document.querySelector("tbody tr button")||{click(){}}).click()` },
  { nome: "realized", path: "/investimenti", azione: `[...document.querySelectorAll("h2")].find((h) => /realized|realizzati/i.test(h.textContent)).scrollIntoView()` },
  { nome: "realized-year", path: `/investimenti?anno=${new Date().getFullYear()}&realized=${new Date().getFullYear() - 1}`, azione: REALIZED(0) },
  { nome: "realized-open", path: "/investimenti", azione: REALIZED(2) },
  { nome: "realized-closed", path: "/investimenti", azione: REALIZED(0) },
  { nome: "realized-gaps", path: "/investimenti", realized: "gaps", azione: REALIZED(1) + `; document.querySelectorAll("details summary").forEach((s) => s.click())` },
  { nome: "realized-refused", path: "/investimenti", realized: "refused", azione: REALIZED(1) },
  { nome: "realized-sections", path: "/investimenti", realized: "sections", azione: REALIZED(1) + `; document.querySelectorAll("details summary").forEach((s) => s.click())` },
  { nome: "realized-no-trades", path: "/investimenti", realized: "trades", azione: `[...document.querySelectorAll("h2")].find((h) => /realized|realizzati/i.test(h.textContent)).scrollIntoView()` },
  { nome: "position-shared", path: "/investimenti", realized: "sections", azione: `[...document.querySelectorAll("tbody tr button")].find((b) => b.textContent.includes("EXTK")).click(); [...document.querySelectorAll("h2")][3].scrollIntoView()` },
  { nome: "position-realized", path: "/investimenti", realized: "gaps", azione: `[...document.querySelectorAll("tbody tr button")].find((b) => b.textContent.includes("EXTK")).click(); [...document.querySelectorAll("h2")][3].scrollIntoView()` },
  { nome: "plan", path: "/piano" },
  { nome: "plan-notes", path: "/piano", azione: `document.querySelectorAll("details summary").forEach((s) => s.click())` },
  { nome: "ask", path: "/chat", layouts: ["mob"] },
  {
    nome: "correction-panel",
    path: "/",
    azione: `(() => { const b = [...document.querySelectorAll('tr[tabindex="0"], button[aria-label*="categor"]')].find((x) => x.offsetParent); b && b.click(); })()`,
  },
];

const LAYOUTS = [["desk", 1440, 900, false], ["mob", 390, 844, true]];

// Run inside the page: what does not fit.
const AUDIT = `(() => {
  const out = { pageWider: document.documentElement.scrollWidth > window.innerWidth + 1, spilled: [], cut: [] };
  const vis = (el) => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0 && getComputedStyle(el).visibility !== "hidden"; };
  for (const el of document.querySelectorAll("body *")) {
    if (!vis(el) || !el.childNodes.length) continue;
    const own = [...el.childNodes].filter((n) => n.nodeType === 3 && n.textContent.trim()).map((n) => n.textContent.trim()).join(" ");
    if (!own) continue;
    const cs = getComputedStyle(el);
    const over = el.scrollWidth - el.clientWidth;
    if (over > 1 && cs.textOverflow === "ellipsis") out.cut.push(own.slice(0, 70));
    else if (over > 1 && cs.overflowX === "visible" && cs.display !== "inline") {
      const r = el.getBoundingClientRect();
      if (r.right > window.innerWidth + 1 && !el.closest(".scorrevole, .overflow-x-auto")) out.spilled.push(own.slice(0, 70));
    }
  }
  return out;
})()`;

const audit = {};
const { proc, ws } = await avviaChrome();
const c = client(ws);
await c.send("Page.enable");
await c.send("Runtime.enable");
const ev = async (e) => (await c.send("Runtime.evaluate", { expression: e, awaitPromise: true, returnByValue: true })).result.value;
try {
  for (const lang of langs.split(",")) {
    await fetch(`${api}/__mock`, { method: "POST", body: JSON.stringify({ language: lang }) });
    for (const st of STATI) {
      for (const [lay, w, h, mobile] of LAYOUTS) {
        if (st.layouts && !st.layouts.includes(lay)) continue;
        await fetch(`${api}/__mock`, { method: "POST", body: JSON.stringify({ realized: st.realized ?? "full" }) });
        for (const tema of ["light", "dark"]) {
          await apri(c, `${web}${st.path}`, { w, h, mobile, tema });
          if (st.azione) {
            await ev(st.azione);
            await sleep(500);
          }
          const f = join(out, `${lang}-${st.nome}-${lay}-${tema}.png`);
          writeFileSync(f, Buffer.from((await c.send("Page.captureScreenshot", { format: "png" })).data, "base64"));
          const a = await ev(AUDIT);
          const lng = await ev("document.documentElement.lang");
          audit[`${lang}-${st.nome}-${lay}-${tema}`] = { ...a, htmlLang: lng };
          if (lng !== lang) console.log(`WRONG LANG ${lang} ${st.nome}: <html lang=${lng}>`);
        }
      }
    }
    // the chat console, desktop: open, ask, answer
    for (const tema of ["light", "dark"]) {
      await apri(c, `${web}/`, { w: 1440, h: 900, mobile: false, tema });
      await c.send("Input.dispatchKeyEvent", { type: "keyDown", key: "k", code: "KeyK", modifiers: 2, windowsVirtualKeyCode: 75 });
      await c.send("Input.dispatchKeyEvent", { type: "keyUp", key: "k", code: "KeyK", modifiers: 2, windowsVirtualKeyCode: 75 });
      await sleep(300);
      await c.send("Input.insertText", { text: lang === "it" ? "quanto ho speso questo mese?" : "how much did I spend this month?" });
      await c.send("Input.dispatchKeyEvent", { type: "keyDown", key: "Enter", code: "Enter", text: "\r", windowsVirtualKeyCode: 13 });
      await c.send("Input.dispatchKeyEvent", { type: "keyUp", key: "Enter", code: "Enter", windowsVirtualKeyCode: 13 });
      await sleep(1500);
      writeFileSync(join(out, `${lang}-chat-console-desk-${tema}.png`), Buffer.from((await c.send("Page.captureScreenshot", { format: "png" })).data, "base64"));
      audit[`${lang}-chat-console-desk-${tema}`] = await ev(AUDIT);
    }
    // the ask page on a phone, after a question
    for (const tema of ["light", "dark"]) {
      await apri(c, `${web}/chat`, { w: 390, h: 844, mobile: true, tema });
      await ev(`document.querySelector("form input").focus()`);
      await c.send("Input.insertText", { text: lang === "it" ? "quanto ho speso questo mese?" : "how much did I spend this month?" });
      await c.send("Input.dispatchKeyEvent", { type: "keyDown", key: "Enter", code: "Enter", text: "\r", windowsVirtualKeyCode: 13 });
      await c.send("Input.dispatchKeyEvent", { type: "keyUp", key: "Enter", code: "Enter", windowsVirtualKeyCode: 13 });
      await sleep(1500);
      writeFileSync(join(out, `${lang}-ask-answer-mob-${tema}.png`), Buffer.from((await c.send("Page.captureScreenshot", { format: "png" })).data, "base64"));
      audit[`${lang}-ask-answer-mob-${tema}`] = await ev(AUDIT);
    }
  }
} finally {
  c.close();
  proc.kill();
}
writeFileSync(join(out, "audit.json"), JSON.stringify(audit, null, 1));
let problems = 0;
for (const [k, a] of Object.entries(audit)) {
  if (a.pageWider || a.spilled?.length || a.cut?.length) {
    problems++;
    console.log(k, a.pageWider ? "PAGE WIDER" : "", a.spilled?.length ? `spilled: ${a.spilled.join(" | ")}` : "", a.cut?.length ? `cut: ${a.cut.join(" | ")}` : "");
  }
}
console.log(`${Object.keys(audit).length} states, ${problems} with something that does not fit`);
