import { ElencoTurni, Ingresso } from "@/components/chat/Conversazione";
import EmptyState from "@/components/shell/EmptyState";
import { fetchReadyServer } from "@/lib/api";
import { getUi } from "@/lib/langServer";

// CHIEDI (tab mobile): la chat a tutto schermo, stessa conversazione
// della console desktop (stato nel guscio). Backend invariato (/api/chat, SSE).
export const dynamic = "force-dynamic";

export default async function ChatPage() {
  const ui = await getUi();
  const { t } = ui;
  // No data at all: there is nothing to ask about. When the API does not answer, the chat says so.
  const ready = await fetchReadyServer().catch(() => null);
  const empty = ready !== null && !ready.bank && ready.nav_days === 0;
  return (
    <div className="flex flex-1 flex-col">
      <h1 className="flex h-[30px] shrink-0 items-center bg-hdr-bg px-3 font-display text-[11px] font-medium uppercase tracking-[0.14em] text-hdr-fg">
        <span>{t("nav.ask")}</span>
      </h1>
      {empty ? (
        <EmptyState title={t("empty.all.title")} body={t("empty.ask.body")} ui={ui} />
      ) : (
        <>
          <div className="flex-1">
            <ElencoTurni />
          </div>
          <div className="sticky bottom-0 mob:bottom-[56px]">
            <Ingresso />
          </div>
        </>
      )}
    </div>
  );
}
