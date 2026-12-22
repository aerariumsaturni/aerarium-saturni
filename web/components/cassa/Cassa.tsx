// CASSA (home): desktop come V3Cassa, mobile come V3Mobile. Entrambe le
// strutture sono nel DOM; quale si vede lo decide il CSS (desk:/mob:), come il guscio.

import {
  descrizionePuntinoConto,
  divideConti,
  pctTesto,
  sopraRitmo,
  statoConto,
  tonoPuntinoConto,
  type Cassa,
} from "@/lib/cassa";
import type { Ui } from "@/lib/ui";
import { Metro, Pannello, Puntino, Readout } from "@/components/v3/ui";
import {
  ContiZero,
  GraficoCategorie,
  GraficoCumulata,
  RigaConto,
  ElencoMovimentiMob,
  Sparkline,
  TabellaMovimenti,
  metaMovimenti,
  saldoConto,
} from "./parti";

// Sub-line of the «variable vs average» readouts.
function testoRitmo(d: Cassa, decimali: number, ui: Ui): string {
  const v = d.variabili_vs_avg;
  if (v.avg == null) return ui.t("cassa.avg_missing");
  const mese = d.partial ? ui.t("cassa.month_at", { pct: pctTesto(d.month_progress) }) : ui.t("cassa.month_closed");
  return `${ui.t("cassa.of", { amount: ui.f.num(v.amount, decimali), avg: ui.f.num(v.avg, decimali) })} · ${mese}`;
}

function subLiquidita(d: Cassa, ui: Ui): { testo: string; attn: boolean } {
  const base = `${ui.tn("cassa.accounts", d.n_accounts)} · ${d.currency}`;
  if (d.fx_incomplete.length > 0) return { testo: `${base} · ${ui.t("cassa.excluded_fx", { currencies: d.fx_incomplete.join(", ") })}`, attn: true };
  return { testo: base, attn: false };
}

export default function CassaView({ d, ui }: { d: Cassa; ui: Ui }) {
  return (
    <>
      <CassaDesk d={d} ui={ui} />
      <CassaMob d={d} ui={ui} />
    </>
  );
}

function CassaDesk({ d, ui }: { d: Cassa; ui: Ui }) {
  const { t, f } = ui;
  const mese = f.monthName(d.month);
  const v = d.variabili_vs_avg;
  const sopra = sopraRitmo(v);
  const liq = subLiquidita(d, ui);
  const { attivi, zero } = divideConti(d.accounts);
  return (
    <div className="hidden min-h-0 flex-1 flex-col desk:flex">
      {/* KPI: 4 in riga da 1100 px, sotto in griglia 2x2 (tutti i numeri
          interi e visibili senza gesti). */}
      <div className="grid shrink-0 grid-cols-2 border-b border-border min-[1100px]:grid-cols-4">
        <Readout
          className="border-r border-border px-[18px] py-3.5 max-[1099.98px]:border-b"
          label={t("cassa.kpi.total_liquidity")}
          value={f.num(d.total)}
          valueClass="text-value"
          sub={liq.testo}
          subClass={liq.attn ? "text-attn-text" : "text-text2"}
        />
        <Readout
          className="border-r border-border px-[18px] py-3.5 max-[1099.98px]:border-b max-[1099.98px]:border-r-0"
          label={t("cassa.spent_in", { when: ui.inMonth(mese) })}
          value={f.num(d.spent.totale)}
          sub={t("cassa.fixed_variable", { fixed: f.num(d.spent.fisse), variable: f.num(d.spent.variabili) })}
        />
        <Readout
          className="border-r border-border px-[18px] py-3.5"
          label={t("cassa.kpi.variable_vs_avg")}
          value={pctTesto(v.pct)}
          sub={testoRitmo(d, 0, ui)}
          subClass={sopra ? "text-attn-text" : "text-text2"}
        >
          <div className="mb-1 mt-1">
            <Metro
              fill={v.pct ?? 0}
              marker={d.partial ? d.month_progress : null}
              tono={sopra ? "attn" : "series1"}
              label={t("cassa.variable_at", { pct: pctTesto(v.pct) })}
            />
          </div>
        </Readout>
        <Readout
          className="px-[18px] py-3.5"
          label={t("cassa.income_in", { when: ui.inMonth(mese) })}
          value={f.num(d.income)}
          valueClass={d.income > 0 ? "text-pos-text" : "text-text2"}
          sub={d.currency}
        />
      </div>

      <div className="grid min-h-0 flex-1 grid-cols-[minmax(340px,440px)_minmax(0,1fr)] max-[899.98px]:grid-cols-1">
        <section className="flex min-h-0 flex-col border-r border-border max-[899.98px]:border-r-0" aria-label={t("cassa.accounts_title")}>
          <Pannello titolo={t("cassa.accounts_title")} meta={t("cassa.accounts_meta")} />
          <div className="min-h-0 overflow-y-auto">
            {attivi.map((c) => (
              <RigaConto key={c.id} c={c} valuta={d.currency} ui={ui} />
            ))}
            <ContiZero conti={zero} valuta={d.currency} ui={ui} />
            <div className="px-3.5 pb-1 pt-2.5 text-[10px] mob:text-[11px] tracking-[0.1em] text-text2">{t("cassa.liquidity_90")}</div>
            <Sparkline serie={d.liquidity_90d} ui={ui} />
          </div>
        </section>

        <section className="flex min-h-0 min-w-0 flex-col">
          <div className="grid shrink-0 grid-cols-1 border-b border-border min-[1200px]:grid-cols-2">
            <Pannello
              className="border-border min-[1200px]:border-r"
              titolo={t("cassa.spending_by_category")}
              meta={t("cassa.vs_avg_6", { month: f.monthWord(d.month) })}
            >
              <div className="max-h-[236px] overflow-y-auto">
                <GraficoCategorie d={d} ui={ui} />
              </div>
            </Pannello>
            <Pannello titolo={t("cassa.cumulative")} meta={t("cassa.cumulative_meta", { month: f.monthWord(d.month) })}>
              <GraficoCumulata d={d} nomeMese={mese} ui={ui} />
            </Pannello>
          </div>
          <Pannello className="min-h-0 flex-1" titolo={t("cassa.transactions")} meta={metaMovimenti(d, ui)}>
            <div className="min-h-0 flex-1 overflow-y-auto">
              <TabellaMovimenti movimenti={d.movements} q={d.q} />
            </div>
          </Pannello>
        </section>
      </div>
    </div>
  );
}

const ULTIMI_MOB = 6;

function CassaMob({ d, ui }: { d: Cassa; ui: Ui }) {
  const { t, f } = ui;
  const mese = f.monthName(d.month);
  const v = d.variabili_vs_avg;
  const sopra = sopraRitmo(v);
  const { attivi, zero } = divideConti(d.accounts);
  return (
    <div className="hidden flex-col mob:flex">
      <div className="border-b border-border px-3.5 pb-3 pt-3.5">
        <div className="text-[10px] mob:text-[11px] tracking-[0.1em] text-text2">{t("cassa.spent_in", { when: ui.inMonth(mese) })}</div>
        <div className="flex items-baseline gap-2.5">
          <span className="tnum text-[32px] font-medium text-strong">{f.num(d.spent.totale)}</span>
          <span className="text-[12px] text-text2">{d.currency}</span>
        </div>
        <div className="text-[12px] text-text2">
          {t("cassa.fixed_variable", { fixed: f.num(d.spent.fisse, 0), variable: f.num(d.spent.variabili, 0) })}
        </div>
        <div className="mt-2.5">
          <Metro
            fill={v.pct ?? 0}
            marker={d.partial ? d.month_progress : null}
            tono={sopra ? "attn" : "series1"}
            alta
            label={t("cassa.variable_at", { pct: pctTesto(v.pct) })}
          />
        </div>
        <div className="mt-1 flex justify-between gap-3 text-[11px]">
          <span className={sopra ? "text-attn-text" : "text-text2"}>
            {v.pct != null ? t("cassa.variable_of_avg", { pct: pctTesto(v.pct) }) : t("cassa.avg_missing")}
          </span>
          <span className="text-text2">{d.partial ? t("cassa.month_at", { pct: pctTesto(d.month_progress) }) : t("cassa.month_closed")}</span>
        </div>
      </div>

      <div className="grid grid-cols-2 border-b border-border">
        <Readout
          className="border-r border-border px-3.5 py-2.5"
          size="md"
          label={t("cassa.kpi.liquidity")}
          value={f.num(d.total)}
          valueClass="text-value"
          sub={d.fx_incomplete.length ? t("cassa.excluded", { currencies: d.fx_incomplete.join(", ") }) : undefined}
          subClass="text-attn-text"
        />
        <Readout
          className="px-3.5 py-2.5"
          size="md"
          label={t("cassa.kpi.income")}
          value={f.num(d.income)}
          valueClass={d.income > 0 ? "text-pos-text" : "text-text2"}
        />
      </div>

      <Pannello titolo={t("cassa.accounts_title")} meta={ui.tn("cassa.accounts", d.n_accounts)}>
        {attivi.map((c) => (
          <div
            key={c.id}
            className="grid min-h-[48px] grid-cols-[10px_minmax(0,1fr)_auto] items-center gap-2.5 border-b border-rowline px-3.5"
          >
            <Puntino tono={tonoPuntinoConto(c)} label={descrizionePuntinoConto(c, ui)} />
            <span className="min-w-0">
              <span className="block truncate">{c.name}</span>
              {/* fonte manuale: si dichiara con la data dell'ultimo estratto */}
              {c.manual && (
                <span className={"block truncate text-[11px] " + (c.stale ? "text-attn-text" : "text-text2")}>
                  {statoConto(c, ui)}
                </span>
              )}
            </span>
            <span className={"tnum text-right " + (c.balance_value == null ? "text-attn-text" : "text-strong")}>
              {saldoConto(c, ui)}
            </span>
          </div>
        ))}
        <ContiZero conti={zero} valuta={d.currency} ui={ui} />
      </Pannello>

      <Pannello titolo={t("cassa.latest")} meta={d.q ? `«${d.q}»` : t("cassa.in_month", { count: d.n_movements })}>
        <ElencoMovimentiMob movimenti={d.movements} primi={ULTIMI_MOB} />
      </Pannello>
    </div>
  );
}
