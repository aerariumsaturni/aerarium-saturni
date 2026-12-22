// The time picker of the Schedule page: a cron expression read as "every day at 07:00", and the
// other way round. Whatever the picker cannot say is "custom", and shows the text as it is.

import { t, type Lang } from "./i18n.ts";

export type Plan =
  | { kind: "daily"; time: string }
  | { kind: "weekly"; time: string; days: number[] } // 0 = Sunday … 6 = Saturday, as in cron
  | { kind: "monthly"; time: string; day: number } // 1 … 28: a day every month has
  | { kind: "custom"; cron: string };

export const WEEK = [1, 2, 3, 4, 5, 6, 0] as const; // the order the page shows: Monday first

const two = (n: number) => String(n).padStart(2, "0");
const whole = (s: string) => /^\d{1,2}$/.test(s);

// "1,3-5" -> [1,3,4,5]; null when it is anything else (steps, names, a star).
function weekdays(field: string): number[] | null {
  const days = new Set<number>();
  for (const part of field.split(",")) {
    const m = /^(\d)(?:-(\d))?$/.exec(part);
    if (!m) return null;
    const from = Number(m[1]);
    const to = m[2] === undefined ? from : Number(m[2]);
    if (from > 7 || to > 7 || from > to) return null;
    for (let d = from; d <= to; d++) days.add(d % 7);
  }
  return [...days].sort((a, b) => a - b);
}

export function parseCron(cron: string): Plan {
  const custom: Plan = { kind: "custom", cron };
  const f = cron.trim().split(/\s+/);
  if (f.length !== 5 || !whole(f[0]) || !whole(f[1])) return custom;
  const minute = Number(f[0]);
  const hour = Number(f[1]);
  if (minute > 59 || hour > 23) return custom;
  const time = `${two(hour)}:${two(minute)}`;
  const [, , dom, month, dow] = f;
  if (month !== "*") return custom;
  if (dom === "*" && dow === "*") return { kind: "daily", time };
  if (dom === "*") {
    const days = weekdays(dow);
    if (!days || days.length === 0) return custom;
    return days.length === 7 ? { kind: "daily", time } : { kind: "weekly", time, days };
  }
  if (dow === "*" && whole(dom)) {
    const day = Number(dom);
    if (day >= 1 && day <= 28) return { kind: "monthly", time, day };
  }
  return custom;
}

// null when the plan is not complete (no time, no day): the page then keeps the Save button off.
export function buildCron(plan: Plan): string | null {
  if (plan.kind === "custom") return plan.cron.trim() || null;
  const m = /^([01]\d|2[0-3]):([0-5]\d)$/.exec(plan.time);
  if (!m) return null;
  const at = `${Number(m[2])} ${Number(m[1])}`;
  if (plan.kind === "daily") return `${at} * * *`;
  if (plan.kind === "monthly") return plan.day >= 1 && plan.day <= 28 ? `${at} ${plan.day} * *` : null;
  const days = [...new Set(plan.days)].filter((d) => d >= 0 && d <= 6).sort((a, b) => a - b);
  if (days.length === 0) return null;
  return days.length === 7 ? `${at} * * *` : `${at} * * ${days.join(",")}`;
}

const LOCALE: Record<Lang, string> = { en: "en-US", it: "it-IT" };

// A Sunday of a known week, formatted: the name of day `d` in the language.
export function dayName(d: number, lang: Lang): string {
  return new Intl.DateTimeFormat(LOCALE[lang], { weekday: "long", timeZone: "UTC" }).format(new Date(Date.UTC(2023, 0, 1 + d)));
}

function list(names: string[], lang: Lang): string {
  return new Intl.ListFormat(LOCALE[lang], { style: "long", type: "conjunction" }).format(names);
}

// "Every day at 07:00", "Every Monday and Thursday at 09:00", "On day 1 of every month at 08:00".
export function describe(plan: Plan, lang: Lang): string {
  if (plan.kind === "custom") return t(lang, "schedule.plan.custom", { cron: plan.cron });
  if (plan.kind === "daily") return t(lang, "schedule.plan.daily", { time: plan.time });
  if (plan.kind === "monthly") return t(lang, "schedule.plan.monthly", { day: plan.day, time: plan.time });
  const names = WEEK.filter((d) => plan.days.includes(d)).map((d) => dayName(d, lang));
  return t(lang, "schedule.plan.weekly", { days: list(names, lang), time: plan.time });
}
