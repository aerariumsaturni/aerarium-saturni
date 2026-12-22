"use client";

import { useEffect, useRef, useState, useTransition } from "react";
import { usePathname, useRouter } from "next/navigation";
import { eSlashCerca } from "@/lib/tasti";
import { useUi } from "@/components/LangProvider";

// Ricerca dei movimenti (CASSA, mockup V3Cassa): il testo va in ?q= e la pagina
// si ri-renderizza sul server (l'API filtra descrizione, controparte e importo).
// Tasto «/» = focus (se non si sta gia' scrivendo altrove), Esc = svuota.
export default function Ricerca({ iniziale }: { iniziale: string }) {
  const router = useRouter();
  const { t } = useUi();
  const pathname = usePathname() ?? "/";
  const [testo, setTesto] = useState(iniziale);
  const [, start] = useTransition();
  const ref = useRef<HTMLInputElement>(null);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (eSlashCerca(e)) {
        e.preventDefault();
        ref.current?.focus();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  // Debounce 300 ms: un solo giro sul server per parola, non uno per tasto.
  useEffect(() => {
    const t = setTimeout(() => {
      const sp = new URLSearchParams(window.location.search);
      const q = testo.trim().slice(0, 100);
      if (q === (sp.get("q") ?? "")) return;
      if (q) sp.set("q", q);
      else sp.delete("q");
      const s = sp.toString();
      start(() => router.replace(s ? `${pathname}?${s}` : pathname, { scroll: false }));
    }, 300);
    return () => clearTimeout(t);
  }, [testo, pathname, router]);

  return (
    <label className="flex h-7 w-[320px] items-center gap-2 border border-input-border bg-input px-2.5">
      <span aria-hidden="true" className="text-accent">
        /
      </span>
      <input
        ref={ref}
        type="search"
        value={testo}
        maxLength={100}
        onChange={(e) => setTesto(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Escape") {
            setTesto("");
            e.currentTarget.blur();
          }
        }}
        placeholder={t("search.placeholder")}
        aria-label={t("search.label")}
        className="min-w-0 flex-1 bg-transparent text-[12px] text-text outline-none placeholder:text-text2"
      />
    </label>
  );
}
