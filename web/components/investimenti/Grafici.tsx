"use client";

// Grafici di INVESTIMENTI nel linguaggio v3: linee piene, nessun gradiente, nessuna
// banda traslucida, tooltip piatto opaco. Serie principale =
// series1 (indicatore), secondarie = series2 / text2 tratteggiata.

import {
  Bar,
  BarChart,
  CartesianGrid,
  Line,
  LineChart,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import type { Benchmark, Dividends, Timeseries } from "@/lib/api";
import { useUi } from "@/components/LangProvider";
import { buildXAxis, isoToMs, niceDomain } from "@/lib/ranges";

const TICK = { fontSize: 10, fill: "var(--text2)", fontFamily: "var(--font-plex-mono), monospace" };
const GRID = "var(--grid)";

interface RigaTip {
  label: string;
  value: string;
  color: string;
  dash?: boolean;
}

export function Tip({ titolo, righe }: { titolo: string; righe: RigaTip[] }) {
  return (
    <div className="border border-border bg-surface2 px-2.5 py-2 text-[11px]">
      <div className="mb-1 text-[10px] mob:text-[11px] tracking-[0.1em] text-text2">{titolo}</div>
      {righe.map((r) => (
        <div key={r.label} className="flex items-center gap-2 py-0.5">
          <i
            aria-hidden="true"
            className={"inline-block w-3 border-t-2 " + (r.dash ? "border-dashed" : "")}
            style={{ borderColor: r.color }}
          />
          <span className="text-text2">{r.label}</span>
          <span className="tnum ml-auto pl-3 text-strong">{r.value}</span>
        </div>
      ))}
    </div>
  );
}

export function Legenda({ voci }: { voci: { label: string; color: string; dash?: boolean; valore?: string }[] }) {
  return (
    <div className="flex flex-wrap gap-x-4 gap-y-1 px-3.5 pb-2.5 text-[11px] text-text2">
      {voci.map((v) => (
        <span key={v.label} className="flex items-center gap-1.5">
          <i
            aria-hidden="true"
            className={"inline-block w-3 border-t-2 " + (v.dash ? "border-dashed" : "")}
            style={{ borderColor: v.color }}
          />
          {v.label}
          {v.valore && <b className="tnum font-medium text-strong">{v.valore}</b>}
        </span>
      ))}
    </div>
  );
}

// --- valore vs versato ---------------------------------------------------------

export function GraficoValore({ ts }: { ts: Timeseries }) {
  const { t, f } = useUi();
  const pts = ts.points;
  const base = pts.length ? pts[0].value : 0;
  const data = pts.map((p) => ({ ts: isoToMs(p.date), iso: p.date, value: p.value, invested: base + p.contributions }));
  const x = buildXAxis(pts.map((p) => p.date), ts.range, f);
  const lo = Math.min(...data.map((d) => Math.min(d.value, d.invested)));
  const hi = Math.max(...data.map((d) => Math.max(d.value, d.invested)));
  const y = data.length ? niceDomain(lo, hi) : [0, 1];
  return (
    <>
      <div className="px-1.5 pt-2.5">
        <ResponsiveContainer width="100%" height={180}>
          <LineChart data={data} margin={{ top: 4, right: 12, bottom: 0, left: 4 }}>
            <CartesianGrid stroke={GRID} vertical={false} />
            <XAxis dataKey="ts" type="number" domain={x.domain} ticks={x.ticks} tickFormatter={x.format} tickLine={false} axisLine={{ stroke: "var(--border)" }} tick={TICK} minTickGap={8} />
            <YAxis domain={y} width={44} tickLine={false} axisLine={false} tickFormatter={f.axis} tick={TICK} />
            <Tooltip
              cursor={{ stroke: GRID }}
              isAnimationActive={false}
              content={({ active, payload }) => {
                const r = payload?.[0]?.payload as (typeof data)[number] | undefined;
                if (!active || !r) return null;
                return (
                  <Tip
                    titolo={f.date(r.iso)}
                    righe={[
                      { label: t("chart.value"), value: f.num(r.value), color: "var(--series1)" },
                      { label: t("chart.contributed"), value: f.num(r.invested), color: "var(--series2)", dash: true },
                      { label: t("chart.difference"), value: f.num(r.value - r.invested), color: "var(--marker)" },
                    ]}
                  />
                );
              }}
            />
            <Line type="monotone" dataKey="invested" stroke="var(--series2)" strokeWidth={1.5} strokeDasharray="4 3" dot={false} isAnimationActive={false} />
            <Line type="monotone" dataKey="value" stroke="var(--series1)" strokeWidth={2} dot={false} activeDot={{ r: 3, fill: "var(--series1)", stroke: "var(--bg)" }} isAnimationActive={false} />
          </LineChart>
        </ResponsiveContainer>
      </div>
      <Legenda
        voci={[
          { label: t("chart.value_lc"), color: "var(--series1)" },
          { label: t("chart.start_plus_contrib"), color: "var(--series2)", dash: true },
        ]}
      />
    </>
  );
}

// --- TWR cumulato ----------------------------------------------------------------

export function GraficoTwr({ ts }: { ts: Timeseries }) {
  const { f } = useUi();
  const data = ts.twr.map((p) => ({ ts: isoToMs(p.date), iso: p.date, pct: p.pct }));
  const x = buildXAxis(ts.twr.map((p) => p.date), ts.range, f);
  const v = data.map((d) => d.pct);
  const y = niceDomain(Math.min(0, ...v), Math.max(0, ...v), 0.12);
  return (
    <div className="px-1.5 pb-2 pt-2.5">
      <ResponsiveContainer width="100%" height={150}>
        <LineChart data={data} margin={{ top: 4, right: 12, bottom: 0, left: 4 }}>
          <CartesianGrid stroke={GRID} vertical={false} />
          <XAxis dataKey="ts" type="number" domain={x.domain} ticks={x.ticks} tickFormatter={x.format} tickLine={false} axisLine={{ stroke: "var(--border)" }} tick={TICK} minTickGap={8} />
          <YAxis domain={y} width={44} tickLine={false} axisLine={false} tickFormatter={(n: number) => f.pct(n, 0)} tick={TICK} />
          <ReferenceLine y={0} stroke="var(--marker)" strokeDasharray="3 3" />
          <Tooltip
            cursor={{ stroke: GRID }}
            isAnimationActive={false}
            content={({ active, payload }) => {
              const r = payload?.[0]?.payload as (typeof data)[number] | undefined;
              if (!active || !r) return null;
              return <Tip titolo={f.date(r.iso)} righe={[{ label: "TWR", value: f.pct(r.pct), color: "var(--series1)" }]} />;
            }}
          />
          <Line type="monotone" dataKey="pct" stroke="var(--series1)" strokeWidth={2} dot={false} activeDot={{ r: 3, fill: "var(--series1)", stroke: "var(--bg)" }} isAnimationActive={false} />
        </LineChart>
      </ResponsiveContainer>
    </div>
  );
}

// --- portafoglio vs benchmark ----------------------------------------------------

const STILI = [
  { color: "var(--series2)", dash: false },
  { color: "var(--text2)", dash: true },
];

export function GraficoBenchmark({ b }: { b: Benchmark }) {
  const { f } = useUi();
  const port = b.series.find((s) => s.key === "portfolio");
  const altri = b.series.filter((s) => s.key !== "portfolio");
  const voci = [
    ...altri.map((s, i) => ({ s, k: `v${i}`, ...STILI[i % STILI.length], w: 1.5 })),
    ...(port ? [{ s: port, k: "vp", color: "var(--series1)", dash: false, w: 2 }] : []),
  ];
  const righe = new Map<string, Record<string, number | string>>();
  for (const v of voci)
    for (const p of v.s.points) {
      const r = righe.get(p.date) ?? { ts: isoToMs(p.date), iso: p.date };
      r[v.k] = p.value;
      righe.set(p.date, r);
    }
  const data = [...righe.values()].sort((a, c) => (a.ts as number) - (c.ts as number));
  const x = buildXAxis(data.map((r) => r.iso as string), b.range, f);
  const vals = data.flatMap((r) => voci.map((v) => r[v.k]).filter((n): n is number => typeof n === "number"));
  const y = niceDomain(Math.min(...vals), Math.max(...vals), 0.1);
  const lettura = [...voci].reverse();
  return (
    <>
      <div className="px-1.5 pt-2.5">
        <ResponsiveContainer width="100%" height={170}>
          <LineChart data={data} margin={{ top: 4, right: 12, bottom: 0, left: 4 }}>
            <CartesianGrid stroke={GRID} vertical={false} />
            <XAxis dataKey="ts" type="number" domain={x.domain} ticks={x.ticks} tickFormatter={x.format} tickLine={false} axisLine={{ stroke: "var(--border)" }} tick={TICK} minTickGap={8} />
            <YAxis domain={y} width={44} tickLine={false} axisLine={false} tickFormatter={(n: number) => String(Math.round(n))} tick={TICK} />
            <ReferenceLine y={100} stroke="var(--marker)" strokeDasharray="3 3" />
            <Tooltip
              cursor={{ stroke: GRID }}
              isAnimationActive={false}
              content={({ active, payload }) => {
                const r = payload?.[0]?.payload as Record<string, number | string> | undefined;
                if (!active || !r) return null;
                return (
                  <Tip
                    titolo={f.date(r.iso as string)}
                    righe={lettura
                      .filter((v) => typeof r[v.k] === "number")
                      .map((v) => ({ label: v.s.label, value: f.num(r[v.k] as number, 1), color: v.color, dash: v.dash }))}
                  />
                );
              }}
            />
            {voci.map((v) => (
              <Line key={v.k} type="monotone" dataKey={v.k} stroke={v.color} strokeWidth={v.w} strokeDasharray={v.dash ? "5 4" : undefined} dot={false} connectNulls isAnimationActive={false} />
            ))}
          </LineChart>
        </ResponsiveContainer>
      </div>
      <Legenda
        voci={lettura.map((v) => {
          const ultimo = v.s.points.at(-1)?.value;
          return { label: v.s.label, color: v.color, dash: v.dash, valore: ultimo != null ? f.num(ultimo, 1) : undefined };
        })}
      />
    </>
  );
}

// --- dividendi per mese ------------------------------------------------------------

export function BarreDividendi({ d }: { d: Dividends }) {
  const { t, f } = useUi();
  const anni = new Set(d.months.map((m) => m.month.slice(0, 4)));
  const data = d.months.map((m) => ({
    ...m,
    label: anni.size > 1 ? `${f.monthShort(m.month)} ${m.month.slice(2, 4)}` : f.monthShort(m.month),
  }));
  return (
    <ResponsiveContainer width="100%" height={140}>
      <BarChart data={data} margin={{ top: 6, right: 12, bottom: 0, left: 4 }}>
        <CartesianGrid stroke={GRID} vertical={false} />
        <XAxis dataKey="label" tickLine={false} axisLine={{ stroke: "var(--border)" }} tick={TICK} />
        <YAxis width={44} tickLine={false} axisLine={false} tickFormatter={(n: number) => f.num(n, 0)} tick={TICK} />
        <Tooltip
          cursor={{ fill: "var(--track)" }}
          isAnimationActive={false}
          content={({ active, payload }) => {
            const r = payload?.[0]?.payload as (typeof data)[number] | undefined;
            if (!active || !r) return null;
            return (
              <Tip
                titolo={r.label}
                righe={[
                  { label: t("inv.gross_cap"), value: f.num(r.gross), color: "var(--series2)" },
                  { label: t("inv.withholding_cap"), value: f.num(r.tax), color: "var(--marker)" },
                  { label: t("inv.net_cap"), value: f.num(r.net), color: "var(--series1)" },
                ]}
              />
            );
          }}
        />
        <Bar dataKey="gross" fill="var(--series2)" maxBarSize={22} isAnimationActive={false} />
        <Bar dataKey="net" fill="var(--series1)" maxBarSize={22} isAnimationActive={false} />
      </BarChart>
    </ResponsiveContainer>
  );
}
