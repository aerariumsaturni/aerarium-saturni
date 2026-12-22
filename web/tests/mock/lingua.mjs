// The language the checks expect: MOCK_LANG=en|it (default en), the same value the mock API
// declares (api-mock.mjs) so that the page and the expectations speak one language.
import { makeUi } from "../../lib/ui.ts";

export const LINGUA = process.env.MOCK_LANG === "it" ? "it" : "en";
export const ui = makeUi(LINGUA, "Europe/Zurich");
export const { t, f } = ui;
