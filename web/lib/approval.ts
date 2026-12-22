// Approving the access at the bank: the countries and banks to choose from, the address that is
// opened, and the page the bank sends the browser back to.

import { problemText } from "./connectors.ts";
import { t, tn, type Lang } from "./i18n.ts";
import { dayText } from "./when.ts";

export const CALLBACK_PATH = "/settings/connectors/callback"; // control/banks_api.py: CALLBACK
export const CONTROL_PANEL = "https://enablebanking.com/cp/";

// An approval lasts 15 minutes in control: the page stops offering its link a little earlier.
export const LINK_MS = 14 * 60_000;

// --- choosing the bank ---------------------------------------------------------------------

// The European Economic Area and the United Kingdom, where the rules on access to accounts apply.
export const COUNTRIES = [
  "AT", "BE", "BG", "CY", "CZ", "DE", "DK", "EE", "ES", "FI", "FR", "GB", "GR", "HR", "HU", "IE",
  "IS", "IT", "LI", "LT", "LU", "LV", "MT", "NL", "NO", "PL", "PT", "RO", "SE", "SI", "SK",
];

export function defaultCountry(lang: Lang): string {
  return lang === "it" ? "IT" : "";
}

export function countryNames(lang: Lang): { code: string; name: string }[] {
  const names = new Intl.DisplayNames([lang], { type: "region" });
  const { compare } = new Intl.Collator(lang);
  return COUNTRIES.map((code) => ({ code, name: names.of(code) ?? code })).sort((a, b) => compare(a.name, b.name));
}

export interface Bank {
  name: string;
  country: string;
}

const fold = (s: string) => s.normalize("NFKD").replace(/\p{M}/gu, "").toLowerCase().trim();

// Banks whose name contains the text; those that start with it first.
export function findBanks(banks: readonly Bank[], text: string): Bank[] {
  const wanted = fold(text);
  const found = banks.filter((b) => fold(b.name).includes(wanted));
  return wanted ? found.sort((a, b) => Number(fold(b.name).startsWith(wanted)) - Number(fold(a.name).startsWith(wanted))) : found;
}

// --- the addresses -------------------------------------------------------------------------

// The address of the approval comes from outside: only an https one is ever opened.
export function httpsOnly(value: unknown): string | null {
  if (typeof value !== "string") return null;
  try {
    const url = new URL(value);
    return url.protocol === "https:" ? url.href : null;
  } catch {
    return null;
  }
}

// The address of our own page of return, from APP_BASE_URL, letter by letter as control writes it
// (control/banks_api.py: _callback): Enable Banking compares the text.
export function ownCallback(base: string | null | undefined): string | null {
  const authority = /^https:\/\/([^/?#]+)/i.exec(base?.trim() ?? "")?.[1];
  const host = authority?.slice(authority.lastIndexOf("@") + 1);
  return host && httpsOnly(`https://${host}`) ? `https://${host}${CALLBACK_PATH}` : null;
}

// What is wrong with an address pasted by hand, before sending it: a catalog key, or null.
export function pastedProblem(text: string): string | null {
  if (text.trim() === "") return "paste.empty";
  try {
    const url = new URL(text.trim());
    if (/^https?:$/.test(url.protocol) && url.searchParams.get("state")) return null;
  } catch {
    // not an address
  }
  return "paste.incomplete";
}

// --- the result ----------------------------------------------------------------------------

export interface Completed {
  bank: string;
  accounts: number;
  consent_until: string | null;
}

export function connectedText(done: Completed, lang: Lang, zone: string | null): string {
  const date = dayText(done.consent_until, lang, zone);
  return tn(lang, date ? "step3.done" : "step3.done_open", done.accounts, { date });
}

// --- the page of return --------------------------------------------------------------------

export type ReturnView = "retry" | "timeout" | "denied" | "expired" | "wrong_bank" | "no_accounts" | "service" | "failed";

const VIEWS: Record<string, ReturnView> = {
  // Nothing was tried yet: the same address still works.
  busy: "retry", too_many_attempts: "retry",
  // The approval is spent, and whether it worked is not known: sending it again cannot help.
  timeout: "timeout", unavailable: "timeout",
  denied: "denied", expired_state: "expired", wrong_bank: "wrong_bank", no_accounts: "no_accounts",
  service: "service", no_answer: "service",
};

export function returnView(code: unknown): ReturnView {
  return typeof code === "string" && Object.hasOwn(VIEWS, code) ? VIEWS[code] : "failed";
}

export function returnText(body: unknown, lang: Lang): string {
  const code = (body as { error?: unknown } | null)?.error;
  return returnView(code) === "timeout" ? t(lang, "return.timeout.body") : problemText(body, lang);
}

export interface Answer {
  ok: boolean;
  body: any; // eslint-disable-line @typescript-eslint/no-explicit-any -- JSON of control
}

// Sends the address the bank came back with, once per page load however many times React runs the
// effect, and takes it out of the address bar at once. It stays only here, in memory, and only
// while sending it again can help.
export function createReturn<A extends Answer>(send: (url: string) => Promise<A>) {
  let address: string | null = null;
  let current: Promise<A> | null = null;

  function go(): Promise<A> {
    current = send(address as string).then((answer) => {
      if (answer.ok || returnView(answer.body?.error) !== "retry") address = null;
      return answer;
    });
    return current;
  }

  return {
    // null: the page was opened without the bank's answer, or reloaded.
    begin(location: Pick<Location, "href" | "pathname" | "search">, history: Pick<History, "state" | "replaceState">): Promise<A> | null {
      if (current) return current;
      const { href, pathname, search } = location;
      const answer = new URLSearchParams(search).get("state") ? ((address = href), go()) : null;
      history.replaceState(history.state, "", pathname);
      return answer;
    },
    canRetry: () => address !== null,
    retry: () => (address === null ? null : go()),
  };
}
