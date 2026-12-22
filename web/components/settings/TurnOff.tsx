"use client";

import { useState } from "react";
import { problemText } from "@/lib/connectors";
import { Button } from "./Fields";
import { Outcome, Panel } from "./Panel";
import { useSettings } from "./SettingsShell";

// Asks before turning a source off, and says what is kept.
export default function TurnOff({ name, path, onDone, onCancel }: { name: string; path: string; onDone: () => Promise<void>; onCancel: () => void }) {
  const { t, lang, call } = useSettings();
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  async function confirm() {
    if (busy) return;
    setBusy(true);
    setProblem(null);
    const r = await call(path, { method: "POST", body: { enabled: false } });
    if (r.ok) return onDone();
    setBusy(false);
    setProblem(problemText(r.body, lang));
  }

  return (
    <Panel title={t("off.title", { name })}>
      <p className="max-w-[62ch]">{t("off.body")}</p>
      <Outcome note={problem ? { tone: "bad", text: problem } : null} />
      <div className="mt-3 flex flex-wrap gap-1.5">
        <Button variant="primary" onClick={confirm} aria-disabled={busy || undefined}>
          {t(busy ? "off.working" : "action.turn_off")}
        </Button>
        <Button onClick={onCancel} disabled={busy}>
          {t("cancel")}
        </Button>
      </div>
    </Panel>
  );
}
