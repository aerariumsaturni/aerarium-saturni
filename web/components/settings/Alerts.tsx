"use client";

import { Fragment, useState } from "react";
import type { SettingItem } from "@/lib/control";
import { alertRows, CHANNELS, channelFields, channelList, isSetUp, withChannel, type Channel } from "@/lib/alerts";
import { testNote } from "@/lib/jobs";
import { isOn } from "@/lib/manage";
import { Button, CheckField } from "./Fields";
import { Block, Failed, Line, Page, SaveBar } from "./Page";
import { More, Outcome } from "./Panel";
import { SettingField } from "./SettingField";
import { useSettings } from "./SettingsShell";
import { useJob } from "./useJob";
import { useSettingsGroup, type SettingsGroup } from "./useSettingsGroup";

// Which alert goes where, how each channel is set up, and a test that tells what happened.
export default function Alerts() {
  const { t } = useSettings();
  const form = useSettingsGroup("/settings");
  const { settings, failed, load, changes, busy, note, save } = form;

  const rows = alertRows(settings ?? []);
  const monitor = (settings ?? []).filter((s) => s.group === "monitor" && !s.env_only);
  const dirty = Object.keys(changes).length > 0;

  return (
    <Page id="alerts-title" title={t("alerts.title")} intro={t("alerts.intro")}>
      {failed && <Failed what={t("alerts.error")} text={failed} onRetry={load} />}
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
          <Block title={t("alerts.types")} intro={t("alerts.types.intro")}>
            <ul>
              {rows.map((row) => (
                <AlertType key={row.type} form={form} row={row} settings={settings} />
              ))}
            </ul>
          </Block>
          {CHANNELS.map((channel) => (
            <ChannelBlock key={channel} channel={channel} form={form} dirty={dirty} />
          ))}
          {monitor.length > 0 && (
            <div className="border-t border-rowline py-3">
              <More title={t("alerts.checks")}>
                <p className="mb-1 text-text2">{t("alerts.checks.intro")}</p>
                {monitor.map((s) => (
                  <Field key={s.key} form={form} setting={s} />
                ))}
              </More>
            </div>
          )}
          <SaveBar busy={busy} dirty={dirty} note={note} />
        </form>
      )}
    </Page>
  );
}

function Field({ form, setting: s }: { form: SettingsGroup; setting: SettingItem }) {
  const { edits, errors, busy, edit, change } = form;
  const { t } = useSettings();
  return (
    <SettingField
      setting={s}
      value={edits[s.key]}
      error={errors[s.key] ?? (edits[s.key] === undefined ? s.error : null)}
      busy={busy}
      onEdit={(value) => edit(s.key, value)}
      onRemove={() => change({ remove: [s.key] }, t("field.removed"))}
      onReset={() => change({ reset: [s.key] }, t("field.reset.done"))}
    />
  );
}

// One alert: on or off, and the channels it is sent to.
function AlertType({ form, row, settings }: { form: SettingsGroup; row: ReturnType<typeof alertRows>[number]; settings: SettingItem[] }) {
  const { t } = useSettings();
  const { edits, errors, edit } = form;
  const on = isOn(edits[row.enabled.key] ?? row.enabled.value);
  const channelsValue = row.channels ? (edits[row.channels.key] ?? row.channels.value ?? "") : "";
  const chosen = channelList(channelsValue);
  const unready = chosen.filter((c) => !isSetUp(settings, c));
  return (
    <li className="border-t border-rowline py-2.5 first:border-t-0" data-alert={row.type.toLowerCase()}>
      <CheckField
        name={row.enabled.key}
        label={row.enabled.label}
        hint={row.enabled.help}
        error={errors[row.enabled.key] ?? null}
        checked={on}
        onChange={(e) => edit(row.enabled.key, e.target.checked ? "true" : "false")}
      />
      {row.channels && on && (
        <fieldset className="mt-1 ml-[30px] min-w-0">
          <legend className="text-[12px] text-text2">{t("alerts.send_to")}</legend>
          <div className="flex flex-wrap gap-x-5">
            {CHANNELS.map((channel) => (
              <CheckField
                key={channel}
                name={`${row.channels!.key}:${channel}`}
                label={t(`alerts.channel.${channel}`)}
                checked={chosen.includes(channel)}
                onChange={(e) => edit(row.channels!.key, withChannel(channelsValue, channel, e.target.checked))}
              />
            ))}
          </div>
          {errors[row.channels.key] && (
            <p role="alert" className="text-[12px] text-neg-text">
              {errors[row.channels.key]}
            </p>
          )}
          {chosen.length === 0 && <p className="text-[12px] text-attn-text">{t("alerts.no_channel")}</p>}
          {unready.length > 0 && (
            <p className="text-[12px] text-attn-text">
              {unready.map((c) => t(`alerts.channel.${c}`)).join(", ")}: {t("alerts.not_set_up")}
            </p>
          )}
        </fieldset>
      )}
    </li>
  );
}

// The fields of a channel, and the button that sends one message through it.
function ChannelBlock({ channel, form, dirty }: { channel: Channel; form: SettingsGroup; dirty: boolean }) {
  const { t, lang } = useSettings();
  const fields = channelFields(form.settings ?? [], channel);
  const [sentOnce, setSentOnce] = useState(false);
  const job = useJob((status, detail) => testNote(status, detail, lang));
  const unsaved = fields.some((s) => form.edits[s.key] !== undefined);
  const blocked = job.running || unsaved || dirty;
  const hintId = `test-hint-${channel}`;
  return (
    <Block title={t(`alerts.channel.${channel}`)} intro={t(`alerts.channel.${channel}.intro`)}>
      <div className="max-w-[640px]">
        {fields.map((s) => (
          <Fragment key={s.key}>
            <Field form={form} setting={s} />
          </Fragment>
        ))}
      </div>
      <div className="mt-2 flex flex-wrap items-center gap-3">
        <Button
          data-action={`test-${channel}`}
          aria-disabled={blocked || undefined}
          aria-describedby={blocked && !job.running ? hintId : undefined}
          onClick={() => {
            if (blocked) return;
            setSentOnce(true);
            void job.ask("/jobs/notify-test", { body: { channel } });
          }}
        >
          {t(job.running ? "alerts.test.sending" : "alerts.test")}
        </Button>
        {blocked && !job.running && (
          <p id={hintId} className="text-[12px] text-text2">
            {t("alerts.test.save_first")}
          </p>
        )}
      </div>
      <p role="status" className="mt-1 text-text2">
        {job.running ? t("alerts.test.waiting") : ""}
      </p>
      {sentOnce && <Outcome note={job.running ? null : job.note} />}
    </Block>
  );
}
