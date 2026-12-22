import { cache } from "react";
import { cookies, headers } from "next/headers";
import { controlState } from "@/lib/controlServer";
import { LANG_COOKIE } from "@/lib/i18n";
import { chooseLang } from "@/lib/lang";
import { makeUi, type Ui } from "@/lib/ui";
import { normZone } from "@/lib/format";
import { valuteOpzionali } from "@/lib/ccyServer";

// The language and the time zone of this request, read once per request. The API says them
// (/api/valute carries APP_LANGUAGE and APP_TIMEZONE); when it does not answer, the cookie of the
// last language used and then the browser's decide, so the dashboard works in the right
// language with the settings service down and, with a stopped API, still in a language.
// The settings area does not wait for the API (middleware.ts marks it): there the settings service
// says the same APP_LANGUAGE.
export const getLangInfo = cache(async (): Promise<{ ui: Ui; fromApi: boolean }> => {
  const h = await headers();
  const jar = await cookies();
  const settingsArea = h.get("x-area") === "settings";
  const valute = settingsArea ? null : await valuteOpzionali();
  const known = settingsArea ? (await controlState())?.language : valute?.language;
  const lang = chooseLang(known, jar.get(LANG_COOKIE)?.value, h.get("accept-language"));
  return { ui: makeUi(lang, normZone(valute?.timezone)), fromApi: !!valute?.language };
});

export async function getUi(): Promise<Ui> {
  return (await getLangInfo()).ui;
}
