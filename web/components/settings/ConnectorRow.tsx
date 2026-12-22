"use client";

import type { ConnectorRow as Row } from "@/lib/control";
import { accessOf, buttonsOf, factsOf, quotaTime, type Action, type Note } from "@/lib/connectors";
import { whenText } from "@/lib/when";
import AccessBar from "./AccessBar";
import { Button } from "./Fields";
import LeftOut from "./LeftOut";
import { Outcome, Technical } from "./Panel";
import { useSettings } from "./SettingsShell";

const TONE: Record<string, string> = { works: "text-pos-text", attention: "text-neg-text", off: "text-text2" };

// The tile of the institution. The name is written beside it, so the image says nothing more to a
// screen reader. The tiles keep their light ground in the dark theme too.
function Tile({ row }: { row: Row }) {
  const size = "aspect-[200/104] w-[86px] mob:w-[70px]";
  if (row.logo) {
    // eslint-disable-next-line @next/next/no-img-element -- a small static SVG
    return <img src={`/providers/${encodeURIComponent(row.logo)}.svg`} alt="" width={86} height={45} className={size} />;
  }
  const initials = row.name.split(/[^\p{L}\p{N}]+/u).filter(Boolean).slice(0, 2).map((w) => w[0]).join("").toUpperCase();
  return (
    <span
      aria-hidden="true"
      className={size + " flex items-center justify-center border border-rowline bg-bg font-display text-[17px] font-medium text-strong [:root[data-theme=dark]_&]:bg-text [:root[data-theme=dark]_&]:text-bg"}
    >
      {initials}
    </span>
  );
}

export default function ConnectorRow({
  row,
  now,
  zone,
  running,
  busy,
  note,
  onAction,
  onClosed,
  children,
}: {
  row: Row;
  now: Date;
  zone: string | null;
  running: boolean; // an update is going on
  busy: boolean; // the last button pressed has not had its answer yet
  note: Note | null;
  onAction: (action: Action) => void;
  onClosed: () => Promise<void>; // some accounts were declared closed
  children?: React.ReactNode; // the panel opened from this row
}) {
  const { t, lang } = useSettings();
  const facts = factsOf(row, lang, zone, now);
  const access = accessOf(row, lang, zone, now);
  const quota = quotaTime(row, now);
  const quotaId = `quota-${row.id}`;
  // What is missing, and how to get it, is told in full where the values are entered.
  const fix = row.state === "setup" && row.missing.length > 0 ? null : row.fix_steps;

  return (
    <li
      data-connector={row.id}
      className="grid grid-cols-[86px_minmax(0,1fr)_auto] items-start gap-x-4 gap-y-3 border-t border-rowline py-3.5 mob:grid-cols-[70px_minmax(0,1fr)] mob:gap-x-3"
    >
      <Tile row={row} />
      <div className="min-w-0 leading-snug">
        <h3 id={`row-${row.id}`} tabIndex={-1} className="break-words text-[14px] font-medium text-strong focus:outline-none">
          {row.name}
        </h3>
        <p className={"font-medium " + (TONE[row.state] ?? "text-text")}>{row.summary}</p>
        {facts && <p className="text-text2">{facts}</p>}
        {row.detail && <p className="mt-1 max-w-[62ch] text-text2">{row.detail}</p>}
        {fix && <p className="mt-1 max-w-[62ch] whitespace-pre-line text-text">{fix}</p>}
        {row.left_out.length > 0 && <LeftOut row={row} onDone={onClosed} />}
        {access && <AccessBar access={access} />}
        {quota && !running && (
          <p id={quotaId} className="mt-1 text-text2">
            {t("row.available", { when: whenText(quota, lang, zone, now) })}
          </p>
        )}
        <p role="status" className="text-text">
          {running ? <span className="mt-1 block">{t("update.running")}</span> : ""}
        </p>
        <Outcome note={running ? null : note} />
        {row.technical && !note?.technical && <Technical text={row.technical} />}
      </div>
      <div className="flex flex-wrap justify-end gap-1.5 mob:col-span-full mob:justify-start">
        {buttonsOf(row, now).map(({ action, primary }) => {
          const updating = action === "update" && running;
          const blocked = busy || updating || (action === "update" && quota !== null);
          return (
            <Button
              key={action}
              data-action={action}
              variant={primary && !updating && !children ? "primary" : "plain"}
              aria-disabled={blocked || undefined}
              aria-describedby={`row-${row.id}` + (action === "update" && quota && !running ? ` ${quotaId}` : "")}
              onClick={() => !blocked && onAction(action)}
            >
              {t(updating ? "action.updating" : `action.${action}`)}
            </Button>
          );
        })}
      </div>
      {children && <div className="col-span-full">{children}</div>}
    </li>
  );
}
