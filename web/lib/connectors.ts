// Rules of the connectors page that need no browser: the order of the rows, their buttons, their
// line of facts, how an update ends, which files may be sent.

import type { ConnectorRow, LeftOut } from "./control.ts";
import { t, tn } from "./i18n.ts";
import { errorKey } from "./settingsAccess.ts";
import { dayText, whenText } from "./when.ts";

// --- the rows ------------------------------------------------------------------------------

const ORDER = ["attention", "setup", "works", "off"];
const rank = (state: string) => (ORDER.includes(state) ? ORDER.indexOf(state) : 1);

// What needs the user comes first. The row of the old connections ("bank:unassigned") stays under
// every bank whatever its state: its text speaks of the banks "listed above".
const OLD_CONNECTIONS = "bank:unassigned";

export function orderRows(rows: readonly ConnectorRow[]): ConnectorRow[] {
  const sorted = rows.filter((r) => r.id !== OLD_CONNECTIONS).sort((a, b) => rank(a.state) - rank(b.state));
  const old = rows.find((r) => r.id === OLD_CONNECTIONS);
  if (old) sorted.splice(sorted.findLastIndex((r) => r.provider === old.provider) + 1, 0, old);
  return sorted;
}

// The rows in the order they had, so that the one with an open panel does not move while its state
// changes; those that were not there come first.
export function keepOrder(rows: readonly ConnectorRow[], before: readonly string[]): ConnectorRow[] {
  return [...rows].sort((a, b) => before.indexOf(a.id) - before.indexOf(b.id));
}

export const ACTIONS = ["renew", "update", "upload", "connect", "turn_on", "manage", "turn_off"] as const;
export type Action = (typeof ACTIONS)[number];

// The time an update is possible again, while that is in the future.
export function quotaTime(row: ConnectorRow, now: Date): string | null {
  const at = row.update_available_at;
  return at && new Date(at).getTime() > now.getTime() ? at : null;
}

// The buttons of a row, in control's order of usefulness. Where there is Manage, turning off is
// inside it. One button is filled, and only on a row that needs the user: the first that can help
// now. None when the row asks about accounts left out: the answer is in the row.
export function buttonsOf(row: ConnectorRow, now: Date): { action: Action; primary: boolean }[] {
  const known = row.actions.filter((a): a is Action => (ACTIONS as readonly string[]).includes(a));
  const shown = known.filter((a) => !known.includes("manage") || a !== "turn_off");
  const helps = (a: Action) =>
    a === "turn_off" ? false : a === "manage" ? row.state === "setup" : a === "update" ? quotaTime(row, now) === null : true;
  const primary = row.state === "attention" || row.state === "setup" ? (row.left_out.length ? undefined : shown.find(helps)) : undefined;
  return shown.map((action) => ({ action, primary: action === primary }));
}

// "Add a bank" at the top of the page. While no bank is connected (or their file cannot be read)
// Enable Banking has a row of its own, with its own way out.
export function canAddBank(rows: readonly ConnectorRow[]): boolean {
  return !rows.some((r) => r.id === "enablebanking");
}

// One line: how many accounts, the last update. How long the access lasts has its own bar.
export function factsOf(row: ConnectorRow, lang: string, zone: string | null, now: Date): string {
  if (row.state === "off") return "";
  const facts: string[] = [];
  if (row.accounts) facts.push(tn(lang, "row.accounts", row.accounts));
  const when = whenText(row.last_update, lang, zone, now);
  if (when) facts.push(t(lang, row.kind === "manual" ? "row.last_upload" : "row.last_update", { when }));
  const line = facts.join(" · ");
  return line.charAt(0).toUpperCase() + line.slice(1);
}

// --- the access to a bank ------------------------------------------------------------------

const DAY = 86_400_000;

export interface Access {
  used: number; // 0-100: how much of it has passed
  tone: "ok" | "soon" | "over";
  text: string;
  from: string;
  until: string;
}

// The bar of a bank's access, from the approval to the day it ends. `soon` is the last eighth of
// it, or as soon as control asks to renew. Null when there is no end to show.
export function accessOf(row: ConnectorRow, lang: string, zone: string | null, now: Date): Access | null {
  if (row.state === "off" || row.state === "setup" || !row.consent_from || !row.consent_until) return null;
  const start = new Date(row.consent_from).getTime();
  const end = new Date(row.consent_until).getTime();
  if (!(end > start)) return null;
  const left = end - now.getTime();
  const used = Math.min(100, Math.max(0, ((now.getTime() - start) / (end - start)) * 100));
  const days = Math.floor(left / DAY); // as control counts them
  const asked = row.state === "attention" && row.actions[0] === "renew";
  return {
    used,
    tone: left <= 0 ? "over" : asked || used >= 87.5 ? "soon" : "ok",
    text: left <= 0 ? t(lang, "access.over") : days === 0 ? t(lang, "access.today") : tn(lang, "access.left", days),
    from: dayText(row.consent_from, lang, zone),
    until: dayText(row.consent_until, lang, zone),
  };
}

// "USD 12.50, on Dec 1, 2026": how the user recognises an account that has no name here.
export function leftOutText(account: LeftOut, lang: string): string {
  if (account.balance === null || !account.currency) return t(lang, "left.unknown");
  const amount = new Intl.NumberFormat(lang === "it" ? "it-IT" : "en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(account.balance);
  return t(lang, "left.balance", { amount: `${amount} ${account.currency}`, date: dayText(account.date, lang, null) });
}

// --- an update -----------------------------------------------------------------------------

export function pollDelay(elapsedMs: number): number {
  return elapsedMs < 120_000 ? 3000 : 10_000;
}

export function isRunning(status: unknown): boolean {
  return status === "queued" || status === "running";
}

export interface Note {
  tone: "ok" | "bad";
  text: string;
  technical?: string;
}

// How an update ended. A refusal says why in words of its own; the detail of a failure holds an
// exit code, so it goes in the technical details (the row, reloaded, says what to do).
export function outcomeOf(status: string, detail: string | null | undefined, lang: string): Note {
  if (status === "ok") return { tone: "ok", text: t(lang, "update.ok") };
  if (status === "partial") return { tone: "bad", text: t(lang, "update.partial") };
  if (status === "refused") return { tone: "bad", text: detail || t(lang, "update.refused") };
  const failed: Note = { tone: "bad", text: t(lang, "update.failed") };
  return detail ? { ...failed, technical: detail } : failed;
}

// The text of a refusal: control's own, which is in the installation's language and says what to
// do; ours when the answer comes from the proxy or from nobody.
export function problemText(body: unknown, lang: string): string {
  const b = body as { error?: unknown; message?: unknown } | null;
  if (typeof b?.message === "string" && b.message) return b.message;
  return t(lang, errorKey(b?.error) ?? "error.generic");
}

// --- files ---------------------------------------------------------------------------------

export const STATEMENT_MAX = 512 * 1024; // the limits of control (control/uploads.py)
export const KEY_MAX = 16 * 1024;
export type FileKind = "statement" | "key";
export const limitOf = (kind: FileKind) => (kind === "statement" ? STATEMENT_MAX : KEY_MAX);

// What is wrong with a file before it is sent: a catalog key, or null.
export function fileProblem(file: { name: string; size: number } | null | undefined, kind: FileKind): string | null {
  if (!file) return "file.choose";
  if (kind === "statement" && !/\.csv$/i.test(file.name)) return "file.not_csv";
  if (file.size === 0) return "file.empty";
  return file.size > limitOf(kind) ? "file.too_large" : null;
}

export function uploadText(result: { new_rows: number; last_movement: string | null }, lang: string): string {
  const news = result.new_rows > 0 ? tn(lang, "upload.new", result.new_rows) : t(lang, "upload.none");
  const date = dayText(result.last_movement, lang, null);
  return date ? `${news} ${t(lang, "upload.last", { date })}` : news;
}
