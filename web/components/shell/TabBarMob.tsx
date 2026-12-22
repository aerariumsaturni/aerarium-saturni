"use client";

import Link from "next/link";
import { SEZIONI_MOB } from "@/lib/sezioni";
import { useUi } from "@/components/LangProvider";

// Tab bar in basso (mobile, mockup V3Mobile): CASSA · SPESE · INVEST. · CHIEDI.
// Bersagli alti 56 px; spazio per la barra di sistema (safe area).
export default function TabBarMob({ pathname }: { pathname: string }) {
  const { t } = useUi();
  return (
    <nav
      aria-label={t("nav.sections")}
      className="sticky bottom-0 z-20 hidden border-t border-border bg-tab-off pb-[env(safe-area-inset-bottom)] mob:flex"
    >
      {SEZIONI_MOB.map((x) => {
        const on = x.attiva(pathname);
        return (
          <Link
            key={x.href}
            href={x.href}
            aria-current={on ? "page" : undefined}
            className={
              "flex min-h-[56px] flex-1 items-center justify-center border-r border-t-2 border-r-border text-[11px] tracking-[0.06em] last:border-r-0 " +
              (on ? "border-t-accent bg-tab-on text-strong" : "border-t-transparent text-text2")
            }
          >
            {t(x.label)}
          </Link>
        );
      })}
    </nav>
  );
}
