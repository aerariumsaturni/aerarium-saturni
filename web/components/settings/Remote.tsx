"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import type { RemoteView } from "@/lib/control";
import { ownCallback } from "@/lib/approval";
import { problemText } from "@/lib/connectors";
import {
  START_COMMAND,
  TAILSCALE_APP,
  TAILSCALE_DNS,
  TAILSCALE_KEYS,
  TAILSCALE_MACHINES,
  addressOf,
  askAgain,
  inUse,
  keyProblem,
  loginLink,
  nameProblem,
  problemKey,
  screenOf,
  type Screen,
} from "@/lib/remote";
import { Button, ButtonLink, PasswordField, TextField } from "./Fields";
import { ControlPanelLink, CopyLine, More, Outcome, Panel } from "./Panel";
import { useSettings, type CallResult } from "./SettingsShell";

// Remote access: one row with the state in words and what to do now. Turning on, turning off and
// leaving the account each open a panel under it, as on the connectors page.

type Open = "on" | "off" | "leave" | null;

const TONE: Partial<Record<Screen, string>> = {
  active: "text-pos-text",
  off: "text-text2",
  outside: "text-text",
  approval: "text-attn-text",
  https: "text-attn-text",
  not_running: "text-attn-text",
};
const ON_THE_WAY: readonly Screen[] = ["starting", "login", "approval", "https"];
const BODY = "max-w-[62ch]";

export default function Remote() {
  const { t, lang, call } = useSettings();
  const [view, setView] = useState<RemoteView | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [refused, setRefused] = useState<string | null>(null); // "Turn off" pressed without a panel
  const [open, setOpen] = useState<Open>(null);
  const [gone, setGone] = useState(false); // turned off from the very address that has stopped
  const latest = useRef(0);
  const row = useRef<HTMLHeadingElement>(null);

  const take = useCallback(
    (r: CallResult) => {
      if (r.ok && typeof r.body?.state === "string") {
        setView(r.body);
        setProblem(null);
      } else if (r.status !== 401) {
        setProblem(problemText(r.body, lang)); // 401: the shell is already showing the login
      }
    },
    [lang],
  );
  const load = useCallback(async () => {
    const turn = ++latest.current;
    const r = await call("/remote");
    if (turn === latest.current) take(r); // else a newer answer is on its way
  }, [call, take]);

  useEffect(() => void load(), [load]);

  const screen = view && screenOf(view);
  const wait = gone || !screen ? null : askAgain(screen);
  useEffect(() => {
    if (gone) return;
    const ask = () => void (document.hidden || load());
    const timer = wait === null ? undefined : setInterval(ask, wait);
    document.addEventListener("visibilitychange", ask); // back from the login page
    return () => {
      clearInterval(timer);
      document.removeEventListener("visibilitychange", ask);
    };
  }, [wait, gone, load]);

  // The panel has gone, and often the button that opened it too: the focus goes to the state.
  const close = () => {
    setOpen(null);
    setRefused(null);
    setTimeout(() => row.current?.focus());
  };
  // Sends a change; null when it was accepted, else the text to show.
  async function send(path: string, method: string, body?: unknown): Promise<string | null> {
    const here = view !== null && location.host === view.address;
    latest.current++; // an answer from before the change does not count any more
    const r = await call(path, { method, body });
    if (!r.ok) return problemText(r.body, lang);
    take(r);
    if (here && r.body.on === false) setGone(true);
    close();
    return null;
  }

  const shown: Screen | "gone" | null = gone ? "gone" : screen;
  const trouble = !gone && view && screen !== "outside" ? problemKey(view.error) : null;
  return (
    <section aria-labelledby="remote-title" className="font-sans text-[13px] text-text [&_a]:text-[13px] [&_a]:tracking-normal [&_button]:text-[13px] [&_button]:tracking-normal">
      <div className="pb-3.5 mob:pt-1">
        <h2 id="remote-title" className="text-[18px] font-medium leading-snug text-strong">
          {t("remote.title")}
        </h2>
        <p className={"text-text2 " + BODY}>{t("remote.intro")}</p>
      </div>
      <div role="alert">
        {problem && !gone && (
          <div className="flex flex-col items-start gap-3 border-t border-rowline py-3.5">
            <p>
              {t("remote.error")} {problem}
            </p>
            <Button onClick={load}>{t("retry")}</Button>
          </div>
        )}
      </div>
      {!shown && !problem && <p className="border-t border-rowline py-3.5 text-text2">{t("loading")}</p>}
      {view && shown && (
        <div data-remote={shown} className="grid grid-cols-[minmax(0,1fr)_auto] items-start gap-x-4 gap-y-3 border-t border-rowline py-3.5 mob:grid-cols-[minmax(0,1fr)]">
          <div className="min-w-0 leading-snug">
            <div role="status">
              <h3 ref={row} tabIndex={-1} className={"text-[14px] font-medium focus:outline-none " + ((shown !== "gone" && TONE[shown]) || "text-strong")}>
                {t(`remote.${shown}.state`)}
              </h3>
            </div>
            <p role="alert" className={"mt-1 text-neg-text empty:hidden " + BODY}>
              {trouble ? t(trouble) : ""}
            </p>
            <Outcome note={refused ? { tone: "bad", text: refused } : null} />
            <div className="mt-1 flex flex-col items-start gap-3 [&>*]:max-w-full">
              {shown === "gone" ? <p className={BODY}>{t("remote.gone.body")}</p> : <Now screen={shown} view={view} onCheck={load} onView={setView} />}
            </div>
          </div>
          <div className="flex flex-wrap justify-end gap-1.5 mob:justify-start">
            {shown === "off" && view.known && open !== "leave" && (
              <Button data-action="leave" onClick={() => setOpen("leave")}>
                {t("remote.leave")}
              </Button>
            )}
            {shown === "off" && open !== "on" && (
              <Button data-action="turn_on" variant={open ? "plain" : "primary"} onClick={() => setOpen("on")}>
                {t("remote.turn_on")}
              </Button>
            )}
            {shown !== "gone" && (shown === "active" || ON_THE_WAY.includes(shown) || (shown === "not_running" && view.on)) && open !== "off" && (
              // Nothing works yet: there is nothing to confirm.
              <Button data-action="turn_off" onClick={() => (shown === "active" ? setOpen("off") : void send("/remote", "PUT", { on: false }).then(setRefused))}>
                {t("remote.turn_off")}
              </Button>
            )}
          </div>
          {shown === "off" && open === "on" && (
            <div className="col-span-full">
              <TurnOn name={view.name} isProtected={view.dashboard_protected} onSend={(body) => send("/remote", "PUT", { on: true, ...body })} onCancel={close} />
            </div>
          )}
          {shown === "active" && open === "off" && (
            <div className="col-span-full">
              <Confirm title="remote.stop.title" action="remote.turn_off" working="remote.stop.working" onConfirm={() => send("/remote", "PUT", { on: false })} onCancel={close}>
                <p>{t("remote.stop.body")}</p>
                {location.host === view.address && <p className="font-medium text-strong">{t("remote.stop.here")}</p>}
                {inUse(view.base_url, addressOf(view) ?? "") && <p>{t("remote.stop.in_use")}</p>}
              </Confirm>
            </div>
          )}
          {shown === "off" && open === "leave" && (
            <div className="col-span-full">
              <Confirm title="remote.leave.title" action="remote.leave" working="remote.leave.working" onConfirm={() => send("/remote/logout", "POST")} onCancel={close}>
                <p>{t("remote.leave.body")}</p>
              </Confirm>
            </div>
          )}
        </div>
      )}
    </section>
  );
}

// A link that leaves the application, in a new tab: this page keeps following the state.
function Outside({ href, label, primary }: { href: string; label: string; primary?: boolean }) {
  const { t } = useSettings();
  return (
    <ButtonLink href={href} target="_blank" rel="noopener noreferrer" variant={primary ? "primary" : "plain"}>
      {t(label)} <span className="sr-only">&nbsp;{t("new_tab")}</span>
    </ButtonLink>
  );
}

// What the state means and what to do now.
function Now({ screen, view, onCheck, onView }: { screen: Screen; view: RemoteView; onCheck: () => Promise<void>; onView: (view: RemoteView) => void }) {
  const { t } = useSettings();
  const [checking, setChecking] = useState(false);
  const [checked, setChecked] = useState(false);
  const link = loginLink(view.login_url);
  const address = addressOf(view);

  if (screen === "off") {
    return (
      <>
        <p className={"text-text2 " + BODY}>{t("remote.off.body")}</p>
        {view.known && <p className={"text-text2 " + BODY}>{t("remote.off.known")}</p>}
      </>
    );
  }
  if (screen === "starting") return view.error ? null : <p className={"text-text2 " + BODY}>{t("remote.starting.body")}</p>;
  if (screen === "outside") return <p className={BODY}>{t("remote.outside.body")}</p>;
  if (screen === "login" && link) {
    return (
      <>
        <p className={BODY}>{t("remote.login.body")}</p>
        <Outside href={link} label="remote.login.open" primary />
        <p className={"text-text2 " + BODY}>{t("remote.login.warning")}</p>
      </>
    );
  }
  if (screen === "approval") {
    return (
      <>
        <p className={BODY}>{t("remote.approval.body")}</p>
        <Outside href={TAILSCALE_MACHINES} label="remote.approval.open" primary />
      </>
    );
  }
  if (screen === "https") {
    return (
      <>
        <ol className={"list-decimal pl-5 marker:text-text2 " + BODY}>
          <li>{t("remote.https.step1")}</li>
          <li>{t("remote.https.step2")}</li>
        </ol>
        <Outside href={TAILSCALE_DNS} label="remote.https.open" primary />
        <p className={"text-text2 " + BODY}>{t("remote.https.after")}</p>
      </>
    );
  }
  if (screen === "not_running") {
    return (
      <>
        <p className={BODY}>{t("remote.not_running.body")}</p>
        <div className="w-full max-w-[520px]">
          <CopyLine value={START_COMMAND} />
        </div>
        <p className={"text-text2 " + BODY}>{t("remote.not_running.old")}</p>
        <Button
          aria-disabled={checking || undefined}
          onClick={async () => {
            if (checking) return;
            setChecking(true);
            setChecked(false);
            await onCheck();
            setChecking(false);
            setChecked(true);
          }}
        >
          {t(checking ? "register.checking" : "remote.not_running.check")}
        </Button>
        <p role="status" className="text-neg-text empty:hidden">
          {checked ? t("remote.not_running.still") : ""}
        </p>
      </>
    );
  }
  if (screen === "active" && address) {
    return (
      <>
        <div className="w-full max-w-[520px]">
          <p className="mb-2">{t("remote.active.body")}</p>
          <CopyLine value={address} />
        </div>
        <p className={"text-text2 " + BODY}>{t("remote.active.device")}</p>
        <UseAddress address={address} view={view} onView={onView} />
      </>
    );
  }
  return null;
}

// Makes the address the one of the application (APP_BASE_URL), then says what to register for the
// banks. Until then nothing about the banks shows: it would not be true yet.
function UseAddress({ address, view, onView }: { address: string; view: RemoteView; onView: (view: RemoteView) => void }) {
  const { t, lang, call } = useSettings();
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const title = useRef<HTMLHeadingElement>(null);
  const done = inUse(view.base_url, address);
  const callback = ownCallback(address);

  async function use() {
    if (busy) return;
    setBusy(true);
    setProblem(null);
    const r = await call("/settings?group=core", { method: "PUT", body: { set: { APP_BASE_URL: address } } });
    setBusy(false);
    if (!r.ok) return setProblem(r.body?.fields?.APP_BASE_URL ?? problemText(r.body, lang));
    onView({ ...view, base_url: address });
    title.current?.focus(); // the button has gone
  }

  return (
    <div className="w-full border-t border-rowline pt-3">
      <h4 ref={title} tabIndex={-1} className="mb-1 text-[14px] font-medium text-strong focus:outline-none">
        {t("remote.use.title")}
      </h4>
      <p role="status" className={"text-pos-text empty:hidden " + BODY}>
        {done ? t("remote.use.done") : ""}
      </p>
      {done ? (
        callback && (
          <div className="max-w-[640px]">
            <p className="mb-2 mt-2">{t("remote.use.banks")}</p>
            <CopyLine value={callback} />
            <div className="mt-3">
              <ControlPanelLink />
            </div>
          </div>
        )
      ) : (
        <>
          <p className={BODY}>{t("remote.use.body")}</p>
          {view.base_url && <p className={"break-words text-text2 " + BODY}>{t("remote.use.other", { address: view.base_url })}</p>}
          <Button data-action="use" onClick={use} aria-disabled={busy || undefined} className="mt-3">
            {t(busy ? "saving" : "remote.use.submit")}
          </Button>
          <Outcome note={problem ? { tone: "bad", text: problem } : null} />
        </>
      )}
    </div>
  );
}

function TurnOn({ name: known, isProtected, onSend, onCancel }: { name: string; isProtected: boolean; onSend: (body: { name: string; auth_key?: string }) => Promise<string | null>; onCancel: () => void }) {
  const { t } = useSettings();
  const [name, setName] = useState(known);
  const [key, setKey] = useState("");
  const [wrong, setWrong] = useState<{ name: string | null; key: string | null }>({ name: null, key: null });
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (busy) return;
    const bad = { name: nameProblem(name.trim()), key: keyProblem(key.trim()) };
    setWrong(bad);
    if (bad.name || bad.key) return;
    setBusy(true);
    setProblem(null);
    const text = await onSend({ name: name.trim(), ...(key.trim() ? { auth_key: key.trim() } : {}) });
    if (text === null) return; // accepted: this panel has already gone
    setBusy(false);
    setProblem(text);
  }

  return (
    <Panel title={t("remote.on.title")}>
      <form method="post" onSubmit={submit} noValidate className="flex max-w-[640px] flex-col items-start gap-3.5 [&>*]:max-w-full">
        <p className={BODY}>{t("remote.on.need")}</p>
        <Outside href={TAILSCALE_APP} label="remote.on.app" />
        {isProtected ? (
          <p className={BODY}>{t("remote.on.protected")}</p>
        ) : (
          <>
            <p className={"text-attn-text " + BODY}>{t("remote.on.open")}</p>
            <ButtonLink href="/settings/general">{t("remote.on.protect")}</ButtonLink>
          </>
        )}
        <div className="w-full max-w-[420px]">
          <TextField
            name="name"
            label={t("remote.on.name")}
            hint={t("remote.on.name.hint")}
            error={wrong.name && t(wrong.name)}
            value={name}
            onChange={(e) => {
              setName(e.target.value);
              setWrong((w) => ({ ...w, name: null }));
            }}
            autoComplete="off"
            autoCapitalize="none"
            autoCorrect="off"
            spellCheck={false}
          />
        </div>
        <div className="w-full max-w-[420px]">
          <More title={t("remote.on.key.more")} open={wrong.key}>
            <PasswordField
              name="auth_key"
              label={t("remote.on.key")}
              hint={t("remote.on.key.hint")}
              showLabel={t("remote.on.key.show")}
              error={wrong.key && t(wrong.key)}
              value={key}
              onChange={(e) => {
                setKey(e.target.value);
                setWrong((w) => ({ ...w, key: null }));
              }}
              autoComplete="off"
            />
            <div className="mt-3">
              <Outside href={TAILSCALE_KEYS} label="remote.on.key.open" />
            </div>
          </More>
        </div>
        <Outcome note={problem ? { tone: "bad", text: problem } : null} />
        <div className="flex flex-wrap gap-1.5">
          <Button type="submit" variant="primary" aria-disabled={busy || undefined}>
            {t(busy ? "remote.on.working" : "remote.turn_on")}
          </Button>
          <Button onClick={onCancel} disabled={busy}>
            {t("cancel")}
          </Button>
        </div>
      </form>
    </Panel>
  );
}

function Confirm({
  title,
  action,
  working,
  onConfirm,
  onCancel,
  children,
}: {
  title: string;
  action: string;
  working: string;
  onConfirm: () => Promise<string | null>;
  onCancel: () => void;
  children: React.ReactNode;
}) {
  const { t } = useSettings();
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  async function confirm() {
    if (busy) return;
    setBusy(true);
    setProblem(null);
    const text = await onConfirm();
    if (text === null) return;
    setBusy(false);
    setProblem(text);
  }

  return (
    <Panel title={t(title)}>
      <div className={"flex flex-col gap-2 " + BODY}>{children}</div>
      <Outcome note={problem ? { tone: "bad", text: problem } : null} />
      <div className="mt-3 flex flex-wrap gap-1.5">
        <Button variant="primary" data-action="confirm" onClick={confirm} aria-disabled={busy || undefined}>
          {t(busy ? working : action)}
        </Button>
        <Button onClick={onCancel} disabled={busy}>
          {t("cancel")}
        </Button>
      </div>
    </Panel>
  );
}
