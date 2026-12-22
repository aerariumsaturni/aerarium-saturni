// Preferenze di visualizzazione ricordate PER DISPOSITIVO: tema e
// layout. Vivono in localStorage (non nel cookie: il server non ne ha bisogno,
// lo script anti-flash le applica a <html> prima del primo paint).
// Ogni accesso a localStorage e' in try/catch: puo' mancare (navigazione privata,
// storage negato) e allora vale il default senza errori.

import { tk } from "./ui.ts";

export const TEMI = ["light", "dark"] as const;
export type Tema = (typeof TEMI)[number];
export const TEMA_DEFAULT: Tema = "light";
// The storage keys keep their first prefix (`vault.`): renaming them would reset the choices
// already stored in the browsers of existing installs.
export const TEMA_KEY = "vault.tema";

export function normTema(v: unknown): Tema {
  return typeof v === "string" && (TEMI as readonly string[]).includes(v)
    ? (v as Tema)
    : TEMA_DEFAULT;
}

// Tema successivo (selettore compatto del mobile: un tocco = tema dopo).
export function temaSuccessivo(t: Tema): Tema {
  return TEMI[(TEMI.indexOf(t) + 1) % TEMI.length];
}

export function leggiTema(): Tema {
  try {
    return normTema(window.localStorage.getItem(TEMA_KEY));
  } catch {
    return TEMA_DEFAULT;
  }
}

export function applicaTema(t: Tema): void {
  document.documentElement.setAttribute("data-theme", t);
  try {
    window.localStorage.setItem(TEMA_KEY, t);
  } catch {
    // storage negato: il tema vale solo per questa pagina
  }
}

// Layout: "auto" = decide la larghezza (breakpoint 900 px); "desk"/"mob" =
// forzatura manuale dell'interruttore DESK/MOB. Su <html> come data-layout, letto
// dalle varianti Tailwind desk:/mob: (tailwind.config.ts).
export const LAYOUTS = ["auto", "desk", "mob"] as const;
export type Layout = (typeof LAYOUTS)[number];
export const LAYOUT_KEY = "vault.layout";
export const BREAKPOINT_DESK = 900; // px: da qui in su il layout automatico e' desk
export const MEDIA_DESK = `(min-width: ${BREAKPOINT_DESK}px)`;

// Sotto questa larghezza il layout desk NON si applica mai, nemmeno forzato:
// su un telefono l'header desktop esce dallo
// schermo e l'interruttore per tornare indietro diventa irraggiungibile.
// Stessa soglia nelle varianti desk:/mob: di tailwind.config.ts.
export const LARGHEZZA_MIN_DESK = 600;

export function normLayout(v: unknown): Layout {
  return v === "desk" || v === "mob" ? v : "auto";
}

// Layout davvero applicabile a questa larghezza: desk sotto la soglia ricade su
// auto. Larghezza <= 0 = ignota: nessun blocco.
export function layoutAmmesso(l: Layout, larghezza: number): Layout {
  return l === "desk" && larghezza > 0 && larghezza < LARGHEZZA_MIN_DESK ? "auto" : l;
}

// Layout al caricamento della pagina. `salvato` = localStorage, `daUrl` = valore di
// ?layout= (uscita d'emergenza: ?layout=auto azzera la preferenza). `memorizza`:
// null = non toccare lo storage, "auto" = cancellare la forzatura, altro = scriverlo.
// La stessa regola e' ricopiata nello script anti-flash (parita' verificata dai test).
export function layoutIniziale(
  salvato: unknown,
  daUrl: unknown,
  larghezza: number,
): { layout: Layout; memorizza: Layout | null } {
  const valido = (v: unknown) => v === "auto" || v === "desk" || v === "mob";
  if (valido(daUrl)) {
    const l = layoutAmmesso(daUrl as Layout, larghezza);
    return { layout: l, memorizza: l };
  }
  const l = normLayout(salvato);
  const ok = layoutAmmesso(l, larghezza);
  return { layout: ok, memorizza: ok !== l ? ok : null };
}

// Etichetta dell'interruttore: dice l'AZIONE (dove porta il tocco), non lo stato
// attuale (A2: «MOB» sul mobile sembrava «sei sul mobile» e portava al desktop).
export function etichettaInterruttore(effettivo: "desk" | "mob"): { testo: string; ariaKey: string } {
  return effettivo === "desk"
    ? { testo: "→ MOB", ariaKey: tk("shell.to_mobile") }
    : { testo: "→ DESK", ariaKey: tk("shell.to_desktop") };
}

// Cosa memorizzare dopo un clic sull'interruttore. `effettivo` = layout che si
// vede ora; `largo` = lo schermo supera il breakpoint. Si passa all'ALTRO layout;
// se quello coincide con l'automatico si torna ad "auto" (nessuna forzatura
// inutile che resterebbe appiccicata cambiando finestra o ruotando il telefono).
export function layoutDopoClic(effettivo: "desk" | "mob", largo: boolean): Layout {
  const altro = effettivo === "desk" ? "mob" : "desk";
  const auto = largo ? "desk" : "mob";
  return altro === auto ? "auto" : altro;
}

export function applicaLayout(scelto: Layout): void {
  const l = layoutAmmesso(scelto, window.innerWidth);
  document.documentElement.setAttribute("data-layout", l);
  try {
    if (l === "auto") window.localStorage.removeItem(LAYOUT_KEY);
    else window.localStorage.setItem(LAYOUT_KEY, l);
  } catch {
    // storage negato: la scelta vale solo per questa pagina
  }
}

// Script anti-flash, inline nel <head>: imposta data-theme e data-layout PRIMA
// del paint (niente lampo del tema chiaro per chi ha scelto DARK, niente salto
// desk -> mob). Nessuna dipendenza, tutto in try/catch: se fallisce valgono i
// default (LIGHT di theme.css, layout automatico per larghezza).
// Il layout segue layoutIniziale(): ?layout= dell'URL, poi localStorage, mai desk
// sotto LARGHEZZA_MIN_DESK (la forzatura si cancella).
export function scriptAntiFlash(): string {
  const q = JSON.stringify;
  const LK = q(LAYOUT_KEY);
  return (
    "(function(){var d=document.documentElement,t,l,u,w=0,s=0;" +
    `try{t=localStorage.getItem(${q(TEMA_KEY)});l=localStorage.getItem(${LK});}catch(e){}` +
    'try{u=new URLSearchParams(window.location.search).get("layout");w=window.innerWidth||0;}catch(e){}' +
    `d.setAttribute("data-theme",${q(TEMI)}.indexOf(t)>=0?t:${q(TEMA_DEFAULT)});` +
    'if(u==="auto"||u==="desk"||u==="mob"){l=u;s=1;}' +
    'if(l!=="desk"&&l!=="mob")l="auto";' +
    `if(l==="desk"&&w>0&&w<${LARGHEZZA_MIN_DESK}){l="auto";s=1;}` +
    'd.setAttribute("data-layout",l);' +
    `if(s){try{if(l==="auto")localStorage.removeItem(${LK});else localStorage.setItem(${LK},l);}catch(e){}}` +
    "})();"
  );
}
