"use client";

import { useEffect, useMemo, useState } from "react";
import type { Missing } from "@/lib/control";
import { countryNames, defaultCountry, findBanks, type Bank } from "@/lib/approval";
import { problemText } from "@/lib/connectors";
import { tn } from "@/lib/i18n";
import ApprovalSteps from "./ApprovalSteps";
import EnableBankingKeys from "./EnableBankingKeys";
import { Button, SelectField, TextField } from "./Fields";
import { Panel } from "./Panel";
import { useSettings } from "./SettingsShell";

// Connecting a bank for the first time, or renewing one: the application's id and key if they are
// missing, then which bank (unless it is known), then the three steps of the approval.
export default function ConnectBank({
  bank,
  label,
  missing,
  zone,
  onChanged,
  onClose,
}: {
  bank?: { name: string; country: string | null }; // to renew it
  label?: string;
  missing: Missing[];
  zone: string | null;
  onChanged: () => Promise<void>;
  onClose: () => void;
}) {
  const { t } = useSettings();
  const [lacking, setLacking] = useState(missing);
  const [chosen, setChosen] = useState<Bank | null>(bank?.country ? { name: bank.name, country: bank.country } : null);

  if (lacking.length > 0) {
    return (
      <Panel key="keys" title={t("keys.title")} onClose={onClose}>
        <EnableBankingKeys
          missing={lacking}
          onReady={async () => {
            setLacking([]);
            await onChanged();
          }}
        />
      </Panel>
    );
  }
  if (!chosen) {
    return (
      <Panel key="choose" title={bank ? t("renew.title", { bank: label ?? bank.name }) : t("add.title")} onClose={onClose}>
        {bank ? (
          // An old connection did not note the country of its bank.
          <Country value="" onChange={(country) => country && setChosen({ name: bank.name, country })} />
        ) : (
          <ChooseBank onChosen={setChosen} onMissing={setLacking} />
        )}
      </Panel>
    );
  }
  const name = label ?? chosen.name;
  return (
    <Panel key={`steps-${chosen.name}`} title={t(bank ? "renew.title" : "connect.title", { bank: name })} onClose={onClose}>
      <ApprovalSteps
        bank={chosen}
        label={name}
        zone={zone}
        onChanged={onChanged}
        onClose={onClose}
        onMissing={setLacking}
        onOther={bank ? undefined : () => setChosen(null)}
      />
    </Panel>
  );
}

function Country({ value, onChange }: { value: string; onChange: (code: string) => void }) {
  const { t, lang } = useSettings();
  const countries = useMemo(() => countryNames(lang), [lang]);
  return (
    <div className="max-w-[460px]">
      <SelectField label={t("add.country")} value={value} onChange={(e) => onChange(e.target.value)}>
        <option value="">{t("add.country.choose")}</option>
        {countries.map((c) => (
          <option key={c.code} value={c.code}>
            {c.name}
          </option>
        ))}
      </SelectField>
    </div>
  );
}

const SHOWN = 8;

function ChooseBank({ onChosen, onMissing }: { onChosen: (bank: Bank) => void; onMissing: (missing: Missing[]) => void }) {
  const { t, lang, call } = useSettings();
  const [country, setCountry] = useState(defaultCountry(lang));
  const [banks, setBanks] = useState<Bank[] | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [text, setText] = useState("");
  const [attempt, setAttempt] = useState(0);

  // The whole list of a country at once: searching in it is then immediate.
  useEffect(() => {
    setBanks(null);
    setProblem(null);
    if (!country) return;
    let current = true;
    void call(`/banks?country=${country}`).then((r) => {
      if (!current) return;
      if (r.ok && Array.isArray(r.body)) setBanks(r.body);
      else if (r.body?.error === "not_set_up" && r.body.missing?.length) onMissing(r.body.missing);
      else setProblem(problemText(r.body, lang));
    });
    return () => {
      current = false;
    };
  }, [country, attempt, call, lang, onMissing]);

  const found = useMemo(() => (banks ? findBanks(banks, text) : []), [banks, text]);
  const more = found.length - SHOWN;
  return (
    <div className="flex flex-col gap-3">
      <Country value={country} onChange={setCountry} />
      {banks && (
        <div className="max-w-[460px]">
          <TextField
            label={t("add.search")}
            hint={t("add.search.hint")}
            type="search"
            value={text}
            onChange={(e) => setText(e.target.value)}
            autoComplete="off"
            spellCheck={false}
          />
        </div>
      )}
      <p role="status" className="text-text2">
        {!country || problem ? "" : !banks ? t("add.loading") : found.length === 0 ? t("add.none") : tn(lang, "add.found", found.length)}
      </p>
      <div role="alert">
        {problem && (
          <div className="flex flex-col items-start gap-3">
            <p className="text-neg-text">{problem}</p>
            <Button onClick={() => setAttempt((n) => n + 1)}>{t("retry")}</Button>
          </div>
        )}
      </div>
      {found.length > 0 && (
        <ul className="max-w-[460px] border-t border-rowline">
          {found.slice(0, SHOWN).map((b) => (
            <li key={b.name} className="border-b border-rowline">
              <button
                type="button"
                data-bank={b.name}
                onClick={() => onChosen(b)}
                className="flex min-h-[40px] w-full items-center justify-between gap-3 px-2 py-2 text-left text-strong hover:bg-btn mob:min-h-[44px]"
              >
                <span className="min-w-0 break-words">{b.name}</span>
                <span aria-hidden="true" className="text-accent">›</span>
              </button>
            </li>
          ))}
        </ul>
      )}
      {more > 0 && <p className="text-text2">{tn(lang, "add.more", more)}</p>}
    </div>
  );
}

