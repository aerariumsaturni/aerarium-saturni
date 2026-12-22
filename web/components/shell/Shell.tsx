"use client";

import { createContext, useCallback, useContext, useEffect, useState, useTransition } from "react";
import { usePathname, useRouter } from "next/navigation";
import { CCY_COOKIE, ccyAlCaricamento, normCcy, saveCcyCookie } from "@/lib/valuta";
import { LANG_COOKIE } from "@/lib/i18n";
import { useUi } from "@/components/LangProvider";
import {
  applicaLayout,
  applicaTema,
  layoutDopoClic,
  leggiTema,
  MEDIA_DESK,
  normTema,
  temaSuccessivo,
  type Tema,
} from "@/lib/preferenze";
import HeaderDesk from "./HeaderDesk";
import HeaderMob from "./HeaderMob";
import ConsoleBar from "./ConsoleBar";
import TabBarMob from "./TabBarMob";
import { ChatProvider } from "@/components/chat/ChatContext";

// Guscio unico della UI v3: header (desk o mob), contenuto, barra
// console (desk) o tab bar (mob). Quale si vede lo decide il CSS (varianti
// desk:/mob: su data-layout), non React: nessun salto al primo paint.

// --- freschezza dei dati (luce nell'header) --------------------------------
// Ogni pagina dichiara l'istante del suo dato piu' recente con <ReportFreshness>;
// null = non dichiarato (luce neutra, «DATI N/D»).
const FreschezzaCtx = createContext<(at: string | null) => void>(() => {});

export function ReportFreshness({ at }: { at: string | null | undefined }) {
  const set = useContext(FreschezzaCtx);
  useEffect(() => {
    set(at ?? null);
    return () => set(null);
  }, [at, set]);
  return null;
}

export interface ShellState {
  pathname: string;
  freschezza: string | null;
  valute: string[]; // valute selezionabili; < 2 = nessun selettore
  ccy: string | null; // valuta CHIESTA (cookie/URL/default); il simbolo a schermo viene dalle risposte
  ccyPending: boolean;
  onCcy: (c: string) => void;
  tema: Tema | null; // null prima del mount (lo stile attivo lo da' il CSS)
  onTema: (t: Tema) => void;
  onTemaCiclo: () => void;
  onLayout: (effettivo: "desk" | "mob") => void;
}

export default function Shell({
  children,
  valute,
  ccyIniziale,
  rememberLang,
}: {
  children: React.ReactNode;
  valute: string[];
  ccyIniziale: string | null;
  rememberLang: boolean; // the language came from the API: keep it for when the API is down
}) {
  const { lang } = useUi();
  const pathname = usePathname() ?? "/";
  const router = useRouter();
  const [freschezza, setFreschezza] = useState<string | null>(null);
  const [ccy, setCcy] = useState<string | null>(ccyIniziale);
  // La lista dei selezionabili arriva dal layout; se il layout non l'ha caricata (si e' aperto
  // prima /settings, che non tocca l'API metriche) la si chiede appena si esce dalle impostazioni.
  const [lista, setLista] = useState<string[]>(valute);
  useEffect(() => {
    if (valute.length) setLista(valute);
  }, [valute]);
  useEffect(() => {
    if (lista.length > 0 || pathname.startsWith("/settings")) return;
    let off = false;
    fetch("/api/valute", { cache: "no-store" })
      .then((r) => (r.ok ? r.json() : null))
      .then((v) => {
        if (off || !v || !Array.isArray(v.allowed) || typeof v.default !== "string") return;
        const cookie = document.cookie.split("; ").find((c) => c.startsWith(`${CCY_COOKIE}=`))?.slice(CCY_COOKIE.length + 1);
        setLista(v.allowed);
        setCcy((c) => c ?? ccyAlCaricamento(cookie, v));
      })
      .catch(() => {});
    return () => {
      off = true;
    };
  }, [pathname, lista.length]);
  // The language the API gave is remembered in a plain cookie (the same the settings page keeps),
  // so that the next page speaks it even if the API does not answer in time.
  useEffect(() => {
    if (rememberLang) document.cookie = `${LANG_COOKIE}=${lang}; path=/; max-age=31536000; samesite=lax`;
  }, [lang, rememberLang]);
  const [ccyPending, startCcy] = useTransition();
  const [tema, setTema] = useState<Tema | null>(null);

  // Dopo il mount: tema reale (per aria-pressed) e ?ccy= dell'URL, che ha la
  // precedenza sul cookie e il layout server non vede.
  useEffect(() => {
    setTema(leggiTema());
    const daUrl = normCcy(new URLSearchParams(window.location.search).get("ccy"));
    if (daUrl && lista.includes(daUrl)) setCcy(daUrl);
  }, [lista]);

  // Valuta: cookie + URL, poi la pagina si ri-renderizza sul server
  // con la nuova valuta (le pagine leggono ?ccy= > cookie).
  const onCcy = useCallback(
    (c: string) => {
      if (c === ccy) return;
      saveCcyCookie(c);
      setCcy(c);
      const sp = new URLSearchParams(window.location.search);
      sp.set("ccy", c);
      startCcy(() => router.replace(`${pathname}?${sp.toString()}`, { scroll: false }));
    },
    [ccy, pathname, router],
  );

  const onTema = useCallback((t: Tema) => {
    applicaTema(t);
    setTema(t);
  }, []);
  const onTemaCiclo = useCallback(() => {
    const t = temaSuccessivo(normTema(document.documentElement.getAttribute("data-theme")));
    applicaTema(t);
    setTema(t);
  }, []);

  const onLayout = useCallback((effettivo: "desk" | "mob") => {
    applicaLayout(layoutDopoClic(effettivo, window.matchMedia(MEDIA_DESK).matches));
  }, []);

  const s: ShellState = {
    pathname,
    freschezza,
    valute: lista,
    ccy,
    ccyPending,
    onCcy,
    tema,
    onTema,
    onTemaCiclo,
    onLayout,
  };

  return (
    <FreschezzaCtx.Provider value={setFreschezza}>
      <ChatProvider>
      <div className="flex min-h-dvh flex-col">
        <HeaderDesk s={s} />
        <HeaderMob s={s} />
        <main className={"flex min-w-0 flex-1 flex-col " + (pathname !== "/chat" ? "desk:pb-[30px]" : "")}>{children}</main>
        {pathname !== "/chat" && <ConsoleBar />}
        <TabBarMob pathname={pathname} />
      </div>
      </ChatProvider>
    </FreschezzaCtx.Provider>
  );
}
