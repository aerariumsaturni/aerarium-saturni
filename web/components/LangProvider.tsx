"use client";

import { createContext, useContext, useMemo, type ReactNode } from "react";
import { makeUi, type Ui } from "@/lib/ui";

// The language of the page for the client components: the layout reads it once, on the server,
// and the browser renders with the same value, so both write the same text.
const Ctx = createContext<Ui>(makeUi("en"));

export function LangProvider({ lang, zone, children }: { lang: string; zone: string; children: ReactNode }) {
  const ui = useMemo(() => makeUi(lang, zone), [lang, zone]);
  return <Ctx.Provider value={ui}>{children}</Ctx.Provider>;
}

export function useUi(): Ui {
  return useContext(Ctx);
}
