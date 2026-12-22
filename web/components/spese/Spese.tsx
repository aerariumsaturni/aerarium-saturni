// SPESE: desktop = elenco categorie a sinistra, dettaglio a destra (di base
// TUTTE le spese del mese; una categoria cliccata lo filtra); mobile = elenco, oppure
// (con ?categoria= o ?tutte=1) il dettaglio come V2MobileSpese in resa v3.

import Link from "next/link";
import {
  deltaTesto,
  righeCategorie,
  type DettaglioCategoria,
  type Spese,
} from "@/lib/cassa";
import type { Ui } from "@/lib/ui";
import { Metro, Pannello, Readout, RigaStato } from "@/components/v3/ui";
import { ElencoMovimentiMob, TabellaMovimenti, hrefCategoria, hrefTutte } from "@/components/cassa/parti";

interface Props {
  d: Spese;
  selezionata: string | null; // categoria del dettaglio; null = tutte le spese
  esplicita: boolean; // true = scelta dall'URL (il mobile mostra il dettaglio)
  oggi: string;
  errore?: string | null;
  ui: Ui;
}

export default function SpeseView(p: Props) {
  return (
    <>
      <SpeseDesk {...p} />
      <SpeseMob {...p} />
    </>
  );
}

// --- elenco categorie -----------------------------------------------------------

function ElencoCategorie({ d, selezionata, mob, ui }: { d: Spese; selezionata: string | null; mob?: boolean; ui: Ui }) {
  const { t, f } = ui;
  const righe = righeCategorie(d.categories, ui);
  if (righe.length === 0) return <RigaStato>{t("cassa.no_spending")}</RigaStato>;
  const tutte = selezionata == null;
  return (
    <ul>
      <li>
        <Link
          href={hrefTutte(d.month, mob)}
          aria-current={tutte && !mob ? "true" : undefined}
          className={
            "grid items-center gap-x-2.5 border-b border-l-2 border-b-border px-3.5 hover:bg-surface2 " +
            (mob ? "min-h-[52px] grid-cols-[minmax(0,1fr)_auto_52px] py-1.5 " : "grid-cols-[minmax(0,1fr)_96px_52px] py-2 ") +
            (tutte && !mob ? "border-l-accent bg-surface2" : "border-l-transparent")
          }
        >
          <span className={"font-semibold tracking-[0.08em] " + (tutte && !mob ? "text-strong" : "text-text")}>{t("spese.all")}</span>
          <span className="tnum text-right">{f.num(d.spent.totale)}</span>
          <span className="tnum text-right text-[11px] text-text2">{mob ? "›" : ""}</span>
        </Link>
      </li>
      {righe.map((r) => {
        const on = r.category === selezionata;
        return (
          <li key={r.category}>
            <Link
              href={hrefCategoria(d.month, r.category)}
              aria-current={on ? "true" : undefined}
              className={
                "grid items-center gap-x-2.5 border-b border-l-2 border-b-rowline px-3.5 hover:bg-surface2 " +
                (mob ? "min-h-[52px] grid-cols-[minmax(0,1fr)_auto_52px] py-1.5 " : "grid-cols-[minmax(0,1fr)_96px_52px] py-2 ") +
                (on ? "border-l-accent bg-surface2" : "border-l-transparent")
              }
            >
              <span className={"truncate " + (on ? "text-strong" : "text-text")} title={ui.category(r.category)}>
                {r.label}
              </span>
              <span className="tnum text-right">{f.num(r.amount)}</span>
              <span className={"tnum text-right text-[11px] " + (r.sopra ? "text-attn-text" : "text-text2")}>{r.delta}</span>
              {r.barra && (
                <span className="col-span-3 mt-1.5">
                  <Metro fill={r.fill} marker={r.marker} tono={r.sopra ? "attn" : "series1"} />
                </span>
              )}
            </Link>
          </li>
        );
      })}
    </ul>
  );
}

// --- barre 6 mesi ----------------------------------------------------------------

export function BarreSeiMesi({ det, ui }: { det: DettaglioCategoria; ui: Ui }) {
  const { t, f } = ui;
  const noti = det.months.map((m) => m.amount).filter((v): v is number => v != null);
  const scala = Math.max(1, ...noti, det.avg ?? 0);
  const ultimo = det.months.length - 1;
  const sopra = det.avg != null && det.amount > det.avg;
  return (
    <div className="px-3.5 pb-2 pt-3">
      <div className="relative grid h-[120px] grid-cols-6 items-end gap-2">
        {det.avg != null && (
          <div
            aria-hidden="true"
            className="absolute inset-x-0 border-t border-dashed border-series2"
            style={{ bottom: `${(det.avg / scala) * 100 * 0.84}%` }}
          />
        )}
        {det.months.map((m, i) => (
          <div key={m.month} className="flex h-full flex-col items-stretch justify-end">
            <span className="tnum text-center text-[10px] mob:text-[11px] text-text2">{m.amount == null ? t("cassa.na") : f.num(m.amount, 0)}</span>
            {m.amount != null && (
              <span
                className={
                  "block border border-border " + (i === ultimo ? (sopra ? "bg-attn" : "bg-series1") : "bg-series2")
                }
                style={{ height: `${(m.amount / scala) * 84}%` }}
              />
            )}
          </div>
        ))}
      </div>
      <div className="mt-1 grid grid-cols-6 gap-2">
        {det.months.map((m, i) => (
          <span key={m.month} className={"text-center text-[10px] mob:text-[11px] tracking-[0.1em] " + (i === ultimo ? "text-strong" : "text-text2")}>
            {f.monthShort(m.month)}
          </span>
        ))}
      </div>
      {det.avg != null && (
        <div className="mt-1.5 flex items-center gap-1.5 text-[11px] text-text2">
          <i aria-hidden="true" className="inline-block w-3 border-t border-dashed border-series2" />
          {t("spese.avg", { amount: f.num(det.avg, 0) })}
        </div>
      )}
    </div>
  );
}

function titoloDettaglio(det: DettaglioCategoria, ui: Ui): string {
  return det.category == null ? ui.t("spese.all_spending") : ui.category(det.category).toUpperCase();
}

function sottoDettaglio(det: DettaglioCategoria, ui: Ui): string {
  const media = det.avg != null ? ui.t("spese.monthly_avg", { amount: ui.f.num(det.avg) }) : ui.t("cassa.avg_missing");
  return `${media} · ${ui.tn("cassa.transaction_count", det.n_movements)}`;
}

// --- desktop -----------------------------------------------------------------------

function SpeseDesk({ d, selezionata, errore, ui }: Props) {
  const { t, f } = ui;
  const mese = f.monthName(d.month);
  const det = d.detail;
  return (
    <div className="hidden min-h-0 flex-1 flex-col desk:flex">
      <div className="grid shrink-0 grid-cols-3 border-b border-border">
        <Link href={hrefTutte(d.month)} className="border-r border-border hover:bg-surface2" aria-label={t("spese.all_in", { when: ui.inMonth(mese).toLowerCase() })}>
          <Readout className="px-[18px] py-3.5" label={t("cassa.spent_in", { when: ui.inMonth(mese) })} value={f.num(d.spent.totale)} sub={d.currency} />
        </Link>
        <Readout className="border-r border-border px-[18px] py-3.5" label={t("spese.fixed")} value={f.num(d.spent.fisse)} valueClass="text-text" sub={d.currency} />
        <Readout className="px-[18px] py-3.5" label={t("spese.variable")} value={f.num(d.spent.variabili)} valueClass="text-text" sub={d.currency} />
      </div>
      <div className="grid min-h-0 flex-1 grid-cols-[minmax(320px,440px)_minmax(0,1fr)]">
        <Pannello className="min-h-0 border-r border-border" titolo={t("spese.categories")} meta={t("cassa.vs_avg_6", { month: f.monthWord(d.month) })}>
          <div className="min-h-0 flex-1 overflow-y-auto">
            {errore && <RigaStato tono="attn">{errore}</RigaStato>}
            <ElencoCategorie d={d} selezionata={selezionata} ui={ui} />
          </div>
        </Pannello>
        <section className="flex min-h-0 min-w-0 flex-col" aria-label={t("spese.detail")}>
          {det ? (
            <>
              <Pannello titolo={titoloDettaglio(det, ui)} meta={`${f.monthWord(d.month)}${d.partial ? ` · ${t("spese.in_progress")}` : ""}`}>
                <div className="grid grid-cols-[minmax(0,1fr)_minmax(0,1.4fr)] border-b border-border">
                  <Readout
                    className="border-r border-border px-[18px] py-3.5"
                    label={t("spese.in_month")}
                    value={f.num(det.amount)}
                    sub={
                      <span className={det.avg != null && det.amount > det.avg ? "text-attn-text" : "text-text2"}>
                        {t("spese.vs_avg", { delta: deltaTesto(det.delta_pct) })}
                      </span>
                    }
                  />
                  <div className="min-w-0">
                    <div className="px-3.5 pt-2.5 text-[10px] mob:text-[11px] tracking-[0.1em] text-text2">{t("spese.last6", { currency: d.currency })}</div>
                    <BarreSeiMesi det={det} ui={ui} />
                  </div>
                </div>
              </Pannello>
              <Pannello className="min-h-0 flex-1" titolo={t("cassa.transactions")} meta={sottoDettaglio(det, ui)}>
                <div className="min-h-0 flex-1 overflow-y-auto">
                  <TabellaMovimenti movimenti={det.movements} q={null} />
                </div>
              </Pannello>
            </>
          ) : (
            <RigaStato>{t("spese.none")}</RigaStato>
          )}
        </section>
      </div>
    </div>
  );
}

// --- mobile ----------------------------------------------------------------------

function SpeseMob({ d, selezionata, esplicita, oggi, errore, ui }: Props) {
  const { t, f } = ui;
  const mese = f.monthName(d.month);
  const det = d.detail;
  if (esplicita && det) {
    const sopra = det.avg != null && det.amount > det.avg;
    const giorno = d.partial && oggi.startsWith(d.month) ? ` · ${t("spese.at_day", { day: parseInt(oggi.slice(8, 10), 10) })}` : "";
    return (
      <div className="hidden flex-col mob:flex">
        <div className="flex min-h-[48px] items-center border-b border-border bg-surface2">
          <Link
            href={`/spese?${new URLSearchParams({ month: d.month })}`}
            aria-label={t("spese.back")}
            className="flex min-h-[48px] min-w-[48px] items-center justify-center text-[15px] text-text"
          >
            ◂
          </Link>
          <span className="truncate font-display font-medium uppercase tracking-[0.1em] text-strong">{t("nav.spending")} › {titoloDettaglio(det, ui)}</span>
        </div>
        <div className="border-b border-border px-3.5 pb-2.5 pt-3.5">
          <div className="text-[10px] mob:text-[11px] tracking-[0.1em] text-text2">
            {mese} {d.month.slice(0, 4)}
            {giorno}
          </div>
          <div className="flex items-baseline justify-between gap-3">
            <span className="tnum text-[32px] font-medium text-strong">{f.num(det.amount)}</span>
            <span className={"text-[13px] " + (sopra ? "text-attn-text" : "text-text2")}>{t("spese.vs_avg", { delta: deltaTesto(det.delta_pct) })}</span>
          </div>
          <div className="text-[12px] text-text2">{sottoDettaglio(det, ui)}</div>
        </div>
        <Pannello titolo={t("spese.last6_title")} meta={t("spese.per_month", { currency: d.currency })}>
          <div className="border-b border-border">
            <BarreSeiMesi det={det} ui={ui} />
          </div>
        </Pannello>
        <Pannello titolo={t("cassa.transactions")} meta={`${det.n_movements}`}>
          <ElencoMovimentiMob movimenti={det.movements} etichetta="conto" />
        </Pannello>
      </div>
    );
  }
  return (
    <div className="hidden flex-col mob:flex">
      <Link href={hrefTutte(d.month, true)} className="block border-b border-border px-3.5 pb-3 pt-3.5 hover:bg-surface2">
        <div className="text-[10px] mob:text-[11px] tracking-[0.1em] text-text2">{t("cassa.spent_in", { when: ui.inMonth(mese) })}</div>
        <div className="flex items-baseline gap-2.5">
          <span className="tnum text-[32px] font-medium text-strong">{f.num(d.spent.totale)}</span>
          <span className="text-[12px] text-text2">{d.currency}</span>
        </div>
        <div className="text-[12px] text-text2">
          {t("cassa.fixed_variable", { fixed: f.num(d.spent.fisse, 0), variable: f.num(d.spent.variabili, 0) })}
        </div>
      </Link>
      <Pannello titolo={t("spese.categories")} meta={t("spese.vs_avg6")}>
        {errore && <RigaStato tono="attn">{errore}</RigaStato>}
        <ElencoCategorie d={d} selezionata={null} mob ui={ui} />
      </Pannello>
    </div>
  );
}
