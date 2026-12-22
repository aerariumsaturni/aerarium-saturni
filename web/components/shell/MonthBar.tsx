import Link from "next/link";
import { giorniNelMese, spostaMese } from "@/lib/mese";
import type { Ui } from "@/lib/ui";

// Barra del mese (CASSA, SPESE): ◂ OTTOBRE 2026 ▸.
// Navigazione via URL (?month=AAAA-MM): ricaricabile e condivisibile, e la
// pagina server legge il mese senza stato client. Nessun hook: va bene sia in
// pagine server sia client. `children` = strumenti a destra (es. ricerca), solo desk.
interface Props {
  mese: string; // "AAAA-MM" gia' validato
  percorso: string; // es. "/spese"
  query?: Record<string, string>; // altri parametri da conservare (es. categoria)
  max?: string; // ultimo mese navigabile (di solito il corrente)
  oggi?: string; // "AAAA-MM-GG": se cade nel mese mostra «GIORNO 10 DI 31»
  children?: React.ReactNode;
  ui: Ui;
}

const BTN =
  "flex items-center justify-center text-text desk:h-7 desk:w-8 desk:border desk:border-border desk:bg-btn " +
  "mob:min-h-[44px] mob:min-w-[52px] mob:text-[15px]";

export default function MonthBar({ mese, percorso, query = {}, max, oggi, children, ui }: Props) {
  const { t, f } = ui;
  const href = (m: string) => `${percorso}?${new URLSearchParams({ ...query, month: m })}`;
  const prec = spostaMese(mese, -1);
  const succ = spostaMese(mese, 1);
  const succOk = !max || succ <= max;
  const giorno = oggi && oggi.startsWith(`${mese}-`) ? parseInt(oggi.slice(8, 10), 10) : null;

  return (
    <div className="flex items-center border-b border-border bg-surface2 desk:h-12 desk:gap-2.5 desk:px-4 mob:justify-between">
      <Link href={href(prec)} aria-label={t("month.previous")} className={BTN + " hover:text-strong"}>
        ◂
      </Link>
      <span className="text-center font-medium tracking-[0.08em] text-strong desk:min-w-[170px] desk:text-[16px] mob:text-[15px]">
        {f.monthTitle(mese)}
      </span>
      {succOk ? (
        <Link href={href(succ)} aria-label={t("month.next")} className={BTN + " hover:text-strong"}>
          ▸
        </Link>
      ) : (
        <span aria-disabled="true" aria-label={t("month.next_unavailable")} className={BTN + " opacity-40"}>
          ▸
        </span>
      )}
      {giorno !== null && (
        <span className="ml-2.5 hidden text-[10px] mob:text-[11px] tracking-[0.1em] text-text2 desk:inline">
          {t("month.day_of", { day: giorno, total: giorniNelMese(mese) })}
        </span>
      )}
      {children && <div className="hidden flex-1 justify-end desk:flex">{children}</div>}
    </div>
  );
}
