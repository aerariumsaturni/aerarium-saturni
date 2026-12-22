import type { Metadata } from "next";
import { controlState } from "@/lib/controlServer";
import { t } from "@/lib/i18n";
import { getLangInfo } from "@/lib/langServer";
import SettingsShell from "@/components/settings/SettingsShell";

// The settings area is drawn on the server from /state of the settings service, so the first
// paint is already in the installation's language and on the right screen. It never calls the
// money API: with `api` down the settings still open, and with `control` down only this area
// says so while the rest of the dashboard is untouched.
export const dynamic = "force-dynamic";

export async function generateMetadata(): Promise<Metadata> {
  const { lang } = (await getLangInfo()).ui;
  return { title: `${t(lang, "meta.title")} · Aerarium Saturni` };
}

export default async function SettingsLayout({ children }: { children: React.ReactNode }) {
  const [state, { ui }] = await Promise.all([controlState(), getLangInfo()]);
  return (
    <SettingsShell initial={state} lang={ui.lang}>
      {children}
    </SettingsShell>
  );
}
