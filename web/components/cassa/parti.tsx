// Parti della CASSA condivise da desktop e mobile (mockup V3Cassa / V3Mobile).
// Componenti server: ricevono la risposta di /api/cassa e la disegnano.

import Link from "next/link";
import {
  massimoTondo,
  polilinea,
  descrizionePuntinoConto,
  righeCategorie,
  statoConto,
  tacchineMesi,
  tonoPuntinoConto,
  type Cassa,
  type ContoCassa,
} from "@/lib/cassa";
import type { Ui } from "@/lib/ui";
import { Metro, Puntino, RigaStato } from "@/components/v3/ui";

// --- conti -------------------------------------------------------------------

export function saldoConto(c: ContoCassa, ui: Ui): string {
  return c.balance_value != null ? ui.f.num(c.balance_value) : ui.t("cassa.na");
}

export function nativoConto(c: ContoCassa, valuta: string, ui: Ui): string {
  return c.currency === valuta ? c.currency : `${c.currency} ${ui.f.num(c.balance)}`;
}

export function RigaConto({ c, valuta, ui }: { c: ContoCassa; valuta: string; ui: Ui }) {
  return (
    <div className="grid grid-cols-[10px_minmax(0,1fr)_auto] items-center gap-2.5 border-b border-rowline px-3.5 py-2.5">
      <Puntino tono={tonoPuntinoConto(c)} label={descrizionePuntinoConto(c, ui)} />
      <div className="min-w-0">
        <div className="truncate text-strong">{c.name}</div>
        <div className={"truncate text-[11px] " + (c.stale ? "text-attn-text" : "text-text2")}>{statoConto(c, ui)}</div>
      </div>
      <div className="tnum text-right">
        <div className={"text-[15px] " + (c.balance_value == null ? "text-attn-text" : "text-strong")}>
          {saldoConto(c, ui)}
        </div>
        <div className="text-[11px] text-text2">{nativoConto(c, valuta, ui)}</div>
      </div>
    </div>
  );
}

// Conti a saldo zero (dormienti): una riga sola, apribile.
export function ContiZero({ conti, valuta, ui }: { conti: ContoCassa[]; valuta: string; ui: Ui }) {
  if (conti.length === 0) return null;
  return (
    <details className="group border-b border-rowline">
      <summary className="flex min-h-[36px] cursor-pointer list-none items-center gap-2.5 px-3.5 text-[11px] tracking-[0.08em] text-text2 hover:text-text mob:min-h-[48px]">
        <span aria-hidden="true" className="text-accent group-open:hidden">
          +
        </span>
        <span aria-hidden="true" className="hidden text-accent group-open:inline">
          −
        </span>
        {ui.tn("cassa.zero_accounts", conti.length)}
      </summary>
      {conti.map((c) => (
        <RigaConto key={c.id} c={c} valuta={valuta} ui={ui} />
      ))}
    </details>
  );
}

// --- sparkline liquidita' 90 giorni ---------------------------------------

export function Sparkline({ serie, ui }: { serie: Cassa["liquidity_90d"]; ui: Ui }) {
  const { t, f } = ui;
  const valori = serie.map((p) => p.value);
  const noti = valori.filter((v): v is number => v != null);
  if (noti.length < 2) return <RigaStato>{t("cassa.history_missing")}</RigaStato>;
  const lo = Math.min(...noti);
  const hi = Math.max(...noti);
  const pad = (hi - lo) * 0.1 || Math.abs(hi) * 0.05 || 1;
  const punti = polilinea(valori, 400, 80, lo - pad, hi + pad);
  const tacche = tacchineMesi(serie.map((p) => p.date), f);
  const primo = noti[0];
  const ultimo = noti[noti.length - 1];
  return (
    <div>
      <svg
        viewBox="0 0 400 80"
        preserveAspectRatio="none"
        className="block h-20 w-full"
        role="img"
        aria-label={t("cassa.liquidity_90_aria", { from: f.num(primo), to: f.num(ultimo) })}
      >
        <line x1="0" y1="40" x2="400" y2="40" stroke="var(--grid)" strokeWidth="1" vectorEffect="non-scaling-stroke" />
        <polyline fill="none" stroke="var(--series1)" strokeWidth="2" vectorEffect="non-scaling-stroke" points={punti} />
      </svg>
      <div className="relative mx-3.5 mb-2.5 mt-0.5 h-3.5 text-[10px] mob:text-[11px] text-text2">
        {tacche.map((t) => (
          <span
            key={`${t.label}-${t.x}`}
            className="absolute top-0"
            style={{ left: `${t.x * 100}%`, transform: t.x > 0.9 ? "translateX(-100%)" : undefined }}
          >
            {t.label}
          </span>
        ))}
      </div>
    </div>
  );
}

// --- spese per categoria ------------------------------------------------------

export function hrefCategoria(mese: string, categoria: string): string {
  return `/spese?${new URLSearchParams({ month: mese, categoria })}`;
}

// Tutte le spese del mese. Su mobile serve `tutte=1` per aprire il dettaglio (senza
// parametri il mobile mostra l'elenco delle categorie).
export function hrefTutte(mese: string, mob = false): string {
  return `/spese?${new URLSearchParams(mob ? { month: mese, tutte: "1" } : { month: mese })}`;
}

export function GraficoCategorie({ d, ui }: { d: Cassa; ui: Ui }) {
  const { t, f } = ui;
  const righe = righeCategorie(d.categories, ui);
  if (righe.length === 0) return <RigaStato>{t("cassa.no_spending")}</RigaStato>;
  return (
    <ul className="py-1.5">
      {righe.map((r) => (
        <li key={r.category}>
          <Link
            href={hrefCategoria(d.month, r.category)}
            className="grid grid-cols-[130px_minmax(0,1fr)_84px_58px] items-center gap-2.5 border-b border-rowline px-3.5 py-1.5 text-text hover:bg-surface2"
          >
            <span className={"truncate " + (r.barra ? "" : "col-span-2")} title={ui.category(r.category)}>
              {r.label}
            </span>
            {!r.barra ? null : (
              <Metro
                fill={r.fill}
                marker={r.marker}
                tono={r.sopra ? "attn" : "series1"}
                alta
                label={`${ui.category(r.category)}: ${f.num(r.amount)}${r.marker != null ? `, ${t("cassa.vs_avg_delta", { delta: r.delta })}` : ""}`}
              />
            )}
            <span className="tnum text-right">{f.num(r.amount)}</span>
            <span className={"tnum text-right text-[11px] " + (r.sopra ? "text-attn-text" : "text-text2")}>
              {r.delta}
            </span>
          </Link>
        </li>
      ))}
    </ul>
  );
}

// --- spesa cumulata del mese vs mese medio -----------------------------------

export function GraficoCumulata({ d, nomeMese, ui }: { d: Cassa; nomeMese: string; ui: Ui }) {
  const { t, f } = ui;
  const mese = d.cumulative.month;
  const media = d.cumulative.avg;
  const tutti = [...mese, ...(media ?? [])].filter((v): v is number => v != null);
  const yMax = massimoTondo(Math.max(0, ...tutti));
  const n = d.days_in_month;
  const v = d.variabili_vs_avg;
  const xs = [1, 10, 20, n];
  return (
    <div className="relative pb-1.5 pl-[46px] pr-3.5 pt-2.5">
      <svg
        viewBox="0 0 310 150"
        preserveAspectRatio="none"
        className="block h-[170px] w-full"
        role="img"
        aria-label={`${t("cassa.cumulative_aria", { month: f.monthWord(d.month), amount: f.num(v.amount, 0) })}${
          v.avg_to_day != null ? `, ${t("cassa.cumulative_aria_avg", { amount: f.num(v.avg_to_day, 0) })}` : ""
        }`}
      >
        {[0, 75, 150].map((y) => (
          <line key={y} x1="0" y1={y} x2="310" y2={y} stroke="var(--grid)" vectorEffect="non-scaling-stroke" />
        ))}
        {media && (
          <polyline
            fill="none"
            stroke="var(--series2)"
            strokeWidth="1.5"
            strokeDasharray="4 3"
            vectorEffect="non-scaling-stroke"
            points={polilinea(media, 310, 150, 0, yMax)}
          />
        )}
        <polyline
          fill="none"
          stroke="var(--series1)"
          strokeWidth="2"
          vectorEffect="non-scaling-stroke"
          points={polilinea(mese, 310, 150, 0, yMax)}
        />
      </svg>
      <div className="absolute left-2 top-2.5 flex h-[170px] w-8 flex-col justify-between text-right text-[10px] mob:text-[11px] text-text2">
        <span>{f.axisSmall(yMax)}</span>
        <span>{f.axisSmall(yMax / 2)}</span>
        <span>0</span>
      </div>
      <div className="relative h-3.5 text-[10px] mob:text-[11px] text-text2">
        {xs.map((g, i) => (
          <span
            key={g}
            className="absolute top-0"
            style={{
              left: `${((g - 1) / (n - 1)) * 100}%`,
              transform: i === xs.length - 1 ? "translateX(-100%)" : i === 0 ? undefined : "translateX(-50%)",
            }}
          >
            {g}
          </span>
        ))}
      </div>
      <div className="flex flex-wrap gap-x-4 pt-1.5 text-[11px]">
        <span className="flex items-center gap-1.5">
          <i aria-hidden="true" className="inline-block h-0.5 w-3 bg-series1" />
          {nomeMese} {f.num(v.amount, 0)}
        </span>
        {v.avg_to_day != null && (
          <span className="flex items-center gap-1.5">
            <i aria-hidden="true" className="inline-block w-3 border-t-2 border-dashed border-series2" />
            {d.partial ? t("cassa.avg_at_day", { day: d.day }) : t("cassa.avg_label")}: {f.num(v.avg_to_day, 0)}
          </span>
        )}
      </div>
    </div>
  );
}

// --- movimenti ------------------------------------------------------------------

export function metaMovimenti(d: Cassa, ui: Ui): string {
  const m = ui.f.monthWord(d.month);
  if (d.q) return `${m} · ${ui.t("cassa.shown_of", { shown: d.movements.length, total: d.n_movements })} · «${d.q}»`;
  return `${m} · ${ui.tn("cassa.transaction_count", d.n_movements)} · ${ui.t("cassa.all_accounts")}`;
}

// Elenchi dei movimenti con correzione della categoria: components/cassa/Movimenti.tsx.
export { ElencoMovimentiMob, TabellaMovimenti } from "./Movimenti";
