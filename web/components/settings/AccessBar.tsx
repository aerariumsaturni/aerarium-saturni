"use client";

import type { Access } from "@/lib/connectors";
import { useSettings } from "./SettingsShell";

const FILL = { ok: "bg-pos", soon: "bg-accent", over: "bg-neg" };
const TEXT = { ok: "text-text", soon: "text-strong", over: "text-neg-text" };

// How much of a bank's access has passed. The words and the two dates say it all, so a screen
// reader gets those and not the bar.
export default function AccessBar({ access }: { access: Access }) {
  const { t } = useSettings();
  return (
    <div data-access={access.tone} className="mt-2.5 max-w-[420px]">
      <p className={"flex flex-wrap justify-between gap-x-3 " + TEXT[access.tone]}>
        <span className="text-text2">{t("access.title")}</span>
        <span className="font-medium">{access.text}</span>
      </p>
      <div aria-hidden="true" className="mt-1.5 h-[6px] bg-border">
        <div className={"h-full " + FILL[access.tone]} style={{ width: `${Math.max(access.used, 1)}%` }} />
      </div>
      <p className="mt-1 flex justify-between gap-3 text-[12px] text-text2">
        <span>{t("access.from", { date: access.from })}</span>
        <span className="text-right">{t("access.until", { date: access.until })}</span>
      </p>
    </div>
  );
}
