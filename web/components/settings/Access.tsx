"use client";

import { useEffect, useState } from "react";
import { Pannello } from "@/components/v3/ui";
import {
  LOGS_COMMAND,
  PASSWORD_MAX,
  PASSWORD_MIN,
  RESET_COMMAND,
  errorKey,
  passwordProblem,
  secondsToWait,
  type View,
} from "@/lib/settingsAccess";
import { Button, PasswordField, TextField } from "./Fields";
import { useSettings, type CallResult } from "./SettingsShell";

// Everything before the sections: claim the page with the setup code, log in, a password file
// that cannot be read, and a service that does not answer. The password and the code live only
// in this component's state, travel in the body of a POST, and are cleared once accepted.

export default function Access({ view }: { view: Exclude<View, "in"> }) {
  // A message that must survive a change of screen ("a password is already set" moves the user
  // from the setup to the login).
  const { t, expired } = useSettings();
  // An ended session explains itself; a deliberate logout does not.
  const [notice, setNotice] = useState<string | null>(expired ? t("error.login_required") : null);
  return (
    <div className="mx-auto w-full max-w-[560px] p-4 mob:px-3.5 desk:pt-8">
      {view === "unavailable" && <Unavailable />}
      {view === "unreadable" && <Unreadable />}
      {(view === "setup" || view === "login") && <Credentials key={view} view={view} notice={notice} setNotice={setNotice} />}
    </div>
  );
}

const BODY = "flex flex-col gap-3 px-3.5 py-3.5 font-sans text-[13px] leading-relaxed text-text";
const STEP = "font-mono text-[12px] font-medium tracking-[0.04em] text-strong";

function Command({ children }: { children: string }) {
  return (
    <pre className="overflow-x-auto border border-border bg-input px-3 py-2 font-mono text-[12px] text-strong">
      <code>{children}</code>
    </pre>
  );
}

// --- the service does not answer -----------------------------------------------------------

function Unavailable() {
  const { t, refresh } = useSettings();
  const [busy, setBusy] = useState(false);
  const [tried, setTried] = useState(false);

  async function retry() {
    setBusy(true);
    await refresh(); // if it answers, the screen changes by itself
    setBusy(false);
    setTried(true);
  }

  return (
    <Pannello titolo={t("unavailable.title")}>
      <div className={BODY}>
        <p>{t("unavailable.body")}</p>
        <Command>{LOGS_COMMAND}</Command>
        <p role="status" className="text-attn-text empty:hidden">
          {tried && !busy ? t("unavailable.still") : ""}
        </p>
        <div>
          <Button variant="primary" onClick={retry} disabled={busy}>
            {busy ? t("retrying") : t("retry")}
          </Button>
        </div>
      </div>
    </Pannello>
  );
}

// --- the password file is damaged ----------------------------------------------------------

function Unreadable() {
  const { t, refresh } = useSettings();
  const [busy, setBusy] = useState(false);
  return (
    <Pannello titolo={t("unreadable.title")}>
      <div className={BODY}>
        <p>{t("unreadable.body")}</p>
        <Command>{RESET_COMMAND}</Command>
        <p>{t("unreadable.after")}</p>
        <div>
          <Button
            variant="primary"
            disabled={busy}
            onClick={async () => {
              setBusy(true);
              await refresh();
              setBusy(false);
            }}
          >
            {busy ? t("retrying") : t("unreadable.check")}
          </Button>
        </div>
      </div>
    </Pannello>
  );
}

// --- setup and login -----------------------------------------------------------------------

// Seconds left after a "too many attempts" answer. Ticks four times a second so that it never
// shows a second late.
function useCountdown() {
  const [until, setUntil] = useState<number | null>(null);
  const [now, setNow] = useState(0);
  useEffect(() => {
    if (until === null) return;
    const id = setInterval(() => {
      const n = Date.now();
      setNow(n);
      if (n >= until) setUntil(null);
    }, 250);
    return () => clearInterval(id);
  }, [until]);
  const left = until === null ? 0 : Math.max(0, Math.ceil((until - now) / 1000));
  const start = (seconds: number) => {
    const n = Date.now();
    setNow(n);
    setUntil(n + seconds * 1000);
  };
  return { left, start };
}

type Problem = { field: "code" | "password" | "form"; text: string };

function Credentials({
  view,
  notice,
  setNotice,
}: {
  view: "setup" | "login";
  notice: string | null;
  setNotice: (text: string | null) => void;
}) {
  const { t, call, setState, refresh, changed, setExpired } = useSettings();
  const setup = view === "setup";
  const [code, setCode] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<Problem | null>(null);
  const [throttled, setThrottled] = useState<string | null>(null); // read once by a screen reader
  const [over, setOver] = useState(false);
  const wait = useCountdown();

  useEffect(() => {
    if (throttled && wait.left === 0) setOver(true);
  }, [throttled, wait.left]);

  const textOf = (r: CallResult): string => {
    const key = errorKey(r.body?.error);
    if (key) return t(key);
    return typeof r.body?.message === "string" ? r.body.message : t("error.generic");
  };
  const on = (field: Problem["field"]) => (problem?.field === field ? problem.text : null);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (busy || wait.left > 0) return;
    setNotice(null);
    setOver(false);

    // Said before sending: nothing leaves the page for an empty or too short password.
    let local: Problem | null = null;
    if (setup && code.trim() === "") local = { field: "code", text: t("code.required") };
    else if (!setup && password === "") local = { field: "password", text: t("password.required") };
    else if (setup) {
      const bad = passwordProblem(password);
      if (bad) local = { field: "password", text: bad === "short" ? t("password.short", { min: PASSWORD_MIN }) : t("password.long", { max: PASSWORD_MAX }) };
    }
    setProblem(local);
    if (local) return;

    setBusy(true);
    const r = await call(setup ? "/setup" : "/login", { method: "POST", body: setup ? { code, password } : { password } });
    setBusy(false);

    if (r.ok) {
      setCode("");
      setPassword("");
      setThrottled(null);
      setExpired(false);
      setState(r.body); // the new state: logged in, so the sections replace this screen
      changed();
      return;
    }
    const error = r.body?.error;
    if (r.status === 429 || error === "too_many_attempts") {
      const seconds = secondsToWait(r.body, r.retryAfter);
      wait.start(seconds);
      setThrottled(t("throttle", { seconds }));
      return;
    }
    if (error === "already_configured" || error === "not_configured" || error === "unreadable") {
      setNotice(textOf(r));
      await refresh(); // the state has changed under us: show the screen that fits it
      return;
    }
    const field = error === "wrong_code" ? "code" : error === "wrong_password" || error === "bad_password_length" ? "password" : "form";
    setProblem({ field, text: textOf(r) });
  }

  const form = (
    // method="post": if the page is submitted before it is ready, the browser must not put the
    // password in the address.
    <form method="post" onSubmit={submit} noValidate className="flex flex-col gap-3.5">
      {setup && (
        <TextField
          label={t("setup.code.label")}
          hint={t("setup.code.hint")}
          error={on("code")}
          name="code"
          value={code}
          onChange={(e) => {
            setCode(e.target.value);
            setProblem(null);
          }}
          autoComplete="one-time-code"
          autoCapitalize="characters"
          autoCorrect="off"
          spellCheck={false}
          required
        />
      )}
      <PasswordField
        label={t(setup ? "setup.password.label" : "login.password.label")}
        hint={setup ? t("password.hint", { min: PASSWORD_MIN }) : undefined}
        error={on("password")}
        name="password"
        value={password}
        onChange={(e) => {
          setPassword(e.target.value);
          setProblem(null);
        }}
        autoComplete={setup ? "new-password" : "current-password"}
        required
      />
      <p role="alert" className="font-sans text-[12px] text-neg-text empty:hidden">
        {on("form") ?? ""}
      </p>
      {/* Too many attempts: a screen reader hears the message once, the eye sees it count down. */}
      <p role="alert" className="sr-only">
        {throttled ?? ""}
      </p>
      {wait.left > 0 && (
        <p aria-hidden="true" className="font-sans text-[12px] text-neg-text">
          {t("throttle", { seconds: wait.left })}
        </p>
      )}
      <p role="status" className="font-sans text-[12px] text-text2 empty:hidden">
        {over && wait.left === 0 ? t("throttle.over") : ""}
      </p>
      <div>
        <Button type="submit" variant="primary" disabled={busy || wait.left > 0}>
          {busy ? t(setup ? "setup.saving" : "login.checking") : t(setup ? "setup.submit" : "login.submit")}
        </Button>
      </div>
    </form>
  );

  return (
    <Pannello titolo={t(setup ? "setup.title" : "login.title")}>
      <div className={BODY}>
        <p role="alert" className="border border-border bg-surface2 px-3 py-2 text-attn-text empty:hidden">
          {notice ?? ""}
        </p>
        {setup ? (
          <>
            <p>{t("setup.intro")}</p>
            <h3 className={STEP}>{t("setup.step1")}</h3>
            <p>{t("setup.step1.body")}</p>
            <Command>{LOGS_COMMAND}</Command>
            <p>{t("setup.step1.after")}</p>
            <h3 className={STEP}>{t("setup.step2")}</h3>
            {form}
          </>
        ) : (
          <>
            <p>{t("login.intro")}</p>
            {form}
            <details className="group border-t border-rowline pt-1">
              <summary className="flex min-h-[32px] cursor-pointer list-none items-center gap-2 font-mono text-[12px] text-text2 hover:text-text mob:min-h-[44px]">
                <span aria-hidden="true" className="text-accent group-open:hidden">+</span>
                <span aria-hidden="true" className="hidden text-accent group-open:inline">−</span>
                {t("login.forgot")}
              </summary>
              <div className="flex flex-col gap-3 pb-2 pt-2">
                <p>{t("login.forgot.body")}</p>
                <Command>{RESET_COMMAND}</Command>
              </div>
            </details>
          </>
        )}
      </div>
    </Pannello>
  );
}
