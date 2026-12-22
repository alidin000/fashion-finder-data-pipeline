import assert from "node:assert/strict";
import test from "node:test";
import { getRedirectUrl, getRewrittenUrl, unstable_getResponseFromNextConfig } from "next/experimental/testing/server.js";
import nextConfig from "../next.config.ts";
import { DEAL_TYPES, dealsFromUrl, EMPTY_DEALS } from "./all-deals.ts";
import { ON_SALE_SEARCH, searchFromUrl } from "./search-url.ts";
import { ADMIN_API } from "./admin.ts";
import { ADMIN_SECTION, clothingSaleHref, SECTIONS } from "./sections.ts";

// Runs an address through next.config.ts's redirects and rewrites, as the server would.
const SITE = "https://fashion-finder.test";
const open = (path: string) => unstable_getResponseFromNextConfig({ url: `${SITE}${path}`, nextConfig });
const tab = (key: string) => SECTIONS.find((section) => section.key === key)!;

test("the header has two tabs, the clothing search and Deals, and each opens its own page", async () => {
  assert.deepEqual(SECTIONS.map((section) => section.key), ["search", "deals"]);
  assert.equal(new Set(SECTIONS.map((section) => section.href)).size, SECTIONS.length);
  for (const section of SECTIONS) {
    const response = await open(section.href);
    assert.equal(getRedirectUrl(response), null, `${section.label} is redirected`);
  }
});

test("an old All deals link lands on the Deals tab for good, with its filters", async () => {
  const filters = { ...EMPTY_DEALS, type: "home" as const, query: "bögre", minDiscount: "40", sort: "price-asc" as const };
  for (const path of ["/all-deals", "/all-deals?type=home&q=b%C3%B6gre&min_discount=40&sort=price-asc"]) {
    const response = await open(path);
    assert.equal(response.status, 308, path);
    const landed = new URL(getRedirectUrl(response)!);
    assert.equal(landed.origin, SITE);
    assert.equal(landed.pathname, tab("deals").href);
    assert.deepEqual(dealsFromUrl(landed.search), path.includes("?") ? filters : EMPTY_DEALS);
    // Where it lands is not sent on again.
    assert.equal(getRedirectUrl(await open(`${landed.pathname}${landed.search}`)), null);
  }
});

test("the deals API keeps its address and still reaches the API", async () => {
  const response = await open("/api/v1/all-deals?type=home&limit=24");
  assert.equal(getRedirectUrl(response), null);
  const target = new URL(getRewrittenUrl(response)!);
  assert.equal(target.pathname, "/api/v1/all-deals");
  assert.equal(target.searchParams.get("type"), "home");
});

test("an old Deals tab link stays a clothing search with On sale on", async () => {
  assert.equal(getRedirectUrl(await open("/?on_sale=1")), null);
  assert.deepEqual(searchFromUrl("?on_sale=1"), ON_SALE_SEARCH);
});

test("only Fashion deals link to the clothing search, which opens on sale with its results in view", async () => {
  const href = clothingSaleHref("fashion")!;
  const link = new URL(href, SITE);
  assert.equal(link.pathname, tab("search").href);
  assert.deepEqual(searchFromUrl(link.search), ON_SALE_SEARCH);
  assert.equal(link.hash, "#results");
  assert.equal(getRedirectUrl(await open(`${link.pathname}${link.search}`)), null);
  for (const type of ["", ...DEAL_TYPES.filter((key) => key !== "fashion")] as const) assert.equal(clothingSaleHref(type), null, type || "all");
});

test("the admin pages are their own, kept out of search engines, and reach the API through this origin", async () => {
  assert.ok(!SECTIONS.some((section) => section.href === ADMIN_SECTION.href), "Admin is not a public tab");
  for (const path of [ADMIN_SECTION.href, ADMIN_SECTION.shopsHref, `${ADMIN_SECTION.shopsHref}?failing=1`]) {
    const response = await open(path);
    assert.equal(getRedirectUrl(response), null, path);
    assert.equal(getRewrittenUrl(response), null, path);
    assert.equal(response.headers.get("x-robots-tag"), "noindex, nofollow", path);
  }
  for (const section of SECTIONS) assert.equal((await open(section.href)).headers.get("x-robots-tag"), null, section.label);
  // The session cookie is set and read on this origin; the rewrite carries the call to the API.
  for (const path of ["session", "login", "pipelines/clothes/start"]) {
    const target = new URL(getRewrittenUrl(await open(`${ADMIN_API}/${path}`))!);
    assert.equal(target.pathname, `/api/v1/admin/${path}`);
  }
});
