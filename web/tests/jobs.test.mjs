// What the pages say about a request that ended, and the checks on a statement file.
import { test } from "node:test";
import assert from "node:assert/strict";

import { jobNote, migrateNote, sizeText, statementProblem, STATEMENT_LIMIT, testNote } from "../lib/jobs.ts";

test("a request that worked says so in the words of its job; the others say what the scheduler said", () => {
  assert.deepEqual(jobNote("backup", "ok", null, "en"), { tone: "ok", text: jobNote("backup", "ok", null, "en").text });
  assert.notEqual(jobNote("backup", "ok", null, "en").text, "backup.ok");
  const bad = jobNote("backup", "failed", "The backup did not finish.", "en");
  assert.deepEqual(bad, { tone: "bad", text: "The backup did not finish." });
  assert.notEqual(jobNote("backup", "failed", null, "en").text, "backup.failed"); // its own words when there is no detail
});

test("the test notification shows the reason and keeps the kind of error as a detail", () => {
  assert.deepEqual(testNote("failed", "The server refused the password.\nSMTPAuthenticationError 535", "en"), {
    tone: "bad",
    text: "The server refused the password.",
    technical: "SMTPAuthenticationError 535",
  });
  assert.deepEqual(testNote("ok", "The server accepted the message.", "en"), { tone: "ok", text: "The server accepted the message." });
  assert.equal(testNote("refused", "This channel does not exist.", "en").tone, "bad");
  assert.notEqual(testNote("failed", null, "en").text, "test.failed");
});

test("the database update says how many updates were applied", () => {
  assert.match(migrateNote(["a", "b"], "en").text, /2/);
  assert.match(migrateNote(["a"], "en").text, /1/);
  assert.doesNotMatch(migrateNote(["a"], "en").text, /updates were/);
  assert.notEqual(migrateNote([], "en").text, "status.update.none");
});

test("a statement file is checked for its type, emptiness and size before it is sent", () => {
  assert.equal(statementProblem(null, "revolutcsv"), "file.choose");
  assert.equal(statementProblem({ name: "a.csv", size: 10 }, "revolutcsv"), null);
  assert.equal(statementProblem({ name: "A.CSV", size: 10 }, "revolutcsv"), null);
  assert.equal(statementProblem({ name: "a.pdf", size: 10 }, "revolutcsv"), "file.not_csv");
  assert.equal(statementProblem({ name: "a.csv", size: 10 }, "buddybankpdf"), "file.not_pdf");
  assert.equal(statementProblem({ name: "a.PDF", size: 10 }, "buddybankpdf"), null);
  assert.equal(statementProblem({ name: "a.csv", size: 0 }, "revolutcsv"), "file.empty");
  assert.equal(statementProblem({ name: "a.csv", size: STATEMENT_LIMIT }, "revolutcsv"), null);
  assert.equal(statementProblem({ name: "a.csv", size: STATEMENT_LIMIT + 1 }, "revolutcsv"), "file.too_large");
  assert.equal(statementProblem({ name: "a.csv.exe", size: 5 }, "revolutcsv"), "file.not_csv");
});

test("sizes are written in the reader's language", () => {
  assert.equal(sizeText(512, "en"), "512 B");
  assert.equal(sizeText(1536, "en"), "1.5 KB");
  assert.equal(sizeText(1536, "it"), "1,5 KB");
  assert.equal(sizeText(5 * 1024 * 1024, "en"), "5 MB");
});

test("jobNote: a job that worked and has something to add says it in its own words", () => {
  assert.deepEqual(jobNote("status.import", "ok", "12 new movements were added.", "en"), { tone: "ok", text: "12 new movements were added." });
});
