"use client";

import { TEMI } from "@/lib/preferenze";
import type { ShellState } from "./Shell";
import { useUi } from "@/components/LangProvider";

// Controlli dell'header condivisi da desk e mob. Lo stato «attivo» del tema lo
// disegna il CSS (globals.css: .tema-btn su data-theme), cosi' e' giusto gia' al
// primo paint; aria-pressed arriva dopo il mount.

export function TemaDesk({ s }: { s: ShellState }) {
  const { t } = useUi();
  return (
    <div className="flex items-center gap-1.5 border-l border-border px-2.5">
      <span className="text-[10px] mob:text-[11px] tracking-[0.1em] text-text2 max-[1099.98px]:sr-only" id="tema-label">
        {t("shell.theme")}
      </span>
      <div role="group" aria-labelledby="tema-label" className="flex">
        {TEMI.map((tema) => (
          <button
            key={tema}
            type="button"
            data-tema={tema}
            aria-pressed={s.tema === null ? undefined : s.tema === tema}
            onClick={() => s.onTema(tema)}
            className="tema-btn h-6 border border-border bg-btn px-2.5 text-[11px] tracking-[0.05em] text-text"
          >
            {tema.toUpperCase()}
          </button>
        ))}
      </div>
    </div>
  );
}

export function TemaMob({ s }: { s: ShellState }) {
  const { t } = useUi();
  return (
    <button
      type="button"
      onClick={s.onTemaCiclo}
      aria-label={t("shell.theme_change")}
      className="min-h-[48px] border-l border-border px-3 text-[11px] tracking-[0.05em] text-text"
    >
      ◐{" "}
      {TEMI.map((tema) => (
        <span key={tema} data-tema={tema} className="tema-nome">
          {tema.toUpperCase()}
        </span>
      ))}
    </button>
  );
}

// Selettore valuta. Evidenzia la valuta CHIESTA; gli importi a
// schermo prendono sempre il simbolo dal `currency` della risposta API.
export function ValutaDesk({ s }: { s: ShellState }) {
  const { t } = useUi();
  if (s.valute.length < 2) return null;
  return (
    <div role="radiogroup" aria-label={t("shell.currency")} className="flex items-center border-l border-border px-2.5">
      {s.valute.map((c) => {
        const on = c === s.ccy;
        return (
          <button
            key={c}
            type="button"
            role="radio"
            aria-checked={on}
            disabled={s.ccyPending}
            onClick={() => s.onCcy(c)}
            className={
              "h-6 border border-border px-2.5 text-[11px] disabled:cursor-wait " +
              (on ? "bg-hdr-bg text-hdr-fg" : "bg-btn text-text")
            }
          >
            {c}
          </button>
        );
      })}
    </div>
  );
}

// Mobile: un solo bottone con la valuta attuale; un tocco passa alla successiva.
export function ValutaMob({ s }: { s: ShellState }) {
  const { t } = useUi();
  if (s.valute.length < 2) return null;
  const i = s.ccy ? s.valute.indexOf(s.ccy) : -1;
  const prossima = s.valute[(i + 1) % s.valute.length];
  return (
    <button
      type="button"
      disabled={s.ccyPending}
      onClick={() => s.onCcy(prossima)}
      aria-label={t("shell.currency_next", { current: s.ccy ?? t("shell.currency_default"), next: prossima })}
      className="min-h-[48px] min-w-[52px] border-l border-border bg-hdr-bg text-[12px] text-hdr-fg disabled:cursor-wait"
    >
      {s.ccy ?? t("shell.currency_short")}
    </button>
  );
}
