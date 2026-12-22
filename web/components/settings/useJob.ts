"use client";

import { useCallback, useState } from "react";
import { problemText, type Note } from "@/lib/connectors";
import { useSettings } from "./SettingsShell";
import { useRequests } from "./useRequests";

// Asks for a job of the scheduler and follows it to its end. One at a time: `running` is true from
// the answer of the page to the end of the request, and the button of the job waits for it.
export function useJob(words: (status: string, detail: string | null) => Note, onEnd?: () => void) {
  const { call, lang } = useSettings();
  const [asking, setAsking] = useState(false);
  const [id, setId] = useState<number | null>(null);
  const [note, setNote] = useState<Note | null>(null);

  useRequests(id === null ? [] : [id], (_done, end) => {
    setId(null);
    setNote(words(end.status, end.detail));
    onEnd?.();
  });

  const ask = useCallback(
    async (path: string, init: { body?: unknown; file?: { data: Blob; type: string } } = {}) => {
      setAsking(true);
      setNote(null);
      const r = await call(path, { method: "POST", body: init.file ? undefined : (init.body ?? {}), file: init.file });
      setAsking(false);
      if (r.ok && typeof r.body?.request_id === "number") setId(r.body.request_id);
      else if (r.status !== 401) setNote({ tone: "bad", text: problemText(r.body, lang) });
      return r.ok;
    },
    [call, lang],
  );

  return { ask, running: asking || id !== null, asking, note, setNote };
}
