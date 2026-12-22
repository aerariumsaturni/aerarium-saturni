"use client";

import Link from "next/link";
import { SEZIONI_DESK } from "@/lib/sezioni";
import { etichettaInterruttore } from "@/lib/preferenze";
import Marchio from "./Marchio";
import Scorrevole from "@/components/v3/Scorrevole";
import { EtichettaDati, LuceDati } from "./Freschezza";
import { TemaDesk, ValutaDesk } from "./Controlli";
import { Ingranaggio } from "@/components/v3/Icone";
import type { ShellState } from "./Shell";
import { useUi } from "@/components/LangProvider";

// Header desktop (mockup V3Cassa): Aerarium Saturni · tab · luce dati · TEMA · EUR/CHF · → MOB.
// Non esce MAI dallo schermo: la barra delle sezioni si restringe
// e scorre in orizzontale con sfumatura, i controlli a destra non si
// comprimono e l'interruttore resta sempre visibile. Sotto 1100 px si nascondono
// solo le scritte accessorie (data dei dati, «TEMA»): la luce e i bottoni restano.
const INTERRUTTORE = etichettaInterruttore("desk");

export default function HeaderDesk({ s }: { s: ShellState }) {
  const { t } = useUi();
  return (
    <header className="sticky top-0 z-20 hidden h-10 items-stretch border-b border-border bg-bar desk:flex">
      <Link
        href="/"
        aria-label="Aerarium Saturni"
        className="flex items-center gap-2.5 whitespace-nowrap border-r border-border px-4 font-display text-[12px] font-bold tracking-[0.16em] text-strong"
      >
        <Marchio colonne={4} size={22} />
        <span className="max-[1099.98px]:sr-only">AERARIVM SATVRNI</span>
      </Link>
      <Scorrevole as="nav" aria-label={t("nav.sections")} className="flex min-w-0 flex-1">
        {SEZIONI_DESK.map((x) => {
          const on = x.attiva(s.pathname);
          return (
            <Link
              key={x.href}
              href={x.href}
              aria-current={on ? "page" : undefined}
              className={
                "flex shrink-0 items-center border-r border-t-2 border-r-border px-[18px] text-[12px] tracking-[0.08em] " +
                (on
                  ? "border-t-accent bg-tab-on text-strong"
                  : "border-t-transparent text-text2 hover:text-text")
              }
            >
              {t(x.label)}
            </Link>
          );
        })}
      </Scorrevole>
      <div className="flex shrink-0 items-stretch">
        <span className="flex items-center gap-2 border-l border-border px-3.5 text-[11px] text-text2">
          <LuceDati at={s.freschezza} />
          <span className="max-[1099.98px]:hidden">
            <EtichettaDati at={s.freschezza} />
          </span>
        </span>
        <TemaDesk s={s} />
        <ValutaDesk s={s} />
        <Link
          href="/settings"
          aria-label={t("shell.settings")}
          title={t("shell.settings")}
          aria-current={s.pathname.startsWith("/settings") ? "page" : undefined}
          className={
            "flex w-10 items-center justify-center border-l border-t-2 border-l-border " +
            (s.pathname.startsWith("/settings")
              ? "border-t-accent bg-tab-on text-strong"
              : "border-t-transparent text-text hover:text-strong")
          }
        >
          <Ingranaggio />
        </Link>
        <button
          type="button"
          onClick={() => s.onLayout("desk")}
          aria-label={t(INTERRUTTORE.ariaKey)}
          title={t(INTERRUTTORE.ariaKey)}
          className="whitespace-nowrap border-l border-border px-3.5 text-[11px] tracking-[0.05em] text-text hover:text-strong"
        >
          {INTERRUTTORE.testo}
        </button>
      </div>
    </header>
  );
}
