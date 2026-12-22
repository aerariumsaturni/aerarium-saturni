"use client";

import { useState } from "react";
import type { ConnectorRow } from "@/lib/control";
import { leftOutText, problemText } from "@/lib/connectors";
import { Button } from "./Fields";
import { Outcome } from "./Panel";
import { useSettings } from "./SettingsShell";

// The accounts a bank's access no longer covers. Whether they were closed is for the user to say:
// one at a time, or all of them.
export default function LeftOut({ row, onDone }: { row: ConnectorRow; onDone: () => Promise<void> }) {
  const { t, lang, call } = useSettings();
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  async function close(accounts: number[]) {
    if (busy) return;
    setBusy(true);
    setProblem(null);
    const r = await call(`/connectors/${encodeURIComponent(row.id)}/closed`, { method: "POST", body: { accounts } });
    if (r.ok) await onDone();
    else setProblem(problemText(r.body, lang));
    setBusy(false);
  }

  return (
    <div className="mt-2.5 max-w-[520px]">
      <ul aria-label={t("left.title")} className="border-b border-rowline">
        {row.left_out.map((account) => {
          const text = leftOutText(account, lang);
          return (
            <li key={account.id} className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1.5 border-t border-rowline py-2">
              <span className="text-text">{text}</span>
              <Button data-action="close-account" aria-label={`${t("left.close")}: ${text}`} aria-disabled={busy || undefined} onClick={() => close([account.id])}>
                {t("left.close")}
              </Button>
            </li>
          );
        })}
      </ul>
      {row.left_out.length > 1 && (
        <Button data-action="close-accounts" variant="primary" className="mt-2.5" aria-disabled={busy || undefined} onClick={() => close(row.left_out.map((a) => a.id))}>
          {t("left.close_all")}
        </Button>
      )}
      <Outcome note={problem ? { tone: "bad", text: problem } : null} />
    </div>
  );
}
