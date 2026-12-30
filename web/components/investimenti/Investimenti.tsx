// INVESTIMENTI: readout NAV/TWR/XIRR/versato, grafici, posizioni con
// dettaglio a pannello, dividendi, costi. Niente hero, niente testo di riempimento:
// le spiegazioni stanno nelle note apribili dei pannelli.

import Link from "next/link";
import { RANGES, type Allocation, type Benchmark, type Costi, type Dividends, type Range, type Realized, type Summary, type Timeseries } from "@/lib/api";
import { toneSegno } from "@/lib/format";
import type { Ui } from "@/lib/ui";
import { Note, Pannello, Readout, RigaStato } from "@/components/v3/ui";
import { BarreDividendi, GraficoBenchmark, GraficoTwr, GraficoValore } from "./Grafici";
import Posizioni from "./Posizioni";
import Realizzati from "./Realizzati";
import Scorrevole from "@/components/v3/Scorrevole";

export interface DatiInvestimenti {
  range: Range;
  anno: number | null;
  realizedYear: number | null;
  summary: Summary;
  ts: Timeseries;
  allocation: Allocation;
  benchmark: Benchmark | null;
  dividends: Dividends | null;
  costi: Costi | null;
  realized: Realized | null;
}

// `anno` filters the costs, `realized` the realized gains: each link keeps the other's year.
export function hrefInvest(range: Range, anno: number | null, realized: number | null): string {
  const sp = new URLSearchParams({ range });
  if (anno != null) sp.set("anno", String(anno));
  if (realized != null) sp.set("realized", String(realized));
  return `/investimenti?${sp}`;
}

// The address and the API say "1A" in every language.
const periodo = (r: string, ui: Ui) => (r === "1A" ? ui.t("inv.range_1y") : r);

// Barra dei periodi (come la barra del mese di CASSA): 1M 6M YTD 1A MAX.
export function BarraPeriodo({ range, anno, realizedYear, asOf, ui }: { range: Range; anno: number | null; realizedYear: number | null; asOf?: string; ui: Ui }) {
  return (
    <div className="flex items-center gap-2.5 border-b border-border bg-surface2 desk:h-12 desk:px-4 mob:justify-between">
      <nav aria-label={ui.t("inv.period")} className="flex mob:flex-1">
        {RANGES.map((r) => {
          const on = r === range;
          return (
            <Link
              key={r}
              href={hrefInvest(r, anno, realizedYear)}
              aria-current={on ? "page" : undefined}
              className={
                "flex items-center justify-center border border-border px-3 text-[12px] tracking-[0.05em] desk:h-7 mob:min-h-[44px] mob:flex-1 " +
                (on ? "bg-hdr-bg text-hdr-fg" : "bg-btn text-text hover:text-strong")
              }
            >
              {periodo(r, ui)}
            </Link>
          );
        })}
      </nav>
      {asOf && <span className="ml-2.5 hidden text-[10px] mob:text-[11px] tracking-[0.1em] text-text2 desk:inline">{ui.t("inv.data_at", { date: ui.f.date(asOf) })}</span>}
    </div>
  );
}

function ReadoutInvest({ s, ui }: { s: Summary; ui: Ui }) {
  const { t, f } = ui;
  const prima = s.nav - s.delta_30g;
  const pct30 = prima > 0 ? (s.delta_30g / prima) * 100 : NaN;
  const cella = "border-border px-[18px] py-3.5 mob:px-3.5 mob:py-2.5";
  return (
    <div className="grid grid-cols-4 border-b border-border mob:grid-cols-2">
      <Readout
        className={cella + " border-r mob:border-b"}
        label={t("inv.nav")}
        value={f.num(s.nav)}
        valueClass="text-value"
        sub={
          <span className={toneSegno(s.delta_30g)}>
            {t("inv.d30", { amount: f.num(s.delta_30g) })}
            {Number.isFinite(pct30) ? ` (${f.pct(pct30, 1)})` : ""}
          </span>
        }
      />
      <Readout className={cella + " border-r desk:border-r mob:border-b mob:border-r-0"} label={`TWR · ${periodo(s.range, ui)}`} value={f.pct(s.twr * 100)} valueClass={toneSegno(s.twr)} sub={t("inv.twr_sub")} />
      <Readout className={cella + " border-r"} label={t("inv.xirr")} value={f.pct(s.xirr * 100)} valueClass={toneSegno(s.xirr)} sub={t("inv.xirr_sub")} />
      <Readout
        className={cella}
        label={t("inv.net_contributed", { range: periodo(s.range, ui) })}
        value={f.num(s.versato_netto)}
        sub={<span className={toneSegno(s.guadagno)}>{t("inv.gain", { amount: f.num(s.guadagno) })}</span>}
      />
    </div>
  );
}

function PannelloDividendi({ d, ui }: { d: Dividends | null; ui: Ui }) {
  const { t, f } = ui;
  if (!d) return <Pannello titolo={t("inv.dividends")}><RigaStato>{t("inv.dividends_missing")}</RigaStato></Pannello>;
  const lordo = d.months.reduce((s, m) => s + m.gross, 0);
  const ritenute = d.months.reduce((s, m) => s + m.tax, 0);
  return (
    <Pannello titolo={t("inv.dividends")} meta={`${periodo(d.range, ui)} · ${d.currency}`}>
      {d.months.length === 0 ? (
        <RigaStato>{t("inv.dividends_none")}</RigaStato>
      ) : (
        <>
          <div className="grid grid-cols-3 border-b border-rowline">
            <Readout className="px-3.5 py-2.5" size="md" label={t("inv.net")} value={f.num(d.cumulato_net)} valueClass="text-pos-text" />
            <Readout className="px-3.5 py-2.5" size="md" label={t("inv.gross")} value={f.num(lordo)} valueClass="text-text" />
            <Readout className="px-3.5 py-2.5" size="md" label={t("inv.withholding")} value={f.num(ritenute)} valueClass="text-text" />
          </div>
          <div className="grid grid-cols-[minmax(0,1.5fr)_minmax(0,1fr)] mob:grid-cols-1">
            <div className="px-1.5 pt-2">
              <BarreDividendi d={d} />
              <div className="flex gap-4 px-2 pb-2 text-[11px] text-text2">
                <span className="flex items-center gap-1.5"><i aria-hidden="true" className="inline-block h-2 w-3 bg-series2" />{t("inv.gross_lc")}</span>
                <span className="flex items-center gap-1.5"><i aria-hidden="true" className="inline-block h-2 w-3 bg-series1" />{t("inv.net_lc")}</span>
              </div>
            </div>
            <table className="w-full border-collapse self-start text-[12px]">
              <caption className="sr-only">{t("inv.dividends_caption")}</caption>
              <thead>
                <tr className="text-[10px] mob:text-[11px] tracking-[0.1em] text-text2">
                  <th scope="col" className="px-3.5 py-1.5 text-left font-normal">{t("inv.security")}</th>
                  <th scope="col" className="px-3.5 py-1.5 text-right font-normal">{t("inv.net")}</th>
                </tr>
              </thead>
              <tbody>
                {d.by_symbol.map((s) => (
                  <tr key={s.symbol} className="border-t border-rowline">
                    <td className="px-3.5 py-1.5">{s.symbol}</td>
                    <td className="tnum px-3.5 py-1.5 text-right">{f.num(s.net)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
      <Note note={[t("inv.dividends_note"), ...(d.fx_note ? [f.note(d.fx_note)] : [])]} titolo={t("common.notes")} />
    </Pannello>
  );
}

function PannelloCosti({ c, range, anno, realizedYear, ui }: { c: Costi | null; range: Range; anno: number | null; realizedYear: number | null; ui: Ui }) {
  const { t, f } = ui;
  if (!c || c.operazioni === 0) {
    return <Pannello titolo={t("inv.costs")}><RigaStato>{c ? t("inv.costs_none") : t("inv.costs_missing")}</RigaStato></Pannello>;
  }
  const anni = c.per_anno.map((a) => a.anno).sort((x, y) => y - x);
  const scelte: [string, number | null][] = [[t("inv.all"), null], ...anni.map((a) => [String(a), a] as [string, number])];
  const proporzionale = c.per_rotta.find((r) => r.tipo === "proporzionale");
  const note = [t("inv.costs_note")];
  if (proporzionale)
    note.push(t("inv.costs_note_route", { route: proporzionale.rotta, pct: f.pct(proporzionale.incidenza_pct ?? NaN, 3, false) }));
  return (
    <Pannello
      titolo={t("inv.costs")}
      meta={c.currency}
      azioni={
        <span className="flex">
          {scelte.map(([l, a]) => (
            <Link
              key={l}
              href={hrefInvest(range, a, realizedYear)}
              aria-current={a === anno ? "page" : undefined}
              className={"flex items-center px-1.5 font-normal tracking-[0.02em] mob:min-h-[44px] mob:px-3 " + (a === anno ? "bg-hdr-fg text-hdr-bg" : "hover:underline")}
            >
              {l}
            </Link>
          ))}
        </span>
      }
    >
      <div className="grid grid-cols-3 border-b border-rowline">
        <Readout className="px-3.5 py-2.5" size="md" label={t("inv.total")} value={f.num(c.totale)} valueClass="text-neg-text" sub={t("inv.costs_sub", { commissions: f.num(c.commissioni), fees: f.num(c.fee) })} />
        <Readout className="px-3.5 py-2.5" size="md" label={t("inv.incidence")} value={c.incidenza_pct == null ? "-" : f.pct(c.incidenza_pct, 3, false)} valueClass="text-text" sub={t("inv.on_volume", { volume: f.num(c.volume) })} />
        <Readout className="px-3.5 py-2.5" size="md" label={t("inv.operations")} value={String(c.operazioni)} valueClass="text-text" />
      </div>
      {/* Su mobile niente colonna TIPO (il colore dell'incidenza e la nota dicono gia'
          quale rotta e' proporzionale) e larghezza minima ridotta: nulla resta tagliato
          a 375 px; se servisse scorrere, Scorrevole sfuma il bordo. */}
      <Scorrevole>
        <table className="w-full min-w-[460px] border-collapse text-[12px] mob:min-w-[320px]">
          <caption className="sr-only">{t("inv.costs_caption")}</caption>
          <thead>
            <tr className="text-[10px] mob:text-[11px] tracking-[0.1em] text-text2">
              <th scope="col" className="px-3.5 py-1.5 text-left font-normal">{t("inv.route")}</th>
              <th scope="col" className="py-1.5 text-right font-normal mob:pl-2.5">{t("inv.op_short")}</th>
              <th scope="col" className="py-1.5 text-right font-normal mob:pl-2.5">{t("inv.volume")}</th>
              <th scope="col" className="py-1.5 text-right font-normal mob:pl-2.5">{t("inv.cost")}</th>
              <th scope="col" className="py-1.5 text-right font-normal mob:pl-2.5 mob:pr-3.5">{t("inv.incid_short")}</th>
              <th scope="col" className="px-3.5 py-1.5 text-left font-normal mob:hidden">{t("inv.kind")}</th>
            </tr>
          </thead>
          <tbody>
            {c.per_rotta.map((r) => (
              <tr key={r.rotta} className="border-t border-rowline">
                <td className="max-w-[180px] truncate px-3.5 py-1.5 mob:max-w-none mob:whitespace-normal" title={r.rotta}>{r.rotta}</td>
                <td className="tnum py-1.5 text-right text-text2 mob:pl-2.5">{r.operazioni}</td>
                <td className="tnum py-1.5 text-right mob:pl-2.5">{f.num(r.volume)}</td>
                <td className="tnum py-1.5 text-right text-neg-text mob:pl-2.5">{f.num(r.commissioni)}</td>
                <td className={"tnum py-1.5 text-right mob:pl-2.5 mob:pr-3.5 " + (r.tipo === "proporzionale" ? "text-attn-text" : "text-text")}>
                  {r.incidenza_pct == null ? "-" : f.pct(r.incidenza_pct, 3, false)}
                </td>
                <td className="px-3.5 py-1.5 text-[11px] text-text2 mob:hidden">{r.tipo ? t(`inv.kind.${r.tipo}`) : "-"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </Scorrevole>
      <Note note={note} titolo={t("common.notes")} />
    </Pannello>
  );
}

const FLEX_SECTIONS: Record<string, string> = { trades: "Trades", corporate_actions: "Corporate Actions" };

// What is missing from the figures on screen, one sentence each: never a zero in its place.
function realizedGaps(r: Realized, ui: Ui): string[] {
  const { t, f } = ui;
  if (r.per_anno.length === 0) return [t("rg.not_read")];
  const years = r.per_anno.filter((y) => !y.complete && (r.anno == null || y.anno === r.anno));
  const list = (ys: typeof years) => ys.map((y) => y.anno).join(", ");
  const out: string[] = [];
  const sections = [...new Set(years.flatMap((y) => y.missing_field))];
  if (sections.length) out.push(t("rg.no_field", { years: list(years.filter((y) => y.missing_field.length)), sections: sections.map((s) => FLEX_SECTIONS[s] ?? s).join(", ") }));
  if (years.some((y) => y.status === "no_section")) out.push(t("rg.no_trades"));
  const open = years.filter((y) => y.status !== "no_field" && y.status !== "no_section");
  const refused = open.filter((y) => y.unavailable && (y.status !== "before_account" || r.anno != null));
  if (refused.length) out.push(t("rg.unavailable_years", { years: list(refused) }));
  const unread = open.filter((y) => !y.first_day && !y.unavailable);
  if (unread.length) out.push(t("rg.unread", { years: list(unread) }));
  for (const y of open) if (y.first_day && y.last_day) out.push(t("rg.partial", { year: String(y.anno), from: f.dateFull(y.first_day), to: f.dateFull(y.last_day) }));
  return out;
}

function PannelloRealizzati({ r, range, anno, realizedYear, ui }: { r: Realized | null; range: Range; anno: number | null; realizedYear: number | null; ui: Ui }) {
  const { t, f } = ui;
  if (!r) return <Pannello titolo={t("rg.title")}><RigaStato>{t("rg.unavailable")}</RigaStato></Pannello>;
  const choices: [string, number | null][] = [[t("inv.all"), null], ...r.per_anno.map((y) => [String(y.anno), y.anno] as [string, number])];
  const gaps = realizedGaps(r, ui);
  const notes = [t("rg.note")];
  if (r.unconverted.length) notes.push(t("rg.note_unconverted", { amounts: r.unconverted.map((u) => `${u.currency} ${f.num(u.realized)}`).join(", ") }));
  if (r.without_pnl) notes.push(ui.tn("rg.note_without", r.without_pnl));
  const before = r.per_anno.filter((y) => y.status === "before_account");
  if (before.length && r.anno == null) notes.push(t("rg.unavailable_years", { years: before.map((y) => y.anno).join(", ") }));
  if (r.coverage.missing_section.includes("corporate_actions")) notes.push(t("rg.no_actions"));
  if (r.coverage.complete_from != null && r.coverage.missing.length > 0) notes.push(t("rg.complete_from", { year: String(r.coverage.complete_from) }));
  return (
    <Pannello
      titolo={t("rg.title")}
      azioni={
        <>
          {/* the currency never gives way to the years: they scroll, it does not shrink */}
          <span className="shrink-0 font-normal tracking-[0.02em]">{r.currency}</span>
          {choices.length > 1 && (
            <Scorrevole as="nav" className="min-w-0" aria-label={t("rg.years")}>
              <span className="flex w-max">
                {choices.map(([l, y]) => (
                  <Link
                    key={l}
                    href={hrefInvest(range, anno, y)}
                    aria-current={y === realizedYear ? "page" : undefined}
                    className={"flex items-center px-1.5 font-normal tracking-[0.02em] mob:min-h-[44px] mob:px-3 " + (y === realizedYear ? "bg-hdr-fg text-hdr-bg" : "hover:underline")}
                  >
                    {l}
                  </Link>
                ))}
              </span>
            </Scorrevole>
          )}
        </>
      }
    >
      {r.per_anno.length > 0 && (
        <div className="grid grid-cols-3 border-b border-rowline">
          <Readout className="px-3.5 py-2.5" size="md" label={t("inv.total")} value={r.realized == null ? "-" : f.num(r.realized)} valueClass={toneSegno(r.realized ?? 0)} sub={r.anno == null ? t("rg.all_years") : String(r.anno)} />
          <Readout className="px-3.5 py-2.5" size="md" label={t("rg.sales")} value={r.realized == null && r.sales_count === 0 ? "-" : String(r.sales_count)} valueClass="text-text" />
          <Readout className="px-3.5 py-2.5" size="md" label={t("rg.securities")} value={r.realized == null && r.sales_count === 0 ? "-" : String(r.securities.length)} valueClass="text-text" sub={r.securities.length ? ui.tn("rg.closed_count", r.securities.filter((s) => s.closed).length) : undefined} />
        </div>
      )}
      {gaps.map((g) => <RigaStato key={g} tono="attn">{g}</RigaStato>)}
      {r.securities.length > 0 ? <Realizzati r={r} /> : gaps.length === 0 && <RigaStato>{t("rg.none")}</RigaStato>}
      <Note note={notes} titolo={t("common.notes")} />
    </Pannello>
  );
}

export default function InvestimentiView({ d, ui }: { d: DatiInvestimenti; ui: Ui }) {
  const { t, f } = ui;
  const { summary: s, ts } = d;
  const fx = [s, ts, d.allocation].find((x) => x.fx_stale);
  const valute = new Set([s.currency, ts.currency, d.allocation.currency]);
  return (
    <>
      <ReadoutInvest s={s} ui={ui} />
      {valute.size > 1 && (
        <RigaStato tono="attn">{t("inv.mixed_currencies", { currencies: [...valute].join(", ") })}</RigaStato>
      )}
      {valute.size === 1 && fx?.fx_fixing_date && (
        <RigaStato tono="attn">{t("inv.fx_stale", { date: f.date(fx.fx_fixing_date) })}</RigaStato>
      )}
      <div className="grid grid-cols-[minmax(0,1fr)_minmax(380px,520px)] mob:grid-cols-1">
        <div className="flex min-w-0 flex-col border-r border-border mob:border-r-0">
          <Pannello titolo={t("inv.value_vs_contrib")} meta={`${periodo(ts.range, ui)} · ${ts.currency}`}>
            {ts.points.length ? <GraficoValore ts={ts} /> : <RigaStato>{t("inv.no_data")}</RigaStato>}
          </Pannello>
          <Pannello titolo={t("inv.twr_return")} meta={`${periodo(ts.range, ui)} · ${t("inv.cumulative", { pct: f.pct(s.twr * 100, 1) })}`}>
            {ts.twr.length ? <GraficoTwr ts={ts} /> : <RigaStato>{t("inv.no_data")}</RigaStato>}
          </Pannello>
          <Pannello titolo={t("inv.vs_benchmark")} meta={t("inv.base100")}>
            {d.benchmark && d.benchmark.series.some((x) => x.points.length) ? (
              <>
                <GraficoBenchmark b={d.benchmark} />
                {d.benchmark.fx_incomplete && <RigaStato tono="attn">{t("inv.fx_missing")}</RigaStato>}
                <Note
                  note={[
                    d.benchmark.currency !== "EUR"
                      ? t("inv.benchmark_note_converted", { currency: d.benchmark.currency })
                      : t("inv.benchmark_note"),
                  ]}
                  titolo={t("common.notes")}
                />
              </>
            ) : (
              <RigaStato>{t("inv.benchmark_missing")}</RigaStato>
            )}
          </Pannello>
        </div>
        <div className="flex min-w-0 flex-col">
          <Posizioni a={d.allocation} nav={s.nav} realized={d.realized} />
          <PannelloRealizzati r={d.realized} range={d.range} anno={d.anno} realizedYear={d.realizedYear} ui={ui} />
        </div>
      </div>
      <div className="grid grid-cols-2 border-t border-border mob:grid-cols-1">
        <div className="min-w-0 border-r border-border mob:border-r-0">
          <PannelloDividendi d={d.dividends} ui={ui} />
        </div>
        <div className="min-w-0">
          <PannelloCosti c={d.costi} range={d.range} anno={d.anno} realizedYear={d.realizedYear} ui={ui} />
        </div>
      </div>
    </>
  );
}
