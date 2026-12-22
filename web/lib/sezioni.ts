// Sections of the UI v3: 4 sections + chat.
// Desktop: tabs in the header; mobile: tab bar at the bottom (PLAN sits under INVEST.).
// `label` is a catalog key (`ui.t(label)`).

import { tk } from "./ui.ts";

export interface Sezione {
  href: string;
  label: string;
  attiva: (pathname: string) => boolean;
}

const su = (base: string) => (p: string) => p === base || p.startsWith(`${base}/`);

export const SEZIONI_DESK: Sezione[] = [
  { href: "/", label: tk("nav.cash"), attiva: (p) => p === "/" },
  { href: "/spese", label: tk("nav.spending"), attiva: su("/spese") },
  { href: "/investimenti", label: tk("nav.investments"), attiva: su("/investimenti") },
  { href: "/piano", label: tk("nav.plan"), attiva: su("/piano") },
];

export const SEZIONI_MOB: Sezione[] = [
  { href: "/", label: tk("nav.cash"), attiva: (p) => p === "/" },
  { href: "/spese", label: tk("nav.spending"), attiva: su("/spese") },
  {
    href: "/investimenti",
    label: tk("nav.invest_short"),
    attiva: (p) => su("/investimenti")(p) || su("/piano")(p),
  },
  { href: "/chat", label: tk("nav.ask"), attiva: su("/chat") },
];
