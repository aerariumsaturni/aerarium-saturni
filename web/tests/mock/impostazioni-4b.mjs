// Le pagine di 4b del servizio finto (control-mock.mjs): avvisi, orari, AI, backup, generali, stato.
// Dati inventati; i testi sono quelli veri di control/locales. `contesto` viene da control-mock.mjs.
//
// Chiavi di `flow` (POST /__mock {"flow": {...}}):
//   test        ok | auth | address | unknown_host | unreachable | timeout | tls | http | smtp | not_configured | other
//   testMs      durata della prova di avviso (default 1500)
//   backup      ok | failed     backupMs: durata (default 2500)      dumps: n (default 6)   nodumps: true
//   lastBackup  ok | failed | never
//   checks      ok | problems | unreadable   (lo stato del controllo)   pending: lista di nomi | null (non si sa)
//   migrate     ok | <codice di errore>      migrateMs
//   import      ok | nothing | nobank | failed     importMs      upload: <codice di errore>
//   protect     true: l'interruttore «chiedi la password» e' acceso
//   running     true: un'esecuzione di «backup» in corso a lungo
// GET /__mock/b mostra gli ultimi valori salvati e le richieste.

export function creaImpostazioni4b(ctx) {
  const { tr, json, rifiuta, fra, pausa, lingua, impostaLingua, base: baseUrl } = ctx;
  let valori, richieste, prossimo, flow;

  const DEF = {
    // [chiave, gruppo, tipo, valore, origine, opzioni]
    core: [
      ["APP_NAME", "core", "str", "Aerarium Saturni"], ["APP_LANGUAGE", "core", "str", "en"], ["APP_TIMEZONE", "core", "str", "Europe/Rome", "env"],
      ["DISPLAY_CCY_DEFAULT", "display", "str", "EUR"], ["DISPLAY_CCY_ALLOWED", "display", "list", "EUR,CHF"], ["APP_BASE_URL", "core", "url", ""],
      ["TOPUP_OWNER_NAMES", "analytics", "list", "Mario Rossi"], ["DASHBOARD_LOGIN_REQUIRED", "core", "bool", "false"],
      ["FONTI_CARTA_PAYPAL", "analytics", "list", ""], ["PAYPAL_TOLLERANZA_CAMBIO", "analytics", "str", "0.05"],
      ["PAYPAL_FINESTRA_GIORNI", "analytics", "int", "7"], ["PAYPAL_MATURAZIONE_GIORNI", "analytics", "int", "10"],
    ],
    monitor: [["MONITOR_INTERVAL_MINUTES", "monitor", "int", "15"], ["MONITOR_DISK_ALERT_PERCENT", "monitor", "int", "85"], ["CONSENT_WARNING_DAYS", "monitor", "int", "7"]],
    scheduler: [
      ["SCHEDULE_INGEST", "scheduler", "str", "0 7 * * *", "env"], ["SCHEDULE_BACKUP", "scheduler", "str", "30 7 * * *"], ["SCHEDULE_GATE_PAYPAL", "scheduler", "str", "45 7 * * *"],
      ["SCHEDULE_GATE_CASH", "scheduler", "str", "0 9 * * 1"], ["SCHEDULE_GATE_FX", "scheduler", "str", "15 9 * * 1"], ["SCHEDULE_REPORT", "scheduler", "str", "0 8 1 * *"],
      ["SCHEDULER_JOB_TIMEOUT_MINUTES", "scheduler", "int", "120"], ["INGESTION_SKIP", "scheduler", "list", ""],
    ],
    backup: [["BACKUP_RETENTION_DAYS", "backup", "int", "14"], ["BACKUP_GPG_RECIPIENT", "backup", "str", ""]],
    ai: [
      ["AI_LLM_PROVIDER", "ai", "str", "none"], ["AI_CLAUDE_BIN", "ai", "str", "claude"], ["AI_CLAUDE_MODEL", "ai", "str", "claude-sonnet-4-6"], ["AI_CLAUDE_TIMEOUT_S", "ai", "int", "180"],
      ["ANTHROPIC_API_KEY", "ai", "str", "", "default", { secret: true }], ["AI_ANTHROPIC_MODEL", "ai", "str", "claude-haiku-5-5"], ["AI_ANTHROPIC_TIMEOUT_S", "ai", "int", "120"],
    ],
  };
  const TIPI_AVVISO = ["source_broken", "source_recovered", "consent_expiring", "manual_upload_rejected", "monthly_report", "monthly_report_manual_banner", "monthly_report_resend"];
  const SENZA_CANALI = ["monthly_report_manual_banner"];
  for (const t of TIPI_AVVISO) {
    const U = t.toUpperCase();
    (DEF[`notify`] ??= []).push([`NOTIFY_${U}_ENABLED`, `notify:${t}`, "bool", t === "monthly_report_resend" ? "false" : "true"]);
    if (!SENZA_CANALI.includes(t)) DEF.notify.push([`NOTIFY_${U}_CHANNELS`, `notify:${t}`, "list", "email"]);
  }
  DEF.notify.push(
    ["NOTIFY_EMAIL_SMTP_HOST", "notify:email", "str", "smtp.example.com", "env"], ["NOTIFY_EMAIL_SMTP_PORT", "notify:email", "int", "587"],
    ["NOTIFY_EMAIL_SMTP_USER", "notify:email", "str", "mario@example.com", "env"], ["NOTIFY_EMAIL_SMTP_PASSWORD", "notify:email", "str", "invented-pw-xy", "env", { secret: true }],
    ["NOTIFY_EMAIL_SMTP_STARTTLS", "notify:email", "bool", "true"], ["NOTIFY_EMAIL_FROM", "notify:email", "email", "alerts@example.com", "env"], ["NOTIFY_EMAIL_TO", "notify:email", "email", ""],
    ["NOTIFY_WEBHOOK_URL", "notify:webhook", "url", "", "default", { secret: true }],
  );
  // Senza valore predefinito (control: "optional"): un campo svuotato si toglie, non si salva vuoto.
  const OPZIONALI = ["APP_BASE_URL", "TOPUP_OWNER_NAMES", "FONTI_CARTA_PAYPAL", "INGESTION_SKIP", "BACKUP_GPG_RECIPIENT", "ANTHROPIC_API_KEY",
    "NOTIFY_WEBHOOK_URL", "NOTIFY_EMAIL_SMTP_HOST", "NOTIFY_EMAIL_SMTP_USER", "NOTIFY_EMAIL_SMTP_PASSWORD", "NOTIFY_EMAIL_FROM", "NOTIFY_EMAIL_TO"];
  const TUTTE = Object.values(DEF).flat();
  const GRUPPI_PROVIDER = /^provider:/;

  function azzera() {
    flow = {};
    richieste = new Map();
    prossimo = 1000;
    valori = Object.fromEntries(TUTTE.map(([k, , , v, s]) => [k, { v, s: s ?? "default" }]));
  }
  azzera();

  const vera = (v) => /^(1|true|yes|on)$/i.test(v);
  const voce = ([k, gruppo, tipo, , , o = {}]) => {
    const v = valori[k];
    const base = { key: k, group: gruppo, type: tipo, label: tr(`setting.${k}.label`), help: tr(`setting.${k}.help`), set: !!v.v, secret: !!o.secret, source: v.s, env_only: false, allow_empty: k.startsWith("SCHEDULE_"), optional: OPZIONALI.includes(k), error: null };
    if (o.secret) return { ...base, masked: v.v ? `••••${v.v.slice(-2)}` : null };
    return { ...base, value: k === "APP_LANGUAGE" ? lingua() : k === "APP_BASE_URL" && baseUrl() ? baseUrl() : v.v };
  };

  function elenco(gruppo) {
    return TUTTE.filter((d) => (gruppo ? d[1] === gruppo || (gruppo === "core" && ["display", "analytics"].includes(d[1])) || (gruppo === "scheduler" && d[1] === "scheduler") : true)).map(voce);
  }

  function errore(k, v) {
    const def = TUTTE.find((d) => d[0] === k);
    if (!def) return tr("control.invalid.unknown");
    if (def[2] === "int" && !/^\d+$/.test(v)) return tr("control.invalid.int_min", { minimum: 1, maximum: "" });
    if (def[2] === "email" && v && !/^[^@\s]+@[^@\s]+$/.test(v)) return tr("control.invalid.email");
    if (def[2] === "bool" && !/^(true|false)$/i.test(v)) return tr("control.invalid.bool");
    if (k.startsWith("SCHEDULE_") && v && v.trim().split(/\s+/).length !== 5) return tr("control.invalid.schedule");
    if (k === "AI_LLM_PROVIDER" && !["none", "claude", "anthropic-api", "mock", "ollama"].includes(v)) return tr("control.invalid.ai_provider");
    if (k === "APP_TIMEZONE" && !/^[A-Za-z_]+(\/[A-Za-z_]+)?$/.test(v)) return tr("control.invalid.timezone");
    if (!v.trim() && !k.startsWith("SCHEDULE_")) return tr("control.invalid.empty");
    return null;
  }

  // --- stato del controllo ---------------------------------------------------------------------
  function controllo() {
    const problemi = flow.checks === "problems";
    const pending = "pending" in flow ? flow.pending : problemi ? ["016-control.sql"] : [];
    const f = (id, fam, status, params = {}) => ({ id, status, title: tr(`control.status.title.${fam}`, params),
      fix: status === "pass" ? "" : tr(`control.status.fix.${fam}.${status}`, params), technical: status === "pass" ? "" : `${id}: ${status}` });
    const lista = [
      f("config.required", "config_required", "pass"), f("config.file", "config_file", flow.checks === "unreadable" ? "fail" : "pass"), f("config.values", "config_values", "pass"), f("db.reachable", "db_reachable", "pass"),
      f("db.migrations", "db_migrations", pending?.length ? "fail" : "pass"), f("providers.enabled", "providers_enabled", "pass"),
      f("provider.ibkr.settings", "provider_settings", problemi ? "fail" : "pass", { name: "Interactive Brokers" }),
      f("notify.source_broken", "notify_source_broken", problemi ? "warn" : "pass"), f("scheduler.heartbeat", "scheduler_heartbeat", "pass"), f("monitor.heartbeat", "monitor_heartbeat", problemi ? "warn" : "pass"),
      f("control.reachable", "control_reachable", "pass"), f("control.password", "control_password", "pass"), f("ai.provider", "ai_provider", problemi ? "fail" : "pass"),
    ];
    return { version: "0.1.0", checks: lista, pending };
  }

  // --- orari -----------------------------------------------------------------------------------
  const ETICHETTE = { ingest: "SCHEDULE_INGEST", backup: "SCHEDULE_BACKUP", "gate-paypal": "SCHEDULE_GATE_PAYPAL", "gate-cassa": "SCHEDULE_GATE_CASH", "gate-valuta": "SCHEDULE_GATE_FX", report: "SCHEDULE_REPORT" };
  const DEFAULTS = { ingest: "0 7 * * *", backup: "30 7 * * *", "gate-paypal": "45 7 * * *", "gate-cassa": "0 9 * * 1", "gate-valuta": "15 9 * * 1", report: "0 8 1 * *" };
  function orari() {
    const jobs = Object.entries(ETICHETTE).map(([id, chiave]) => {
      const cron = valori[chiave].v;
      const domani = (h, m) => { const d = new Date(Date.now() + 86_400_000); d.setUTCHours(h, m, 0, 0); return d.toISOString().replace("Z", "+00:00"); };
      const parti = cron.trim().split(/\s+/);
      return { id, setting: chiave, label: tr(`control.job.${id}`), help: tr(`control.job.${id}.help`), cron, enabled: !!cron.trim(), invalid: false, default: DEFAULTS[id], source: valori[chiave].s,
        next_run: cron.trim() ? domani(+parti[1] % 24, +parti[0] % 60) : null, last_run: id === "report" ? null : fra(0, -3), last_status: id === "gate-cassa" ? "failed" : id === "report" ? null : "ok", last_known: true };
    });
    return { timezone: valori.APP_TIMEZONE.v, jobs };
  }

  // --- richieste di lavori -----------------------------------------------------------------------
  const nuova = (job, durata, esito, detail = null) => {
    const id = prossimo++;
    richieste.set(id, { job, fine: Date.now() + durata, esito, detail });
    return id;
  };
  const DETTAGLI_PROVA = { auth: "auth", address: "address", unknown_host: "unknown_host", unreachable: "unreachable", timeout: "timeout", tls: "tls", http: "http", smtp: "smtp", not_configured: "not_configured", other: "other" };
  const TECNICI = { auth: "SMTPAuthenticationError 535", address: "SMTPRecipientsRefused", unknown_host: "gaierror", unreachable: "ConnectionRefusedError", timeout: "TimeoutError", tls: "SSLError", http: "HTTPError 404", smtp: "SMTPResponseException 554", not_configured: "ChannelNotConfigured", other: "RuntimeError" };

  function dumps() {
    if (flow.nodumps) return [];
    const n = flow.dumps ?? 6;
    const out = [];
    for (let i = 0; i < n; i++) {
      const d = new Date(Date.now() - i * 86_400_000);
      const stamp = `${d.getUTCFullYear()}${String(d.getUTCMonth() + 1).padStart(2, "0")}${String(d.getUTCDate()).padStart(2, "0")}-073000`;
      for (const [db, size] of [["metabase", 1_900_000], ["fintech", 4_300_000 + i * 7000]]) {
        out.push({ name: `${db}-${stamp}.dump${valori.BACKUP_GPG_RECIPIENT.v ? ".gpg" : ""}`, database: db, size, at: `${d.toISOString().slice(0, 10)}T07:30:00+00:00`, encrypted: !!valori.BACKUP_GPG_RECIPIENT.v });
      }
    }
    return out;
  }

  // Risponde se la rotta e' una delle sue; null altrimenti.
  async function rotta(req, res, url, grezzo, dati) {
    const p = decodeURIComponent(url.pathname);
    const chiave = `${req.method} ${p}`;
    const gruppo = url.searchParams.get("group");
    if (chiave === "GET /__mock/b") return json(res, 200, { valori, richieste: [...richieste.entries()] });
    if (chiave === "GET /settings" && !(gruppo && GRUPPI_PROVIDER.test(gruppo)) && gruppo !== "core-only") {
      return json(res, 200, elenco(gruppo));
    }
    if (chiave === "PUT /settings" && !(gruppo && GRUPPI_PROVIDER.test(gruppo))) {
      const errori = {};
      for (const [k, v] of Object.entries(dati.set ?? {})) { const e = errore(k, String(v)); if (e) errori[k] = e; }
      if (Object.keys(errori).length) return rifiuta(res, 422, "invalid_settings", { fields: errori });
      for (const [k, v] of Object.entries(dati.set ?? {})) { valori[k] = { v: String(v).trim(), s: "page" }; if (k === "APP_LANGUAGE") impostaLingua(v); }
      for (const k of dati.remove ?? []) valori[k] = { v: "", s: "page" };
      for (const k of dati.reset ?? []) { const d = TUTTE.find((x) => x[0] === k); valori[k] = { v: d?.[3] ?? "", s: d?.[4] ?? "default" }; }
      return json(res, 200, elenco(gruppo));
    }
    if (chiave === "GET /schedule") return json(res, 200, orari());
    if (chiave === "GET /backups") {
      const lista = dumps();
      const last = { never: null, failed: { at: fra(0, -3), status: "failed" } }[flow.lastBackup] ?? { at: fra(0, -3), status: "ok" };
      return json(res, 200, { dumps: lista, total: lista.length, retention_days: +valori.BACKUP_RETENTION_DAYS.v, encrypted: lista[0]?.encrypted ?? null, last_run: last });
    }
    if (chiave === "GET /status") { await pausa(flow.statusMs ?? 300); return json(res, 200, controllo()); }
    if (chiave === "POST /jobs/migrate") {
      await pausa(flow.migrateMs ?? 600);
      if (flow.migrate && flow.migrate !== "ok") return rifiuta(res, flow.migrate === "migration_failed" ? 500 : 409, flow.migrate);
      const fatti = controllo().pending ?? [];
      flow.pending = []; flow.checks = flow.checks === "problems" ? "ok" : flow.checks;
      return json(res, 200, { applied: fatti });
    }
    let m = p.match(/^\/jobs\/(backup|doctor|notify-test|import-statement)$/);
    if (m && req.method === "POST") {
      if (m[1] === "backup") {
        if (flow.running) return json(res, 202, { request_id: nuova("backup", 600_000, "ok") });
        return json(res, 202, { request_id: nuova("backup", flow.backupMs ?? 2500, flow.backup ?? "ok", flow.backup === "failed" ? tr("scheduler.request.backup_failed", { code: 1 }) : null) });
      }
      if (m[1] === "notify-test") {
        const e = flow.test ?? "ok";
        const detail = e === "ok" ? tr(`notify.test.ok.${dati.channel}`) : `${tr(`notify.test.${DETTAGLI_PROVA[e]}`, { status: 404 })}\n${TECNICI[e]}`;
        return json(res, 202, { request_id: nuova("notify-test", flow.testMs ?? 1500, e === "ok" ? "ok" : "failed", detail) });
      }
      return json(res, 202, { request_id: nuova(m[1], 800, "ok") });
    }
    m = p.match(/^\/uploads\/statement\/(revolutcsv|buddybankpdf)$/);
    if (m && req.method === "POST") {
      await pausa(300);
      if (flow.upload) return rifiuta(res, 422, flow.upload, {}, { type: m[1] === "revolutcsv" ? "CSV" : "PDF" });
      if (req.headers["content-type"] !== (m[1] === "revolutcsv" ? "text/csv" : "application/pdf")) return rifiuta(res, 415, "wrong_file_type", {}, { type: "CSV" });
      const [esito, chiave] = { ok: ["ok", "import_done"], nothing: ["ok", "import_nothing_new"], nobank: ["refused", "import_no_bank"] }[flow.import ?? "ok"] ?? ["failed", "import_failed"];
      return json(res, 202, { request_id: nuova("import-statement", flow.importMs ?? 2000, esito, tr(`scheduler.request.${chiave}`, { code: 4, count: 12 })) });
    }
    m = p.match(/^\/requests\/(\d+)$/);
    if (m && req.method === "GET" && richieste.has(+m[1])) {
      const r = richieste.get(+m[1]);
      if (Date.now() < r.fine) return json(res, 200, { status: "running", detail: null });
      return json(res, 200, { status: r.esito, detail: r.detail });
    }
    return null;
  }

  return { rotta, azzera, flow: (f) => { flow = { ...flow, ...f }; if ("protect" in f) valori.DASHBOARD_LOGIN_REQUIRED = { v: String(!!f.protect), s: "page" }; }, protetta: () => vera(valori.DASHBOARD_LOGIN_REQUIRED.v) };
}
