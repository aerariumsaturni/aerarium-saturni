"use client";

import { useEffect, useRef } from "react";
import { isRunning, pollDelay } from "@/lib/connectors";
import { useSettings } from "./SettingsShell";

export interface Finished {
  status: string;
  detail: string | null;
}

// Follows the updates that are running: asks for each every few seconds, not while the tab is
// hidden, and at once when it is visible again. `onDone` is called once for each.
export function useRequests(ids: number[], onDone: (id: number, end: Finished) => void) {
  const { call } = useSettings();
  const done = useRef(onDone);
  useEffect(() => {
    done.current = onDone;
  });
  const since = useRef(new Map<number, number>());
  const key = [...new Set(ids)].sort((a, b) => a - b).join(",");

  useEffect(() => {
    if (!key) return;
    let stopped = false;
    let asking = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const open = new Set(key.split(",").map(Number));
    for (const id of open) if (!since.current.has(id)) since.current.set(id, Date.now());

    const plan = () => {
      clearTimeout(timer);
      if (stopped || document.hidden || open.size === 0) return;
      const newest = Math.max(...[...open].map((id) => since.current.get(id) ?? 0));
      timer = setTimeout(ask, pollDelay(Date.now() - newest));
    };
    const ask = async () => {
      if (asking) return;
      asking = true;
      for (const id of [...open]) {
        const r = await call(`/requests/${id}`);
        if (stopped) return;
        // Not found: nothing to wait for any more. Any other failure: ask again later.
        const ended = r.ok ? !isRunning(r.body?.status) : r.status === 404;
        if (!ended) continue;
        open.delete(id);
        since.current.delete(id);
        done.current(id, { status: r.ok ? String(r.body.status) : "failed", detail: r.ok ? (r.body.detail ?? null) : null });
      }
      asking = false;
      plan();
    };
    const visible = () => (document.hidden ? clearTimeout(timer) : void ask());

    plan();
    document.addEventListener("visibilitychange", visible);
    return () => {
      stopped = true;
      clearTimeout(timer);
      document.removeEventListener("visibilitychange", visible);
    };
  }, [key, call]);
}
