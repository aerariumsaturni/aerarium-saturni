"use client";

import { isOffered, OWN_KEYS, PROVIDER_KEY, PROVIDERS, providerOf } from "@/lib/ai";
import { Failed, Line, Page, SaveBar } from "./Page";
import { SettingField } from "./SettingField";
import { useSettings } from "./SettingsShell";
import { useSettingsGroup } from "./useSettingsGroup";

// Which service writes the short texts, its own settings, and what it is sent.
export default function AiSettings() {
  const { t } = useSettings();
  const form = useSettingsGroup("/settings?group=ai");
  const { settings, failed, load, edits, errors, busy, note, edit, change, changes } = form;
  const current = settings?.find((s) => s.key === PROVIDER_KEY);
  const provider = providerOf(edits[PROVIDER_KEY] ?? current?.value);
  const own = isOffered(provider) ? OWN_KEYS[provider] : [];
  // What was typed for a service that is not chosen any more is not saved.
  const mine = Object.fromEntries(Object.entries(changes).filter(([key]) => key === PROVIDER_KEY || own.includes(key)));
  const dirty = Object.keys(mine).length > 0;

  return (
    <Page id="ai-title" title={t("ai.title")} intro={t("ai.intro")}>
      {failed && <Failed what={t("ai.error")} text={failed} onRetry={load} />}
      {!settings && !failed && <Line>{t("loading")}</Line>}
      {settings && current && (
        <form
          method="post"
          noValidate
          onSubmit={(e) => {
            e.preventDefault();
            if (dirty) void change({ set: mine }, t("saved"));
          }}
        >
          <fieldset className="min-w-0 border-t border-rowline py-3.5">
            <legend className="text-[14px] font-medium text-strong">{current.label}</legend>
            <p className="max-w-[62ch] text-text2">{current.help}</p>
            <div className="mt-1">
              {PROVIDERS.map((p) => (
                <label key={p} className="flex min-h-[26px] cursor-pointer items-start gap-3 py-0.5 mob:min-h-[44px] [@media(pointer:coarse)]:min-h-[44px]">
                  <input
                    type="radio"
                    name={PROVIDER_KEY}
                    value={p}
                    checked={provider === p}
                    onChange={() => edit(PROVIDER_KEY, p)}
                    className="mt-0.5 h-[18px] w-[18px] shrink-0 accent-accent"
                  />
                  <span className="min-w-0">
                    <span className="text-strong">{t(`ai.provider.${p}`)}</span>
                    <span className="block text-text2">{t(`ai.provider.${p}.text`)}</span>
                  </span>
                </label>
              ))}
              {!isOffered(provider) && (
                <p className="mt-1 text-attn-text">{t("ai.provider.other", { value: provider })}</p>
              )}
            </div>
            {errors[PROVIDER_KEY] && (
              <p role="alert" className="text-[12px] text-neg-text">
                {errors[PROVIDER_KEY]}
              </p>
            )}
          </fieldset>
          <p className="border-t border-rowline py-3.5 text-text" data-sends>
            {t(isOffered(provider) ? `ai.sends.${provider}` : "ai.sends.other")}
          </p>
          {own.length > 0 && (
            <div className="max-w-[640px] border-t border-rowline py-1">
              {own.map((key) => {
                const s = settings.find((x) => x.key === key);
                return (
                  s && (
                    <SettingField
                      key={key}
                      setting={s}
                      value={edits[key]}
                      error={errors[key] ?? (edits[key] === undefined ? s.error : null)}
                      busy={busy}
                      onEdit={(value) => edit(key, value)}
                      onRemove={() => change({ remove: [key] }, t("field.removed"))}
                      onReset={() => change({ reset: [key] }, t("field.reset.done"))}
                    />
                  )
                );
              })}
            </div>
          )}
          {provider === "claude" && <p className="text-text2">{t("ai.claude.note")}</p>}
          <SaveBar busy={busy} dirty={dirty} note={note} />
        </form>
      )}
    </Page>
  );
}
