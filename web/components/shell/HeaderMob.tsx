"use client";

import Link from "next/link";
import Marchio from "./Marchio";
import { LuceDati } from "./Freschezza";
import { Ingranaggio } from "@/components/v3/Icone";
import { TemaMob, ValutaMob } from "./Controlli";
import type { ShellState } from "./Shell";
import { etichettaInterruttore } from "@/lib/preferenze";
import { useUi } from "@/components/LangProvider";

// Header mobile compatto (mockup V3Mobile): Aerarium Saturni (solo segno) · luce dati · tema · valuta.
// Sul telefono NIENTE interruttore DESK/MOB (il desktop su un
// telefono non serve e il bottone era una trappola). Compare solo se il mobile e'
// stato FORZATO su uno schermo largo (variante mobforzato:), altrimenti chi lo ha
// forzato non tornerebbe indietro. Bersagli >= 44 px.
const INTERRUTTORE = etichettaInterruttore("mob");
export default function HeaderMob({ s }: { s: ShellState }) {
  const { t } = useUi();
  return (
    <header className="sticky top-0 z-20 hidden min-h-[48px] items-center border-b border-border bg-bar pt-[env(safe-area-inset-top)] mob:flex">
      <Link
        href="/"
        aria-label="Aerarium Saturni"
        className="flex min-h-[48px] min-w-[48px] items-center pl-3.5 pr-3 text-strong"
      >
        <Marchio colonne={4} size={24} />
      </Link>
      <LuceDati at={s.freschezza} />
      <span className="flex-1" />
      <TemaMob s={s} />
      <ValutaMob s={s} />
      <Link
        href="/settings"
        aria-label={t("shell.settings")}
        title={t("shell.settings")}
        aria-current={s.pathname.startsWith("/settings") ? "page" : undefined}
        className={
          "flex min-h-[48px] min-w-[48px] items-center justify-center border-l border-border " +
          (s.pathname.startsWith("/settings") ? "bg-tab-on text-strong" : "text-text")
        }
      >
        <Ingranaggio />
      </Link>
      <button
        type="button"
        onClick={() => s.onLayout("mob")}
        aria-label={t(INTERRUTTORE.ariaKey)}
        title={t(INTERRUTTORE.ariaKey)}
        className="hidden min-h-[48px] min-w-[64px] items-center justify-center whitespace-nowrap border-l border-border px-2 text-[11px] tracking-[0.05em] text-text mobforzato:flex"
      >
        {INTERRUTTORE.testo}
      </button>
    </header>
  );
}
