"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { problemText, type Note } from "@/lib/connectors";
import { jobNote, migrateNote, STATEMENT_LIMIT, STATEMENT_TYPE, statementProblem, type StatementProvider } from "@/lib/jobs";
import { Button, FileField } from "./Fields";
import { Block, Failed, Line, Page } from "./Page";
import { More, Outcome } from "./Panel";
import { useSettings } from "./SettingsShell";
import { useJob } from "./useJob";

interface Check {
  id: string;
  status: "pass" | "warn" | "fail";
  title: string;
  fix: string;
  technical: string;
}
interface Checkup {
  version: string;
  checks: Check[];
  pending: string[] | null; // null: not known
}

const TONE = { pass: "text-pos-text", warn: "text-attn-text", fail: "text-neg-text" } as const;

export default function Status() {
  const { t, call, lang } = useSettings();
  const [data, setData] = useState<Checkup | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [reading, setReading] = useState(false);
  const [updating, setUpdating] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [updated, setUpdated] = useState<Note | null>(null);

  const read = useCallback(async () => {
    setReading(true);
    const r = await call("/status");
    setReading(false);
    if (r.ok && Array.isArray(r.body?.checks)) {
      setData(r.body);
      setProblem(null);
    } else if (r.status !== 401) {
      setProblem(problemText(r.body, lang));
    }
  }, [call, lang]);
  useEffect(() => void read(), [read]);

  async function update() {
    setUpdating(true);
    setUpdated(null);
    setConfirming(false);
    const r = await call("/jobs/migrate", { method: "POST", body: {} });
    setUpdating(false);
    setUpdated(r.ok ? migrateNote(r.body?.applied, lang) : { tone: "bad", text: problemText(r.body, lang) });
    await read();
  }

  const waiting = data?.pending ?? [];
  const worst = data?.checks.some((c) => c.status === "fail") ? "fail" : data?.checks.some((c) => c.status === "warn") ? "warn" : "pass";

  return (
    <Page id="status-title" title={t("status.title")} intro={t("status.intro")}>
      <div className="flex flex-wrap items-center gap-3 pb-3">
        <Button data-action="check" onClick={() => !reading && void read()} aria-disabled={reading || undefined}>
          {t(reading ? "status.checking" : "status.check")}
        </Button>
        {data && <p className="text-text2">{t("status.version", { version: data.version })}</p>}
      </div>
      {problem && <Failed what={t("status.error")} text={problem} onRetry={read} />}
      {!data && !problem && <Line>{t("loading")}</Line>}
      {data && (
        <>
          <p role="status" className={"border-t border-rowline py-3 font-medium " + TONE[worst]} data-summary={worst}>
            {t(`status.summary.${worst}`)}
          </p>
          <ul aria-label={t("status.title")}>
            {data.checks.map((c) => (
              <li key={c.id} data-check={c.id} data-status={c.status} className="border-t border-rowline py-2.5">
                <div className="flex flex-wrap items-baseline justify-between gap-x-4">
                  <h3 className="text-[13px] font-medium text-strong">{c.title}</h3>
                  <span className={TONE[c.status]}>{t(`status.${c.status}`)}</span>
                </div>
                {c.fix && <p className="max-w-[62ch] text-text">{c.fix}</p>}
                {c.technical && c.status !== "pass" && (
                  <More title={t("technical")}>
                    <p className="break-words font-mono text-[12px] text-text2">{c.technical}</p>
                  </More>
                )}
              </li>
            ))}
          </ul>
          {waiting.length > 0 && (
            <Block title={t("status.update.title")} intro={tPending(t, waiting.length)}>
              <ul className="mb-2 font-mono text-[12px] text-text2">
                {waiting.map((name) => (
                  <li key={name}>{name}</li>
                ))}
              </ul>
              {!confirming ? (
                <Button data-action="update-database" variant="primary" aria-disabled={updating || undefined} onClick={() => !updating && setConfirming(true)}>
                  {t(updating ? "status.update.working" : "status.update.button")}
                </Button>
              ) : (
                <div role="group" aria-label={t("status.update.button")} className="border-l-2 border-accent pl-3">
                  <p className="mb-2 max-w-[62ch]">{t("status.update.confirm")}</p>
                  <div className="flex flex-wrap gap-1.5">
                    <Button autoFocus data-action="update-database-confirm" variant="primary" onClick={() => void update()}>
                      {t("status.update.button")}
                    </Button>
                    <Button onClick={() => setConfirming(false)}>{t("cancel")}</Button>
                  </div>
                </div>
              )}
            </Block>
          )}
          {data.pending === null && (
            <p className="border-t border-rowline py-3 text-text2">{t("status.update.unknown")}</p>
          )}
          <Outcome note={updated} />
        </>
      )}
      <Block title={t("status.import.title")} intro={t("status.import.intro")}>
        <ImportStatement provider="revolutcsv" />
        <ImportStatement provider="buddybankpdf" />
      </Block>
    </Page>
  );
}

function tPending(t: (key: string, params?: Record<string, string | number>) => string, count: number): string {
  return t(count === 1 ? "status.update.waiting_one" : "status.update.waiting", { count });
}

// One old statement file: sent, then imported by the scheduler when no other job is running.
function ImportStatement({ provider }: { provider: StatementProvider }) {
  const { t, lang } = useSettings();
  const form = useRef<HTMLFormElement>(null);
  const [file, setFile] = useState<File | null>(null);
  const [wrong, setWrong] = useState<string | null>(null);
  const job = useJob((status, detail) => jobNote("status.import", status, detail, lang), () => {
    setFile(null);
    form.current?.reset();
  });
  const check = (f: File | null) => {
    const bad = f ? statementProblem(f, provider) : null;
    setWrong(bad && t(bad, { limit: STATEMENT_LIMIT / 1024 }));
  };

  async function send(e: React.FormEvent) {
    e.preventDefault();
    if (job.running) return;
    const bad = statementProblem(file, provider);
    setWrong(bad && t(bad, { limit: STATEMENT_LIMIT / 1024 }));
    if (bad || !file) return;
    await job.ask(`/uploads/statement/${provider}`, { file: { data: file, type: STATEMENT_TYPE[provider].mime } });
  }

  return (
    <form ref={form} onSubmit={send} noValidate data-import={provider} className="mb-4 flex max-w-[460px] flex-col gap-3 last:mb-0">
      <FileField
        file={file}
        label={t(`status.import.${provider}`)}
        hint={t(`status.import.${provider}.hint`, { limit: STATEMENT_LIMIT / 1024 / 1024 })}
        accept={provider === "revolutcsv" ? ".csv,text/csv" : ".pdf,application/pdf"}
        error={wrong}
        onFile={(f) => {
          setFile(f);
          job.setNote(null);
          check(f);
        }}
      />
      <div>
        <Button type="submit" variant="primary" aria-disabled={job.running || undefined}>
          {t(job.running ? "status.import.working" : "upload.submit")}
        </Button>
      </div>
      <p role="status" className="text-text2">
        {job.running && !job.asking ? t("status.import.waiting") : ""}
      </p>
      <Outcome note={job.running ? null : job.note} />
    </form>
  );
}
