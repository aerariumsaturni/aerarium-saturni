"use client";

// Conversazione (console desktop e pagina CHIEDI): turni + riga d'ingresso.
// Risultati degli strumenti come tabelle piatte con intestazioni leggibili.

import { forwardRef, useEffect, useRef, useState } from "react";
import { etichettaChiave, valoreChat } from "@/lib/chatFormat";
import { useChat, type Turno } from "./ChatContext";
import { useUi } from "@/components/LangProvider";

function isRecord(v: unknown): v is Record<string, unknown> {
  return typeof v === "object" && v !== null && !Array.isArray(v);
}

function Tabella({ righe }: { righe: Record<string, unknown>[] }) {
  const ui = useUi();
  const colonne = Array.from(
    righe.reduce<Set<string>>((s, r) => {
      Object.keys(r).forEach((k) => s.add(k));
      return s;
    }, new Set()),
  );
  return (
    <div className="overflow-x-auto">
      <table className="w-full border-collapse text-[12px]">
        <thead>
          <tr className="text-[10px] mob:text-[11px] tracking-[0.1em] text-text2">
            {colonne.map((c) => (
              <th key={c} scope="col" className="border-b border-rowline px-2 py-1 text-left font-normal">
                {etichettaChiave(c, ui)}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {righe.map((r, i) => (
            <tr key={i} className="border-b border-rowline">
              {colonne.map((c) => (
                <td key={c} className={"tnum px-2 py-1 " + (typeof r[c] === "number" ? "text-right" : "")}>
                  {valoreChat(r[c], ui)}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function Valore({ nome, valore }: { nome: string; valore: unknown }) {
  const ui = useUi();
  if (Array.isArray(valore) && valore.length > 0 && isRecord(valore[0])) {
    return (
      <div className="mt-2">
        <div className="mb-1 text-[10px] mob:text-[11px] tracking-[0.1em] text-text2">{etichettaChiave(nome, ui)}</div>
        <Tabella righe={valore as Record<string, unknown>[]} />
      </div>
    );
  }
  if (isRecord(valore)) {
    return (
      <div className="mt-2">
        <div className="mb-1 text-[10px] mob:text-[11px] tracking-[0.1em] text-text2">{etichettaChiave(nome, ui)}</div>
        <div className="border-l border-rowline pl-3">
          {Object.entries(valore).map(([k, v]) => (
            <Valore key={k} nome={k} valore={v} />
          ))}
        </div>
      </div>
    );
  }
  return (
    <div className="flex justify-between gap-4 border-b border-rowline py-1 text-[12px]">
      <span className="text-text2">{etichettaChiave(nome, ui)}</span>
      <span className="tnum text-text">{Array.isArray(valore) ? valore.map((x) => valoreChat(x, ui)).join(", ") : valoreChat(valore, ui)}</span>
    </div>
  );
}

function TurnoView({ turno: t }: { turno: Turno }) {
  const ui = useUi();
  // a code the page has no text for ("chat.error.<code>" comes back as it is) reads as a plain failure
  const dettaglio = t.errore ? ui.t(`chat.error.${t.errore}`) : "";
  const testoErrore = dettaglio.startsWith("chat.error.") ? ui.t("chat.error.other") : dettaglio;
  return (
    <div className="border-b border-rowline px-3.5 py-3 text-[13px]">
      <div className="text-strong">
        <span aria-hidden="true" className="text-accent">
          &gt;{" "}
        </span>
        {t.domanda}
      </div>
      {t.strumento && t.strumento !== "nessuno" && (
        <div className="mt-1 text-[11px] text-text2">
          {etichettaChiave(t.strumento, ui)}
          {t.parametri && Object.keys(t.parametri).length > 0
            ? " · " + Object.entries(t.parametri).map(([k, v]) => `${etichettaChiave(k, ui).toLowerCase()} ${valoreChat(v, ui)}`).join(" · ")
            : ""}
        </div>
      )}
      {t.nessuno && <div className="mt-1 text-text2">{t.motivo ?? ui.t("chat.no_tool")}</div>}
      {t.risultato && (
        <div className="mt-2 border border-border bg-surface2 px-3 py-2">
          {Object.entries(t.risultato).map(([k, v]) => (
            <Valore key={k} nome={k} valore={v} />
          ))}
        </div>
      )}
      {t.spiegazione && <div className="mt-2 font-sans text-text">{t.spiegazione}</div>}
      {t.spiegazione === null && !t.errore && <div className="mt-2 text-[11px] text-text2">{ui.t("chat.no_explanation")}</div>}
      {t.errore && <div className="mt-2 text-attn-text">{testoErrore}</div>}
      {t.attesa && (
        <div className="mt-1 text-[11px] text-text2" aria-live="polite">
          {ui.t(`chat.wait.${t.attesa}`)}
        </div>
      )}
    </div>
  );
}

export function BadgeAi() {
  const { online } = useChat();
  const { t } = useUi();
  if (online !== false) return null;
  return (
    <span
      title={t("chat.offline_title")}
      className="shrink-0 border border-attn px-1.5 py-px text-[10px] mob:text-[11px] tracking-[0.05em] text-attn-text"
    >
      {t("chat.offline")}
    </span>
  );
}

export function ElencoTurni() {
  const { turni } = useChat();
  const { t } = useUi();
  const fondo = useRef<HTMLDivElement>(null);
  useEffect(() => {
    fondo.current?.scrollIntoView({ block: "end" });
  }, [turni]);
  if (turni.length === 0) {
    return (
      <p className="px-3.5 py-3 text-[12px] text-text2">
        {t("chat.examples")}
      </p>
    );
  }
  return (
    <div>
      {turni.map((turno, i) => (
        <TurnoView key={i} turno={turno} />
      ))}
      <div ref={fondo} />
    </div>
  );
}

export const Ingresso = forwardRef<HTMLInputElement, { onEsc?: () => void; autoFocus?: boolean }>(function Ingresso(
  { onEsc, autoFocus },
  ref,
) {
  const { invia, inCorso } = useChat();
  const { t } = useUi();
  const [testo, setTesto] = useState("");
  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        const d = testo;
        setTesto("");
        void invia(d);
      }}
      className="flex min-h-[40px] items-center gap-2.5 border-t border-border bg-input px-3.5 mob:min-h-[52px]"
    >
      <span aria-hidden="true" className="text-accent">
        &gt;
      </span>
      <input
        ref={ref}
        value={testo}
        onChange={(e) => setTesto(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Escape") onEsc?.();
        }}
        disabled={inCorso}
        autoFocus={autoFocus}
        aria-label={t("chat.input_label")}
        placeholder={inCorso ? t("chat.waiting") : t("chat.ask_placeholder")}
        className="min-w-0 flex-1 bg-transparent text-[13px] text-text outline-none mob:min-h-[44px] mob:text-[16px] placeholder:text-text2 disabled:opacity-60"
      />
      <BadgeAi />
    </form>
  );
});
