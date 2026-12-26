"use client";

// Posizioni: tabella densa + dettaglio a pannello (niente modali).
// Desktop: il pannello «DETTAGLIO» sta sotto la tabella, nella stessa colonna;
// mobile: la riga scelta si apre sul posto. Pesi sul NAV del conto IBKR (titoli +
// cassa IBKR = 100%), la liquidita' bancaria vive in CASSA.

import { Fragment, useState } from "react";
import type { Allocation, Holding, Realized } from "@/lib/api";
import { toneSegno } from "@/lib/format";
import type { Ui } from "@/lib/ui";
import { useUi } from "@/components/LangProvider";
import { Pannello } from "@/components/v3/ui";

const isEtf = (h: Holding) => (h.sub_category ?? "").toUpperCase() === "ETF";

export interface RigaPosizione {
  key: string;
  nome: string;
  tipo: string; // catalog key of the kind
  valore: number;
  peso: number; // punti percentuali sul NAV
  h: Holding | null; // null = cassa IBKR
}

export function righePosizioni(a: Allocation, nav: number, ui: Ui): RigaPosizione[] {
  const denom = nav > 0 ? nav : a.total || 1;
  const righe: RigaPosizione[] = a.holdings.map((h) => ({
    key: h.symbol,
    nome: h.symbol,
    tipo: isEtf(h) ? ui.t("pos.kind.etf") : ui.t("pos.kind.stock"),
    valore: h.value,
    peso: (h.value / denom) * 100,
    h,
  }));
  const cassa = nav - a.total;
  if (cassa > 0.005) righe.push({ key: "__cassa", nome: ui.t("pos.ibkr_cash"), tipo: ui.t("pos.kind.cash"), valore: cassa, peso: (cassa / denom) * 100, h: null });
  return righe;
}

function Proprieta({ r, valuta, realized, ui }: { r: RigaPosizione; valuta: string; realized: Realized | null; ui: Ui }) {
  const { t, f } = ui;
  const h = r.h;
  const voci: [string, string, string?][] = [];
  const g = h && realized?.currency === valuta ? realized.positions.find((p) => p.symbol === h.symbol) : undefined;
  if (h) {
    const c = h.currency || valuta;
    voci.push([t("pos.p.kind"), r.tipo]);
    voci.push(["ISIN", h.isin ?? t("cassa.na")], [t("pos.p.currency"), c]);
    if (h.quantity != null) voci.push([t("pos.p.quantity"), f.num(h.quantity, h.quantity % 1 ? 4 : 0)]);
    if (h.avg_cost != null) voci.push([t("pos.p.avg_cost"), `${c} ${f.num(h.avg_cost)}`]);
    if (h.current_price != null) voci.push([t("pos.p.price"), `${c} ${f.num(h.current_price)}`]);
    if (h.cost_basis != null) voci.push([t("pos.p.cost"), `${c} ${f.num(h.cost_basis)}`]);
    if (h.market_value != null) voci.push([t("pos.p.value"), `${c} ${f.num(h.market_value)}`]);
    if (c !== valuta) voci.push([t("pos.p.value_in", { currency: valuta }), f.num(h.value)]);
    if (g) {
      if (c !== valuta && h.pnl != null) voci.push([t("pos.p.unrealized", { currency: c }), f.num(h.pnl), toneSegno(h.pnl)]);
      for (const k of ["unrealized", "realized", "total"] as const) {
        const n = g[k];
        if (k === "realized" && h.pnl_pct != null) voci.push([t("pos.p.unrealized_pct"), f.pct(h.pnl_pct), toneSegno(h.pnl_pct)]);
        voci.push([t(`pos.p.${k}`, { currency: valuta }), n == null ? "-" : f.num(n), n == null ? undefined : toneSegno(n)]);
      }
    } else if (h.pnl != null) voci.push([t("pos.p.gain"), `${c} ${f.num(h.pnl)}`, toneSegno(h.pnl)]);
    if (!g && h.pnl_pct != null) voci.push([t("pos.p.gain_pct"), f.pct(h.pnl_pct), toneSegno(h.pnl_pct)]);
    if (h.multiple != null) voci.push([t("pos.p.multiple"), `×${f.num(h.multiple)}`]);
    voci.push([t("pos.p.weight"), f.pct(r.peso, 1, false)]);
    if (c !== "EUR" && h.fx_rate != null) voci.push([t("pos.p.fx", { currency: c }), f.num(h.fx_rate, 4)]);
  } else {
    voci.push([t("pos.p.value"), `${valuta} ${f.num(r.valore)}`], [t("pos.p.weight"), f.pct(r.peso, 1, false)]);
  }
  const cov = realized?.coverage;
  return (
    <>
      <dl className="grid grid-cols-[minmax(0,1fr)_auto] text-[12px]">
        {voci.map(([k, v, tono]) => (
          <Fragment key={k}>
            <dt className="border-b border-rowline px-3.5 py-1.5 text-text2">{k}</dt>
            <dd className={"tnum border-b border-rowline px-3.5 py-1.5 text-right " + (tono ?? "text-text")}>{v}</dd>
          </Fragment>
        ))}
      </dl>
      {g && g.shared_with.length > 0 && (
        <p className="border-b border-rowline px-3.5 py-1.5 text-[12px] text-text2">{t("pos.realized_shared", { names: g.shared_with.join(", ") })}</p>
      )}
      {g && cov && cov.missing.length > 0 && (
        <p className="px-3.5 py-1.5 text-[12px] text-attn-text">
          {cov.complete_from == null ? t("pos.realized_incomplete") : t("pos.realized_from", { year: String(cov.complete_from) })}
        </p>
      )}
    </>
  );
}

export default function Posizioni({ a, nav, realized }: { a: Allocation; nav: number; realized: Realized | null }) {
  const ui = useUi();
  const { t, f } = ui;
  const righe = righePosizioni(a, nav, ui);
  const [scelta, setScelta] = useState<string | null>(null);
  const sel = righe.find((r) => r.key === scelta) ?? null;
  const valuta = a.currency;
  return (
    <>
      <Pannello titolo={t("pos.title")} meta={ui.tn("pos.meta", a.holdings.length, { currency: valuta })}>
        <table className="w-full table-fixed border-collapse text-[12px]">
          <caption className="sr-only">{t("pos.caption")}</caption>
          <colgroup>
            <col />
            {/* Su mobile niente colonna TIPO (sta nel dettaglio della riga) e colonne
                numeriche piu' strette: il titolo resta leggibile. */}
            <col className="w-[64px] mob:hidden" />
            <col className="w-[104px] mob:w-[96px]" />
            <col className="w-[60px] mob:w-[52px]" />
            <col className="w-[72px] mob:w-[64px]" />
          </colgroup>
          <thead>
            <tr className="text-[10px] mob:text-[11px] tracking-[0.1em] text-text2">
              <th scope="col" className="px-3.5 py-1.5 text-left font-normal">{t("inv.security")}</th>
              <th scope="col" className="py-1.5 text-left font-normal mob:hidden">{t("inv.kind")}</th>
              <th scope="col" className="py-1.5 text-right font-normal">{t("pos.col.value")}</th>
              <th scope="col" className="py-1.5 text-right font-normal">{t("pos.col.weight")}</th>
              <th scope="col" className="py-1.5 pr-3.5 text-right font-normal">{t("pos.col.pnl")}</th>
            </tr>
          </thead>
          <tbody>
            {righe.map((r) => {
              const on = r.key === scelta;
              return (
                <Fragment key={r.key}>
                  <tr
                    className={"cursor-pointer border-t border-rowline hover:bg-surface2 " + (on ? "bg-surface2" : "")}
                    onClick={() => setScelta(on ? null : r.key)}
                  >
                    <td className="truncate px-3.5 py-0 mob:whitespace-normal">
                      <button
                        type="button"
                        aria-expanded={on}
                        onClick={(e) => {
                          e.stopPropagation();
                          setScelta(on ? null : r.key);
                        }}
                        className={"w-full truncate py-1.5 text-left mob:min-h-[44px] mob:whitespace-normal mob:[overflow-wrap:anywhere] " + (on ? "text-strong" : "text-text")}
                      >
                        {r.nome}
                      </button>
                    </td>
                    <td className="py-1.5 text-[11px] text-text2 mob:hidden">{r.tipo}</td>
                    <td className="tnum py-1.5 text-right">{f.num(r.valore)}</td>
                    <td className="tnum py-1.5 text-right text-text2">{f.pct(r.peso, 1, false)}</td>
                    <td className={"tnum py-1.5 pr-3.5 text-right " + (r.h?.pnl_pct != null ? toneSegno(r.h.pnl_pct) : "text-text2")}>
                      {r.h?.pnl_pct != null ? f.pct(r.h.pnl_pct, 1) : "-"}
                    </td>
                  </tr>
                  {on && (
                    <tr className="hidden mob:table-row">
                      <td colSpan={4} className="border-t border-rowline bg-surface2 p-0">
                        <Proprieta r={r} valuta={valuta} realized={realized} ui={ui} />
                      </td>
                    </tr>
                  )}
                </Fragment>
              );
            })}
          </tbody>
          <tfoot>
            <tr className="border-t border-border text-strong">
              <td className="px-3.5 py-1.5 text-[11px] tracking-[0.08em]">NAV</td>
              <td className="mob:hidden" />
              <td className="tnum py-1.5 text-right">{f.num(nav)}</td>
              <td className="tnum py-1.5 text-right text-text2">100%</td>
              <td />
            </tr>
          </tfoot>
        </table>
      </Pannello>
      <div className="hidden desk:block">
        <Pannello titolo={sel ? t("pos.detail_of", { name: sel.nome }) : t("pos.detail")} meta={sel?.h ? sel.tipo.toLowerCase() : undefined}>
          {sel ? (
            <Proprieta r={sel} valuta={valuta} realized={realized} ui={ui} />
          ) : (
            <p className="px-3.5 py-2.5 text-[12px] text-text2">{t("pos.select")}</p>
          )}
        </Pannello>
      </div>
    </>
  );
}
