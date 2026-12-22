"use client";

// Elenchi dei movimenti (CASSA, SPESE) con correzione della categoria.
// Clic/Invio su un movimento apre la scelta: desktop = pannello laterale, mobile =
// foglio dal basso. Salvataggio = aggiornamento ottimistico + router.refresh()
// (ricalcolo di totali e categorie sul server); errori mostrati nel pannello.

import { useCallback, useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import {
  NON_CATEGORIZZATO,
  categoriaMovimento,
  descrizioneMovimento,
  importoMovimento,
  toneMovimento,
  type MovimentoCassa,
} from "@/lib/cassa";
import {
  CATEGORIE,
  applicaCorrezione,
  erroreDaStatus,
  etichettaFonte,
  type FonteCategoria,
} from "@/lib/correzione";
import { useUi } from "@/components/LangProvider";

type Correzioni = Record<number, { category: string; category_source: FonteCategoria }>;

function useCorrezione(movimenti: MovimentoCassa[]) {
  const [correzioni, setCorrezioni] = useState<Correzioni>({});
  const [scelto, setScelto] = useState<number | null>(null);
  const lista = applicaCorrezione(movimenti, correzioni);
  const mov = scelto == null ? null : (lista.find((m) => m.id === scelto) ?? null);
  return { lista, mov, apri: setScelto, chiudi: () => setScelto(null), setCorrezioni };
}

// --- tabella desktop ------------------------------------------------------------

export function TabellaMovimenti({ movimenti, q }: { movimenti: MovimentoCassa[]; q: string | null }) {
  const ui = useUi();
  const { t, f } = ui;
  const c = useCorrezione(movimenti);
  const origine = useRef<HTMLElement | null>(null);
  if (movimenti.length === 0) {
    return (
      <p className="px-3.5 py-2.5 text-[12px] text-text2">
        {q ? t("cassa.none_for", { q }) : t("cassa.none_in_month")}
      </p>
    );
  }
  return (
    <>
      <table className="w-full table-fixed border-collapse">
        <caption className="sr-only">{t("tx.caption")}</caption>
        <colgroup>
          <col className="w-[68px]" />
          <col className="w-[132px]" />
          <col />
          <col className="w-[150px]" />
          <col className="w-[124px]" />
        </colgroup>
        <thead className="sr-only">
          <tr>
            <th scope="col">{t("tx.date")}</th>
            <th scope="col">{t("tx.account")}</th>
            <th scope="col">{t("tx.description")}</th>
            <th scope="col">{t("tx.category")}</th>
            <th scope="col">{t("tx.amount")}</th>
          </tr>
        </thead>
        <tbody>
          {c.lista.map((m) => {
            const on = c.mov?.id === m.id;
            return (
              <tr
                key={m.id}
                tabIndex={0}
                aria-label={t("tx.fix_aria", { description: descrizioneMovimento(m, ui), amount: importoMovimento(m, f) })}
                onClick={(e) => {
                  origine.current = e.currentTarget;
                  c.apri(m.id);
                }}
                onKeyDown={(e) => {
                  if (e.key === "Enter" || e.key === " ") {
                    e.preventDefault();
                    origine.current = e.currentTarget;
                    c.apri(m.id);
                  }
                }}
                className={"cursor-pointer border-b border-rowline hover:bg-surface2 " + (on ? "bg-surface2" : "")}
              >
                <td className="py-[7px] pl-3.5 text-text2">{f.date(m.date)}</td>
                <td className="truncate py-[7px] pr-3 text-[11px] uppercase text-text2">{m.account}</td>
                <td className="truncate py-[7px] pr-3 font-sans" title={descrizioneMovimento(m, ui)}>
                  {descrizioneMovimento(m, ui)}
                </td>
                <td className="truncate py-[7px] pr-3 text-[11px] text-text2">
                  {categoriaMovimento(m, ui)}
                  {m.category_source === "manuale" && <span className="text-value" title={t("tx.by_hand")}> ·M<span className="sr-only"> {t("tx.by_hand_short")}</span></span>}
                </td>
                <td className={"tnum py-[7px] pr-3.5 text-right " + toneMovimento(m)}>{importoMovimento(m, f)}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
      {c.mov && (
        <SceltaCategoria
          key={c.mov.id}
          m={c.mov}
          onChiudi={() => {
            c.chiudi();
            origine.current?.focus();
          }}
          onSalvato={(id, v) => c.setCorrezioni((x) => ({ ...x, [id]: v }))}
        />
      )}
    </>
  );
}

// --- elenco mobile ----------------------------------------------------------------

export function ElencoMovimentiMob({
  movimenti,
  etichetta,
  primi,
}: {
  movimenti: MovimentoCassa[];
  etichetta?: "categoria" | "conto";
  primi?: number; // mostra i primi N, gli altri dietro «TUTTI (n) ›»
}) {
  const ui = useUi();
  const { t, f } = ui;
  const c = useCorrezione(movimenti);
  const [tutti, setTutti] = useState(false);
  const origine = useRef<HTMLElement | null>(null);
  if (movimenti.length === 0) return <p className="px-3.5 py-2.5 text-[12px] text-text2">{t("cassa.none_in_month")}</p>;
  const visibili = primi && !tutti ? c.lista.slice(0, primi) : c.lista;
  return (
    <>
      {visibili.map((m) => {
        const cat = categoriaMovimento(m, ui);
        const sotto =
          etichetta === "conto" || cat === ui.category(NON_CATEGORIZZATO).toUpperCase() ? m.account.toUpperCase() : cat;
        return (
          <button
            key={m.id}
            type="button"
            onClick={(e) => {
              origine.current = e.currentTarget;
              c.apri(m.id);
            }}
            aria-label={t("tx.fix_aria", { description: descrizioneMovimento(m, ui), amount: importoMovimento(m, f) })}
            className="grid min-h-[48px] w-full grid-cols-[44px_minmax(0,1fr)_auto] items-center gap-2.5 border-b border-rowline px-3.5 text-left"
          >
            <span className="text-[12px] text-text2">{f.date(m.date)}</span>
            <span className="min-w-0">
              <span className="block truncate font-sans">{descrizioneMovimento(m, ui)}</span>
              <span className="block truncate text-[10px] mob:text-[11px] tracking-[0.1em] text-text2">
                {sotto}
                {m.category_source === "manuale" && <span className="text-value" title={t("tx.by_hand")}> ·M<span className="sr-only"> {t("tx.by_hand_short")}</span></span>}
              </span>
            </span>
            <span className={"tnum text-right " + toneMovimento(m)}>{importoMovimento(m, f)}</span>
          </button>
        );
      })}
      {primi && !tutti && movimenti.length > primi && (
        <button
          type="button"
          onClick={() => setTutti(true)}
          className="flex min-h-[48px] w-full items-center justify-end px-3.5 text-[11px] tracking-[0.08em] text-text2"
        >
          {t("tx.all", { count: movimenti.length })}
        </button>
      )}
      {c.mov && (
        <SceltaCategoria
          key={c.mov.id}
          m={c.mov}
          onChiudi={() => {
            c.chiudi();
            origine.current?.focus();
          }}
          onSalvato={(id, v) => c.setCorrezioni((x) => ({ ...x, [id]: v }))}
        />
      )}
    </>
  );
}

// --- scelta della categoria ---------------------------------------------------------

function SceltaCategoria({
  m,
  onChiudi,
  onSalvato,
}: {
  m: MovimentoCassa;
  onChiudi: () => void;
  onSalvato: (id: number, v: { category: string; category_source: FonteCategoria }) => void;
}) {
  const router = useRouter();
  const ui = useUi();
  const { t, f } = ui;
  const attuale = (CATEGORIE as readonly string[]).includes(m.category) ? m.category : null;
  const [scelta, setScelta] = useState<string | null>(attuale);
  const [regola, setRegola] = useState(false);
  const [stato, setStato] = useState<"pronto" | "salvo" | "errore">("pronto");
  const [errore, setErrore] = useState<string | null>(null);
  const pannello = useRef<HTMLDivElement>(null);
  const chiudiRef = useRef(onChiudi);
  chiudiRef.current = onChiudi;
  const haControparte = !!m.counterparty?.trim();

  useEffect(() => {
    const primo =
      pannello.current?.querySelector<HTMLInputElement>('input[name="categoria"]:checked') ??
      pannello.current?.querySelector<HTMLInputElement>('input[name="categoria"]');
    primo?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") chiudiRef.current();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const salva = useCallback(async () => {
    if (!scelta) return;
    setStato("salvo");
    setErrore(null);
    const prima = { category: m.category, category_source: (m.category_source ?? null) as FonteCategoria };
    onSalvato(m.id, { category: scelta, category_source: "manuale" }); // ottimistico
    try {
      const r = await fetch(`/api/movimenti/${m.id}/categoria`, {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ categoria: scelta, crea_regola: regola }),
      });
      const j = (await r.json().catch(() => ({}))) as { category?: string; category_source?: FonteCategoria; detail?: unknown; code?: string };
      if (!r.ok) throw new Error(j.code ? t(`correction.error.${j.code}`) : erroreDaStatus(r.status, j.detail, ui));
      onSalvato(m.id, { category: j.category ?? scelta, category_source: j.category_source ?? "manuale" });
      router.refresh(); // totali, categorie e regole applicate ad altri movimenti
      onChiudi();
    } catch (e) {
      onSalvato(m.id, prima); // annulla l'ottimistico
      setErrore(e instanceof Error ? e.message : t("correction.error.save_failed"));
      setStato("errore");
    }
  }, [scelta, regola, m, onSalvato, onChiudi, router, t, ui]);

  return (
    <div className="fixed inset-0 z-40 desk:bottom-[30px] desk:top-10" role="presentation">
      <button type="button" aria-label={t("common.close")} tabIndex={-1} onClick={onChiudi} className="absolute inset-0 h-full w-full cursor-default bg-bg/60" />
      <div
        ref={pannello}
        role="dialog"
        aria-modal="true"
        aria-labelledby="scelta-cat-titolo"
        className="absolute flex flex-col border-border bg-surface2 desk:bottom-0 desk:right-0 desk:top-0 desk:w-[360px] desk:border-l mob:inset-x-0 mob:bottom-0 mob:max-h-[82dvh] mob:border-t mob:pb-[env(safe-area-inset-bottom)]"
      >
        <div className="flex h-[30px] shrink-0 items-center justify-between bg-hdr-bg px-3 text-[11px] font-semibold tracking-[0.08em] text-hdr-fg">
          <span id="scelta-cat-titolo" className="font-display font-medium uppercase tracking-[0.14em]">{t("correction.title")}</span>
          <button type="button" onClick={onChiudi} className="min-h-[30px] font-normal tracking-[0.02em] hover:underline mob:min-h-[44px]">
            {t("chat.close")}
          </button>
        </div>
        <div className="shrink-0 border-b border-rowline px-3.5 py-2.5">
          <div className="flex items-baseline justify-between gap-3">
            <span className="truncate font-sans text-strong">{descrizioneMovimento(m, ui)}</span>
            <span className={"tnum shrink-0 " + toneMovimento(m)}>{importoMovimento(m, f)}</span>
          </div>
          <div className="mt-0.5 text-[11px] text-text2">
            {f.date(m.date)} · {m.account} · {t("correction.current")} {ui.category(m.category)}{" "}
            <span className="border border-border px-1 text-[10px] mob:text-[11px] tracking-[0.05em]">{etichettaFonte(m.category_source, ui)}</span>
          </div>
        </div>
        <div className="min-h-0 flex-1 overflow-y-auto">
        <fieldset>
          <legend className="sr-only">{t("correction.new_category")}</legend>
          {CATEGORIE.map((k) => (
            <label
              key={k}
              className={
                "flex min-h-[32px] cursor-pointer items-center gap-2.5 border-b border-rowline px-3.5 text-[13px] hover:bg-bg mob:min-h-[44px] " +
                (scelta === k ? "text-strong" : "text-text")
              }
            >
              <input
                type="radio"
                name="categoria"
                value={k}
                checked={scelta === k}
                onChange={() => setScelta(k)}
                className="h-3.5 w-3.5 accent-[var(--accent)]"
              />
              <span className="flex-1">{ui.category(k)}</span>
              {k === attuale && <span className="text-[10px] mob:text-[11px] tracking-[0.1em] text-text2">{t("correction.current_tag")}</span>}
            </label>
          ))}
        </fieldset>
        </div>
        <div className="shrink-0 border-t border-border px-3.5 py-2.5">
          <label className={"flex min-h-[32px] items-center gap-2.5 text-[12px] mob:min-h-[44px] " + (haControparte ? "text-text" : "text-text2")}>
            <input
              type="checkbox"
              checked={regola}
              disabled={!haControparte}
              onChange={(e) => setRegola(e.target.checked)}
              className="h-3.5 w-3.5 accent-[var(--accent)]"
            />
            {haControparte ? t("correction.always_for", { counterparty: m.counterparty!.trim() }) : t("correction.always_needs")}
          </label>
          {errore && (
            <p role="alert" className="py-1 text-[12px] text-attn-text">
              {errore}
            </p>
          )}
          <div className="mt-1.5 flex gap-2">
            <button
              type="button"
              onClick={salva}
              disabled={!scelta || stato === "salvo" || (scelta === m.category && !regola)}
              className="h-8 flex-1 border border-border bg-hdr-bg text-[12px] tracking-[0.05em] text-hdr-fg disabled:opacity-50 mob:min-h-[44px]"
            >
              {stato === "salvo" ? t("correction.saving") : t("correction.save")}
            </button>
            <button
              type="button"
              onClick={onChiudi}
              className="h-8 border border-border bg-btn px-4 text-[12px] tracking-[0.05em] text-text mob:min-h-[44px]"
            >
              {t("correction.cancel")}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
