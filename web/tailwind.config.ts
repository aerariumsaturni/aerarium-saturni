import type { Config } from "tailwindcss";
import plugin from "tailwindcss/plugin";

// UI v3 «Industrial». I colori NON sono qui: ogni nome punta a una
// variabile CSS di app/theme.css (unica fonte, due temi su :root[data-theme]).
// color-mix tiene vivi i modificatori di opacita' di Tailwind (bg-card/95):
// <alpha-value> vale 1 se non c'e' modificatore.
const v = (name: string) =>
  `color-mix(in srgb, var(--${name}) calc(<alpha-value> * 100%), transparent)`;

const config: Config = {
  content: [
    "./app/**/*.{ts,tsx}",
    "./components/**/*.{ts,tsx}",
    "./lib/**/*.{ts,tsx}",
  ],
  theme: {
    extend: {
      colors: {
        // --- token v3 (nomi del mockup) ---
        bg: v("bg"),
        bar: v("bar"),
        surface2: v("surface2"),
        border: v("border"),
        rowline: v("rowline"),
        text: v("text"),
        text2: v("text2"),
        strong: v("strong"),
        accent: v("accent"),
        value: v("value"),
        "hdr-bg": v("hdr-bg"),
        "hdr-fg": v("hdr-fg"),
        btn: v("btn"),
        input: v("input"),
        "input-border": v("input-border"),
        track: v("track"),
        marker: v("marker"),
        grid: v("grid"),
        series1: v("series1"),
        series2: v("series2"),
        attn: v("attn"),
        "attn-text": v("attn-text"),
        pos: v("pos"),
        neg: v("neg"),
        "pos-text": v("pos-text"),
        "neg-text": v("neg-text"),
        console: v("console"),
        "tab-on": v("tab-on"),
        "tab-off": v("tab-off"),
      },
      fontFamily: {
        sans: ["var(--font-plex-sans)", "system-ui", "sans-serif"],
        mono: ["var(--font-plex-mono)", "ui-monospace", "monospace"],
        display: ["var(--font-cinzel)", "Georgia", "serif"],
      },
    },
    // Angoli vivi (raggi 0-1 px): sostituisce l'intera scala.
    borderRadius: {
      none: "0",
      px: "1px",
      sm: "0",
      DEFAULT: "1px",
      md: "1px",
      lg: "1px",
      xl: "1px",
      "2xl": "1px",
      full: "0",
      card: "0",
      panel: "0",
    },
    // Nessuna ombra: la scala diventa vuota.
    boxShadow: {
      none: "none",
      sm: "none",
      DEFAULT: "none",
      md: "none",
      lg: "none",
      xl: "none",
      "2xl": "none",
      inner: "none",
    },
  },
  plugins: [
    // Varianti di layout: desk: / mob: seguono il layout EFFETTIVO,
    // cioe' la forzatura DESK/MOB (data-layout su <html>) oppure, in automatico,
    // la larghezza (breakpoint 900 px). Le breakpoint sm:/md: seguono solo la
    // larghezza e non vedono la forzatura: nei componenti nuovi usare desk:/mob:.
    // Sotto 600 px (LARGHEZZA_MIN_DESK di lib/preferenze.ts) vale SEMPRE mob, anche
    // con data-layout=desk (rete di sicurezza se il telefono ruota
    // o lo script anti-flash non ha cancellato la forzatura).
    plugin(({ addVariant }) => {
      addVariant("mob", [
        ":root[data-layout=mob] &",
        "@media (max-width: 899.98px) { :root:not([data-layout=desk]) & }",
        "@media (max-width: 599.98px) { :root[data-layout=desk] & }",
      ]);
      addVariant("desk", [
        "@media (min-width: 600px) { :root[data-layout=desk] & }",
        "@media (min-width: 900px) { :root:not([data-layout=mob]) & }",
      ]);
      // Mobile FORZATO su uno schermo largo: solo qui l'header mobile mostra
      // l'interruttore «→ DESK» (sul telefono non serve).
      addVariant("mobforzato", "@media (min-width: 600px) { :root[data-layout=mob] & }");
    }),
  ],
};

export default config;
