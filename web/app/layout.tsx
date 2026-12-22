import type { Metadata, Viewport } from "next";
import { Cinzel, IBM_Plex_Mono, IBM_Plex_Sans } from "next/font/google";
import "./theme.css";
import "./globals.css";
import { TEMA_DEFAULT, scriptAntiFlash } from "@/lib/preferenze";
import { ccyDaCookie, valuteOpzionali } from "@/lib/ccyServer";
import { getLangInfo, getUi } from "@/lib/langServer";
import { headers } from "next/headers";
import Shell from "@/components/shell/Shell";
import { LangProvider } from "@/components/LangProvider";

// next/font scarica e self-hosta i font a BUILD-time: a runtime nessuna richiesta
// a Google Fonts (coerente con loopback / offline). IBM Plex Mono per dati ed
// etichette, IBM Plex Sans per le descrizioni.
const plexMono = IBM_Plex_Mono({
  subsets: ["latin"],
  variable: "--font-plex-mono",
  weight: ["400", "500", "600"],
  display: "swap",
});

const plexSans = IBM_Plex_Sans({
  subsets: ["latin"],
  variable: "--font-plex-sans",
  weight: ["400", "500"],
  display: "swap",
});

// Cinzel (OFL): solo per marchio e titoli di rilievo (classe font-display).
const cinzel = Cinzel({
  subsets: ["latin"],
  variable: "--font-cinzel",
  weight: ["500", "700"],
  display: "swap",
});

export async function generateMetadata(): Promise<Metadata> {
  const ui = await getUi();
  return { title: "Aerarium Saturni", description: ui.t("meta.description") };
}

// Viewport mobile: device-width; zoom utente NON disabilitato (a11y);
// viewportFit:cover per il notch. Niente themeColor: i colori vivono solo in
// theme.css e la chrome del browser segue color-scheme del tema.
export const viewport: Viewport = {
  width: "device-width",
  initialScale: 1,
  viewportFit: "cover",
};

// Il guscio legge la configurazione valute: ogni richiesta e' dinamica.
export const dynamic = "force-dynamic";

export default async function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  // Le impostazioni non dipendono dall'API metriche: li' niente ricerca valute (middleware.ts
  // marca la richiesta), cosi' si aprono anche con l'API ferma o lenta.
  const impostazioni = (await headers()).get("x-area") === "settings";
  const { ui, fromApi } = await getLangInfo();
  const valute = impostazioni ? null : await valuteOpzionali();
  const ccy = impostazioni ? null : await ccyDaCookie(valute);
  return (
    // data-theme di default lato server; lo script lo corregge prima del paint
    // (suppressHydrationWarning: gli attributi cambiano di proposito sul client).
    // Idem data-layout (auto = per larghezza, breakpoint 900 px).
    <html
      lang={ui.lang}
      data-theme={TEMA_DEFAULT}
      data-layout="auto"
      suppressHydrationWarning
      className={`${plexMono.variable} ${plexSans.variable} ${cinzel.variable}`}
    >
      <head>
        <script dangerouslySetInnerHTML={{ __html: scriptAntiFlash() }} />
      </head>
      <body className="min-h-screen bg-bg font-mono text-text">
        <LangProvider lang={ui.lang} zone={ui.zone}>
          <Shell valute={valute?.allowed ?? []} ccyIniziale={ccy} rememberLang={fromApi}>
            {children}
          </Shell>
        </LangProvider>
      </body>
    </html>
  );
}
