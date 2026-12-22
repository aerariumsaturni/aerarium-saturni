// Catalogs of the settings area: same keys, same placeholders, fallback to English.
import { fileURLToPath } from "node:url";
import { test } from "node:test";
import assert from "node:assert/strict";
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";

import { LANGS, LANG_COOKIE, negotiate, normLang, pickLang, t } from "../lib/i18n.ts";

const load = (l) => JSON.parse(readFileSync(new URL(`../messages/${l}.json`, import.meta.url), "utf8"));
const en = load("en");
const it = load("it");
const holes = (s) => [...s.matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort();

test("en and it have exactly the same keys", () => {
  assert.deepEqual(Object.keys(it).sort(), Object.keys(en).sort());
});

test("every key has the same placeholders in both languages", () => {
  for (const k of Object.keys(en)) assert.deepEqual(holes(it[k]), holes(en[k]), k);
});

test("no empty text, no emoji, no placeholder text, no leading or trailing space", () => {
  for (const [name, cat] of [["en", en], ["it", it]]) {
    for (const [k, v] of Object.entries(cat)) {
      assert.equal(typeof v, "string", `${name}:${k}`);
      assert.ok(v.length > 0, `${name}:${k} is empty`);
      assert.equal(v, v.trim(), `${name}:${k} has outer space`);
      assert.doesNotMatch(v, /\p{Extended_Pictographic}/u, `${name}:${k} has an emoji`);
      assert.doesNotMatch(v, /lorem|todo|coming soon|prossimamente|tbd|xxx/i, `${name}:${k}`);
    }
  }
});

// Words that are the same in both languages: names of things (AI, Backup, Email, Webhook) and
// "Password". Any other text that is the same is probably a translation left undone.
const SAME_WORD = new Set([
  "nav.ai", "nav.backup", "login.password.label", "ai.title", "backup.title", "alerts.channel.email", "alerts.channel.webhook",
]);
test("Italian is not a copy of English (every text differs, except the words that are the same)", () => {
  const same = Object.keys(en).filter((k) => en[k] === it[k] && !SAME_WORD.has(k));
  assert.deepEqual(same, []);
});

test("t: substitutes placeholders and picks the language", () => {
  assert.equal(t("en", "throttle", { seconds: 42 }), en.throttle.replace("{seconds}", "42"));
  assert.equal(t("it", "throttle", { seconds: 42 }), it.throttle.replace("{seconds}", "42"));
});

test("t: unknown language falls back to English; unknown key returns the key", () => {
  assert.equal(t("fr", "login.title"), en["login.title"]);
  assert.equal(t(null, "login.title"), en["login.title"]);
  assert.equal(t("en", "no.such.key"), "no.such.key");
});

test("t: a placeholder without a value stays visible, a value is never interpreted as a template", () => {
  assert.equal(t("en", "throttle", {}), en.throttle);
  assert.equal(t("en", "throttle", { seconds: "{seconds} $& $1" }), en.throttle.replace("{seconds}", () => "{seconds} $& $1"));
});

test("normLang and negotiate", () => {
  assert.deepEqual([...LANGS], ["en", "it"]);
  assert.equal(normLang("it"), "it");
  assert.equal(normLang("IT-ch"), "it");
  assert.equal(normLang("de"), null);
  assert.equal(normLang(undefined), null);
  assert.equal(negotiate("it-CH,it;q=0.9,en;q=0.8"), "it");
  assert.equal(negotiate("de,en;q=0.5"), "en");
  assert.equal(negotiate("fr-FR,fr;q=0.9"), "en");
  assert.equal(negotiate(null), "en");
  assert.equal(negotiate("en;q=0.3,it;q=0.9"), "it");
});

// Every key the code asks for exists.
function sources(dir) {
  return readdirSync(dir).flatMap((n) => {
    const p = join(dir, n);
    return statSync(p).isDirectory() ? sources(p) : /\.tsx?$/.test(n) ? [p] : [];
  });
}
test("every key used by the settings code is in the catalog", () => {
  const root = fileURLToPath(new URL("..", import.meta.url));
  const files = [...sources(join(root, "components/settings")), ...sources(join(root, "app/settings"))];
  assert.ok(files.length > 0);
  const used = new Set();
  for (const f of files) {
    for (const m of readFileSync(f, "utf8").matchAll(/\bt[rn]?\(\s*(?:lang,\s*)?"([a-z][\w.]*)"/g)) used.add(m[1]);
  }
  assert.ok(used.size > 10, "the scan finds the keys");
  const all = { ...load("remote.en"), ...en };
  for (const k of used) assert.ok(k in all, `missing key ${k}`);
});

test("pickLang: the remembered language comes before the browser's", () => {
  assert.equal(LANG_COOKIE, "settings_lang");
  assert.equal(pickLang("it", "en-US,en;q=0.9"), "it");
  assert.equal(pickLang("en", "it-IT,it"), "en");
  assert.equal(pickLang("de", "it-IT,it"), "it"); // not one of ours: ignored
  assert.equal(pickLang(undefined, "it"), "it");
  assert.equal(pickLang(undefined, undefined), "en");
});
