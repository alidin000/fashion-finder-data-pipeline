import assert from "node:assert/strict";
import test from "node:test";
import { DEALS_SEARCH, EMPTY_SEARCH, effectiveSort, searchFromUrl, searchToUrl } from "./search-url.ts";

test("a shared address brings back the same search, Hungarian text included", () => {
  const search = { query: "fekete kabát", category: "coats", colour: "fekete", size: "M", maxPrice: "20000", source: "reserved", onSale: true, sort: "price-asc" as const, look: true };
  assert.deepEqual(searchFromUrl(`?${searchToUrl(search)}`), search);
});

test("the same search always writes the same address, without empty fields", () => {
  assert.equal(searchToUrl({ ...EMPTY_SEARCH, maxPrice: "15000", query: " red dress " }), "q=red+dress&max_price=15000");
});

test("values the form cannot show are dropped, not searched", () => {
  const state = searchFromUrl("?q=jacket&category=../admin&max_price=12e3&sort=evil&source=%3Cscript%3E&look=yes");
  assert.deepEqual(state, { ...EMPTY_SEARCH, query: "jacket" });
});

test("an address with nothing to search keeps the start state", () => {
  assert.equal(searchFromUrl(""), null);
  assert.equal(searchFromUrl("?sort=price-asc&utm_source=newsletter"), null);
});

test("an overlong shared query is cut, not refused", () => {
  assert.equal(searchFromUrl(`?q=${"a".repeat(500)}`)?.query.length, 200);
});

test("the Deals tab has its own address and sorts by biggest discount until another order is picked", () => {
  assert.equal(searchToUrl(DEALS_SEARCH), "on_sale=1");
  assert.deepEqual(searchFromUrl("?on_sale=1"), DEALS_SEARCH);
  assert.equal(effectiveSort({ query: "", sort: null, onSale: true }), "discount");
  assert.equal(effectiveSort({ query: "kabát", sort: null, onSale: true }), "discount");
  assert.equal(effectiveSort({ query: "kabát", sort: "price-asc", onSale: true }), "price-asc");
  // Leaving the deals brings back the usual order.
  assert.equal(effectiveSort({ query: "kabát", sort: null, onSale: false }), "relevance");
  assert.equal(effectiveSort({ query: "", sort: null, onSale: false }), "price-asc");
  // Best match means nothing without words.
  assert.equal(effectiveSort({ query: " ", sort: "relevance", onSale: true }), "discount");
  assert.equal(effectiveSort({ query: "kabát", sort: "discount", onSale: false }), "discount");
});
