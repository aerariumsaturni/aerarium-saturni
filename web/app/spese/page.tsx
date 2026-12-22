import MonthBar from "@/components/shell/MonthBar";
import ApiNonRaggiungibile from "@/components/shell/ApiNonRaggiungibile";
import EmptyState from "@/components/shell/EmptyState";
import SpeseView from "@/components/spese/Spese";
import { ApiError, fetchSpeseServer } from "@/lib/api";
import type { Spese } from "@/lib/cassa";
import { ccyDaRichiesta, valuteOpzionali } from "@/lib/ccyServer";
import { normMese } from "@/lib/mese";
import { getUi } from "@/lib/langServer";

// SPESE: categorie del mese vs media 6 mesi + dettaglio (barre 6 mesi,
// movimenti) di una categoria, o di TUTTE le spese se non ne e' scelta nessuna;
// tutto da /api/spese (?month, ?categoria, ?ccy). `tutte=1` apre il dettaglio su mobile.
export const dynamic = "force-dynamic";

const primo = (v: string | string[] | undefined) => (Array.isArray(v) ? v[0] : v);

export default async function SpesePage({
  searchParams,
}: {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const sp = await searchParams;
  const ui = await getUi();
  const oggi = ui.f.today();
  const corrente = oggi.slice(0, 7);
  const chiesto = normMese(primo(sp.month)) ?? corrente;
  const mese = chiesto > corrente ? corrente : chiesto;
  const categoria = (primo(sp.categoria) ?? "").trim().slice(0, 100) || null;
  const tutte = !categoria && primo(sp.tutte) === "1";
  const valute = await valuteOpzionali();
  const ccy = await ccyDaRichiesta(sp, valute);

  // La barra del mese conserva la categoria scelta.
  const barra = (
    <MonthBar mese={mese} percorso="/spese" query={categoria ? { categoria } : {}} max={corrente} oggi={oggi} ui={ui} />
  );

  let d: Spese;
  let errore: string | null = null;
  let selezionata: string | null = categoria;
  try {
    d = await fetchSpeseServer(mese, categoria, ccy);
  } catch (e) {
    // Categoria mai vista nella finestra del mese (404): si torna all'elenco.
    if (!(e instanceof ApiError && e.status === 404 && categoria)) {
      return (
        <>
          {barra}
          <ApiNonRaggiungibile ui={ui} />
        </>
      );
    }
    errore = ui.t("spese.no_spending_for", { category: ui.category(categoria) });
    selezionata = null;
    try {
      d = await fetchSpeseServer(mese, null, ccy);
    } catch {
      return (
        <>
          {barra}
          <ApiNonRaggiungibile ui={ui} />
        </>
      );
    }
  }

  if (d.has_accounts === false) return <EmptyState title={ui.t("empty.bank.title")} body={ui.t("empty.bank.body")} ui={ui} />;

  // Dettaglio aperto su mobile: categoria valida dall'URL, oppure «tutte».
  const esplicita = (!!categoria && !errore) || tutte;

  return (
    <div className="flex flex-col desk:h-[calc(100dvh-70px)]">
      <div className={esplicita ? "mob:hidden" : ""}>{barra}</div>
      <SpeseView d={d} selezionata={selezionata} esplicita={esplicita} oggi={oggi} errore={errore} ui={ui} />
    </div>
  );
}
