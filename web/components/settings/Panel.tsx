"use client";

import { useEffect, useRef, useState } from "react";
import type { Note } from "@/lib/connectors";
import { CONTROL_PANEL } from "@/lib/approval";
import { Button, ButtonLink } from "./Fields";
import { useSettings } from "./SettingsShell";

// Pieces shared by the panels that open on the connectors page.

// A panel under a row (or at the top of the page). It takes the focus when it opens, so that the
// keyboard and a screen reader follow; whoever opened it takes the focus back when it closes.
export function Panel({ title, onClose, children }: { title: string; onClose?: () => void; children: React.ReactNode }) {
  const { t } = useSettings();
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => {
    heading.current?.focus();
    heading.current?.scrollIntoView({ block: "nearest" });
  }, []);
  const box = useRef<HTMLDivElement>(null);
  useKeptFocus(box, heading);
  return (
    <div ref={box} data-panel className="border border-border bg-surface2 px-4 py-4 mob:px-3.5">
      <div className="mb-3 flex items-start justify-between gap-3">
        <h3 ref={heading} tabIndex={-1} className="min-w-0 break-words pt-1.5 text-[16px] font-medium leading-snug text-strong focus:outline-none">
          {title}
        </h3>
        {onClose && (
          <Button onClick={onClose} className="shrink-0">
            {t("close")}
          </Button>
        )}
      </div>
      {children}
    </div>
  );
}

// A step of a panel often replaces the button that was just pressed. The keyboard then stays where
// it was: on the first control of the same part of the panel, else on the panel's title.
const CONTROLS = "a[href], button:not([disabled]), input, select, summary";
function useKeptFocus(box: React.RefObject<HTMLElement | null>, heading: React.RefObject<HTMLElement | null>) {
  useEffect(() => {
    const root = box.current;
    if (!root) return;
    let last: Element | null = null;
    let around: Element[] = [];
    const remember = (e: FocusEvent) => {
      last = e.target as Element;
      around = [];
      for (let el = last.parentElement; el && el !== root; el = el.parentElement) around.push(el);
    };
    const watch = new MutationObserver(() => {
      if (!last || last.isConnected || document.activeElement !== document.body) return;
      const part = around.find((el) => el.isConnected && el.querySelector(CONTROLS));
      last = null;
      (part?.querySelector<HTMLElement>(CONTROLS) ?? heading.current)?.focus();
    });
    root.addEventListener("focusin", remember);
    watch.observe(root, { childList: true, subtree: true });
    return () => {
      root.removeEventListener("focusin", remember);
      watch.disconnect();
    };
  }, [box, heading]);
}

// Where the outcome of an action appears. Both regions are always in the page and empty, so that
// a screen reader announces what comes into them.
export function Outcome({ note, className = "" }: { note: Note | null; className?: string }) {
  const body = note && (
    <>
      <p className={"mt-2 " + (note.tone === "ok" ? "text-pos-text" : "text-neg-text")}>{note.text}</p>
      {note.technical && <Technical text={note.technical} />}
    </>
  );
  return (
    <div className={className}>
      <div role="status">{note?.tone === "ok" && body}</div>
      <div role="alert">{note?.tone === "bad" && body}</div>
    </div>
  );
}

// `open`: each new value (a new list of errors, say) opens it. The user can always close it.
export function More({ title, children, open }: { title: string; children: React.ReactNode; open?: unknown }) {
  const box = useRef<HTMLDetailsElement>(null);
  useEffect(() => {
    if (open && box.current) box.current.open = true;
  }, [open]);
  return (
    <details ref={box}>
      <summary className="flex min-h-[32px] cursor-pointer list-none items-center gap-2 text-text2 hover:text-text mob:min-h-[44px] [@media(pointer:coarse)]:min-h-[44px]">
        <span aria-hidden="true" className="font-mono text-accent [details[open]>summary>&]:hidden">+</span>
        <span aria-hidden="true" className="hidden font-mono text-accent [details[open]>summary>&]:inline">−</span>
        {title}
      </summary>
      <div className="pb-1 pt-1">{children}</div>
    </details>
  );
}

export function Technical({ text }: { text: string }) {
  const { t } = useSettings();
  return (
    <More title={t("technical")}>
      <p className="break-words font-mono text-[12px] text-text2">{text}</p>
    </More>
  );
}

// A value to copy exactly as it is.
export function CopyLine({ value }: { value: string }) {
  const { t } = useSettings();
  const [done, setDone] = useState<"copied" | "failed" | null>(null);
  async function copy() {
    try {
      await navigator.clipboard.writeText(value); // refused without https, except on localhost
      setDone("copied");
    } catch {
      setDone("failed");
    }
  }
  return (
    <div>
      <div className="flex items-stretch gap-2 mob:flex-col">
        <code className="min-w-0 flex-1 select-all break-all border border-border bg-input px-3 py-2 font-mono text-[12px] leading-relaxed text-strong">
          {value}
        </code>
        <Button onClick={copy} className="mob:self-start">
          {t(done === "copied" ? "copy.done" : "copy")}
        </Button>
      </div>
      <p role="status" className="text-text2">
        {done === "copied" ? <span className="sr-only">{t("copy.done")}</span> : done === "failed" ? t("copy.failed") : ""}
      </p>
    </div>
  );
}

export function ControlPanelLink() {
  const { t } = useSettings();
  return (
    <ButtonLink href={CONTROL_PANEL} target="_blank" rel="noopener noreferrer">
      {t("keys.open")} <span className="sr-only">&nbsp;{t("new_tab")}</span>
    </ButtonLink>
  );
}
