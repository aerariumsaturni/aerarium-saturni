"use client";

// Realized gains: one row per security, opened in place on its sales (like the positions on a
// phone). A closed position is said with a word, not only with a colour.

import { Fragment, useState } from "react";
import type { Realized, RealizedSecurity } from "@/lib/api";
import { toneSegno } from "@/lib/format";
import type { Ui } from "@/lib/ui";
import { useUi } from "@/components/LangProvider";
import Scorrevole from "@/components/v3/Scorrevole";

const HEAD = "text-[10px] mob:text-[11px] tracking-[0.1em] text-text2";

function Sales({ s, ui }: { s: RealizedSecurity; ui: Ui }) {
  const { t, f } = ui;
  return (
    <Scorrevole>
      <table className="w-full border-collapse text-[12px]">
        <caption className="sr-only">{t("rg.sales_caption", { name: s.symbol })}</caption>
        <thead>
          <tr className={HEAD}>
            <th scope="col" className="py-1.5 pl-3.5 text-left font-normal">{t("rg.date")}</th>
            <th scope="col" className="py-1.5 pl-2.5 text-right font-normal">{t("rg.quantity")}</th>
            <th scope="col" className="py-1.5 pl-2.5 text-right font-normal">{t("rg.price")}</th>
            <th scope="col" className="py-1.5 pl-2.5 text-right font-normal">{t("rg.commission")}</th>
            <th scope="col" className="py-1.5 pl-2.5 pr-3.5 text-right font-normal">{t("rg.gain")}</th>
          </tr>
        </thead>
        <tbody>
          {s.sales.map((x, i) => (
            <tr key={`${x.date}-${i}`} className="border-t border-rowline align-top">
              <td className="tnum py-1.5 pl-3.5">
                {f.dateFull(x.date)}
                {x.kind !== "sale" && <span className="block text-[11px] text-text2">{t(`rg.kind.${x.kind}`)}</span>}
              </td>
              <td className="tnum py-1.5 pl-2.5 text-right">{f.num(x.quantity, x.quantity % 1 ? 4 : 0)}</td>
              <td className="tnum py-1.5 pl-2.5 text-right">{x.price == null ? "-" : `${x.currency} ${f.num(x.price)}`}</td>
              <td className="tnum py-1.5 pl-2.5 text-right text-text2">{x.commission == null ? "-" : `${x.commission_currency} ${f.num(x.commission)}`}</td>
              <td className={"tnum py-1.5 pl-2.5 pr-3.5 text-right " + toneSegno(x.realized ?? x.realized_native ?? 0)}>
                {x.realized != null ? f.num(x.realized) : x.realized_native != null ? `${x.currency} ${f.num(x.realized_native)}` : "-"}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </Scorrevole>
  );
}

export default function Realizzati({ r }: { r: Realized }) {
  const ui = useUi();
  const { t, f } = ui;
  const [open, setOpen] = useState<string | null>(null);
  return (
    <table className="w-full table-fixed border-collapse text-[12px]">
      <caption className="sr-only">{t("rg.caption")}</caption>
      <colgroup>
        <col />
        <col className="w-[72px]" />
        <col className="w-[120px] mob:w-[112px]" />
      </colgroup>
      <thead>
        <tr className={HEAD}>
          <th scope="col" className="px-3.5 py-1.5 text-left font-normal">{t("inv.security")}</th>
          <th scope="col" className="py-1.5 text-right font-normal">{t("rg.sales")}</th>
          <th scope="col" className="py-1.5 pr-3.5 text-right font-normal">{t("rg.gain")}</th>
        </tr>
      </thead>
      <tbody>
        {r.securities.map((s) => {
          const on = s.id === open;
          const toggle = () => setOpen(on ? null : s.id);
          return (
            <Fragment key={s.id}>
              <tr className={"cursor-pointer border-t border-rowline hover:bg-surface2 " + (on ? "bg-surface2" : "")} onClick={toggle}>
                <td className="px-3.5 py-0">
                  <button
                    type="button"
                    aria-expanded={on}
                    onClick={(e) => {
                      e.stopPropagation();
                      toggle();
                    }}
                    className={"flex w-full flex-wrap items-baseline gap-x-2 py-1.5 text-left mob:min-h-[44px] mob:content-center " + (on ? "text-strong" : "text-text")}
                  >
                    <span aria-hidden="true" className="text-accent">{on ? "−" : "+"}</span>
                    <span className="[overflow-wrap:anywhere]">{s.symbol}</span>
                    {s.closed && <span className="text-[10px] tracking-[0.1em] text-text2 mob:text-[11px]">{t("rg.closed")}</span>}
                    {s.former_symbols.length > 0 && <span className="text-[11px] text-text2">{t("rg.formerly", { names: s.former_symbols.join(", ") })}</span>}
                  </button>
                </td>
                <td className="tnum py-1.5 text-right text-text2">{s.sales_count}</td>
                <td className={"tnum py-1.5 pr-3.5 text-right " + toneSegno(s.realized ?? 0)}>
                  {s.realized != null && f.num(s.realized)}
                  {s.unconverted.map((u) => (
                    <span key={u.currency} className={"block " + toneSegno(u.realized)}>{`${u.currency} ${f.num(u.realized)}`}</span>
                  ))}
                  {s.realized == null && s.unconverted.length === 0 && "-"}
                </td>
              </tr>
              {on && (
                <tr>
                  <td colSpan={3} className="border-t border-rowline bg-surface2 p-0">
                    <Sales s={s} ui={ui} />
                  </td>
                </tr>
              )}
            </Fragment>
          );
        })}
      </tbody>
    </table>
  );
}
