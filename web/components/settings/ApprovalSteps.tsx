"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import type { Missing } from "@/lib/control";
import { LINK_MS, connectedText, httpsOnly, pastedProblem, returnText, returnView, type Bank, type Completed } from "@/lib/approval";
import { problemText } from "@/lib/connectors";
import { Button, ButtonLink, TextField } from "./Fields";
import { ControlPanelLink, CopyLine, More } from "./Panel";
import { useSettings } from "./SettingsShell";

interface Started {
  url: string | null;
  return: "automatic" | "paste";
  redirect_url: string;
  redirect_registered: boolean;
  suggested_redirect_url: string | null;
}

// The three steps of an approval: open the bank, approve there, done. The link is prepared as soon
// as the steps open, so that opening the bank is a plain link: no window that a browser blocks.
export default function ApprovalSteps({
  bank,
  label,
  zone,
  onChanged,
  onClose,
  onMissing,
  onOther,
}: {
  bank: Bank;
  label: string;
  zone: string | null;
  onChanged: () => Promise<void>;
  onClose: () => void;
  onMissing: (missing: Missing[]) => void;
  onOther?: () => void; // back to the list of banks
}) {
  const { t, lang, call } = useSettings();
  const [started, setStarted] = useState<Started | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [preparing, setPreparing] = useState(true);
  const [stale, setStale] = useState(false);
  const [checked, setChecked] = useState<"register" | "next_time" | null>(null); // which "Check again" was answered
  const [opened, setOpened] = useState(false);
  const [waiting, setWaiting] = useState(false);
  const [done, setDone] = useState<Completed | null>(null);
  const turn = useRef(0);
  const readyAt = useRef(0);
  const { name, country } = bank;

  const prepare = useCallback(async () => {
    const mine = ++turn.current;
    setPreparing(true);
    setProblem(null);
    const r = await call("/banks/start", { method: "POST", body: { bank: name, country } });
    if (mine !== turn.current) return;
    setPreparing(false);
    setStale(false);
    setOpened(false);
    readyAt.current = Date.now();
    if (r.ok) setStarted(r.body);
    else if (r.body?.error === "not_set_up" && r.body.missing?.length) onMissing(r.body.missing);
    else {
      setStarted(null);
      setProblem(problemText(r.body, lang));
    }
  }, [call, name, country, lang, onMissing]);

  const begun = useRef(false);
  useEffect(() => {
    if (begun.current) return; // React runs this twice in development: one approval is enough
    begun.current = true;
    void prepare();
  }, [prepare]);

  useEffect(() => {
    if (!started?.url) return;
    const timer = setTimeout(() => setStale(true), LINK_MS);
    return () => clearTimeout(timer);
  }, [started]);

  const check = async (where: "register" | "next_time") => {
    if (preparing) return;
    setChecked(null);
    await prepare();
    setChecked(where);
  };

  // Only an https address is ever opened, whatever the service answered.
  const url = httpsOnly(started?.url);
  const broken = started?.redirect_registered === true && !url;
  if (started && !started.redirect_registered) {
    return (
      <Register
        started={started}
        checking={preparing}
        still={checked === "register" && !preparing}
        problem={problem}
        onCheck={() => check("register")}
      />
    );
  }

  const automatic = started?.return === "automatic";
  const current = done ? 3 : opened || waiting ? 2 : 1;
  const paste = (
    <PasteAddress
      onTyped={() => setOpened(true)}
      onWaiting={setWaiting}
      onDone={async (result) => {
        setDone(result);
        await onChanged();
      }}
      onOver={onChanged}
      onStartAgain={prepare}
    />
  );
  return (
    <div>
      <ol className="grid grid-cols-3 border border-border bg-bg mob:grid-cols-1">
        <Step n={1} current={current} title={t("step1.title")}>
          <p>{t("step1.body", { bank: label })}</p>
          {!done && (
            <div className="mt-3 flex flex-col items-start gap-2">
              {stale || broken || problem ? (
                <>
                  <p role="alert" className="text-neg-text">
                    {problem ?? t(broken ? "error.generic" : "step1.stale")}
                  </p>
                  <Button variant="primary" onClick={prepare} aria-disabled={preparing || undefined}>
                    {t(preparing ? "step1.preparing" : problem || broken ? "retry" : "step1.again")}
                  </Button>
                </>
              ) : preparing || !url ? (
                <Button variant="primary" aria-disabled="true">
                  {t("step1.preparing")}
                </Button>
              ) : (
                <ButtonLink
                  data-open-bank
                  variant={opened ? "plain" : "primary"}
                  href={url}
                  target={automatic ? undefined : "_blank"}
                  rel="noopener noreferrer"
                  onClick={(e) => {
                    // The timer sleeps with the computer: look at the clock too.
                    if (Date.now() - readyAt.current > LINK_MS) {
                      e.preventDefault();
                      return setStale(true);
                    }
                    setOpened(true);
                  }}
                >
                  {t("step1.open", { bank: label })}
                  {!automatic && <span className="sr-only">&nbsp;{t("new_tab")}</span>}
                </ButtonLink>
              )}
              {onOther && !waiting && <Button onClick={onOther}>{t("add.other")}</Button>}
            </div>
          )}
        </Step>
        <Step n={2} current={current} title={t("step2.title")}>
          {automatic ? (
            <>
              <p>{t("step2.automatic")}</p>
              {!done && (
                <More title={t("step2.automatic.stuck")}>
                  <p className="mb-2">{t("step2.paste.short")}</p>
                  {paste}
                </More>
              )}
            </>
          ) : (
            <>
              <p className="mb-3">{t("step2.paste", { address: started?.redirect_url ?? "https://localhost" })}</p>
              {!done && started && paste}
            </>
          )}
        </Step>
        <Step n={3} current={current} title={t("step3.title")}>
          <div role="status">
            {done ? <p className="font-medium text-pos-text">{connectedText(done, lang, zone)}</p> : <p>{t("step3.before")}</p>}
          </div>
          {done && (
            <Button variant="primary" onClick={onClose} className="mt-3">
              {t("close")}
            </Button>
          )}
        </Step>
      </ol>
      {!done && started?.suggested_redirect_url && (
        <div className="mt-2">
          <More title={t("register.next_time")}>
            <p className="mb-2 max-w-[62ch]">{t("register.next_time.body")}</p>
            <div className="flex max-w-[640px] flex-col gap-2">
              <CopyLine value={started.suggested_redirect_url} />
              <div className="flex flex-wrap gap-1.5">
                <ControlPanelLink />
                <Button onClick={() => check("next_time")} aria-disabled={preparing || undefined}>
                  {t(preparing ? "register.checking" : "register.check")}
                </Button>
              </div>
              <p role="alert" className="text-neg-text">
                {checked === "next_time" && !preparing ? t("register.still") : ""}
              </p>
            </div>
          </More>
        </div>
      )}
    </div>
  );
}

function Step({ n, current, title, children }: { n: number; current: number; title: string; children: React.ReactNode }) {
  const on = n === current;
  return (
    <li
      aria-current={on ? "step" : undefined}
      className={
        "min-w-0 border-l border-t-2 border-l-border p-3.5 first:border-l-0 mob:border-l-0 " +
        (on ? "border-t-accent" : "border-t-transparent mob:border-t-border mob:first:border-t-transparent")
      }
    >
      <h4 className={"mb-1 text-[14px] font-medium " + (on ? "text-strong" : "text-text2")}>
        {n}. {title}
      </h4>
      <div className={on ? "text-text" : "text-text2"}>{children}</div>
    </li>
  );
}

// The return address is not registered at Enable Banking: the exact line to add, where, and a
// check. With the page's own address the return is automatic; the other one is always offered.
function Register({ started, checking, still, problem, onCheck }: { started: Started; checking: boolean; still: boolean; problem: string | null; onCheck: () => void }) {
  const { t } = useSettings();
  const own = started.suggested_redirect_url;
  return (
    <div className="max-w-[640px]">
      <h4 className="mb-1 text-[14px] font-medium text-strong">{t("register.title")}</h4>
      <p className="mb-3">{t("register.body")}</p>
      <CopyLine value={own ?? started.redirect_url} />
      <p className="mb-3 mt-2 text-text2">{t(own ? "register.automatic" : "register.paste")}</p>
      {own && own !== started.redirect_url && (
        <div className="mb-3">
          <More title={t("register.other")}>
            <p className="mb-2">{t("register.other.body")}</p>
            <CopyLine value={started.redirect_url} />
          </More>
        </div>
      )}
      <div className="flex flex-wrap gap-1.5">
        <Button variant="primary" onClick={() => !checking && onCheck()} aria-disabled={checking || undefined}>
          {t(checking ? "register.checking" : "register.check")}
        </Button>
        <ControlPanelLink />
      </div>
      <p role="alert" className="mt-2 text-neg-text">
        {problem ?? (still ? t("register.still") : "")}
      </p>
    </div>
  );
}

// The address of the page where the bank left the browser, pasted by hand. It is kept while
// sending it again can help, and forgotten as soon as it was used.
function PasteAddress({ onTyped, onWaiting, onDone, onOver, onStartAgain }: { onTyped: () => void; onWaiting: (on: boolean) => void; onDone: (result: Completed) => Promise<void>; onOver: () => Promise<void>; onStartAgain: () => void }) {
  const { t, lang, call } = useSettings();
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [wrong, setWrong] = useState<string | null>(null);
  const [again, setAgain] = useState(false); // the same address may work now
  const [over, setOver] = useState<string | null>(null); // this approval cannot be used any more

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (busy) return;
    const bad = pastedProblem(text);
    setWrong(bad && t(bad));
    if (bad) return;
    setBusy(true);
    onWaiting(true);
    const r = await call("/banks/complete", { method: "POST", body: { url: text.trim() } });
    setBusy(false);
    onWaiting(false);
    if (r.ok) {
      setText("");
      return onDone(r.body);
    }
    const retry = returnView(r.body?.error) === "retry";
    if (retry || r.body?.error === "need_full_address") {
      setAgain(retry);
      return setWrong(problemText(r.body, lang));
    }
    setText("");
    setOver(returnText(r.body, lang));
    await onOver(); // it may have worked all the same: the row says so
  }

  if (over) {
    return (
      <div className="flex flex-col items-start gap-3">
        <p role="alert" className="text-neg-text">
          {over}
        </p>
        <Button
          variant="primary"
          onClick={() => {
            setOver(null);
            onStartAgain();
          }}
        >
          {t("start_again")}
        </Button>
      </div>
    );
  }
  return (
    <form method="post" onSubmit={submit} noValidate className="flex flex-col gap-3">
      <TextField
        label={t("paste.label")}
        name="address"
        inputMode="url"
        value={text}
        error={wrong}
        readOnly={busy}
        onChange={(e) => {
          setText(e.target.value);
          setWrong(null);
          setAgain(false);
          onTyped();
        }}
        placeholder="https://"
        autoComplete="off"
        autoCapitalize="none"
        autoCorrect="off"
        spellCheck={false}
      />
      <div>
        <Button type="submit" aria-disabled={busy || undefined} variant={text ? "primary" : "plain"}>
          {t(busy ? "register.checking" : again ? "retry" : "paste.submit")}
        </Button>
      </div>
      <p role="status">{busy ? t("step2.waiting") : ""}</p>
    </form>
  );
}
