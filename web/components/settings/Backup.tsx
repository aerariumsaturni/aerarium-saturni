"use client";

import { useCallback, useEffect, useState } from "react";
import { problemText } from "@/lib/connectors";
import { jobNote, restoreGuide, sizeText } from "@/lib/jobs";
import { whenText } from "@/lib/when";
import { Button, ButtonLink } from "./Fields";
import { Block, Failed, Page, SaveBar } from "./Page";
import { Outcome } from "./Panel";
import { SettingField } from "./SettingField";
import { useSettings } from "./SettingsShell";
import { useJob } from "./useJob";
import { useSettingsGroup } from "./useSettingsGroup";

interface Dump {
  name: string;
  database: string;
  size: number;
  at: string;
  encrypted: boolean;
}
interface Backups {
  dumps: Dump[];
  total: number;
  retention_days: number;
  encrypted: boolean | null; // of the newest copies; null: there is none yet
  last_run: { at: string | null; status: string } | null;
}

export default function Backup() {
  const { t, lang, call } = useSettings();
  const [data, setData] = useState<Backups | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [zone, setZone] = useState<string | null>(null);
  const [now, setNow] = useState(() => new Date());
  const read = useCallback(async () => {
    const r = await call("/backups");
    setNow(new Date());
    if (r.ok && Array.isArray(r.body?.dumps)) {
      setData(r.body);
      setProblem(null);
    } else if (r.status !== 401) {
      setProblem(problemText(r.body, lang));
    }
  }, [call, lang]);
  const group = useSettingsGroup("/settings?group=backup", read);
  useEffect(() => {
    void read();
    void call("/settings?group=core").then((r) => {
      const found = r.ok && Array.isArray(r.body) && r.body.find((s: { key: string }) => s.key === "APP_TIMEZONE");
      if (found?.value) setZone(found.value);
    });
  }, [read, call]);

  const job = useJob((status, detail) => jobNote("backup", status, detail, lang), () => void read());
  const { settings, edits, errors, busy, edit, change, changes, note } = group;
  const dirty = Object.keys(changes).length > 0;
  const last = data?.last_run;
  const lastWhen = whenText(last?.at, lang, zone, now);

  return (
    <Page id="backup-title" title={t("backup.title")} intro={t("backup.intro")}>
      <Block
        title={t("backup.now.title")}
        intro={t("backup.now.text")}
        aside={
          <Button data-action="backup" variant="primary" aria-disabled={job.running || undefined} onClick={() => !job.running && void job.ask("/jobs/backup")}>
            {t(job.running ? "backup.working" : "backup.now")}
          </Button>
        }
      >
        <p role="status" className="text-text2">
          {job.running ? t("backup.waiting") : ""}
        </p>
        <Outcome note={job.running ? null : job.note} />
        {data && (
          <p className={last?.status === "failed" ? "text-neg-text" : "text-text"}>
            {!last
              ? t("backup.last.never")
              : last.status === "failed"
                ? t("backup.last.failed", { when: lastWhen })
                : t("backup.last.ok", { when: lastWhen })}
          </p>
        )}
      </Block>
      <Block title={t("backup.list")} intro={data ? t(`backup.encrypted.${data.encrypted === null ? "unknown" : data.encrypted ? "yes" : "no"}`, { days: data.retention_days }) : undefined}>
        {problem && <Failed what={t("backup.error")} text={problem} onRetry={read} />}
        {!data && !problem && <p className="text-text2">{t("loading")}</p>}
        {data && data.dumps.length === 0 && <p className="text-text2">{t("backup.empty")}</p>}
        {data && data.dumps.length > 0 && (
          <>
            <ul aria-label={t("backup.list")}>
              {data.dumps.map((d) => (
                <li key={d.name} data-dump={d.name} className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-0.5 border-t border-rowline py-2 first:border-t-0">
                  <span className="min-w-0 break-all font-mono text-[12px] text-strong">{d.name}</span>
                  <span className="text-text2">
                    {whenText(d.at, lang, zone, now)} · {sizeText(d.size, lang)}
                    {d.encrypted ? ` · ${t("backup.encrypted.tag")}` : ""}
                  </span>
                </li>
              ))}
            </ul>
            {data.total > data.dumps.length && <p className="mt-1 text-text2">{t("backup.shown", { shown: data.dumps.length, total: data.total })}</p>}
          </>
        )}
      </Block>
      <Block title={t("backup.settings")}>
        <form
          method="post"
          noValidate
          className="max-w-[640px]"
          onSubmit={(e) => {
            e.preventDefault();
            if (dirty) void change({ set: changes }, t("saved"));
          }}
        >
          {(settings ?? [])
            .filter((s) => !s.env_only)
            .map((s) => (
              <SettingField
                key={s.key}
                setting={s}
                value={edits[s.key]}
                error={errors[s.key] ?? (edits[s.key] === undefined ? s.error : null)}
                busy={busy}
                onEdit={(value) => edit(s.key, value)}
                onRemove={() => change({ remove: [s.key] }, t("field.removed"))}
                onReset={() => change({ reset: [s.key] }, t("field.reset.done"))}
              />
            ))}
          {!settings && <p className="text-text2">{t("loading")}</p>}
          <SaveBar busy={busy} dirty={dirty} note={note} />
        </form>
      </Block>
      <Block title={t("backup.restore.title")} intro={t("backup.restore.text")}>
        <ButtonLink href={restoreGuide(lang)} target="_blank" rel="noopener noreferrer">
          {t("backup.restore.open")} <span className="sr-only">&nbsp;{t("new_tab")}</span>
        </ButtonLink>
      </Block>
    </Page>
  );
}
