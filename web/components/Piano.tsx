"use client";

import { useCallback, useEffect, useState } from "react";
import FirePanel from "./Fire";
import MonteCarloPanel from "./MonteCarlo";
import type { Ready } from "@/lib/api";

// Sezione PIANO: FIRE + Monte Carlo, spostati qui dalla vecchia pagina
// unica con lo stesso comportamento (linguaggio v3).

// --- Override proiezioni -------------------------------------------
// Il contributo mensile e' CONDIVISO tra FIRE e Monte Carlo, quindi lo stato
// vive qui (lift state) e pilota entrambe le card. Le spese annue riguardano
// solo il FIRE ma viaggiano nello stesso oggetto (una sola chiave persistita).
// Persistenza: SOLO localStorage (niente backend, niente cookie): sono ipotesi
// personali di esplorazione, non dati del patrimonio. null = default automatico.
// gli override sono importi, quindi hanno una VALUTA. Si salvano con la
// valuta in cui sono stati inseriti e valgono solo quando si guarda quella valuta:
// 500 €/mese non diventano 500 CHF/mese cambiando il selettore (voci senza valuta,
// salvate prima, sono in EUR).
export interface ProjectionOverrides {
  contributo: number | null; // /mese nella valuta dell'override, >= 0
  spese: number | null; // /anno nella valuta dell'override, > 0
}

// Same `vault.` prefix as the other storage keys (see lib/preferenze.ts): existing browsers rely on it.
const OVERRIDES_KEY = "vault.proiezioni.overrides";
const NO_OVERRIDES: ProjectionOverrides = { contributo: null, spese: null };

interface StoredOverrides extends ProjectionOverrides {
  ccy: string; // valuta in cui sono stati inseriti
}
const NO_STORED: StoredOverrides = { ...NO_OVERRIDES, ccy: "EUR" };

// Lettura difensiva: localStorage puo' mancare (SSR) o contenere spazzatura.
// Valori fuori dominio vengono scartati (stesse regole del backend).
function loadOverrides(): StoredOverrides {
  if (typeof window === "undefined") return NO_STORED;
  try {
    const raw = window.localStorage.getItem(OVERRIDES_KEY);
    if (!raw) return NO_STORED;
    const parsed = JSON.parse(raw) as {
      contributo_mensile?: unknown;
      spese_annue?: unknown;
      ccy?: unknown;
    };
    const c = parsed.contributo_mensile;
    const s = parsed.spese_annue;
    return {
      contributo: typeof c === "number" && Number.isFinite(c) && c >= 0 ? c : null,
      spese: typeof s === "number" && Number.isFinite(s) && s > 0 ? s : null,
      ccy: typeof parsed.ccy === "string" ? parsed.ccy : "EUR",
    };
  } catch {
    return NO_STORED;
  }
}

export default function Piano({ ccy, ready }: { ccy: string; ready: Ready | null }) {
  // Override proiezioni: ripristinati da localStorage al mount.
  // L'initializer gira anche in SSR ma li' torna i null (guard su window);
  // nessun mismatch di hydration perche' i controlli compaiono solo dopo la
  // prima fetch client-side delle card.
  const [stored, setStored] = useState<StoredOverrides>(loadOverrides);
  // Gli override valgono solo nella valuta in cui sono stati inseriti.
  const overrides: ProjectionOverrides =
    stored.ccy === ccy ? { contributo: stored.contributo, spese: stored.spese } : NO_OVERRIDES;
  const setOverrides = useCallback(
    (o: ProjectionOverrides) => setStored({ ...o, ccy }),
    [ccy],
  );

  // Write-through: ogni modifica finisce su disco; senza override la chiave
  // sparisce (stato pulito = nessuna traccia).
  useEffect(() => {
    try {
      if (stored.contributo === null && stored.spese === null) {
        window.localStorage.removeItem(OVERRIDES_KEY);
      } else {
        window.localStorage.setItem(
          OVERRIDES_KEY,
          JSON.stringify({
            contributo_mensile: stored.contributo ?? undefined,
            spese_annue: stored.spese ?? undefined,
            ccy: stored.ccy,
          }),
        );
      }
    } catch {
      // localStorage pieno o negato: gli override restano solo in sessione
    }
  }, [stored]);

  return (
    <div className="grid grid-cols-2 border-b border-border mob:grid-cols-1">
      {/* FIRE: FOTOGRAFIA, rifetcha solo al cambio degli override. */}
      <div className="min-w-0 border-r border-border mob:border-r-0">
        <FirePanel ready={ready} ccy={ccy} overrides={overrides} onOverrides={setOverrides} />
      </div>
      {/* Monte Carlo: versione probabilistica del FIRE; il contributo
          personalizzato impostato nella card FIRE pilota anche questa. */}
      <div className="min-w-0">
        <MonteCarloPanel navDays={ready?.nav_days ?? null} ccy={ccy} contributo={overrides.contributo} />
      </div>
    </div>
  );
}
