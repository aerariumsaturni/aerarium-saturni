"use client";

// Stato della chat condiviso dal guscio: la console desktop e la pagina
// CHIEDI mostrano la STESSA conversazione, che sopravvive al cambio di sezione.
// Backend invariato: POST /api/chat (SSE, lib/chatStream.ts). Lo stato del
// servizio (badge AI OFFLINE) arriva da GET /api/chat/health.

import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from "react";
import { usePathname } from "next/navigation";
import { leggiSSE, type ChatEvent } from "@/lib/chatStream";

// `attesa` and `errore` are codes: the page writes them in the language in use
// (`chat.wait.<code>`, `chat.error.<code>`).
export interface Turno {
  domanda: string;
  strumento?: string;
  parametri?: Record<string, unknown>;
  motivo?: string;
  nessuno?: boolean; // no tool can answer; `motivo` is the reason the service gave, if any
  risultato?: Record<string, unknown>;
  spiegazione?: string | null;
  errore?: string;
  attesa?: "routing" | "query" | "explain";
}

interface ChatState {
  turni: Turno[];
  inCorso: boolean;
  online: boolean | null; // null = non ancora verificato
  invia: (domanda: string) => Promise<void>;
  ricontrolla: () => void;
}

const Ctx = createContext<ChatState | null>(null);

export function useChat(): ChatState {
  const c = useContext(Ctx);
  if (!c) throw new Error("useChat outside ChatProvider");
  return c;
}

const OGNI_MS = 60_000;

export function ChatProvider({ children }: { children: ReactNode }) {
  const [turni, setTurni] = useState<Turno[]>([]);
  const [inCorso, setInCorso] = useState(false);
  const [online, setOnline] = useState<boolean | null>(null);

  const ricontrolla = useCallback(() => {
    fetch("/api/chat/health", { cache: "no-store" })
      .then((r) => r.json())
      .then((j: { online?: boolean }) => setOnline(j.online === true))
      .catch(() => setOnline(false));
  }, []);

  // Not in the settings area: whoever is there may not be logged in yet, and with the password on
  // for the whole dashboard the question would be refused.
  const inSettings = (usePathname() ?? "").startsWith("/settings");
  useEffect(() => {
    if (inSettings) return;
    ricontrolla();
    const t = setInterval(ricontrolla, OGNI_MS);
    return () => clearInterval(t);
  }, [ricontrolla, inSettings]);

  const aggiornaUltimo = useCallback((patch: Partial<Turno>) => {
    setTurni((prev) => {
      const nuovi = [...prev];
      nuovi[nuovi.length - 1] = { ...nuovi[nuovi.length - 1], ...patch };
      return nuovi;
    });
  }, []);

  const invia = useCallback(
    async (testo: string) => {
      const domanda = testo.trim();
      if (!domanda || inCorso) return;
      setInCorso(true);
      setTurni((prev) => [...prev, { domanda, attesa: "routing" }]);
      let errore = false;
      try {
        const res = await fetch("/api/chat", {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({ domanda }),
        });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        for await (const ev of leggiSSE(res) as AsyncGenerator<ChatEvent>) {
          if (ev.evento === "instradato") {
            if (ev.strumento === "nessuno") aggiornaUltimo({ attesa: undefined, nessuno: true, motivo: ev.motivo || undefined });
            else aggiornaUltimo({ strumento: ev.strumento, parametri: ev.parametri, attesa: "query" });
          } else if (ev.evento === "dati") {
            aggiornaUltimo({ risultato: ev.risultato, attesa: "explain" });
          } else if (ev.evento === "spiegazione") {
            aggiornaUltimo({ spiegazione: ev.spiegazione || null, attesa: undefined });
          } else if (ev.evento === "errore") {
            errore = true;
            aggiornaUltimo({ errore: ev.codice ?? ev.tipo, attesa: undefined });
          }
        }
      } catch {
        errore = true;
        aggiornaUltimo({ errore: "network", attesa: undefined });
      } finally {
        setInCorso(false);
        if (errore) ricontrolla(); // un errore puo' voler dire servizio giu'
      }
    },
    [inCorso, aggiornaUltimo, ricontrolla],
  );

  return <Ctx.Provider value={{ turni, inCorso, online, invia, ricontrolla }}>{children}</Ctx.Provider>;
}
