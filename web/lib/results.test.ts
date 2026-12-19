import assert from "node:assert/strict";
import test from "node:test";
import { filterSummary, resultsHeading } from "./results.ts";
import { EMPTY_SEARCH } from "./search-url.ts";

// Intl puts a no-break space between thousands; compare with plain spaces.
const plain = (value: string) => value.replace(/\u00a0/g, " ");
const shops = (key: string) => ({ reserved: "Reserved" })[key] ?? key;

test("heads the results with the words searched, or says where they came from", () => {
  assert.deepEqual(resultsHeading("text", " fekete kabát "), { lead: "Results for", subject: "“fekete kabát”" });
  assert.deepEqual(resultsHeading("text", ""), { lead: "", subject: "Your finds" });
  assert.deepEqual(resultsHeading("photo", "ignored"), { lead: "", subject: "Like your photo" });
});

test("repeats every filter the search used, budget read from the words included", () => {
  const state = { ...EMPTY_SEARCH, category: "coats", colour: " fekete ", size: "M", maxPrice: "15000", source: "reserved" };
  assert.equal(plain(filterSummary(state, shops)), "Coats · fekete · size M · under 15 000 Ft · Reserved");
  assert.equal(filterSummary(EMPTY_SEARCH, shops), "");
  // A shop the page has no name for still shows, as its key.
  assert.equal(filterSummary({ ...EMPTY_SEARCH, source: "newshop" }, shops), "newshop");
});

test("deals say so: in the heading without words, in the summary with them", () => {
  assert.deepEqual(resultsHeading("text", "", true), { lead: "", subject: "Deals right now" });
  assert.deepEqual(resultsHeading("text", "kabát", true), { lead: "Deals for", subject: "“kabát”" });
  assert.equal(filterSummary({ ...EMPTY_SEARCH, query: "kabát", onSale: true, source: "reserved" }, shops), "Reserved · on sale only");
  assert.equal(filterSummary({ ...EMPTY_SEARCH, onSale: true }, shops), "");
});
