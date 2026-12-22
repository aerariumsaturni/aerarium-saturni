"use client";

import { useEffect, useId, useRef, useState } from "react";
import { fetchFire, type Fire, type Ready } from "@/lib/api";
import { useUi } from "@/components/LangProvider";
import { ConnectLink } from "@/components/shell/EmptyState";
import { parseAmount } from "@/lib/format";
import { tk, type Ui } from "@/lib/ui";
import { Metro, Note, Pannello, Readout, RigaStato } from "@/components/v3/ui";
import type { ProjectionOverrides } from "./Piano";

// Number in the fields: without a thousands separator, with the decimal sign of the language.
function numPlain(n: number, lang: string): string {
  const s = String(Math.round(n * 100) / 100);
  return lang === "it" ? s.replace(".", ",") : s;
}

// "2063-05" -> "May 2063" / "05/2063" (a far date: whole month and year).
function fiDateLabel(ym: string, ui: Ui): string {
  return ui.lang === "en" ? `${ui.f.monthAbbr(parseInt(ym.slice(5, 7), 10) - 1)} ${ym.slice(0, 4)}` : `${ym.slice(5, 7)}/${ym.slice(0, 4)}`;
}

// The scenario names the API sends (analytics/fire.py) are codes, not texts.
const NOMI_SCENARI: Record<string, string> = {
  prudente: tk("piano.scenario.prudente"),
  base: tk("piano.scenario.base"),
  ottimista: tk("piano.scenario.ottimista"),
};

interface Props {
  ccy: string; // valuta richiesta; quella mostrata viene dalla risposta
  ready: Ready | null; // what there is data for; null = not known
  overrides: ProjectionOverrides; // ipotesi personalizzate (null = default dai dati)
  onOverrides: (o: ProjectionOverrides) => void; // lift state in Piano
}

// Card "FIRE": numero FIRE, barra di progresso, patrimonio e le
// 3 date FI per scenario deterministico. È una FOTOGRAFIA: non dipende dai
// tab periodo (nessuna prop range) e degrada in autonomia (pattern
// BenchmarkChart/Savings, senza SSR iniziale). Rifetcha SOLO al cambio degli
// override (contributo/spese personalizzati, commit su blur/Invio).
// Posizione: dopo "Risparmio" — il FIRE è la domanda successiva al saving
// rate ("a questo ritmo, quando basta?") e ne consuma gli stessi aggregati.
export default function FirePanel({ ccy, ready, overrides, onOverrides }: Props) {
  const ui = useUi();
  const { t, f } = ui;
  const [data, setData] = useState<Fire | null>(null);
  const [failed, setFailed] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [staleAfterError, setStaleAfterError] = useState(false);
  // Default AUTOMATICI (senza override), per i placeholder: la risposta con
  // override riflette gli override, quindi i default vanno catturati da una
  // fetch senza parametri (una sola volta).
  const [defaults, setDefaults] = useState<{
    contributo: number;
    spese: number;
  } | null>(null);
  const defaultsRequested = useRef(false);
  // I default dipendono dalla valuta: al cambio si richiedono di nuovo.
  const defaultsCcy = useRef(ccy);
  if (defaultsCcy.current !== ccy) {
    defaultsCcy.current = ccy;
    defaultsRequested.current = false;
  }

  const { contributo, spese } = overrides;
  const hasOverride = contributo !== null || spese !== null;

  // Without a full month of spending there is no default to estimate: the panel asks for the
  // yearly amount instead of calling the API for a figure it cannot give.
  const canEstimate = ready === null || ready.spending;
  const canAsk = canEstimate || spese !== null;

  useEffect(() => {
    if (!canAsk) {
      setData(null);
      setRefreshing(false);
      return;
    }
    let alive = true;
    setRefreshing(true);
    fetchFire({ contributoMensile: contributo, speseAnnue: spese }, ccy)
      .then((f) => {
        if (!alive) return;
        setData(f);
        setStaleAfterError(false);
        // Senza override questa risposta E' il default: niente doppia fetch.
        if (contributo === null && spese === null) {
          setDefaults({ contributo: f.contributo_mensile, spese: f.spese_annue });
          defaultsRequested.current = true;
        }
      })
      .catch(() => {
        if (!alive) return;
        setFailed(true); // degrado sobrio, niente crash
        setStaleAfterError(true); // se c'erano gia' dati, ora sono stantii
      })
      .finally(() => {
        if (alive) setRefreshing(false);
      });
    // Placeholder onesti anche quando un override arriva gia' persistito dal
    // mount: una fetch parallela senza parametri recupera i default automatici.
    // I default non dipendono dagli override: niente guard "alive" (il valore
    // resta valido anche se nel frattempo l'effetto si e' riseguito).
    if ((contributo !== null || spese !== null) && canEstimate && !defaultsRequested.current) {
      defaultsRequested.current = true;
      fetchFire(undefined, ccy)
        .then((f) => {
          setDefaults({
            contributo: f.contributo_mensile,
            spese: f.spese_annue,
          });
        })
        .catch(() => {
          defaultsRequested.current = false; // ritenta al prossimo cambio; intanto placeholder "auto"
        });
    }
    return () => {
      alive = false;
    };
  }, [contributo, spese, ccy, canAsk, canEstimate]);

  // Valuta dalla RISPOSTA, mai dalla prop `ccy` richiesta.
  const cur = data?.currency ?? ccy;

  const fields = (
    <div className="flex flex-wrap items-center gap-x-4 gap-y-2 border-b border-rowline bg-surface2 px-3.5 py-2">
      <OverrideField
        label={t("piano.contribution_field", { currency: cur })}
        placeholder={defaults ? f.num(defaults.contributo, 0) : t("piano.auto")}
        committed={contributo}
        validate={(n) => n >= 0}
        onCommit={(n) => onOverrides({ contributo: n, spese })}
      />
      <OverrideField
        label={t("piano.spending_field", { currency: cur })}
        placeholder={defaults ? f.num(defaults.spese, 0) : t("piano.auto")}
        committed={spese}
        validate={(n) => n > 0}
        onCommit={(n) => onOverrides({ contributo, spese: n })}
      />
      {hasOverride && (
        <button
          type="button"
          onClick={() => onOverrides({ contributo: null, spese: null })}
          className="h-7 border border-border bg-btn px-2.5 text-[11px] tracking-[0.05em] text-text hover:text-strong mob:min-h-[44px]"
        >
          {t("piano.reset")}
        </button>
      )}
      {refreshing && <span className="text-[11px] text-text2">{t("piano.refreshing")}</span>}
    </div>
  );

  return (
    <Pannello
      titolo="FIRE"
      meta={
        <>
          {hasOverride && data && <span className="text-attn-text">{t("piano.custom")} · </span>}
          {cur}
        </>
      }
    >
      {(data || !canAsk || !canEstimate) && fields}
      {!canAsk ? (
        <div className="px-3.5 py-3 text-[12px] text-text2">
          <p>{ready?.bank ? t("piano.no_full_month") : t("piano.no_bank")}</p>
          {!ready?.bank && <ConnectLink ui={ui} />}
        </div>
      ) : !data ? (
        <RigaStato>{failed ? t("piano.fire_missing") : t("common.loading")}</RigaStato>
      ) : (
        <>
          {staleAfterError && (
            <RigaStato tono="attn">{t("piano.stale_fire")}</RigaStato>
          )}

          <div className="grid grid-cols-4 border-b border-rowline mob:grid-cols-2">
            <Readout className="px-3.5 py-2.5" size="md" label={t("piano.fire_number")} value={f.num(data.fire_number, 0)} sub={t("piano.spending_times", { amount: f.num(data.spese_annue, 0), multiple: data.multiplo })} />
            <Readout className="px-3.5 py-2.5" size="md" label={t("piano.progress")} value={f.pct(data.progress * 100, 1, false)} valueClass="text-value" sub={t("piano.of_fire")} />
            <Readout className="px-3.5 py-2.5" size="md" label={t("piano.net_worth")} value={f.num(data.patrimonio, 0)} sub={t("piano.ibkr_plus")} />
            <Readout className="px-3.5 py-2.5" size="md" label={t("piano.contribution")} value={f.num(data.contributo_mensile, 0)} sub={t("piano.per_month")} />
          </div>

          <div className="border-b border-rowline px-3.5 py-3">
            <Metro fill={data.progress} alta label={t("piano.progress_aria", { pct: f.pct(data.progress * 100, 1, false) })} />
            <div className="tnum mt-1 flex justify-between text-[10px] mob:text-[11px] text-text2">
              {[0, 0.25, 0.5, 0.75, 1].map((share) => (
                <span key={share}>{f.num(data.fire_number * share, 0)}</span>
              ))}
            </div>
          </div>

          <table className="w-full border-collapse text-[12px]">
            <caption className="sr-only">{t("piano.fi_caption")}</caption>
            <thead>
              <tr className="text-[10px] mob:text-[11px] tracking-[0.1em] text-text2">
                <th scope="col" className="px-3.5 py-1.5 text-left font-normal">{t("piano.scenario")}</th>
                <th scope="col" className="py-1.5 text-right font-normal">{t("piano.real_per_year")}</th>
                <th scope="col" className="py-1.5 text-right font-normal">{t("piano.fi_date")}</th>
                <th scope="col" className="px-3.5 py-1.5 text-right font-normal">{t("piano.years")}</th>
              </tr>
            </thead>
            <tbody>
              {data.scenarios.map((s) => (
                <tr key={s.nome} className="border-t border-rowline">
                  <td className="px-3.5 py-1.5">{(NOMI_SCENARI[s.nome] ? t(NOMI_SCENARI[s.nome]) : s.nome).toUpperCase()}</td>
                  <td className="tnum py-1.5 text-right text-text2">{f.pct(s.rendimento_annuo * 100, 0, false)}</td>
                  <td className="tnum py-1.5 text-right text-strong">{s.data_fi !== null ? fiDateLabel(s.data_fi, ui) : t("piano.beyond_60")}</td>
                  <td className="tnum px-3.5 py-1.5 text-right text-text2">{s.anni !== null ? f.num(s.anni, 1) : "-"}</td>
                </tr>
              ))}
            </tbody>
          </table>

          <Note note={[
            t("piano.auto_note"),
            ...data.assumptions.map(f.note),
          ]} titolo={t("piano.assumptions")} />
        </>
      )}
    </Pannello>
  );
}

// Campo override: commit su blur/Invio, NON a ogni tasto e NIENTE
// debounce — un fetch a meta' digitazione ("3" mentre si scrive "300")
// produrrebbe date FI e percentili spuri, e il debounce non lo elimina se si
// digita lentamente; il commit esplicito si'. Vuoto = default automatico.
// La validazione client (contributo >= 0, spese > 0) anticipa i domini del
// backend: input invalido -> bordo rosso, nessun commit, nessuna fetch.
function OverrideField({
  label,
  placeholder,
  committed,
  validate,
  onCommit,
}: {
  label: string;
  placeholder: string; // default automatico corrente ("auto" se non ancora noto)
  committed: number | null; // valore attivo (null = default dai dati)
  validate: (n: number) => boolean; // dominio client (stesse regole del backend)
  onCommit: (n: number | null) => void;
}) {
  const { lang, t, f } = useUi();
  const messageId = useId();
  const [draft, setDraft] = useState(
    committed === null ? "" : numPlain(committed, lang),
  );
  const [problem, setProblem] = useState<string | null>(null); // why the text is refused

  // Riallinea il campo quando il valore committato cambia dall'esterno
  // (ripristina, o restore da localStorage arrivato dopo il primo render).
  useEffect(() => {
    setDraft(committed === null ? "" : numPlain(committed, lang));
    setProblem(null);
  }, [committed, lang]);

  // Reads the text (null = empty, the default) and says what is wrong with it, if anything.
  const read = (text: string): { value: number | null; problem: string | null } => {
    const n = parseAmount(text, lang);
    if (n === undefined) return { value: null, problem: t("piano.amount_unreadable", { example: f.num(40000.5) }) };
    if (n !== null && !validate(n)) return { value: null, problem: t("piano.amount_too_low") };
    return { value: n, problem: null };
  };

  const commit = () => {
    const { value, problem } = read(draft);
    setProblem(problem);
    if (problem === null && value !== committed) onCommit(value); // refused: nothing is fetched
  };

  return (
    <div>
      <label className="flex items-center gap-2 text-[10px] mob:text-[11px] tracking-[0.1em] text-text2">
        {label}
        <input
          type="text"
          inputMode="decimal"
          value={draft}
          placeholder={placeholder}
          aria-invalid={problem !== null}
          aria-describedby={problem === null ? undefined : messageId}
          onChange={(e) => {
            setDraft(e.target.value);
            if (problem !== null) setProblem(read(e.target.value).problem); // clears as soon as it is right
          }}
          onBlur={commit}
          onKeyDown={(e) => {
            if (e.key === "Enter") e.currentTarget.blur(); // blur = commit
          }}
          className={
            "tnum h-7 w-[96px] border bg-input px-2 text-right text-[12px] text-strong outline-none placeholder:text-text2 mob:min-h-[44px] mob:text-[16px] " +
            (problem !== null ? "border-neg" : "border-input-border focus:border-accent")
          }
        />
      </label>
      {problem !== null && (
        <p id={messageId} role="alert" className="mt-1 max-w-[260px] text-[11px] text-neg-text">
          {problem}
        </p>
      )}
    </div>
  );
}
