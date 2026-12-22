import type { Ui } from "@/lib/ui";

// Common error state of the sections when the metrics API does not answer.
export default function ApiNonRaggiungibile({ ui }: { ui: Ui }) {
  return (
    <section className="m-4 max-w-[680px] border border-border bg-surface2">
      <h1 className="flex h-[26px] items-center bg-hdr-bg px-2.5 font-display text-[11px] font-medium uppercase tracking-[0.14em] text-hdr-fg">
        {ui.t("api_down.title")}
      </h1>
      <p className="px-3.5 py-3 font-sans text-[13px] text-text">
        {ui.t("api_down.before")} <code className="font-mono text-strong">docker compose up -d</code> {ui.t("api_down.after")}
      </p>
    </section>
  );
}
