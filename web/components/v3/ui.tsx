// Primitive del linguaggio v3 «Industrial» (mockup V3Cassa): pannello con
// barra titolo teal, readout, barra con marcatore, puntino di stato. Piatto: niente
// ombre, niente raggi, niente gradienti. Colori solo per nome di token.
// Scala tipografica: 10 etichette · 11 meta · 12 secondario · 13 corpo · 16 titolo
// · 20 readout mobile · 30 readout desktop. Sul mobile il
// minimo sale a 11 px per le etichette e 12 px per le sottoetichette.

import type { ReactNode } from "react";

// Pannello: barra titolo (maiuscolo, teal) + meta a destra + corpo.
export function Pannello({
  titolo,
  meta,
  azioni,
  children,
  className = "",
  id,
}: {
  titolo: ReactNode;
  meta?: ReactNode;
  azioni?: ReactNode; // controlli a destra nella barra (es. info, anno)
  children?: ReactNode;
  className?: string;
  id?: string;
}) {
  return (
    <section className={"flex min-w-0 flex-col " + className} aria-labelledby={id}>
      <h2
        id={id}
        className="flex h-[26px] shrink-0 items-center justify-between gap-3 bg-hdr-bg px-2.5 font-display text-[11px] font-medium uppercase tracking-[0.14em] text-hdr-fg mob:h-auto mob:tracking-[0.1em] mob:min-h-[30px] mob:gap-x-3 mob:gap-y-0.5 mob:px-3 mob:py-1"
      >
        {/* Su mobile titolo e meta vanno a capo invece di troncarsi. */}
        <span className="truncate mob:whitespace-normal">{titolo}</span>
        <span className="flex min-w-0 items-center gap-2 font-mono normal-case">
          {meta != null && (
            <span className="truncate font-normal tracking-[0.02em] mob:whitespace-normal mob:text-right">{meta}</span>
          )}
          {azioni}
        </span>
      </h2>
      {children}
    </section>
  );
}

// Readout strumentale: etichetta, valore, sotto-riga. Stessa forma ovunque.
export function Readout({
  label,
  value,
  valueClass = "text-strong",
  sub,
  subClass = "text-text2",
  children,
  className = "",
  size = "lg",
}: {
  label: ReactNode;
  value: ReactNode;
  valueClass?: string;
  sub?: ReactNode;
  subClass?: string;
  children?: ReactNode;
  className?: string;
  size?: "lg" | "md";
}) {
  return (
    <div className={"min-w-0 " + className}>
      <div className="text-[10px] mob:text-[11px] tracking-[0.1em] text-text2">{label}</div>
      {/* Il valore non si tronca MAI (un importo con «…» e' un dato perso):
          se non ci sta va a capo. La sotto-riga sta su 2 righe al massimo sul desk; sul
          mobile non si taglia mai, va a capo quanto serve. */}
      <div
        className={
          "tnum font-medium leading-tight [overflow-wrap:anywhere] " +
          (size === "lg" ? "text-[30px] mob:text-[20px] " : "text-[20px] ") +
          valueClass
        }
      >
        {value}
      </div>
      {children}
      {sub != null && <div className={"line-clamp-2 text-[12px] mob:line-clamp-none " + subClass}>{sub}</div>}
    </div>
  );
}

// Barra piatta con riempimento e marcatore verticale (es. «punto del mese»,
// «media 6 mesi»). Frazioni 0..1; il riempimento oltre 1 si ferma al bordo.
export function Metro({
  fill,
  marker,
  tono = "series1",
  alta = false,
  label,
}: {
  fill: number;
  marker?: number | null;
  tono?: "series1" | "attn";
  alta?: boolean;
  label?: string; // descrizione per lettori di schermo
}) {
  const f = clamp01(fill);
  return (
    <span
      role={label ? "img" : undefined}
      aria-label={label}
      className={"relative block border border-border bg-track " + (alta ? "h-2" : "h-1.5")}
    >
      <span
        className={"absolute inset-y-0 left-0 " + (tono === "attn" ? "bg-attn" : "bg-series1")}
        style={{ width: `${f * 100}%` }}
      />
      {marker != null && (
        <span
          className="absolute -bottom-1 -top-1 w-0.5 bg-marker"
          style={{ left: `calc(${clamp01(marker) * 100}% - 1px)` }}
        />
      )}
    </span>
  );
}

export function clamp01(n: number): number {
  return Number.isFinite(n) ? Math.min(1, Math.max(0, n)) : 0;
}

// Puntino di stato 8×8: verde = aggiornato, lilla = vecchio, neutro (solo bordo) =
// stato senza giudizio di freschezza (es. conto a fonte manuale ancora entro soglia).
// `tono` vince su `vecchio` quando e' dato.
const TONO_PUNTINO = { pos: "bg-pos", attn: "bg-attn", neutro: "border border-text2" } as const;

export function Puntino({
  vecchio = false,
  tono,
  label,
}: {
  vecchio?: boolean;
  tono?: keyof typeof TONO_PUNTINO;
  label: string;
}) {
  return (
    <span
      role="img"
      aria-label={label}
      title={label}
      className={"inline-block h-2 w-2 shrink-0 " + TONO_PUNTINO[tono ?? (vecchio ? "attn" : "pos")]}
    />
  );
}

// Riga di stato dentro un pannello (vuoto, errore): allineata a sinistra, breve.
export function RigaStato({ children, tono = "text2" }: { children: ReactNode; tono?: "text2" | "attn" }) {
  return (
    <p className={"px-3.5 py-2.5 text-[12px] " + (tono === "attn" ? "text-attn-text" : "text-text2")}>{children}</p>
  );
}

// Note metodologiche a richiesta: un interruttore «i» nella barra del
// pannello apre l'elenco. Le note non stanno nel flusso dei dati.
export function Note({ note, titolo }: { note: string[]; titolo: string }) {
  if (note.length === 0) return null;
  return (
    <details className="group border-t border-rowline">
      <summary className="flex min-h-[32px] cursor-pointer list-none items-center gap-2 px-3.5 text-[11px] tracking-[0.08em] text-text2 hover:text-text mob:min-h-[44px]">
        <span aria-hidden="true" className="text-accent group-open:hidden">
          +
        </span>
        <span aria-hidden="true" className="hidden text-accent group-open:inline">
          −
        </span>
        {titolo.toUpperCase()} ({note.length})
      </summary>
      <ul className="px-3.5 pb-3 font-sans text-[12px] leading-relaxed text-text2">
        {note.map((n) => (
          <li key={n} className="border-t border-rowline py-1.5 first:border-t-0">
            {n}
          </li>
        ))}
      </ul>
    </details>
  );
}
