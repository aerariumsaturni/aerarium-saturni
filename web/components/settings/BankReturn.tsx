"use client";

import { useCallback, useEffect, useState } from "react";
import { connectedText, createReturn, returnText, returnView } from "@/lib/approval";
import { Button, ButtonLink } from "./Fields";
import { useSettings, type CallResult } from "./SettingsShell";

// Where the bank sends the browser after the approval, often on a phone where nobody is logged
// in. It finishes that one approval and shows its outcome, and nothing else.

// One for each load of the page, outside React: the effect may run twice, the address goes once.
let back: ReturnType<typeof createReturn<CallResult>> | null = null;

export default function BankReturn() {
  const { t, lang, call } = useSettings();
  const [answer, setAnswer] = useState<CallResult | "waiting" | "empty">("waiting");

  useEffect(() => {
    let current = true;
    back ??= createReturn((url) => call("/banks/complete", { method: "POST", body: { url } }));
    const sent = back.begin(window.location, window.history);
    if (sent) void sent.then((r) => current && setAnswer(r));
    else setAnswer("empty");
    // Next.js keeps the address this page was opened with and could write it back: tell it too,
    // once it listens (it starts after the first effects have run).
    const timer = setTimeout(() => window.history.replaceState(null, "", window.location.pathname));
    return () => {
      current = false;
      clearTimeout(timer);
    };
  }, [call]);

  const retry = useCallback(() => {
    const sent = back?.retry();
    if (!sent) return;
    setAnswer("waiting");
    void sent.then(setAnswer);
  }, []);

  // The phone where the approval ends may not have the application's time zone: only a login gives
  // it. The day is then the one of the phone.
  let title: string, body: string;
  let button = <ButtonLink href="/settings/connectors" variant="primary">{t("start_again")}</ButtonLink>;
  let tone = "text-text";
  if (answer === "waiting") {
    [title, body] = [t("return.waiting.title"), t("return.waiting.body")];
    button = <></>;
  } else if (answer === "empty") {
    [title, body] = [t("return.empty.title"), t("return.empty.body")];
    button = <ButtonLink href="/settings/connectors" variant="primary">{t("return.back")}</ButtonLink>;
  } else if (answer.ok) {
    [title, body] = [t("return.done.title", { bank: answer.body.bank }), connectedText(answer.body, lang, null)];
    button = <ButtonLink href="/settings/connectors" variant="primary">{t("return.back")}</ButtonLink>;
    tone = "text-pos-text";
  } else {
    const view = returnView(answer.body?.error);
    [title, body] = [t(`return.${view}.title`), returnText(answer.body, lang)];
    if (view === "retry") button = <Button variant="primary" onClick={retry}>{t("retry")}</Button>;
    if (view === "timeout") button = <ButtonLink href="/settings/connectors" variant="primary">{t("return.back")}</ButtonLink>;
  }

  return (
    <div className="mx-auto w-full max-w-[560px] p-4 font-sans text-[14px] leading-relaxed text-text desk:pt-10 [&_a]:text-[13px] [&_a]:tracking-normal [&_button]:text-[13px] [&_button]:tracking-normal">
      <div role="status" aria-busy={answer === "waiting"} data-return={typeof answer === "string" ? answer : answer.ok ? "done" : returnView(answer.body?.error)}>
        <h2 className={"mb-1 text-[18px] font-medium leading-snug " + (tone === "text-text" ? "text-strong" : tone)}>{title}</h2>
        <p>{body}</p>
      </div>
      <div className="mt-4 flex flex-wrap gap-1.5">{button}</div>
    </div>
  );
}
