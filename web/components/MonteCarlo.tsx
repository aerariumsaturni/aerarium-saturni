"use client";

import { useEffect, useState } from "react";
import {
  Area,
  CartesianGrid,
  ComposedChart,
  Line,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { fetchMonteCarlo, type MonteCarlo } from "@/lib/api";
import { useUi } from "@/components/LangProvider";
import { ConnectLink } from "@/components/shell/EmptyState";
import { Note, Pannello, RigaStato } from "@/components/v3/ui";
import { Legenda, Tip } from "@/components/investimenti/Grafici";

const TICK = { fontSize: 10, fill: "var(--text2)", fontFamily: "var(--font-plex-mono), monospace" };

interface Props {
  // Contributo mensile personalizzato, CONDIVISO con la card FIRE:
  // lo stato vive in Dashboard, i controlli nella card FIRE. null = default.
  contributo: number | null;
  ccy: string; // valuta richiesta; quella mostrata viene dalla risposta
  navDays: number | null; // days of account value at the broker; null = not known
}

// Card "Proiezione Monte Carlo": fan chart p10–p90 con mediana su
// 20 anni, tabella orizzonti 5/10/20 anni e probabilita' di raggiungere il
// numero FIRE. E' una FOTOGRAFIA come la card FIRE: nessuna prop range,
// degrada in autonomia (pattern FirePanel); rifetcha SOLO al cambio del
// contributo personalizzato. I numeri arrivano TUTTI dal backend
// NumPy: qui si disegna e basta.
export default function MonteCarloPanel({ contributo, ccy, navDays }: Props) {
  const { t, f } = useUi();
  const [data, setData] = useState<MonteCarlo | null>(null);
  const [failed, setFailed] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [staleAfterError, setStaleAfterError] = useState(false);

  const enough = navDays === null || navDays >= 2; // the returns to sample need two days

  useEffect(() => {
    if (!enough) return;
    let alive = true;
    setRefreshing(true);
    fetchMonteCarlo(contributo, ccy)
      .then((mc) => {
        if (!alive) return;
        setData(mc);
        setStaleAfterError(false);
      })
      .catch(() => {
        if (!alive) return;
        setFailed(true); // degrado sobrio, niente crash
        setStaleAfterError(true); // se c'erano gia' dati, ora sono stantii
      })
      .finally(() => {
        if (alive) setRefreshing(false);
      });
    return () => {
      alive = false;
    };
  }, [contributo, ccy, enough]);

  // Valuta dalla RISPOSTA, mai dalla prop `ccy` richiesta.
  const cur = data?.currency ?? ccy;

  // anno 0 = patrimonio attuale (le tre curve partono dallo stesso punto).
  const rows = data
    ? [
        { anno: 0, p10: data.patrimonio, p50: data.patrimonio, p90: data.patrimonio, band: [data.patrimonio, data.patrimonio] as [number, number] },
        ...data.percentili.p50.map((p, i) => ({
          anno: p.anno,
          p10: data.percentili.p10[i].valore,
          p50: p.valore,
          p90: data.percentili.p90[i].valore,
          band: [data.percentili.p10[i].valore, data.percentili.p90[i].valore] as [number, number],
        })),
      ]
    : [];
  const probPerAnni = new Map((data?.prob_fire ?? []).map((p) => [p.anni, p.probabilita]));

  return (
    <Pannello
      titolo={t("mc.title")}
      meta={
        <>
          {contributo !== null && data && <span className="text-attn-text">{t("piano.custom")} · </span>}
          {data ? `${t("mc.paths", { count: f.num(data.traiettorie, 0) })} · ${cur}` : cur}
        </>
      }
    >
      {!enough ? (
        <div className="px-3.5 py-3 text-[12px] text-text2">
          <p>{navDays === 0 ? t("mc.no_investments") : t("mc.one_day")}</p>
          {navDays === 0 && <ConnectLink ui={{ t }} />}
        </div>
      ) : !data ? (
        <RigaStato>{failed ? t("mc.missing") : t("mc.running")}</RigaStato>
      ) : (
        <>
          {staleAfterError && (
            <RigaStato tono="attn">{t("mc.stale")}</RigaStato>
          )}
          <div className="px-1.5 pt-2.5">
            <ResponsiveContainer width="100%" height={200}>
              <ComposedChart data={rows} margin={{ top: 4, right: 12, bottom: 0, left: 4 }}>
                <CartesianGrid stroke="var(--grid)" vertical={false} />
                <XAxis
                  dataKey="anno"
                  type="number"
                  domain={[0, 20]}
                  ticks={[0, 5, 10, 15, 20]}
                  tickFormatter={(a: number) => (a === 0 ? t("mc.today") : t("mc.years_short", { years: a }))}
                  tickLine={false}
                  axisLine={{ stroke: "var(--border)" }}
                  tick={TICK}
                />
                <YAxis width={44} tickLine={false} axisLine={false} tickFormatter={f.axis} tick={TICK} />
                <Tooltip
                  cursor={{ stroke: "var(--grid)" }}
                  isAnimationActive={false}
                  content={({ active, payload }) => {
                    const r = payload?.[0]?.payload as (typeof rows)[number] | undefined;
                    if (!active || !r) return null;
                    return (
                      <Tip
                        titolo={r.anno === 0 ? t("mc.today_caps") : t("mc.in_years", { years: r.anno })}
                        righe={[
                          { label: "p90", value: f.num(r.p90, 0), color: "var(--series2)" },
                          { label: "p50", value: f.num(r.p50, 0), color: "var(--series1)" },
                          { label: "p10", value: f.num(r.p10, 0), color: "var(--series2)", dash: true },
                        ]}
                      />
                    );
                  }}
                />
                {/* Banda p10-p90 a tinta piatta e opaca (niente trasparenze) */}
                <Area type="monotone" dataKey="band" stroke="none" fill="var(--track)" fillOpacity={1} dot={false} activeDot={false} isAnimationActive={false} />
                <Line type="monotone" dataKey="p90" stroke="var(--series2)" strokeWidth={1} dot={false} activeDot={false} isAnimationActive={false} />
                <Line type="monotone" dataKey="p10" stroke="var(--series2)" strokeWidth={1} strokeDasharray="4 3" dot={false} activeDot={false} isAnimationActive={false} />
                <Line type="monotone" dataKey="p50" stroke="var(--series1)" strokeWidth={2} dot={false} activeDot={{ r: 3, fill: "var(--series1)", stroke: "var(--bg)" }} isAnimationActive={false} />
              </ComposedChart>
            </ResponsiveContainer>
          </div>
          <Legenda
            voci={[
              { label: t("mc.median"), color: "var(--series1)" },
              { label: "p90", color: "var(--series2)" },
              { label: "p10", color: "var(--series2)", dash: true },
            ]}
          />
          {/* mob:pl-2.5: sul telefono le colonne P10/P50/P90 non si toccano (cifre attaccate). */}
          <table className="w-full border-collapse text-[12px]">
            <caption className="sr-only">{t("mc.caption")}</caption>
            <thead>
              <tr className="text-[10px] mob:text-[11px] tracking-[0.1em] text-text2">
                <th scope="col" className="px-3.5 py-1.5 text-left font-normal">{t("mc.horizon")}</th>
                <th scope="col" className="py-1.5 text-right font-normal mob:pl-2.5">P10</th>
                <th scope="col" className="py-1.5 text-right font-normal mob:pl-2.5">P50</th>
                <th scope="col" className="py-1.5 text-right font-normal mob:pl-2.5">P90</th>
                <th scope="col" className="px-3.5 py-1.5 text-right font-normal">{t("mc.prob_fire")}</th>
              </tr>
            </thead>
            <tbody>
              {data.orizzonti.map((o) => {
                const prob = probPerAnni.get(o.anni);
                return (
                  <tr key={o.anni} className="border-t border-rowline">
                    <td className="px-3.5 py-1.5">{t("mc.n_years", { years: o.anni })}</td>
                    <td className="tnum py-1.5 text-right mob:pl-2.5 text-text2">{f.num(o.p10, 0)}</td>
                    <td className="tnum py-1.5 text-right mob:pl-2.5 text-strong">{f.num(o.p50, 0)}</td>
                    <td className="tnum py-1.5 text-right mob:pl-2.5 text-text2">{f.num(o.p90, 0)}</td>
                    <td className="tnum px-3.5 py-1.5 text-right">{prob !== undefined ? f.pct(prob * 100, 1, false) : "-"}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          <div className="border-t border-rowline px-3.5 py-2 text-[11px] text-text2">
            {t("mc.start", { amount: f.num(data.patrimonio, 0) })} · {t("mc.contribution_month", { amount: f.num(data.contributo_mensile, 0) })}
            {contributo !== null && <span className="text-attn-text"> ({t("mc.custom_word")})</span>}
            {data.fire_number !== null && ` · ${t("mc.fire_number", { amount: f.num(data.fire_number, 0) })}`}
            {data.rendimento_atteso_reale != null && ` · ${t("mc.expected_return", { pct: f.pct(data.rendimento_atteso_reale * 100, 1, false) })}`}
          </div>
          <Note note={data.assumptions.map(f.note)} titolo={t("piano.assumptions")} />
        </>
      )}
    </Pannello>
  );
}
