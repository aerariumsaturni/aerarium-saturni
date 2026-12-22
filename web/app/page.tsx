import MonthBar from "@/components/shell/MonthBar";
import ApiNonRaggiungibile from "@/components/shell/ApiNonRaggiungibile";
import EmptyState from "@/components/shell/EmptyState";
import { ReportFreshness } from "@/components/shell/Shell";
import CassaView from "@/components/cassa/Cassa";
import Ricerca from "@/components/cassa/Ricerca";
import { fetchCassaServer } from "@/lib/api";
import { freschezzaConti } from "@/lib/cassa";
import { ccyDaRichiesta, valuteOpzionali } from "@/lib/ccyServer";
import { normMese } from "@/lib/mese";
import { getUi } from "@/lib/langServer";

// CASSA (home): conti, speso del mese, variabili vs media, movimenti.
// Tutto da /api/cassa (?month, ?q, ?ccy): la pagina non ricalcola nulla.
export const dynamic = "force-dynamic";

const primo = (v: string | string[] | undefined) => (Array.isArray(v) ? v[0] : v);

export default async function CassaPage({
  searchParams,
}: {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const sp = await searchParams;
  const ui = await getUi();
  const oggi = ui.f.today();
  const corrente = oggi.slice(0, 7);
  const chiesto = normMese(primo(sp.month)) ?? corrente;
  const mese = chiesto > corrente ? corrente : chiesto; // l'API rifiuta il futuro
  const q = (primo(sp.q) ?? "").trim().slice(0, 100) || null;
  const valute = await valuteOpzionali();
  const ccy = await ccyDaRichiesta(sp, valute);

  const barra = (
    <MonthBar mese={mese} percorso="/" query={q ? { q } : {}} max={corrente} oggi={oggi} ui={ui}>
      <Ricerca iniziale={q ?? ""} />
    </MonthBar>
  );

  let d;
  try {
    d = await fetchCassaServer(mese, ccy, q);
  } catch {
    return (
      <>
        {barra}
        <ApiNonRaggiungibile ui={ui} />
      </>
    );
  }

  if (d.has_accounts === false) return <EmptyState title={ui.t("empty.bank.title")} body={ui.t("empty.bank.body")} ui={ui} />;

  return (
    <div className="flex flex-col desk:h-[calc(100dvh-70px)]">
      <ReportFreshness at={freschezzaConti(d.accounts)} />
      {barra}
      <CassaView d={d} ui={ui} />
    </div>
  );
}
