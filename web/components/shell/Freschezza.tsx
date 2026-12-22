"use client";

import { useEffect, useState } from "react";
import { useUi } from "@/components/LangProvider";
import { tk } from "@/lib/ui";

// Luce di freschezza dei dati: verde = dato aggiornato da <= 48 h,
// lilla = piu' vecchio, neutra = la pagina non l'ha dichiarato.
// L'eta' si calcola solo sul client (dopo il mount): il server non conosce
// l'ora del browser e un confronto in SSR darebbe mismatch di hydration.
const SOGLIA_MS = 48 * 3600 * 1000;

// Una data sola vale fino alla fine di quel giorno.
function istante(at: string): number {
  return /^\d{4}-\d{2}-\d{2}$/.test(at) ? Date.parse(`${at}T23:59:59Z`) : Date.parse(at);
}

export function useStatoFreschezza(at: string | null): "recente" | "vecchio" | "ignoto" {
  const [stato, setStato] = useState<"recente" | "vecchio" | "ignoto">("ignoto");
  useEffect(() => {
    if (!at || Number.isNaN(istante(at))) return setStato("ignoto");
    setStato(Date.now() - istante(at) <= SOGLIA_MS ? "recente" : "vecchio");
  }, [at]);
  return stato;
}

const COLORE = { recente: "bg-pos", vecchio: "bg-attn", ignoto: "border border-text2" };
const DESCR = {
  recente: tk("shell.fresh_recent"),
  vecchio: tk("shell.fresh_old"),
  ignoto: tk("shell.fresh_unknown"),
};

export function LuceDati({ at }: { at: string | null }) {
  const stato = useStatoFreschezza(at);
  const { t } = useUi();
  return (
    <span
      role="img"
      aria-label={t(DESCR[stato])}
      title={t(DESCR[stato])}
      className={"inline-block h-2 w-2 shrink-0 " + COLORE[stato]}
    />
  );
}

export function EtichettaDati({ at }: { at: string | null }) {
  const { t, f } = useUi();
  return <>{at ? t("shell.data_at", { date: f.dateTime(at) }) : t("shell.data_na")}</>;
}
