// Which settings "Manage" shows for a connector, and what a save sends.

import type { SettingItem } from "./control.ts";

// On and off have their own button, which also knows about the other places that switch a source
// off: two controls for one thing would contradict each other.
const elsewhere = (s: SettingItem) => /^PROVIDER_[A-Z0-9]+_ENABLED$/.test(s.key) || s.key === "ENABLEBANKING_BANKS_OFF";

// Right as they are for almost everybody: paths, numeric limits, the return address, and what the
// page can only show because it lives in .env.
const advanced = (s: SettingItem) => s.env_only || s.type === "path" || s.type === "int" || s.key === "ENABLEBANKING_REDIRECT_URL";

export function sections(settings: readonly SettingItem[]): { main: SettingItem[]; advanced: SettingItem[] } {
  const shown = settings.filter((s) => !elsewhere(s));
  return { main: shown.filter((s) => !advanced(s)), advanced: shown.filter(advanced) };
}

// The values to save: only those that differ from what is in force. An empty secret field means
// "leave it": removing one is its own button.
export function changesOf(settings: readonly SettingItem[], edits: Readonly<Record<string, string>>): Record<string, string> {
  const changes: Record<string, string> = {};
  for (const s of settings) {
    const typed = edits[s.key];
    if (typed === undefined || s.env_only) continue;
    if (s.secret ? typed.trim() !== "" : typed !== (s.value ?? "")) changes[s.key] = typed;
  }
  return changes;
}

export type Change = { set?: Record<string, string>; remove?: string[]; reset?: string[] };

// The service refuses an empty value, because it could not be told from a value not set. A field
// the user emptied is a removal, when the setting may be absent.
export function emptied(settings: readonly SettingItem[], change: Change): Change {
  const gone = Object.keys(change.set ?? {}).filter((key) => {
    const s = settings.find((x) => x.key === key);
    return s && s.optional && !s.allow_empty && change.set![key].trim() === "";
  });
  if (!gone.length) return change;
  const set = Object.fromEntries(Object.entries(change.set!).filter(([key]) => !gone.includes(key)));
  return { ...change, set, remove: [...(change.remove ?? []), ...gone] };
}

// A yes/no setting as control reads it from .env: 1, true, yes or on, in any case.
export const isOn = (value: string | undefined | null): boolean => /^(1|true|yes|on)$/i.test((value ?? "").trim());
