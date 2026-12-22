// Which language the dashboard speaks. The rule is the same on the server and in the browser, so
// that both write the same text (no hydration mismatch).

import { normLang, negotiate, type Lang } from "./i18n.ts";

// 1. the language of the application, as the API says it (APP_LANGUAGE: the settings page changes
//    it and the next page load has it, with no restart);
// 2. the one remembered in the browser (the API did not answer in time: the dashboard still
//    speaks the language it spoke last, and the settings service is not needed);
// 3. the language of the browser; 4. English, when nothing says otherwise.
export function chooseLang(
  fromApi: unknown,
  remembered: unknown,
  acceptLanguage: string | null | undefined,
): Lang {
  return normLang(fromApi) ?? normLang(remembered) ?? negotiate(acceptLanguage);
}
