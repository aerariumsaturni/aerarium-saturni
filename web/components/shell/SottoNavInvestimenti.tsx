"use client";

import Link from "next/link";
import { tk } from "@/lib/ui";
import { useUi } from "@/components/LangProvider";

// Sul mobile la tab bar ha INVEST. ma non PIANO (mockup V3Mobile): questa
// sotto-navigazione, solo mob, tiene PIANO raggiungibile dal telefono.
export default function SottoNavInvestimenti({ attiva }: { attiva: "investimenti" | "piano" }) {
  const { t } = useUi();
  const voci = [
    { href: "/investimenti", label: tk("nav.investments"), id: "investimenti" },
    { href: "/piano", label: tk("nav.plan"), id: "piano" },
  ] as const;
  return (
    <nav aria-label={t("nav.investments_plan")} className="mb-3 hidden border border-border mob:flex">
      {voci.map((v) => {
        const on = v.id === attiva;
        return (
          <Link
            key={v.id}
            href={v.href}
            aria-current={on ? "page" : undefined}
            className={
              "flex min-h-[44px] flex-1 items-center justify-center text-[11px] tracking-[0.08em] " +
              (on ? "bg-hdr-bg text-hdr-fg" : "bg-btn text-text")
            }
          >
            {t(v.label)}
          </Link>
        );
      })}
    </nav>
  );
}
