"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import type { ConnectorRow as Row, SettingItem } from "@/lib/control";
import { canAddBank, keepOrder, orderRows, outcomeOf, problemText, type Action, type Note } from "@/lib/connectors";
import ConnectBank from "./ConnectBank";
import ConnectorRow from "./ConnectorRow";
import { Button } from "./Fields";
import ManageConnector from "./ManageConnector";
import { Panel } from "./Panel";
import { useSettings } from "./SettingsShell";
import TurnOff from "./TurnOff";
import UploadStatement from "./UploadStatement";
import { useRequests } from "./useRequests";

// The connectors page: one row for each bank and source, what is wrong first. One panel at a time
// opens under the row it belongs to; adding a bank opens at the top, because the row it starts
// from disappears once a bank is connected.

type Open = { kind: "add" } | { kind: "renew" | "manage" | "upload" | "off"; id: string };

const focusRow = (id: string) => document.getElementById(`row-${id}`)?.focus();
const onRow = (id: string) => `/connectors/${encodeURIComponent(id)}`;

export default function Connectors() {
  const { t, lang, call } = useSettings();
  const [rows, setRows] = useState<Row[] | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [zone, setZone] = useState<string | null>(null);
  const [now, setNow] = useState(() => new Date());
  const [open, setOpen] = useState<Open | null>(null);
  const [busy, setBusy] = useState<Record<string, boolean>>({}); // rows waiting for an answer
  const [notes, setNotes] = useState<Record<string, Note>>({});
  const [asked, setAsked] = useState<Record<string, number>>({}); // updates started here
  const ended = useRef(new Set<number>()); // a list read just before the end still names them
  const opener = useRef<HTMLElement | null>(null);
  const addButton = useRef<HTMLButtonElement>(null);
  const title = useRef<HTMLHeadingElement>(null);
  const latest = useRef(0);
  const refreshed = useRef(0);
  const panelOpen = useRef(false);
  useEffect(() => {
    panelOpen.current = open !== null;
    if (!open) setRows((all) => all && orderRows(all)); // the order waited for the panel to close
  }, [open]);

  const note = useCallback((id: string, value: Note | null) => {
    setNotes(({ [id]: _, ...others }) => (value ? { ...others, [id]: value } : others));
  }, []);

  const load = useCallback(async () => {
    const turn = ++latest.current;
    const r = await call("/connectors");
    if (turn !== latest.current) return; // a newer answer is on its way
    setNow(new Date());
    if (r.ok && Array.isArray(r.body)) {
      const fresh = orderRows(r.body);
      setRows((all) => (all && panelOpen.current ? keepOrder(fresh, all.map((row) => row.id)) : fresh));
      setProblem(null);
    } else if (r.status !== 401) {
      setProblem(problemText(r.body, lang)); // 401: the shell is already showing the login
    }
  }, [call, lang]);

  useEffect(() => {
    void load();
    void call("/settings?group=core").then((r) => {
      const zone = r.ok && Array.isArray(r.body) && (r.body as SettingItem[]).find((s) => s.key === "APP_TIMEZONE")?.value;
      if (zone) setZone(zone);
    });
    // Coming back to the tab or to the window: often both events, one reading.
    const visible = () => {
      if (document.hidden || Date.now() - refreshed.current < 1000) return;
      refreshed.current = Date.now();
      void load();
    };
    document.addEventListener("visibilitychange", visible);
    window.addEventListener("focus", visible);
    const clock = setInterval(() => setNow(new Date()), 30_000); // "Available again at" comes to an end
    return () => {
      document.removeEventListener("visibilitychange", visible);
      window.removeEventListener("focus", visible);
      clearInterval(clock);
    };
  }, [call, load]);

  // --- updates
  const requestOf = (row: Row): number | null =>
    asked[row.id] ?? (row.request_id !== null && !ended.current.has(row.request_id) ? row.request_id : null);
  const running = (rows ?? []).map(requestOf).filter((id): id is number => id !== null);
  useRequests(running, (id, end) => {
    ended.current.add(id);
    for (const row of rows ?? []) if (asked[row.id] === id || row.request_id === id) note(row.id, outcomeOf(end.status, end.detail, lang));
    setAsked((all) => Object.fromEntries(Object.entries(all).filter(([, request]) => request !== id)));
    void load();
  });
  // --- panels
  const show = (panel: Open) => {
    if (!open) opener.current = document.activeElement as HTMLElement | null;
    setOpen(panel);
  };
  const close = () => {
    const from = open;
    setOpen(null);
    // After the panel has gone: back to the button that opened it, or to its row.
    setTimeout(() => {
      if (opener.current?.isConnected) opener.current.focus();
      else if (from && "id" in from) focusRow(from.id);
      else (addButton.current ?? title.current)?.focus(); // "Add a bank" was away while its panel was open
      opener.current = null;
    });
  };

  // The button pressed may not be there after the change: the focus then goes to the row.
  const settle = async (id: string) => {
    await load();
    setTimeout(() => {
      if (document.activeElement === document.body) focusRow(id);
    });
  };

  async function act(row: Row, action: Action) {
    if (busy[row.id]) return;
    if (action === "connect") return show({ kind: "add" });
    if (action === "turn_off") return show({ kind: "off", id: row.id });
    if (action === "renew" || action === "manage" || action === "upload") {
      opener.current = document.activeElement as HTMLElement | null;
      note(row.id, null);
      return setOpen({ kind: action, id: row.id });
    }
    setBusy((all) => ({ ...all, [row.id]: true }));
    note(row.id, null);
    const r = await (action === "update"
      ? call(`${onRow(row.id)}/update`, { method: "POST" })
      : call(`${onRow(row.id)}/enabled`, { method: "POST", body: { enabled: true } }));
    setBusy(({ [row.id]: _, ...others }) => others);
    if (!r.ok) note(row.id, { tone: "bad", text: problemText(r.body, lang) });
    else if (action === "update") setAsked((all) => ({ ...all, [row.id]: r.body.request_id }));
    else note(row.id, { tone: "ok", text: t("row.turned_on") });
    await settle(row.id);
  }

  const panelOf = (row: Row) => {
    if (!open || !("id" in open) || open.id !== row.id) return null;
    if (open.kind === "renew" && row.bank) {
      return <ConnectBank key="renew" bank={{ name: row.bank, country: row.country }} label={row.name} missing={row.missing} zone={zone} onChanged={load} onClose={close} />;
    }
    if (open.kind === "upload") return <UploadStatement name={row.name} onChanged={load} onClose={close} />;
    if (open.kind === "manage") {
      return (
        <ManageConnector
          row={row}
          onChanged={load}
          onClose={close}
          onRenew={row.actions.includes("renew") ? () => setOpen({ kind: "renew", id: row.id }) : undefined}
          onTurnOff={row.actions.includes("turn_off") ? () => setOpen({ kind: "off", id: row.id }) : undefined}
        />
      );
    }
    if (open.kind === "off") {
      return (
        <TurnOff
          name={row.name}
          path={`${onRow(row.id)}/enabled`}
          onCancel={close}
          onDone={async () => {
            note(row.id, { tone: "ok", text: t("row.turned_off") });
            await load();
            close();
          }}
        />
      );
    }
    return null;
  };

  const adding = open?.kind === "add";
  return (
    <section aria-labelledby="connectors-title" className="font-sans text-[13px] text-text [&_button]:text-[13px] [&_button]:tracking-normal">
      <div className="flex items-start justify-between gap-3 pb-3.5 mob:pt-1">
        <div className="min-w-0">
          <h2 ref={title} id="connectors-title" tabIndex={-1} className="focus:outline-none text-[18px] font-medium leading-snug text-strong">
            {t("connectors.title")}
          </h2>
          <p className="text-text2">{t("connectors.intro")}</p>
        </div>
        {rows && canAddBank(rows) && !adding && (
          <Button ref={addButton} data-action="add" onClick={() => show({ kind: "add" })} className="shrink-0">
            {t("connectors.add")}
          </Button>
        )}
      </div>
      {adding && (
        <div className="pb-4">
          <ConnectBank
            missing={rows?.find((r) => r.provider === "enablebanking")?.missing ?? []}
            zone={zone}
            onChanged={load}
            onClose={close}
          />
        </div>
      )}
      <div role="alert">
        {problem && (
          <div className="flex flex-col items-start gap-3 border-t border-rowline py-3.5">
            <p>{t("connectors.error")} {problem}</p>
            <Button onClick={load}>{t("retry")}</Button>
          </div>
        )}
      </div>
      {rows === null && !problem && (
        <Line>{t("loading")}</Line>
      )}
      {rows?.length === 0 && <Line>{t("connectors.empty")}</Line>}
      {rows && rows.length > 0 && (
        <ul aria-label={t("connectors.title")}>
          {rows.map((row) => (
            <ConnectorRow
              key={row.id}
              row={row}
              now={now}
              zone={zone}
              running={requestOf(row) !== null}
              busy={busy[row.id] === true}
              note={notes[row.id] ?? null}
              onAction={(action) => act(row, action)}
              onClosed={async () => {
                await settle(row.id);
                note(row.id, { tone: "ok", text: t("left.done") });
              }}
            >
              {panelOf(row)}
            </ConnectorRow>
          ))}
        </ul>
      )}
    </section>
  );
}

function Line({ children }: { children: React.ReactNode }) {
  return <p className="border-t border-rowline py-3.5 text-text2">{children}</p>;
}
