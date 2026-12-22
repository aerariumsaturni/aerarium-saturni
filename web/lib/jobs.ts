// What the pages that ask the scheduler for something say about how it ended, and which file may
// be sent as a statement. No browser needed.

import type { Note } from "./connectors.ts";
import { t, tn } from "./i18n.ts";

// A request of the page ended `status` with a `detail` the scheduler wrote in the language of the
// installation; one that ended well has it only when there is something to add. `prefix` names the texts of the job: `<prefix>.ok` and `<prefix>.failed`.
export function jobNote(prefix: string, status: string, detail: string | null | undefined, lang: string): Note {
  if (status === "ok") return { tone: "ok", text: detail || t(lang, `${prefix}.ok`) };
  return { tone: "bad", text: detail || t(lang, `${prefix}.failed`) };
}

// The test notification: the scheduler stores the sentence about what happened, and below it, on
// a line of its own, the kind of error (never the server's text).
export function testNote(status: string, detail: string | null | undefined, lang: string): Note {
  const [text, technical] = (detail ?? "").split("\n");
  if (status === "ok") return { tone: "ok", text: text || t(lang, "test.ok") };
  const note: Note = { tone: "bad", text: text || t(lang, "test.failed") };
  return technical ? { ...note, technical } : note;
}

export function migrateNote(applied: unknown, lang: string): Note {
  const n = Array.isArray(applied) ? applied.length : 0;
  return { tone: "ok", text: n === 0 ? t(lang, "status.update.none") : tn(lang, "status.update.done", n) };
}

// --- statements --------------------------------------------------------------------------

export type StatementProvider = "revolutcsv" | "buddybankpdf";
export const STATEMENT_LIMIT = 8 * 1024 * 1024; // control/jobs.py
export const STATEMENT_TYPE: Record<StatementProvider, { ext: string; mime: string }> = {
  revolutcsv: { ext: "csv", mime: "text/csv" },
  buddybankpdf: { ext: "pdf", mime: "application/pdf" },
};

// What is wrong with a file before it is sent: a catalog key, or null.
export function statementProblem(file: { name: string; size: number } | null | undefined, provider: StatementProvider): string | null {
  if (!file) return "file.choose";
  const { ext } = STATEMENT_TYPE[provider];
  if (!new RegExp(`\\.${ext}$`, "i").test(file.name)) return `file.not_${ext}`;
  if (file.size === 0) return "file.empty";
  return file.size > STATEMENT_LIMIT ? "file.too_large" : null;
}

// --- sizes and times ---------------------------------------------------------------------

export function sizeText(bytes: number, lang: string): string {
  const number = (n: number) => new Intl.NumberFormat(lang === "it" ? "it-IT" : "en-US", { maximumFractionDigits: 1 }).format(n);
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${number(bytes / 1024)} KB`;
  if (bytes < 1024 * 1024 * 1024) return `${number(bytes / 1024 / 1024)} MB`;
  return `${number(bytes / 1024 / 1024 / 1024)} GB`;
}

// The guide on restoring a backup, in the reader's language. It overwrites the database, so it is
// a procedure to follow on purpose and not a button.
export function restoreGuide(lang: string): string {
  const base = "https://github.com/aerariumsaturni/aerarium-saturni/blob/main/docs";
  return lang === "it" ? `${base}/it/getting-started.md#backup-e-ripristino` : `${base}/en/getting-started.md#backups-and-restore`;
}
