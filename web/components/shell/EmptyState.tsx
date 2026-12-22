import Link from "next/link";
import type { Ui } from "@/lib/ui";

// The state of a section that has no data yet: what is missing and where to add it. Not an error:
// an install with only banks, or a new one, is a normal install.
export default function EmptyState({ title, body, connect = true, ui }: { title: string; body: string; connect?: boolean; ui: Ui }) {
  return (
    <section className="m-4 max-w-[680px] border border-border bg-surface2">
      <h1 className="flex h-[26px] items-center bg-hdr-bg px-2.5 font-display text-[11px] font-medium uppercase tracking-[0.14em] text-hdr-fg">
        {title}
      </h1>
      <div className="px-3.5 py-3 font-sans text-[13px] text-text">
        <p>{body}</p>
        {connect && <ConnectLink ui={ui} />}
      </div>
    </section>
  );
}

export function ConnectLink({ ui }: { ui: Pick<Ui, "t"> }) {
  return (
    <Link href="/settings/connectors" className="mt-1.5 inline-flex items-center text-strong underline underline-offset-4 mob:min-h-[44px]">
      {ui.t("empty.open_connectors")}
    </Link>
  );
}
