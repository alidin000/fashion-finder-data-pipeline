import assert from "node:assert/strict";
import test from "node:test";
import { resultsHeading } from "./results.ts";

test("heads the results with the words searched, or says where they came from", () => {
  assert.deepEqual(resultsHeading("text", " fekete kabát "), { lead: "Results for", subject: "“fekete kabát”" });
  assert.deepEqual(resultsHeading("text", ""), { lead: "", subject: "Your finds" });
  assert.deepEqual(resultsHeading("photo", "ignored"), { lead: "", subject: "Like your photo" });
});

test("deals say so in the heading", () => {
  assert.deepEqual(resultsHeading("text", "", true), { lead: "", subject: "Deals right now" });
  assert.deepEqual(resultsHeading("text", "kabát", true), { lead: "Deals for", subject: "“kabát”" });
});
