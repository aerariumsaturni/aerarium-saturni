"use client";

import { useRef, useState } from "react";
import { fileProblem, limitOf, problemText, uploadText, type Note } from "@/lib/connectors";
import { Button, FileField } from "./Fields";
import { Outcome, Panel } from "./Panel";
import { useSettings } from "./SettingsShell";

// A statement exported by hand. What can be told from the file itself is told before sending it.
export default function UploadStatement({ name, onChanged, onClose }: { name: string; onChanged: () => Promise<void>; onClose: () => void }) {
  const { t, lang, call } = useSettings();
  const form = useRef<HTMLFormElement>(null);
  const [file, setFile] = useState<File | null>(null);
  const [wrong, setWrong] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<Note | null>(null);
  const short = name.replace(/\s*\(.*\)$/, ""); // "Alpian (CSV statement upload)" -> "Alpian"

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (busy) return;
    setNote(null);
    const bad = fileProblem(file, "statement");
    setWrong(bad && t(bad, { limit: limitOf("statement") / 1024 }));
    if (bad || !file) return;
    setBusy(true);
    const r = await call("/uploads/alpian", { method: "POST", file: { data: file, type: "text/csv" } });
    setBusy(false);
    if (r.ok) {
      setNote({ tone: "ok", text: uploadText(r.body, lang) });
      setFile(null);
      form.current?.reset();
    } else {
      setNote({ tone: "bad", text: problemText(r.body, lang) });
    }
    await onChanged();
  }

  return (
    <Panel title={t("upload.title")} onClose={onClose}>
      <p className="mb-3 max-w-[62ch]">{t("upload.body", { name: short })}</p>
      <form ref={form} onSubmit={submit} noValidate className="flex max-w-[460px] flex-col gap-3">
        <FileField
          file={file}
          label={t("file.label")}
          accept=".csv,text/csv"
          error={wrong}
          onFile={(f) => {
            setFile(f);
            setNote(null);
            const bad = f && fileProblem(f, "statement");
            setWrong(bad ? t(bad, { limit: limitOf("statement") / 1024 }) : null);
          }}
        />
        <div>
          <Button type="submit" variant="primary" aria-disabled={busy || undefined}>
            {t(busy ? "upload.working" : "upload.submit")}
          </Button>
        </div>
      </form>
      <Outcome note={note} />
    </Panel>
  );
}
