"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { problemText } from "@/lib/connectors";
import { buildCron, describe, parseCron, WEEK, dayName, type Plan } from "@/lib/schedule";
import { whenText } from "@/lib/when";
import { Button, CheckField, SelectField, TextField } from "./Fields";
import { Block, Failed, Line, Page, SaveBar } from "./Page";
import { More } from "./Panel";
import { SettingField } from "./SettingField";
import { useSettings } from "./SettingsShell";
import { useSettingsGroup } from "./useSettingsGroup";

// A job of GET /schedule. `cron` is what is in force; "" is a job that is off.
interface Job {
  id: string;
  setting: string;
  label: string;
  help: string;
  cron: string;
  enabled: boolean;
  invalid: boolean;
  default: string;
  source: string;
  next_run: string | null;
  last_run: string | null;
  last_status: string | null;
  last_known: boolean;
}

// What the user is choosing for one job: on or off, and when.
interface Draft {
  enabled: boolean;
  plan: Plan;
}

const draftOf = (job: Job): Draft => ({
  enabled: job.enabled,
  plan: parseCron(job.cron || job.default),
});

// The text to save for a draft: "" for off, null while the choice is not complete.
const cronOf = (d: Draft): string | null => (d.enabled ? buildCron(d.plan) : "");

export default function Schedule() {
  const { t, lang, call } = useSettings();
  const [data, setData] = useState<{ timezone: string; jobs: Job[] } | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [drafts, setDrafts] = useState<Record<string, Draft>>({});
  const [now, setNow] = useState(() => new Date());
  const group = useSettingsGroup("/settings?group=scheduler");
  const { settings, change, busy, note, setNote, errors } = group;

  const read = useCallback(async () => {
    const r = await call("/schedule");
    setNow(new Date());
    if (r.ok && Array.isArray(r.body?.jobs)) {
      setData(r.body);
      setProblem(null);
      setDrafts({});
    } else if (r.status !== 401) {
      setProblem(problemText(r.body, lang));
    }
  }, [call, lang]);
  useEffect(() => void read(), [read]);

  const jobs = data?.jobs ?? [];
  const draft = (job: Job): Draft => drafts[job.id] ?? draftOf(job);
  const set = (job: Job, next: Draft) => {
    setNote(null);
    setDrafts((all) => ({ ...all, [job.id]: next }));
  };

  // What would be saved: only the jobs whose text differs from what is in force.
  const pending = useMemo(() => {
    const out: Record<string, string> = {};
    let incomplete = false;
    for (const job of jobs) {
      if (!drafts[job.id]) continue;
      const cron = cronOf(drafts[job.id]);
      if (cron === null) incomplete = true;
      else if (cron !== job.cron) out[job.setting] = cron;
    }
    return { changes: out, incomplete };
  }, [drafts, jobs]);
  const merged = { ...pending.changes, ...group.changes };
  const dirty = Object.keys(merged).length > 0;
  const other = (settings ?? []).filter((s) => !s.key.startsWith("SCHEDULE_") && !s.env_only);

  async function save() {
    if (pending.incomplete || !dirty) return;
    if (await change({ set: merged }, t("schedule.saved"))) await read();
  }

  async function backToStandard(job: Job) {
    if (await change({ reset: [job.setting] }, t("schedule.reset.done"))) await read();
  }

  return (
    <Page id="schedule-title" title={t("schedule.title")} intro={t("schedule.intro")}>
      {problem && <Failed what={t("schedule.error")} text={problem} onRetry={read} />}
      {!data && !problem && <Line>{t("loading")}</Line>}
      {data && (
        <form
          method="post"
          noValidate
          onSubmit={(e) => {
            e.preventDefault();
            void save();
          }}
        >
          <ul>
            {jobs.map((job) => (
              <JobRow
                key={job.id}
                job={job}
                draft={draft(job)}
                zone={data.timezone}
                now={now}
                error={errors[job.setting] ?? null}
                changed={drafts[job.id] !== undefined && cronOf(drafts[job.id]) !== job.cron}
                onChange={(next) => set(job, next)}
                onReset={() => void backToStandard(job)}
                busy={busy}
              />
            ))}
          </ul>
          <p className="border-t border-rowline pt-2.5 text-text2">{t("schedule.zone", { zone: data.timezone })}</p>
          {other.length > 0 && (
            <div className="border-t border-rowline py-3">
              <More title={t("schedule.more")}>
                <div className="max-w-[640px]">
                  {other.map((s) => (
                    <SettingField
                      key={s.key}
                      setting={s}
                      value={group.edits[s.key]}
                      error={errors[s.key] ?? (group.edits[s.key] === undefined ? s.error : null)}
                      busy={busy}
                      onEdit={(value) => group.edit(s.key, value)}
                      onRemove={() => group.change({ remove: [s.key] }, t("field.removed"))}
                      onReset={() => group.change({ reset: [s.key] }, t("field.reset.done"))}
                    />
                  ))}
                </div>
              </More>
            </div>
          )}
          <SaveBar busy={busy} dirty={dirty && !pending.incomplete} note={note} />
          {pending.incomplete && <p className="text-[12px] text-attn-text">{t("schedule.incomplete")}</p>}
        </form>
      )}
    </Page>
  );
}

function JobRow({
  job,
  draft,
  zone,
  now,
  error,
  changed,
  onChange,
  onReset,
  busy,
}: {
  job: Job;
  draft: Draft;
  zone: string;
  now: Date;
  error: string | null;
  changed: boolean;
  onChange: (next: Draft) => void;
  onReset: () => void;
  busy: boolean;
}) {
  const { t, lang } = useSettings();
  const { plan } = draft;
  const next = whenText(job.next_run, lang, zone, now);
  const last = whenText(job.last_run, lang, zone, now);

  const kind = (value: string): Plan => {
    const time = plan.kind === "custom" ? "07:00" : plan.time;
    if (value === "weekly") return { kind: "weekly", time, days: [1] };
    if (value === "monthly") return { kind: "monthly", time, day: 1 };
    if (value === "custom") return { kind: "custom", cron: buildCron(plan) ?? job.default };
    return { kind: "daily", time };
  };

  return (
    <li data-job={job.id} className="border-t border-rowline py-3.5 first:border-t-0">
      <CheckField
        name={`on-${job.id}`}
        label={job.label}
        hint={job.help}
        error={error}
        checked={draft.enabled}
        onChange={(e) => onChange({ ...draft, enabled: e.target.checked })}
      />
      <div className="ml-[30px] mob:ml-0">
        {draft.enabled && (
          <div className="mt-1 flex flex-wrap items-start gap-x-4 gap-y-1">
            <div className="w-[170px] mob:w-full">
              <SelectField label={t("schedule.repeat")} value={plan.kind} onChange={(e) => onChange({ ...draft, plan: kind(e.target.value) })}>
                <option value="daily">{t("schedule.kind.daily")}</option>
                <option value="weekly">{t("schedule.kind.weekly")}</option>
                <option value="monthly">{t("schedule.kind.monthly")}</option>
                <option value="custom">{t("schedule.kind.custom")}</option>
              </SelectField>
            </div>
            {plan.kind !== "custom" && (
              <div className="w-[130px] mob:w-full">
                <TextField
                  type="time"
                  label={t("schedule.time")}
                  value={plan.time}
                  onChange={(e) => onChange({ ...draft, plan: { ...plan, time: e.target.value } })}
                />
              </div>
            )}
            {plan.kind === "monthly" && (
              <div className="w-[130px] mob:w-full">
                <TextField
                  type="number"
                  inputMode="numeric"
                  min={1}
                  max={28}
                  label={t("schedule.day")}
                  hint={t("schedule.day.hint")}
                  value={String(plan.day)}
                  onChange={(e) => onChange({ ...draft, plan: { ...plan, day: Number(e.target.value) } })}
                />
              </div>
            )}
            {plan.kind === "custom" && (
              <div className="min-w-[220px] flex-1 mob:w-full">
                <TextField
                  label={t("schedule.cron")}
                  hint={t("schedule.cron.hint")}
                  value={plan.cron}
                  autoComplete="off"
                  spellCheck={false}
                  onChange={(e) => onChange({ ...draft, plan: { kind: "custom", cron: e.target.value } })}
                />
              </div>
            )}
          </div>
        )}
        {draft.enabled && plan.kind === "weekly" && (
          <fieldset className="mt-1 min-w-0">
            <legend className="text-[12px] text-text2">{t("schedule.days")}</legend>
            <div className="flex flex-wrap gap-x-4">
              {WEEK.map((d) => (
                <CheckField
                  key={d}
                  name={`${job.id}-day-${d}`}
                  label={dayName(d, lang)}
                  checked={plan.days.includes(d)}
                  onChange={(e) =>
                    onChange({ ...draft, plan: { ...plan, days: e.target.checked ? [...plan.days, d] : plan.days.filter((x) => x !== d) } })
                  }
                />
              ))}
            </div>
          </fieldset>
        )}
        <p className="mt-1 text-text">
          {!draft.enabled
            ? t("schedule.off")
            : changed
              ? t("schedule.after_save", { plan: describe(plan, lang) })
              : job.invalid
                ? t("schedule.invalid")
                : `${describe(parseCron(job.cron), lang)}${next ? `. ${t("schedule.next", { when: next })}` : ""}`}
        </p>
        {!changed && job.last_known && (
          <p className="text-text2">
            {last
              ? t(job.last_status === "failed" ? "schedule.last.failed" : job.last_status === "running" ? "schedule.last.running" : "schedule.last.ok", { when: last })
              : t("schedule.last.never")}
          </p>
        )}
        {job.source === "page" && (
          <p className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-[12px] text-text2">
            {t("field.from_page")}
            <Button onClick={onReset} disabled={busy}>
              {t("schedule.reset")}
            </Button>
          </p>
        )}
      </div>
    </li>
  );
}
