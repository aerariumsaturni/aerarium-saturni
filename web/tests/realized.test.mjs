// Realized gains on the Investments page: the links of the two year filters, and what the
// section must never do (show a missing year as zero, say "closed" with a colour only).
import { fileURLToPath } from "node:url";
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { makeUi } from "../lib/ui.ts";

const root = fileURLToPath(new URL("..", import.meta.url));
const read = (p) => readFileSync(join(root, p), "utf8");
const page = read("components/investimenti/Investimenti.tsx");
const rows = read("components/investimenti/Realizzati.tsx");
const positions = read("components/investimenti/Posizioni.tsx");

test("every link of the page keeps the range and both years", () => {
  const calls = [...page.matchAll(/hrefInvest\(([^)]*)\)/g)].map((m) => m[1]).filter((a) => !a.includes(":"));
  assert.deepEqual(calls.sort(), ["r, anno, realizedYear", "range, a, realizedYear", "range, anno, y"]);
  assert.match(page, /sp\.set\("anno"/);
  assert.match(page, /sp\.set\("realized"/);
});

test("a figure that was not read is a dash, never a zero", () => {
  assert.match(page, /r\.realized == null \? "-"/);
  assert.match(positions, /n == null \? "-"/);
  assert.doesNotMatch(page + rows + positions, /realized \?\? 0\)\}<|f\.num\([^)]*realized \?\? 0/);
});

test("closed, the missing field and the commission are said in words, in both languages", () => {
  assert.match(rows, /s\.closed && .*t\("rg\.closed"\)/);
  for (const [lang, closed, net] of [["en", "CLOSED", /net of the commission/], ["it", "CHIUSO", /al netto della commissione/]]) {
    const { t } = makeUi(lang, "UTC");
    assert.equal(t("rg.closed"), closed);
    assert.match(t("rg.note"), net);
    assert.match(t("rg.no_field", { years: "2026", sections: "Trades" }), /2026.*"Realized P\/L".*Trades/);
  }
});

test("a missing Corporate Actions section is a note; only years without sales data warn on a position", () => {
  assert.match(page, /missing_section\.includes\("corporate_actions"\)\) notes\.push/);
  assert.match(positions, /cov\.missing\.length > 0 && \(/);
  assert.doesNotMatch(positions, /cov\.complete\b/);
});
