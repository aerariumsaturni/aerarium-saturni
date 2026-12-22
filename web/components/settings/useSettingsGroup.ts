"use client";

import { useCallback, useEffect, useState } from "react";
import type { SettingItem } from "@/lib/control";
import { problemText, type Note } from "@/lib/connectors";
import { changesOf, emptied, type Change } from "@/lib/manage";
import { useSettings } from "./SettingsShell";

// The settings of a part of the application, read from `path` (GET /settings, saved with PUT on
// the same address), with what was typed and not saved yet. Every change goes through `change`:
// only what was saved is forgotten, what was typed and refused stays.
export function useSettingsGroup(path: string, after?: () => Promise<void> | void) {
  const { lang, call, t } = useSettings();
  const [settings, setSettings] = useState<SettingItem[] | null>(null);
  const [failed, setFailed] = useState<string | null>(null);
  const [edits, setEdits] = useState<Record<string, string>>({});
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<Note | null>(null);

  const load = useCallback(async () => {
    setFailed(null);
    const r = await call(path);
    if (r.ok && Array.isArray(r.body)) setSettings(r.body);
    else if (r.status !== 401) setFailed(problemText(r.body, lang));
  }, [call, path, lang]);
  useEffect(() => void load(), [load]);

  const change = useCallback(
    async (wanted: Change, done: string): Promise<boolean> => {
      if (busy) return false;
      setBusy(true);
      setNote(null);
      const body = emptied(settings ?? [], wanted);
      const r = await call(path, { method: "PUT", body });
      setBusy(false);
      const keys = [...Object.keys(body.set ?? {}), ...(body.remove ?? []), ...(body.reset ?? [])];
      if (!r.ok) {
        const fields: Record<string, string> = r.body?.fields ?? {};
        setErrors(fields);
        setNote({ tone: "bad", text: problemText(r.body, lang) });
        return false;
      }
      setErrors({});
      setEdits((all) => Object.fromEntries(Object.entries(all).filter(([key]) => !keys.includes(key))));
      if (Array.isArray(r.body)) setSettings(r.body);
      setNote({ tone: "ok", text: done });
      await after?.();
      return true;
    },
    [busy, call, path, lang, after, settings],
  );

  const edit = useCallback((key: string, value: string | undefined) => {
    setEdits(({ [key]: _, ...rest }) => (value === undefined ? rest : { ...rest, [key]: value }));
    setErrors(({ [key]: __, ...rest }) => rest);
    setNote(null);
  }, []);

  const byKey = (key: string) => settings?.find((s) => s.key === key);
  const changes = changesOf(settings ?? [], edits);
  const save = () => (Object.keys(changes).length ? change({ set: changes }, t("saved")) : Promise.resolve(true));

  return { settings, byKey, failed, edits, errors, busy, note, setNote, load, change, edit, changes, save };
}

export type SettingsGroup = ReturnType<typeof useSettingsGroup>;
