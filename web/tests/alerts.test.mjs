// The Alerts page: types and channels from the list of settings. Invented data.
import { test } from "node:test";
import assert from "node:assert/strict";

import { alertRows, channelFields, channelList, isSetUp, withChannel } from "../lib/alerts.ts";

const item = (key, group, extra = {}) => ({ key, group, type: "str", label: key, help: "", set: false, secret: false, source: "default", env_only: false, error: null, value: "", ...extra });
const list = [
  item("NOTIFY_SOURCE_BROKEN_ENABLED", "notify:source_broken", { type: "bool", value: "true" }),
  item("NOTIFY_SOURCE_BROKEN_CHANNELS", "notify:source_broken", { type: "list", value: "email" }),
  item("NOTIFY_MONTHLY_REPORT_MANUAL_BANNER_ENABLED", "notify:monthly_report_manual_banner", { type: "bool" }),
  item("NOTIFY_EMAIL_SMTP_HOST", "notify:email", { set: true }),
  item("NOTIFY_EMAIL_FROM", "notify:email", { set: true }),
  item("NOTIFY_EMAIL_TO", "notify:email"),
  item("REPORT_SMTP_HOST", "notify:email", { env_only: true }),
  item("NOTIFY_WEBHOOK_URL", "notify:webhook", { set: true, secret: true }),
];

test("every alert type is a row, with its channels when it has them", () => {
  const rows = alertRows(list);
  assert.deepEqual(rows.map((r) => r.type), ["SOURCE_BROKEN", "MONTHLY_REPORT_MANUAL_BANNER"]);
  assert.equal(rows[0].channels.key, "NOTIFY_SOURCE_BROKEN_CHANNELS");
  assert.equal(rows[1].channels, null);
});

test("a channel's fields are its own and never the older .env names", () => {
  assert.deepEqual(channelFields(list, "email").map((s) => s.key), ["NOTIFY_EMAIL_SMTP_HOST", "NOTIFY_EMAIL_FROM", "NOTIFY_EMAIL_TO"]);
  assert.deepEqual(channelFields(list, "webhook").map((s) => s.key), ["NOTIFY_WEBHOOK_URL"]);
});

test("a channel is set up when what it needs is set", () => {
  assert.equal(isSetUp(list, "email"), false); // no recipient yet
  assert.equal(isSetUp(list, "webhook"), true);
});

test("the list of channels is read and written in a fixed order", () => {
  assert.deepEqual(channelList("webhook, email"), ["email", "webhook"]);
  assert.deepEqual(channelList(""), []);
  assert.deepEqual(channelList(undefined), []);
  assert.equal(withChannel("email", "webhook", true), "email,webhook");
  assert.equal(withChannel("webhook", "email", true), "email,webhook");
  assert.equal(withChannel("email,webhook", "email", false), "webhook");
  assert.equal(withChannel("email", "email", false), "");
  assert.equal(withChannel("", "webhook", true), "webhook");
  assert.equal(withChannel("email,ntfy", "email", false), "ntfy"); // a channel set in .env stays
});
