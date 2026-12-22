import ApiNonRaggiungibile from "@/components/shell/ApiNonRaggiungibile";
import EmptyState from "@/components/shell/EmptyState";
import SottoNavInvestimenti from "@/components/shell/SottoNavInvestimenti";
import { ReportFreshness } from "@/components/shell/Shell";
import InvestimentiView, { BarraPeriodo } from "@/components/investimenti/Investimenti";
import { ccyDaRichiesta, valuteOpzionali } from "@/lib/ccyServer";
import { getUi } from "@/lib/langServer";
import {
  ApiError,
  RANGES,
  fetchAllocationServer,
  fetchBenchmarkServer,
  fetchCostiServer,
  fetchDividendsServer,
  fetchSummaryServer,
  fetchTimeseriesServer,
  type Range,
} from "@/lib/api";

// INVESTIMENTI: tutto renderizzato sul server da ?range= (1M…MAX) e
// ?anno= (costi). Benchmark, dividendi e costi sono opzionali: se non rispondono
// il loro pannello lo dice, il resto della pagina resta.
export const dynamic = "force-dynamic";

const primo = (v: string | string[] | undefined) => (Array.isArray(v) ? v[0] : v);

export default async function Page({
  searchParams,
}: {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const sp = await searchParams;
  const ui = await getUi();
  const r = primo(sp.range);
  const range: Range = (RANGES as string[]).includes(r ?? "") ? (r as Range) : "YTD";
  const a = parseInt(primo(sp.anno) ?? "", 10);
  const anno = Number.isInteger(a) && a > 1990 && a < 2200 ? a : null;
  try {
    const valute = await valuteOpzionali();
    const ccy = await ccyDaRichiesta(sp, valute);
    const [summary, ts, allocation, benchmark, dividends, costi] = await Promise.all([
      // 422 = the API is up and has fewer than two days of account value.
      fetchSummaryServer(range, ccy).catch((e) => {
        if (e instanceof ApiError && e.status === 422) return null;
        throw e;
      }),
      fetchTimeseriesServer(range, ccy),
      fetchAllocationServer(ccy),
      fetchBenchmarkServer(range, ccy).catch(() => null),
      fetchDividendsServer(range, ccy).catch(() => null),
      fetchCostiServer(anno, ccy).catch(() => null),
    ]);
    if (summary === null) {
      const started = ts.points.length > 0;
      return (
        <>
          <div className="px-3 pt-3 desk:hidden">
            <SottoNavInvestimenti attiva="investimenti" />
          </div>
          <EmptyState
            title={started ? ui.t("empty.invest_started.title") : ui.t("empty.invest.title")}
            body={started ? ui.t("empty.invest_started.body") : ui.t("empty.invest.body")}
            connect={!started}
            ui={ui}
          />
        </>
      );
    }
    const asOf = ts.points.at(-1)?.date;
    return (
      <div className="flex flex-col">
        <ReportFreshness at={asOf} />
        <div className="px-3 pt-3 mob:block desk:hidden">
          <SottoNavInvestimenti attiva="investimenti" />
        </div>
        <BarraPeriodo range={range} anno={anno} asOf={asOf} ui={ui} />
        <InvestimentiView d={{ range, anno, summary, ts, allocation, benchmark, dividends, costi }} ui={ui} />
      </div>
    );
  } catch {
    return <ApiNonRaggiungibile ui={ui} />;
  }
}
