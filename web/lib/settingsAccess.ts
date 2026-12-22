// Rules of the settings area that do not need a browser: which screen a /state answer calls
// for, the password rule, how long to wait after too many attempts, and the sections.

import type { ControlState } from "./control.ts";

// Commands shown to the user. Not translated: they are typed as they are.
export const LOGS_COMMAND = "docker compose logs control";
export const RESET_COMMAND = "docker compose run --rm cli reset-password";

export type View = "unavailable" | "setup" | "login" | "unreadable" | "in";

function isState(x: unknown): x is ControlState {
  const s = x as Partial<ControlState> | null;
  return (
    typeof s === "object" &&
    s !== null &&
    typeof s.configured === "boolean" &&
    typeof s.unreadable === "boolean" &&
    typeof s.authenticated === "boolean"
  );
}

// null, or anything that is not a /state answer (control down, an error body), is "unavailable".
// A damaged password file wins over everything: nobody can log in and the setup must not be
// offered, as it would be refused.
export function viewOf(state: unknown): View {
  if (!isState(state)) return "unavailable";
  if (state.unreadable) return "unreadable";
  if (!state.configured) return "setup";
  return state.authenticated ? "in" : "login";
}

// control accepts 10 to 1024 characters. Counted as code points, as control counts them.
export const PASSWORD_MIN = 10;
export const PASSWORD_MAX = 1024;

export function passwordProblem(password: string): "short" | "long" | null {
  const length = [...password].length;
  return length < PASSWORD_MIN ? "short" : length > PASSWORD_MAX ? "long" : null;
}

// Seconds to wait after a 429: the body of control, else the Retry-After header, else 5.
export function secondsToWait(body: unknown, header: string | null): number {
  const ok = (n: unknown): n is number => typeof n === "number" && Number.isFinite(n) && n > 0;
  const fromBody = (body as { retry_after?: unknown } | null)?.retry_after;
  const fromHeader = header === null ? NaN : Number(header);
  const seconds = ok(fromBody) ? fromBody : ok(fromHeader) ? fromHeader : 5;
  return Math.min(3600, Math.ceil(seconds));
}

// Errors the access screens have a text for (catalog key `error.<code>`). For any other code the
// message of control itself is shown, which is already in the installation's language.
const KNOWN_ERRORS = new Set([
  "wrong_password",
  "wrong_code",
  "bad_password_length",
  "already_configured",
  "not_configured",
  "unreadable",
  "too_many_attempts",
  "login_required",
  "unavailable",
  "timeout",
  "busy",
  "internal",
  "too_large",
]);

export function errorKey(code: unknown): string | null {
  return typeof code === "string" && KNOWN_ERRORS.has(code) ? `error.${code}` : null;
}

// Sections of the settings area. Only those that exist: a section is added here together with
// its page (a test checks that each one has a page).
export interface Section {
  href: string;
  labelKey: string;
}
export const SECTIONS: readonly Section[] = [
  { href: "/settings/connectors", labelKey: "nav.connectors" },
  { href: "/settings/alerts", labelKey: "nav.alerts" },
  { href: "/settings/schedule", labelKey: "nav.schedule" },
  { href: "/settings/remote", labelKey: "nav.remote" },
  { href: "/settings/ai", labelKey: "nav.ai" },
  { href: "/settings/backup", labelKey: "nav.backup" },
  { href: "/settings/general", labelKey: "nav.general" },
  { href: "/settings/status", labelKey: "nav.status" },
];
