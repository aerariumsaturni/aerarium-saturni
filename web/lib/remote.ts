// Remote access through Tailscale: which screen for which answer of GET /remote, how often to ask,
// and the checks made before a value is sent or a link is shown.

import type { RemoteView } from "./control.ts";

// Pages of Tailscale the user is sent to (tailscale.com/docs, read on 2026-12-22).
export const TAILSCALE_APP = "https://tailscale.com/download";
export const TAILSCALE_DNS = "https://console.tailscale.com/admin/dns";
export const TAILSCALE_MACHINES = "https://console.tailscale.com/admin/machines";
export const TAILSCALE_KEYS = "https://console.tailscale.com/admin/settings/keys";

// Typed as it is, so not translated.
export const START_COMMAND = "docker compose up -d tailscale";

export type Screen = "outside" | "not_running" | "off" | "starting" | "stopping" | "login" | "approval" | "https" | "active";
const SCREENS: readonly string[] = ["not_running", "off", "starting", "stopping", "login", "approval", "https", "active"];

// A state we do not know, or one without the value it needs, is "starting": nothing to press but
// "turn off", and the next answer may say more.
export function screenOf(view: RemoteView): Screen {
  if (view.managed_outside) return "outside";
  if (!SCREENS.includes(view.state)) return "starting";
  if (view.state === "login" && !loginLink(view.login_url)) return "starting";
  if (view.state === "active" && !addressOf(view)) return "starting";
  return view.state as Screen;
}

// Control checks both already; a link is not drawn from anything else here either.
export function loginLink(value: unknown): string | null {
  return typeof value === "string" && /^https:\/\/login\.tailscale\.com\/[A-Za-z0-9/_-]+$/.test(value) ? value : null;
}

export function addressOf(view: Pick<RemoteView, "address">): string | null {
  return /^[a-z0-9-]+\.[a-z0-9-]+\.ts\.net$/.test(view.address ?? "") ? `https://${view.address}` : null;
}

// Milliseconds before the next question, null when nothing changes by itself.
export function askAgain(screen: Screen): number | null {
  if (screen === "off" || screen === "outside" || screen === "not_running") return null;
  return screen === "active" ? 20_000 : 3000;
}

const PROBLEMS = ["auth_key", "no_answer", "serve", "not_removed", "wanted"];
export function problemKey(error: unknown): string | null {
  return typeof error === "string" && PROBLEMS.includes(error) ? `remote.problem.${error}` : null;
}

// The rules of control (control/remote.py), to answer while the user is still in the field.
export function nameProblem(name: string): string | null {
  return /^(?!-)[a-z0-9-]{1,63}$/.test(name) && !name.endsWith("-") ? null : "remote.on.name.wrong";
}

// Empty = log in with the link.
export function keyProblem(key: string): string | null {
  return key === "" || /^tskey-auth-[A-Za-z0-9_-]{1,200}$/.test(key) ? null : "remote.on.key.wrong";
}

// The application already uses this address (a final slash does not count).
export function inUse(base: string, address: string): boolean {
  return base.trim().replace(/\/+$/, "").toLowerCase() === address;
}
