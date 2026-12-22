import assert from "node:assert/strict";
import test from "node:test";
import { appendDeals, dealCountText, dealsFromUrl, dealsHeading, dealsRequest, dealsToUrl, EMPTY_DEALS, formatHuf, parseDealFacets, parseDealItem, parseDealsPage, typeChips, withoutDealFilters } from "./all-deals.ts";

const ITEM = {
  id: 1,
  source_key: "emag",
  source_name: "eMAG",
  title: "Vezeték nélküli fejhallgató",
  category: null,
  price_amount: "21190",
  currency: "HUF",
  deal: { was: "25990", percent: 18, basis: "shop" },
  source_url: "https://www.emag.hu/p/1",
  image_urls: ["https://img.example/1.jpg"],
  availability_status: "in_stock",
  last_checked_at: "2026-12-22T10:39:34+00:00",
  type: "electronics",
  type_label: "Electronics",
};

test("a shared address brings back the same filters, Hungarian words included", () => {
  const state = { type: "electronics" as const, query: "fülhallgató", source: "emag", minDiscount: "40", minPrice: "5000", maxPrice: "30000", sort: "price-asc" as const };
  assert.deepEqual(dealsFromUrl(`?${dealsToUrl(state)}`), state);
});

test("the same filters always write the same address, and every deal is the bare tab", () => {
  assert.equal(dealsToUrl(EMPTY_DEALS), "");
  assert.equal(dealsToUrl({ ...EMPTY_DEALS, sort: "price-desc", query: " lego ", type: "toys" }), "type=toys&q=lego&sort=price-desc");
  assert.deepEqual(dealsFromUrl("?sort=discount"), EMPTY_DEALS);
});

test("values the form cannot show are dropped, not sent to the API", () => {
  const state = dealsFromUrl("?type=garden&min_discount=35&sort=evil&source=%3Cscript%3E&min_price=-5&max_price=12e3&q=" + "x".repeat(300));
  assert.deepEqual(state, { ...EMPTY_DEALS, query: "x".repeat(200) });
});

test("a lowest price above the highest matches nothing, so both limits go", () => {
  assert.deepEqual(dealsFromUrl("?min_price=30000&max_price=10000&type=food"), { ...EMPTY_DEALS, type: "food" });
});

test("the API request always names the order and page size, and the cursor only for later pages", () => {
  const state = { ...EMPTY_DEALS, type: "home" as const, minDiscount: "20" };
  assert.equal(dealsRequest(state).toString(), "type=home&min_discount=20&sort=discount&limit=24");
  assert.equal(dealsRequest(state, "abc").get("cursor"), "abc");
});

test("clearing filters keeps the chosen order", () => {
  assert.deepEqual(withoutDealFilters({ ...EMPTY_DEALS, type: "books", query: "harry", sort: "price-asc" }), { ...EMPTY_DEALS, sort: "price-asc" });
});

test("a valid deal is read whole, with only https photos", () => {
  const item = parseDealItem({ ...ITEM, image_urls: ["http://img.example/plain.jpg", "https://img.example/1.jpg", "javascript:alert(1)", 5] });
  assert.deepEqual(item, {
    id: 1, sourceKey: "emag", shop: "eMAG", title: "Vezeték nélküli fejhallgató", category: null, price: "21190",
    deal: { was: "25990", percent: 18, basis: "shop" }, url: "https://www.emag.hu/p/1", images: ["https://img.example/1.jpg"],
    stock: "in_stock", checkedAt: "2026-12-22T10:39:34+00:00", type: "electronics", typeLabel: "Electronics",
  });
});

test("a deal the card cannot show honestly is dropped", () => {
  const bad = [
    { ...ITEM, deal: null },
    { ...ITEM, deal: { was: "25990", percent: 95, basis: "shop" } },
    { ...ITEM, deal: { was: "20000", percent: 18, basis: "shop" }, price_amount: "21190" },
    { ...ITEM, source_url: "javascript:alert(1)" },
    { ...ITEM, source_url: "/relative" },
    { ...ITEM, price_amount: "1e9" },
    { ...ITEM, currency: "EUR" },
    { ...ITEM, title: "   " },
    { ...ITEM, id: "1" },
    { ...ITEM, source_key: "../shop" },
  ];
  for (const raw of bad) assert.equal(parseDealItem(raw), null, JSON.stringify(raw));
});

test("missing extras fall back quietly: shop key as name, stock unknown, an unknown type keeps the API's label", () => {
  const item = parseDealItem({ ...ITEM, source_name: undefined, availability_status: "maybe", last_checked_at: "yesterday", type: "garden", type_label: "Garden", image_urls: undefined });
  assert.equal(item?.shop, "emag");
  assert.equal(item?.stock, "unknown");
  assert.equal(item?.checkedAt, null);
  assert.equal(item?.type, null);
  assert.equal(item?.typeLabel, "Garden");
  assert.deepEqual(item?.images, []);
});

test("a page keeps the deals it can show; counts come only with the first page", () => {
  const page = parseDealsPage({ items: [ITEM, { ...ITEM, id: 2, deal: "50%" }], next_cursor: "c2", facets: null });
  assert.equal(page?.items.length, 1);
  assert.equal(page?.nextCursor, "c2");
  assert.equal(page?.facets, null);
  assert.equal(parseDealsPage({ items: "nope" }), null);
  assert.equal(parseDealsPage("<html>"), null);
  assert.equal(parseDealsPage({ items: [], next_cursor: "" })?.nextCursor, null);
});

test("counts keep known types, real shops and sane discount steps", () => {
  const facets = parseDealFacets({
    types: [{ key: "electronics", label: "Electronics", count: 12 }, { key: "garden", count: 3 }, { key: "electronics", count: 99 }, { key: "toys", count: -1 }],
    shops: [{ key: "emag", name: "eMAG", count: 40 }, { key: "<b>", name: "x", count: 1 }, { key: "idle", name: "Idle", count: 0 }],
    discounts: [{ min: 20, count: 30 }, { min: 200, count: 1 }],
    total: 51,
  });
  assert.deepEqual(facets, { types: [{ key: "electronics", count: 12 }], shops: [{ key: "emag", name: "eMAG", count: 40 }], discounts: [{ min: 20, count: 30 }], total: 51 });
});

test("type chips hide empty types except the chosen one, in a fixed order", () => {
  const facets = parseDealFacets({ types: [{ key: "toys", count: 2 }, { key: "electronics", count: 12 }, { key: "books", count: 0 }], total: 14 });
  assert.deepEqual(typeChips(facets, "").map((chip) => `${chip.key || "all"}:${chip.count}`), ["all:14", "electronics:12", "toys:2"]);
  assert.deepEqual(typeChips(facets, "pets").map((chip) => chip.key), ["", "electronics", "toys", "pets"]);
  // No counts (the request failed): every type stays reachable.
  assert.equal(typeChips(null, "").length, 11);
});

test("the heading and count say what is shown", () => {
  assert.equal(dealsHeading({ type: "", query: "" }), "Every deal");
  assert.equal(dealsHeading({ type: "electronics", query: "tv" }), "Electronics deals for “tv”");
  assert.equal(dealsHeading({ type: "", query: "lego" }), "Deals for “lego”");
  assert.equal(dealCountText(24, 51, true), "24 of 51 deals");
  assert.equal(dealCountText(51, 51, false), "51 deals");
  assert.equal(dealCountText(1, null, false), "1 deal");
  assert.equal(dealCountText(24, null, true), "24 deals so far");
});

test("a next page never shows a deal twice", () => {
  const first = parseDealsPage({ items: [ITEM, { ...ITEM, id: 2 }] })!.items;
  const next = parseDealsPage({ items: [{ ...ITEM, id: 2 }, { ...ITEM, id: 3 }] })!.items;
  assert.deepEqual(appendDeals(first, next).map((item) => item.id), [1, 2, 3]);
});

test("forints are grouped the Hungarian way", () => {
  assert.equal(formatHuf("21190").replace(/\s/g, " "), "21 190");
  assert.equal(formatHuf("14990.50").replace(/\s/g, " "), "14 990,50");
});
