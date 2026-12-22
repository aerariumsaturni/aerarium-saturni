// The screenshots of the READMEs: brand/screenshots/<en|it>/<page>-<light|dark>.png, 1440 px wide.
// Invented data only: it needs the mocks (api-mock.mjs, control-mock.mjs) and the web app on them.
// Usage: node tests/mock/screenshot-readme.mjs <web-url> <api-mock-url> <control-mock-url|-> <output-folder> [page,...]
// Look at every picture before you commit it, and reduce it to 256 colours to keep the files small.
import { mkdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { apri, avviaChrome, client } from "./screenshot.mjs";

const [web, api, control, out, only] = process.argv.slice(2);
if (!web || !api || !control || !out) {
  console.error("usage: node tests/mock/screenshot-readme.mjs <web-url> <api-mock-url> <control-mock-url|-> <output-folder> [page,...]");
  process.exit(2);
}
const PAGES = [
  { name: "cash", path: "/?ccy=CHF", h: 900 },
  { name: "spending", path: "/spese?ccy=CHF", h: 900 },
  { name: "investments", path: "/investimenti?ccy=CHF", h: 900 },
  { name: "connectors", path: "/settings/connectors", h: 900 },
  { name: "remote", path: "/settings/remote", h: 700, flow: { remote: "off" } },
  { name: "status", path: "/settings/status", h: 900 },
].filter((p) => !only || only.split(",").includes(p.name));
const post = (url, body) => fetch(`${url}/__mock`, { method: "POST", body: JSON.stringify(body) });

const { proc, ws } = await avviaChrome();
const c = client(ws);
await c.send("Page.enable");
await c.send("Runtime.enable");
try {
  for (const language of ["en", "it"]) {
    mkdirSync(join(out, language), { recursive: true });
    await post(api, { language });
    for (const { name, path, h, flow } of PAGES) {
      if (path.startsWith("/settings")) await post(control, { state: "in", language, flow });
      for (const tema of ["light", "dark"]) {
        await apri(c, web + path, { w: 1440, h, mobile: false, tema });
        const { data } = await c.send("Page.captureScreenshot", { format: "png" });
        const file = join(out, language, `${name}-${tema}.png`);
        writeFileSync(file, Buffer.from(data, "base64"));
        console.log(file);
      }
    }
  }
} finally {
  c.close();
  proc.kill();
}
