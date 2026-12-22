"use client";

import { useState } from "react";
import type { SettingItem } from "@/lib/control";
import { isOn } from "@/lib/manage";
import { Button, CheckField, PasswordField, SelectField, TextField } from "./Fields";
import { useSettings } from "./SettingsShell";

// One setting of GET /settings as a row of a form: its label, its help, where its value comes
// from, and what can be done with it. A secret is never shown, only that it is set and its last
// two characters; replacing and removing it are buttons of their own. `value` is what was typed
// and not saved yet.
const FIELD = "border-t border-rowline py-3 first:border-t-0";

export function SettingField({
  setting: s,
  value,
  error,
  busy,
  onEdit,
  onRemove,
  onReset,
  choices,
}: {
  setting: SettingItem;
  value: string | undefined; // what was typed and not saved yet
  error: string | null | undefined;
  busy: boolean;
  onEdit: (value: string | undefined) => void;
  onRemove: () => Promise<boolean>;
  onReset: () => Promise<boolean>;
  choices?: { value: string; label: string }[]; // a list to choose from instead of free text
}) {
  const { t } = useSettings();
  const [removing, setRemoving] = useState(false);

  const source =
    s.source === "page" ? (
      <p className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-[12px] text-text2">
        {t("field.from_page")}
        <Button onClick={() => void onReset()} disabled={busy}>
          {t("field.reset")}
        </Button>
      </p>
    ) : s.env_only ? null : (
      <p className="mt-1 text-[12px] text-text2">{s.set || !s.secret ? t(s.source === "env" ? "field.from_env" : "field.from_default") : ""}</p>
    );

  if (s.env_only) {
    return (
      <div className={FIELD} data-setting={s.key}>
        <p className="text-[12px] text-text">{s.label}</p>
        <p className="break-all font-mono text-strong">{s.secret ? `${t(s.set ? "field.set" : "field.not_set")}${s.masked ? ` · ${s.masked}` : ""}` : s.value || "–"}</p>
        <p className="text-[12px] text-text2">{s.help} {t("field.env_only")}</p>
        {error && <p className="text-[12px] text-neg-text">{error}</p>}
      </div>
    );
  }

  if (!s.secret && s.type === "bool") {
    return (
      <div className={FIELD} data-setting={s.key}>
        <CheckField
          name={s.key}
          label={s.label}
          hint={s.help}
          error={error}
          checked={isOn(value ?? s.value)}
          onChange={(e) => onEdit(e.target.checked ? "true" : "false")}
        />
        {source}
      </div>
    );
  }

  if (!s.secret && choices) {
    const current = value ?? s.value ?? "";
    return (
      <div className={FIELD} data-setting={s.key}>
        <SelectField name={s.key} label={s.label} hint={s.help} error={error} value={current} onChange={(e) => onEdit(e.target.value)}>
          {/* a value the page does not offer (set in .env) stays visible instead of vanishing */}
          {!choices.some((c) => c.value === current) && <option value={current}>{current}</option>}
          {choices.map((c) => (
            <option key={c.value} value={c.value}>
              {c.label}
            </option>
          ))}
        </SelectField>
        {source}
      </div>
    );
  }

  if (!s.secret) {
    return (
      <div className={FIELD} data-setting={s.key}>
        <TextField
          name={s.key}
          label={s.label}
          hint={s.help}
          error={error}
          inputMode={s.type === "int" ? "numeric" : undefined}
          value={value ?? s.value ?? ""}
          onChange={(e) => onEdit(e.target.value)}
          autoComplete="off"
          spellCheck={false}
        />
        {source}
      </div>
    );
  }

  // A secret is never shown: only that it is there, and its last two characters.
  const typing = value !== undefined;
  return (
    <div className={FIELD} data-setting={s.key}>
      {typing ? (
        <>
          <PasswordField
            name={s.key}
            label={s.label}
            hint={s.help}
            error={error}
            value={value}
            onChange={(e) => onEdit(e.target.value)}
            showLabel={t("field.show")}
            autoComplete="off"
            autoFocus
          />
          <Button onClick={() => onEdit(undefined)} disabled={busy} className="mt-2">
            {t("cancel")}
          </Button>
        </>
      ) : (
        <>
          <p className="text-[12px] text-text">{s.label}</p>
          <div className="flex flex-wrap items-center gap-1.5">
            <p className="mr-2 font-mono text-strong">
              {t(s.set ? "field.set" : "field.not_set")}
              {s.set && s.masked ? ` · ${s.masked}` : ""}
            </p>
            <Button data-field="replace" aria-label={`${t(s.set ? "field.replace" : "field.enter")}: ${s.label}`} onClick={() => onEdit("")}>
              {t(s.set ? "field.replace" : "field.enter")}
            </Button>
            {s.set && (
              <Button data-field="remove" aria-label={`${t("field.remove")}: ${s.label}`} aria-expanded={removing} onClick={() => setRemoving(true)}>
                {t("field.remove")}
              </Button>
            )}
          </div>
          <p className="mt-1 text-[12px] text-text2">{s.help}</p>
          {error && <p role="alert" className="text-[12px] text-neg-text">{error}</p>}
          {removing && (
            <div role="group" aria-label={`${t("field.remove")}: ${s.label}`} className="mt-2 border-l-2 border-accent pl-3">
              <p className="mb-2">{t("field.remove.confirm")}</p>
              <div className="flex flex-wrap gap-1.5">
                <Button
                  autoFocus
                  data-field="remove-confirm"
                  disabled={busy}
                  onClick={async () => {
                    if (await onRemove()) setRemoving(false);
                  }}
                >
                  {t("field.remove")}
                </Button>
                <Button disabled={busy} onClick={() => setRemoving(false)}>
                  {t("cancel")}
                </Button>
              </div>
            </div>
          )}
        </>
      )}
      {!typing && source}
    </div>
  );
}
