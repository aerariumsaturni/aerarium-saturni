// The Alerts page: which alert types exist, which channels each goes to, and which channels are
// set up. Built from GET /settings, so a type or channel added in the code shows up by itself.

import type { SettingItem } from "./control.ts";

export const CHANNELS = ["email", "webhook"] as const;
export type Channel = (typeof CHANNELS)[number];

// The keys a channel needs before it can send; email also sends with the older REPORT_* names set
// in .env, which the page cannot see, so "not set up" is only a hint.
const NEEDED: Record<Channel, string[]> = {
  email: ["NOTIFY_EMAIL_SMTP_HOST", "NOTIFY_EMAIL_FROM", "NOTIFY_EMAIL_TO"],
  webhook: ["NOTIFY_WEBHOOK_URL"],
};

export interface AlertRow {
  type: string;
  enabled: SettingItem;
  channels: SettingItem | null; // a type with no channels is an option of another one
}

export function alertRows(settings: readonly SettingItem[]): AlertRow[] {
  const rows: AlertRow[] = [];
  for (const s of settings) {
    const m = /^NOTIFY_([A-Z_]+)_ENABLED$/.exec(s.key);
    if (!m) continue;
    rows.push({ type: m[1], enabled: s, channels: settings.find((c) => c.key === `NOTIFY_${m[1]}_CHANNELS`) ?? null });
  }
  return rows;
}

export function channelFields(settings: readonly SettingItem[], channel: Channel): SettingItem[] {
  return settings.filter((s) => s.group === `notify:${channel}` && !s.env_only);
}

export function channelList(value: string | undefined): Channel[] {
  const wanted = (value ?? "").split(",").map((c) => c.trim());
  return CHANNELS.filter((c) => wanted.includes(c));
}

// The list with one channel switched on or off, in the order of CHANNELS. A channel the page does
// not know (added in .env) stays where it was.
export function withChannel(value: string | undefined, channel: Channel, on: boolean): string {
  const others = (value ?? "")
    .split(",")
    .map((c) => c.trim())
    .filter((c) => c && !(CHANNELS as readonly string[]).includes(c));
  const known = channelList(value).filter((c) => c !== channel);
  if (on) known.push(channel);
  return [...CHANNELS.filter((c) => known.includes(c)), ...others].join(",");
}

export function isSetUp(settings: readonly SettingItem[], channel: Channel): boolean {
  return NEEDED[channel].every((key) => settings.find((s) => s.key === key)?.set === true);
}
