"use client";

import { Button } from "./Fields";
import { Outcome } from "./Panel";
import { useSettings } from "./SettingsShell";
import type { Note } from "@/lib/connectors";

// The frame every settings page shares with the connectors page: a title and one sentence, then
// blocks separated by a line, no cards. The wrapper sets the size of the text of the area.
export function Page({ id, title, intro, children }: { id: string; title: string; intro: string; children: React.ReactNode }) {
  return (
    <section aria-labelledby={id} className="font-sans text-[13px] text-text [&_button]:text-[13px] [&_button]:tracking-normal">
      <div className="pb-3.5 mob:pt-1">
        <h2 id={id} tabIndex={-1} className="text-[18px] font-medium leading-snug text-strong focus:outline-none">
          {title}
        </h2>
        <p className="max-w-[62ch] text-text2">{intro}</p>
      </div>
      {children}
    </section>
  );
}

// A part of a page. `title` is its heading; `aside` sits at the right of it (a button).
export function Block({ title, intro, aside, children }: { title: string; intro?: string; aside?: React.ReactNode; children: React.ReactNode }) {
  return (
    <div className="border-t border-rowline py-4">
      <div className="mb-2 flex items-start justify-between gap-3 mob:flex-col mob:gap-2">
        <div className="min-w-0">
          <h3 className="text-[14px] font-medium text-strong">{title}</h3>
          {intro && <p className="max-w-[62ch] text-text2">{intro}</p>}
        </div>
        {aside && <div className="shrink-0">{aside}</div>}
      </div>
      {children}
    </div>
  );
}

export function Line({ children }: { children: React.ReactNode }) {
  return <p className="border-t border-rowline py-3.5 text-text2">{children}</p>;
}

// Reading a page's data failed: what, and a way to try again.
export function Failed({ what, text, onRetry }: { what: string; text: string; onRetry: () => void }) {
  const { t } = useSettings();
  return (
    <div role="alert" className="flex flex-col items-start gap-3 border-t border-rowline py-3.5">
      <p>
        {what} {text}
      </p>
      <Button onClick={onRetry}>{t("retry")}</Button>
    </div>
  );
}

// The save button of a form and its outcome.
export function SaveBar({ busy, dirty, note, label }: { busy: boolean; dirty: boolean; note: Note | null; label?: string }) {
  const { t } = useSettings();
  return (
    <div className="pt-3">
      <Button type="submit" variant="primary" aria-disabled={busy || !dirty || undefined}>
        {t(busy ? "saving" : "manage.save")}
        {label ? <span className="sr-only">&nbsp;{label}</span> : null}
      </Button>
      <Outcome note={note} />
    </div>
  );
}
