import assert from "node:assert/strict";
import test from "node:test";
import { EMPTY_SEARCH, effectiveSort, ON_SALE_SEARCH, searchFromUrl, searchToUrl, typedSearch } from "./search-url.ts";

test("a shared address brings back the same search, Hungarian text included", () => {
  const search = { query: "fekete kabát", category: "coats", colour: "fekete", size: "M", gender: "women", minPrice: "5000", maxPrice: "20000", source: "reserved", onSale: true, sort: "price-asc" as const, look: true };
  assert.deepEqual(searchFromUrl(`?${searchToUrl(search)}`), search);
});

test("who it is for and a lowest price are in the address, and alone are a search", () => {
  const search = { ...EMPTY_SEARCH, query: "football shoes", size: "42", gender: "men", minPrice: "8000" };
  assert.equal(searchToUrl(search), "q=football+shoes&size=42&gender=men&min_price=8000");
  assert.deepEqual(searchFromUrl("?q=football+shoes&size=42&gender=men&min_price=8000"), search);
  assert.deepEqual(searchFromUrl("?gender=kids"), { ...EMPTY_SEARCH, gender: "kids" });
  assert.deepEqual(searchFromUrl("?min_price=3000"), { ...EMPTY_SEARCH, minPrice: "3000" });
});

test("addresses saved before gender and min_price existed open as before", () => {
  assert.deepEqual(searchFromUrl("?q=kab%C3%A1t&size=M&max_price=15000&on_sale=1"), { ...EMPTY_SEARCH, query: "kabát", size: "M", maxPrice: "15000", onSale: true });
});

test("the same search always writes the same address, without empty fields", () => {
  assert.equal(searchToUrl({ ...EMPTY_SEARCH, maxPrice: "15000", query: " red dress " }), "q=red+dress&max_price=15000");
});

test("values the form cannot show are dropped, not searched", () => {
  const state = searchFromUrl("?q=jacket&category=../admin&max_price=12e3&min_price=-5&gender=unisex&sort=evil&source=%3Cscript%3E&look=yes");
  assert.deepEqual(state, { ...EMPTY_SEARCH, query: "jacket" });
});

test("an address with nothing to search keeps the start state", () => {
  assert.equal(searchFromUrl(""), null);
  assert.equal(searchFromUrl("?sort=price-asc&utm_source=newsletter"), null);
});

test("an overlong shared query is cut, not refused", () => {
  assert.equal(searchFromUrl(`?q=${"a".repeat(500)}`)?.query.length, 200);
});

test("clothes on sale keep the address old Deals links use, biggest discount first until another order is picked", () => {
  assert.equal(searchToUrl(ON_SALE_SEARCH), "on_sale=1");
  assert.deepEqual(searchFromUrl("?on_sale=1"), ON_SALE_SEARCH);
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

test("typing new words after clothes on sale with Men chosen starts a clean search", () => {
  const typed = typedSearch({ query: "fekete kabát", maxPrice: "30000" }, false);
  assert.deepEqual(typed, { ...EMPTY_SEARCH, query: "fekete kabát", maxPrice: "30000" });
  // Not on sale, nobody chosen, best match: the heading says "Results for", not "Deals for".
  assert.equal(typed.onSale, false);
  assert.equal(effectiveSort(typed), "relevance");
  assert.notDeepEqual(typed, { ...ON_SALE_SEARCH, gender: "men", query: "fekete kabát", maxPrice: "30000" });
});
