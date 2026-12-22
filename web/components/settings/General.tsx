"use client";

import { LANGS } from "@/lib/i18n";
import { isOn } from "@/lib/manage";
import { Block, Failed, Line, Page, SaveBar } from "./Page";
import { More } from "./Panel";
import { SettingField } from "./SettingField";
import { useSettings } from "./SettingsShell";
import { useSettingsGroup } from "./useSettingsGroup";

const MAIN = ["APP_NAME", "APP_LANGUAGE", "APP_TIMEZONE", "DISPLAY_CCY_DEFAULT", "DISPLAY_CCY_ALLOWED", "APP_BASE_URL", "TOPUP_OWNER_NAMES"];
const PROTECT = "DASHBOARD_LOGIN_REQUIRED";
const PAYPAL = ["FONTI_CARTA_PAYPAL", "PAYPAL_TOLLERANZA_CAMBIO", "PAYPAL_FINESTRA_GIORNI", "PAYPAL_MATURAZIONE_GIORNI"];
const COVERAGE = "COPERTURA_BANCARIA_PIENA_DA";

// A language is written in itself, so that someone who cannot read this one can still find theirs.
const languageChoices = () =>
  LANGS.map((code) => {
    const name = new Intl.DisplayNames([code], { type: "language" }).of(code) ?? code;
    return { value: code, label: name.charAt(0).toLocaleUpperCase(code) + name.slice(1) };
  });

export default function General() {
  const { t, refresh } = useSettings();
  const form = useSettingsGroup("/settings", refresh);
  const { settings, failed, load, edits, errors, busy, note, edit, change, changes, save } = form;
  const dirty = Object.keys(changes).length > 0;
  const by = (key: string) => settings?.find((s) => s.key === key);
  const field = (key: string) => {
    const s = by(key);
    return (
      s && (
        <SettingField
          key={key}
          setting={s}
          value={edits[key]}
          error={errors[key] ?? (edits[key] === undefined ? s.error : null)}
          busy={busy}
          choices={key === "APP_LANGUAGE" ? languageChoices() : undefined}
          onEdit={(value) => edit(key, value)}
          onRemove={() => change({ remove: [key] }, t("field.removed"))}
          onReset={() => change({ reset: [key] }, t("field.reset.done"))}
        />
      )
    );
  };
  const protect = by(PROTECT);
  const turningOn = protect && edits[PROTECT] !== undefined && isOn(edits[PROTECT]) && !isOn(protect.value);

  return (
    <Page id="general-title" title={t("general.title")} intro={t("general.intro")}>
      {failed && <Failed what={t("general.error")} text={failed} onRetry={load} />}
      {!settings && !failed && <Line>{t("loading")}</Line>}
      {settings && (
        <form
          method="post"
          noValidate
          onSubmit={(e) => {
            e.preventDefault();
            void save();
          }}
        >
          <div className="max-w-[640px] border-t border-rowline py-1">{MAIN.map(field)}</div>
          {protect && (
            <Block title={t("general.protect.title")}>
              <div className="max-w-[640px]">
                {field(PROTECT)}
                {turningOn && (
                  <p role="status" className="text-attn-text">
                    {t("general.protect.warn")}
                  </p>
                )}
              </div>
            </Block>
          )}
          <div className="border-t border-rowline py-3">
            <More title={t("general.coverage")}>
              <div className="max-w-[640px]">{field(COVERAGE)}</div>
            </More>
            <More title={t("general.more")}>
              <p className="mb-1 text-text2">{t("general.more.intro")}</p>
              <div className="max-w-[640px]">{PAYPAL.map(field)}</div>
            </More>
          </div>
          <SaveBar busy={busy} dirty={dirty} note={note} />
        </form>
      )}
    </Page>
  );
}
