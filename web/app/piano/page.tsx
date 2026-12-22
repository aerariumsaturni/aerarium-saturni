import Piano from "@/components/Piano";
import ApiNonRaggiungibile from "@/components/shell/ApiNonRaggiungibile";
import EmptyState from "@/components/shell/EmptyState";
import SottoNavInvestimenti from "@/components/shell/SottoNavInvestimenti";
import { ApiError, fetchReadyServer, type Ready } from "@/lib/api";
import { ccyDaRichiesta, valuteOpzionali } from "@/lib/ccyServer";
import { getUi } from "@/lib/langServer";

// PIANO: FIRE + Monte Carlo esistenti dentro il nuovo guscio; i
// pannelli caricano e degradano da soli.
export const dynamic = "force-dynamic";

export default async function PianoPage({
  searchParams,
}: {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const ui = await getUi();
  const valute = await valuteOpzionali();
  // Valuta chiesta; senza scelta ne' configurazione "" = default dell'API.
  const ccy = (await ccyDaRichiesta(await searchParams, valute)) ?? valute?.default ?? "";
  // What there is data for: a panel does not ask for a figure that cannot exist yet.
  let ready: Ready | null = null;
  let down = false;
  try {
    ready = await fetchReadyServer(ccy);
  } catch (e) {
    down = !(e instanceof ApiError); // an HTTP error: the panels ask, and say what they find
  }
  return (
    <div className="flex flex-col">
      <div className="px-3 pt-3 desk:hidden">
        <SottoNavInvestimenti attiva="piano" />
      </div>
      {down ? (
        <ApiNonRaggiungibile ui={ui} />
      ) : ready && !ready.bank && ready.nav_days === 0 ? (
        <EmptyState title={ui.t("empty.all.title")} body={ui.t("empty.plan.body")} ui={ui} />
      ) : (
        /* key = valuta: un cambio dal selettore rimonta i pannelli. */
        <Piano key={ccy} ccy={ccy} ready={ready} />
      )}
    </div>
  );
}
