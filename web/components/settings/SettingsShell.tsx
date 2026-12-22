"use client";

import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import type { ControlState } from "@/lib/control";
import { CALLBACK_PATH } from "@/lib/approval";
import { LANG_COOKIE, normLang, t as translate, type Lang, type Params } from "@/lib/i18n";
import { safeNext } from "@/lib/dashboardGate";
import { SECTIONS, viewOf } from "@/lib/settingsAccess";
import Access from "./Access";

// Shell of the settings area. It holds what every screen of the area shares: the language, the
// state of the session, and `call()`, the one way to talk to the settings service. Which screen
// shows (setup, login, the sections) follows the state; an expired session sends the user back
// to the login on the same address, and after the login the same page comes back.

export interface CallResult {
  ok: boolean;
  status: number; // 0 = the browser could not reach the server
  body: any; // eslint-disable-line @typescript-eslint/no-explicit-any -- JSON of control; each caller narrows
  retryAfter: string | null;
}

interface Ctx {
  lang: Lang;
  t: (key: string, params?: Params) => string;
  state: ControlState | null; // null = the service does not answer
  setState: (s: ControlState | null) => void;
  // `body` is sent as JSON; `file` as it is, with its own type.
  call: (path: string, init?: { method?: string; body?: unknown; file?: { data: Blob; type: string } }) => Promise<CallResult>;
  refresh: () => Promise<void>;
  // The session changed (login, setup, logout): the router must not reuse what it kept of this
  // area, which still says the opposite.
  changed: () => void;
  // The session ended by itself (not by a deliberate logout): the login says so.
  expired: boolean;
  setExpired: (value: boolean) => void;
}

const SettingsCtx = createContext<Ctx | null>(null);

export function useSettings(): Ctx {
  const ctx = useContext(SettingsCtx);
  if (!ctx) throw new Error("useSettings outside SettingsShell");
  return ctx;
}

export default function SettingsShell({
  initial,
  lang: initialLang,
  children,
}: {
  initial: ControlState | null;
  lang: Lang;
  children: React.ReactNode;
}) {
  const router = useRouter();
  // The bank sends the browser back to this page, often on a phone where nobody is logged in: it
  // finishes one approval and shows nothing else, so it needs neither the login nor the sections.
  const returning = usePathname() === CALLBACK_PATH;
  const [state, setState] = useState<ControlState | null>(initial);
  const [expired, setExpired] = useState(false);
  // The language of the installation, as soon as control has said it; until then the one the
  // server chose (also the one for a state it could not read).
  const lang = normLang(state?.language) ?? initialLang;
  const t = useCallback((key: string, params?: Params) => translate(lang, key, params), [lang]);

  const call = useCallback<Ctx["call"]>(async (path, init = {}) => {
    try {
      const res = await fetch(`/api/control${path}`, {
        method: init.method ?? "GET",
        body: init.file ? init.file.data : init.body === undefined ? undefined : JSON.stringify(init.body),
        headers: init.file
          ? { "content-type": init.file.type }
          : init.body === undefined
            ? undefined
            : { "content-type": "application/json" },
        credentials: "same-origin",
        cache: "no-store",
      });
      const body = await res.json().catch(() => ({ error: "unavailable" }));
      if (res.status === 401 && body?.error === "login_required") {
        setExpired(true);
        setState((s) => (s ? { ...s, authenticated: false } : s));
      }
      return { ok: res.ok, status: res.status, body, retryAfter: res.headers.get("retry-after") };
    } catch {
      return { ok: false, status: 0, body: { error: "unavailable" }, retryAfter: null };
    }
  }, []);

  const refresh = useCallback(async () => {
    const r = await call("/state");
    setState(r.ok && viewOf(r.body) !== "unavailable" ? r.body : null);
  }, [call]);

  const changed = useCallback(() => router.refresh(), [router]);

  // The router can hand this layout the state it had when the user last left the area. Ask again
  // on arrival; a failed answer leaves what the server drew (this is a check, not a screen).
  useEffect(() => {
    void call("/state").then((r) => {
      if (r.ok && viewOf(r.body) !== "unavailable") setState(r.body);
    });
  }, [call]);

  // Remember the language control reports, for the day it does not answer.
  useEffect(() => {
    const known = normLang(state?.language);
    if (known) document.cookie = `${LANG_COOKIE}=${known}; path=/; max-age=31536000; samesite=lax`;
  }, [state?.language]);

  // The rest of the page (the header, the language of the document) is drawn by the server: when
  // the language changes here, ask for it again.
  useEffect(() => {
    if (lang !== initialLang) router.refresh();
  }, [lang, initialLang, router]);

  const ctx = useMemo<Ctx>(
    () => ({ lang, t, state, setState, call, refresh, changed, expired, setExpired }),
    [lang, t, state, call, refresh, changed, expired],
  );
  const view = viewOf(state);

  // The dashboard sent the user here to log in (`?next=/spese`): once in, back to that page.
  // Only after a login made on this page: someone already logged in who opens this address stays.
  const wasOut = useRef(view !== "in");
  useEffect(() => {
    if (view !== "in") {
      wasOut.current = true;
    } else if (wasOut.current) {
      wasOut.current = false;
      const next = safeNext(new URLSearchParams(window.location.search).get("next"));
      if (next) router.replace(next);
    }
  }, [view, router]);

  return (
    <SettingsCtx.Provider value={ctx}>
      <div lang={lang} className="flex min-w-0 flex-1 flex-col">
        <h1 className="sr-only">{t("shell.title")}</h1>
        {returning ? (
          children
        ) : view === "in" && state ? (
          <Sections state={state}>{children}</Sections>
        ) : (
          <Access view={view === "in" ? "login" : view} />
        )}
      </div>
    </SettingsCtx.Provider>
  );
}

function Sections({ state, children }: { state: ControlState; children: React.ReactNode }) {
  const { t, call, setState, setExpired, changed } = useSettings();
  const pathname = usePathname() ?? "";
  const [leaving, setLeaving] = useState(false);
  const [failed, setFailed] = useState(false);

  async function logout() {
    setLeaving(true);
    setFailed(false);
    const r = await call("/logout", { method: "POST" }); // 200 also when the session had already ended
    setLeaving(false);
    // Only a real answer ends the screen: 200, or 401 (no session left). Anything else means
    // the session may still be open, so the page must not look logged out.
    if (r.ok || r.status === 401) {
      setExpired(false);
      setState({ ...state, authenticated: false });
      changed();
    } else {
      setFailed(true);
    }
  }

  // On a narrow screen the sections scroll sideways: the open one must be in view.
  useEffect(() => {
    document.querySelector<HTMLElement>("nav[aria-label] [aria-current=page]")?.scrollIntoView({ block: "nearest", inline: "center" });
  }, [pathname]);

  const item =
    "flex min-h-[40px] items-center whitespace-nowrap px-4 text-[12px] tracking-[0.04em] mob:min-h-[44px] ";
  return (
    <div className="mx-auto flex w-full max-w-[1100px] min-w-0 flex-1 gap-5 p-4 desk:py-5 mob:flex-col mob:gap-3 mob:px-0 mob:py-0">
      <nav
        aria-label={t("nav.label")}
        className="flex shrink-0 desk:w-[170px] desk:flex-col desk:border-r desk:border-border mob:overflow-x-auto mob:border-b mob:border-border"
      >
        {SECTIONS.map((s) => {
          const on = pathname === s.href || pathname.startsWith(`${s.href}/`);
          return (
            <Link
              key={s.href}
              href={s.href}
              aria-current={on ? "page" : undefined}
              className={
                item +
                "border-accent " +
                (on
                  ? "bg-tab-on text-strong desk:border-l-2 mob:border-b-2"
                  : "text-text2 hover:text-text desk:border-l-2 desk:border-l-transparent mob:border-b-2 mob:border-b-transparent")
              }
            >
              {t(s.labelKey)}
            </Link>
          );
        })}
        <button
          type="button"
          onClick={logout}
          disabled={leaving}
          className={item + "text-text2 hover:text-text disabled:cursor-wait desk:mt-4 desk:border-l-2 desk:border-l-transparent mob:ml-auto"}
        >
          {t("nav.logout")}
        </button>
        {failed && (
          <p role="alert" className="px-4 py-2 font-sans text-[12px] text-neg-text desk:max-w-[170px]">
            {t("error.logout")}
          </p>
        )}
      </nav>
      <div className="min-w-0 flex-1 mob:px-3.5 mob:pb-4">
        {state.settings_unreadable && (
          <p role="status" className="mb-4 border border-border bg-surface2 px-3.5 py-2.5 font-sans text-[13px] text-attn-text">
            {t("banner.settings_unreadable")}
          </p>
        )}
        {children}
      </div>
    </div>
  );
}
