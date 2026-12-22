"use client";

import { useEffect, useRef, useState } from "react";
import { BadgeAi, ElencoTurni, Ingresso } from "@/components/chat/Conversazione";
import { useChat } from "@/components/chat/ChatContext";
import { eCtrlK } from "@/lib/tasti";
import { useUi } from "@/components/LangProvider";

// Console in basso (desktop, mockup V3Cassa). Chiusa = barra di 30 px; CTRL+K (o
// clic) la apre sopra il contenuto con la conversazione e mette il focus
// sull'ingresso; Esc la chiude. La conversazione e' quella del guscio (ChatContext).

export default function ConsoleBar() {
  const [aperta, setAperta] = useState(false);
  const ingresso = useRef<HTMLInputElement>(null);
  const { turni, inCorso } = useChat();
  const { t, tn } = useUi();

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (eCtrlK(e)) {
        e.preventDefault();
        setAperta(true);
        setTimeout(() => ingresso.current?.focus(), 0);
      } else if (e.key === "Escape" && aperta) {
        setAperta(false);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [aperta]);

  return (
    <div className="fixed inset-x-0 bottom-0 z-30 hidden flex-col desk:flex">
      {aperta && (
        <section
          aria-label={t("chat.console")}
          className="flex max-h-[55vh] min-h-[220px] flex-col border-t border-border bg-console"
        >
          <div className="flex h-[26px] shrink-0 items-center justify-between bg-hdr-bg px-2.5 text-[11px] font-semibold tracking-[0.08em] text-hdr-fg">
            <span className="font-display font-medium uppercase tracking-[0.14em]">{t("nav.ask")}</span>
            <button
              type="button"
              onClick={() => setAperta(false)}
              className="font-normal tracking-[0.02em] hover:underline"
            >
              {t("chat.close")}
            </button>
          </div>
          <div className="min-h-0 flex-1 overflow-y-auto">
            <ElencoTurni />
          </div>
          <Ingresso ref={ingresso} onEsc={() => setAperta(false)} autoFocus />
        </section>
      )}
      {!aperta && (
        <button
          type="button"
          onClick={() => {
            setAperta(true);
            setTimeout(() => ingresso.current?.focus(), 0);
          }}
          aria-keyshortcuts="Control+K"
          className="flex h-[30px] items-center gap-2.5 border-t border-border bg-console px-4 text-left text-[12px] text-text2 hover:text-text"
        >
          <span aria-hidden="true" className="text-accent">
            &gt;
          </span>
          <span className="flex-1 truncate">
            {inCorso ? t("chat.answering") : turni.length ? tn("chat.questions", turni.length) : t("chat.ask_placeholder")}
          </span>
          <BadgeAi />
          <span className="text-[10px] mob:text-[11px] tracking-[0.1em]">CTRL+K</span>
        </button>
      )}
    </div>
  );
}
