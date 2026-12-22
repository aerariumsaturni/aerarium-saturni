"use client";

import { useState } from "react";
import type { ConnectorRow, SettingItem } from "@/lib/control";
import { fileProblem, limitOf, problemText, type Note } from "@/lib/connectors";
import { sections } from "@/lib/manage";
import { Button, FileField } from "./Fields";
import { More, Outcome, Panel } from "./Panel";
import { SettingField as Field } from "./SettingField";
import { useSettings } from "./SettingsShell";
import { useSettingsGroup } from "./useSettingsGroup";

// The settings of one source, with the labels control gives them. What was typed lives here until
// it is saved, or until the panel closes.
export default function ManageConnector({
  row,
  onChanged,
  onClose,
  onRenew,
  onTurnOff,
}: {
  row: ConnectorRow;
  onChanged: () => Promise<void>;
  onClose: () => void;
  onRenew?: () => void;
  onTurnOff?: () => void;
}) {
  const { t } = useSettings();
  const path = `/settings?group=${encodeURIComponent(`provider:${row.provider}`)}`;
  const { settings, failed, edits, errors, busy, note, load, change, edit, changes } = useSettingsGroup(path, onChanged);

  const { main, advanced } = sections(settings ?? []);
  const isBank = row.provider === "enablebanking";
  const fields = (list: SettingItem[]) =>
    list.map((s) => (
      <Field
        key={s.key}
        setting={s}
        value={edits[s.key]}
        error={errors[s.key] ?? (edits[s.key] === undefined ? s.error : null)}
        busy={busy}
        onEdit={(value) => edit(s.key, value)}
        onRemove={() => change({ remove: [s.key] }, t("field.removed"))}
        onReset={() => change({ reset: [s.key] }, t("field.reset.done"))}
      />
    ));
  // An error must not stay hidden in a closed section.
  const hidden = advanced.some((s) => errors[s.key]) ? errors : advanced.some((s) => s.error);
  const editable = [...main, ...advanced].some((s) => !s.env_only);

  const values = settings && (
    <div className="max-w-[640px]">
      {row.state === "setup" && row.missing.length > 0 && row.fix_steps && (
        <div className="mb-2">
          <More title={t("manage.steps")} open>
            <p className="whitespace-pre-line">{row.fix_steps}</p>
          </More>
        </div>
      )}
      {isBank && <KeyFile missing={row.missing.some((m) => m.upload)} onChanged={onChanged} />}
      <form
        method="post"
        noValidate
        onSubmit={(e) => {
          e.preventDefault();
          if (Object.keys(changes).length) void change({ set: changes }, t("saved"));
        }}
      >
        {main.length > 0 ? fields(main) : !isBank && <p className="text-text2">{t("manage.nothing")}</p>}
        {advanced.length > 0 && (
          <div className="border-t border-rowline py-1">
            <More title={t("manage.advanced")} open={hidden}>{fields(advanced)}</More>
          </div>
        )}
        {editable && (
          <Button type="submit" variant="primary" aria-disabled={busy || Object.keys(changes).length === 0 || undefined}>
            {t(busy ? "saving" : "manage.save")}
          </Button>
        )}
      </form>
      <Outcome note={note} />
    </div>
  );

  return (
    <Panel title={t("manage.title", { name: row.name })} onClose={onClose}>
      {(onRenew || onTurnOff) && (
        <dl className="mb-4 max-w-[640px]">
          {onRenew && (
            <Choice name={t("manage.renew")} text={t("manage.renew.text")}>
              <Button data-action="renew" onClick={onRenew}>
                {t("action.renew")}
              </Button>
            </Choice>
          )}
          {onTurnOff && (
            <Choice name={t("manage.off")} text={t("manage.off.text")}>
              <Button data-action="turn_off" onClick={onTurnOff}>
                {t("action.turn_off")}
              </Button>
            </Choice>
          )}
        </dl>
      )}
      {failed && (
        <div role="alert" className="mb-3 flex flex-col items-start gap-3">
          <p>{t("manage.error")} {failed}</p>
          <Button onClick={load}>{t("retry")}</Button>
        </div>
      )}
      {!settings && !failed && <p role="status" className="text-text2">{t("loading")}</p>}
      {values &&
        // The keys of Enable Banking belong to every bank, and are rarely touched.
        (row.bank ? (
          <div className="max-w-[640px] border-t border-rowline py-1">
            <More title={t("manage.keys")} open={row.missing.length > 0 || Object.keys(errors).length > 0}>
              <p className="mb-2 text-text2">{t("manage.shared")}</p>
              {values}
            </More>
          </div>
        ) : (
          values
        ))}
    </Panel>
  );
}

// What can be done with a source: what it is, what happens, its button.
function Choice({ name, text, children }: { name: string; text: string; children: React.ReactNode }) {
  return (
    <div className="flex items-start justify-between gap-4 border-t border-rowline py-3 mob:flex-col mob:gap-2">
      <div className="min-w-0">
        <dt className="font-medium text-strong">{name}</dt>
        <dd className="text-text2">{text}</dd>
      </div>
      <dd className="shrink-0">{children}</dd>
    </div>
  );
}

// The private key of the Enable Banking application is a file: it is sent, never shown.
function KeyFile({ missing, onChanged }: { missing: boolean; onChanged: () => Promise<void> }) {
  const { t, lang, call } = useSettings();
  const [choosing, setChoosing] = useState(false);
  const [file, setFile] = useState<File | null>(null);
  const [wrong, setWrong] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<Note | null>(null);

  async function send() {
    if (busy) return;
    const bad = fileProblem(file, "key");
    setWrong(bad && t(bad, { limit: limitOf("key") / 1024 }));
    if (bad || !file) return;
    setBusy(true);
    const r = await call("/uploads/enablebanking-key", { method: "POST", file: { data: file, type: "application/x-pem-file" } });
    setBusy(false);
    if (!r.ok) return setWrong(problemText(r.body, lang));
    setFile(null);
    setChoosing(false);
    setNote({ tone: "ok", text: t("key.saved") });
    await onChanged();
  }

  return (
    <div className="border-b border-rowline pb-3" data-setting="key">
      {choosing ? (
        <div className="flex flex-col gap-2">
          <FileField
            file={file}
            label={t("key.label")}
            hint={t("key.hint")}
            accept=".pem,.key"
            error={wrong}
            autoFocus
            onFile={(f) => {
              setFile(f);
              setWrong(null);
            }}
          />
          <div className="flex flex-wrap gap-1.5">
            <Button variant="primary" onClick={send} aria-disabled={busy || undefined}>
              {t(busy ? "upload.working" : "upload.submit")}
            </Button>
            <Button
              disabled={busy}
              onClick={() => {
                setChoosing(false);
                setFile(null);
                setWrong(null);
              }}
            >
              {t("cancel")}
            </Button>
          </div>
        </div>
      ) : (
        <>
          <p className="text-[12px] text-text">{t("key.label")}</p>
          <div className="flex flex-wrap items-center gap-1.5">
            <p className="mr-2 text-strong">{t(missing ? "key.not_set" : "key.set")}</p>
            <Button
              aria-label={`${t(missing ? "field.enter" : "field.replace")}: ${t("key.label")}`}
              onClick={() => {
                setNote(null);
                setChoosing(true);
              }}
            >
              {t(missing ? "field.enter" : "field.replace")}
            </Button>
          </div>
        </>
      )}
      <Outcome note={note} />
    </div>
  );
}
