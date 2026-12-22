"use client";

import { useEffect, useState } from "react";
import type { Missing, SettingItem } from "@/lib/control";
import { ownCallback } from "@/lib/approval";
import { fileProblem, limitOf, problemText } from "@/lib/connectors";
import { Button, FileField, TextField } from "./Fields";
import { ControlPanelLink, CopyLine, More } from "./Panel";
import { useSettings } from "./SettingsShell";

const GROUP = "/settings?group=provider%3Aenablebanking";

// Asked once, before the first bank: what Enable Banking is, where to get the id and the key of
// one's own application, and where to put them.
export default function EnableBankingKeys({ missing, onReady }: { missing: Missing[]; onReady: () => Promise<void> }) {
  const { t, lang, call } = useSettings();
  const [address, setAddress] = useState<string | null>(null);
  const [own, setOwn] = useState<string | null>(null); // the page the bank can send the browser back to
  const [values, setValues] = useState<Record<string, string>>({});
  const [file, setFile] = useState<File | null>(null);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [saved, setSaved] = useState<string[]>([]); // not asked again if the other one was refused
  const [busy, setBusy] = useState(false);
  const open = missing.filter((m) => !saved.includes(m.key));

  useEffect(() => {
    const read = async (path: string, key: string) => {
      const r = await call(path);
      return (r.ok && Array.isArray(r.body) && (r.body as SettingItem[]).find((s) => s.key === key)?.value) || null;
    };
    void read(GROUP, "ENABLEBANKING_REDIRECT_URL").then(setAddress);
    void read("/settings?group=core", "APP_BASE_URL").then((base) => setOwn(ownCallback(base)));
  }, [call]);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (busy) return;
    const wrong: Record<string, string> = {};
    for (const m of open) {
      const bad = m.upload ? fileProblem(file, "key") : values[m.key]?.trim() ? null : "keys.required";
      if (bad) wrong[m.key] = t(bad, { limit: limitOf("key") / 1024 });
    }
    setErrors(wrong);
    if (Object.keys(wrong).length) return;

    setBusy(true);
    const done = [...saved];
    const fields = open.filter((m) => !m.upload);
    if (fields.length) {
      const set = Object.fromEntries(fields.map((m) => [m.key, values[m.key].trim()]));
      const r = await call(GROUP, { method: "PUT", body: { set } });
      if (r.ok) done.push(...fields.map((m) => m.key));
      else for (const m of fields) wrong[m.key] = r.body?.fields?.[m.key] ?? problemText(r.body, lang);
    }
    const key = open.find((m) => m.upload);
    if (key && file) {
      const r = await call("/uploads/enablebanking-key", { method: "POST", file: { data: file, type: "application/x-pem-file" } });
      if (r.ok) done.push(key.key);
      else wrong[key.key] = problemText(r.body, lang);
    }
    setBusy(false);
    setSaved(done);
    setErrors(wrong);
    if (missing.every((m) => done.includes(m.key))) {
      setValues({});
      setFile(null);
      await onReady();
    }
  }

  const step = "border-t border-rowline py-3";
  return (
    <form method="post" onSubmit={submit} noValidate className="max-w-[640px]">
      <p className="mb-3">{t("keys.intro")}</p>
      <ol className="list-decimal pl-5 marker:text-text2">
        <li className={step}>
          <p className="mb-2">{t("keys.step1")}</p>
          <ControlPanelLink />
        </li>
        {(own || address) && (
          <li className={step}>
            <p className="mb-2">{t("keys.step2")}</p>
            <CopyLine value={(own ?? address) as string} />
            {own && <p className="mt-2 text-text2">{t("register.automatic")}</p>}
            {own && address && address !== own && (
              <More title={t("register.other")}>
                <p className="mb-2">{t("register.other.body")}</p>
                <CopyLine value={address} />
              </More>
            )}
          </li>
        )}
        <li className={step}>{t("keys.step3")}</li>
        <li className={step}>
          <p className="mb-3">{t("keys.step4")}</p>
          <div className="flex flex-col gap-3.5">
            {open.map((m) =>
              m.upload ? (
                <FileField
                  file={file}
                  key={m.key}
                  label={t("key.label")}
                  hint={t("key.hint")}
                  accept=".pem,.key"
                  error={errors[m.key]}
                  onFile={(f) => {
                    setFile(f);
                    setErrors(({ [m.key]: _, ...rest }) => rest);
                  }}
                />
              ) : (
                <TextField
                  key={m.key}
                  name={m.key}
                  label={m.label}
                  hint={m.help}
                  error={errors[m.key]}
                  value={values[m.key] ?? ""}
                  onChange={(e) => {
                    setValues((v) => ({ ...v, [m.key]: e.target.value }));
                    setErrors(({ [m.key]: _, ...rest }) => rest);
                  }}
                  autoComplete="off"
                  spellCheck={false}
                />
              ),
            )}
          </div>
        </li>
      </ol>
      <Button type="submit" variant="primary" aria-disabled={busy || undefined}>
        {t(busy ? "saving" : "keys.submit")}
      </Button>
    </form>
  );
}
