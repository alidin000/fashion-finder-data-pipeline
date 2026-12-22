import assert from "node:assert/strict";
import test from "node:test";
import { adminRequest, checkLimit, filterShops, formatDuration, hasAdminHint, hasShopFilters, nextRuns, NO_SHOP_FILTERS, parseOverview, parseSession, runBadge, type ShopRow, shopFiltersFromUrl, shopFiltersToUrl, wallTimeIn } from "./admin.ts";

const CLOTHES = [
  { time: "08:17", command: "discover" as const },
  { time: "20:17", command: "refresh" as const },
];
const BUDAPEST = "Europe/Budapest";
const iso = (runs: { at: Date }[]) => runs.map((run) => run.at.toISOString());

test("the next runs are the workflows' Budapest times, in winter and in summer", () => {
  // 07:00 in Budapest (UTC+1): both runs are still ahead today.
  assert.deepEqual(iso(nextRuns(CLOTHES, BUDAPEST, new Date("2026-12-22T06:00:00Z"))), ["2026-12-22T07:17:00.000Z", "2026-12-22T19:17:00.000Z"]);
  // 21:00: the morning run comes first, tomorrow.
  const evening = nextRuns(CLOTHES, BUDAPEST, new Date("2026-12-22T20:00:00Z"));
  assert.deepEqual(iso(evening), ["2026-12-23T07:17:00.000Z", "2026-12-23T19:17:00.000Z"]);
  assert.deepEqual(evening.map((run) => run.command), ["discover", "refresh"]);
  // Summer time (UTC+2).
  assert.deepEqual(iso(nextRuns(CLOTHES, BUDAPEST, new Date("2026-07-01T05:00:00Z"))), ["2026-07-01T06:17:00.000Z", "2026-07-01T18:17:00.000Z"]);
  // The night the clocks go forward: the morning run follows the new offset.
  assert.equal(iso(nextRuns(CLOTHES, BUDAPEST, new Date("2026-03-28T22:00:00Z")))[0], "2026-03-29T06:17:00.000Z");
  // At the exact minute the run is due it counts as started, so the next one is shown.
  assert.equal(iso(nextRuns(CLOTHES, BUDAPEST, new Date("2026-12-22T07:17:00Z")))[0], "2026-12-22T19:17:00.000Z");
  assert.equal(wallTimeIn(BUDAPEST, 2026, 10, 25, 22, 47).toISOString(), "2026-10-25T21:47:00.000Z");
});

test("the Admin tab shows only for the API's sign-in hint", () => {
  assert.equal(hasAdminHint("ff_admin=1"), true);
  assert.equal(hasAdminHint("csrftoken=abc; ff_admin=1; other=2"), true);
  for (const cookies of ["", "ff_admin=0", "ff_admin=", "xff_admin=1", "ff_admin=1x", "csrftoken=ff_admin=1"]) assert.equal(hasAdminHint(cookies), false, cookies);
});

test("admin calls stay on this origin and every post carries the CSRF token", () => {
  const [url, init] = adminRequest("/overview");
  assert.equal(url, "/api/v1/admin/overview");
  assert.equal(init.method, undefined);
  assert.equal(init.credentials, "same-origin");
  assert.equal(init.cache, "no-store");
  const [startUrl, start] = adminRequest("/pipelines/deals/start", { csrfToken: "tok", body: { command: "refresh", limit: 200, source: "" } });
  assert.equal(startUrl, "/api/v1/admin/pipelines/deals/start");
  assert.equal(start.method, "POST");
  assert.deepEqual(start.headers, { Accept: "application/json", "Content-Type": "application/json", "X-CSRFToken": "tok" });
  assert.deepEqual(JSON.parse(String(start.body)), { command: "refresh", limit: 200, source: "" });
  for (const path of ["https://evil.example/x", "//evil.example/x", "/../ingest/offers", "overview", "/shops?x=1"]) assert.throws(() => adminRequest(path), /not an admin path/, path);
});

test("the limit is a whole number in the API's range", () => {
  assert.deepEqual(checkLimit(" 500 ", 20000), { limit: 500 });
  assert.deepEqual(checkLimit("20000", 20000), { limit: 20000 });
  for (const text of ["", "0", "-5", "5e2", "1.5", "20001", "abc"]) assert.ok("error" in checkLimit(text, 20000), text);
});

test("a run's badge says what it is doing or how it ended", () => {
  assert.deepEqual(runBadge({ status: "in_progress", conclusion: "" }), { label: "Running", tone: "active" });
  assert.deepEqual(runBadge({ status: "queued", conclusion: "" }), { label: "Queued", tone: "active" });
  assert.deepEqual(runBadge({ status: "pending", conclusion: "" }), { label: "Waiting", tone: "active" });
  assert.deepEqual(runBadge({ status: "completed", conclusion: "success" }), { label: "Succeeded", tone: "ok" });
  assert.deepEqual(runBadge({ status: "completed", conclusion: "failure" }), { label: "Failed", tone: "bad" });
  assert.deepEqual(runBadge({ status: "completed", conclusion: "timed_out" }), { label: "Timed out", tone: "bad" });
  assert.deepEqual(runBadge({ status: "completed", conclusion: "cancelled" }), { label: "Cancelled", tone: "muted" });
  assert.equal(formatDuration(2760), "46 min");
  assert.equal(formatDuration(3900), "1 h 5 min");
  assert.equal(formatDuration(7200), "2 h");
  assert.equal(formatDuration(40), "40 s");
  assert.equal(formatDuration(null), "");
});

const row = (key: string, extra: Partial<ShopRow> = {}): ShopRow => ({
  key, name: key, pipeline: "clothes", type: "fashion", configStatus: "auto", scheduled: true, crawlable: true, notes: "",
  offers: 0, deals: 0, changes: [], failing: false, checks: 0, idleAfter: 0, latest: null, previous: null, ...extra,
});

test("shop filters combine, and survive a reload through the address", () => {
  const rows = [
    row("reserved", { name: "Reserved", changes: ["big drop"] }),
    row("ikea", { name: "IKEA", pipeline: "deals", type: "home", failing: true, changes: ["now blocked"] }),
    row("zara", { name: "Zara", scheduled: false, configStatus: "blocked" }),
    row("emag", { name: "eMAG", pipeline: "deals", type: "mixed", failing: true }),
    row("butorkiraly", { name: "Bútorkirály", pipeline: "deals", type: "home" }),
  ];
  const keys = (filters: Partial<typeof NO_SHOP_FILTERS>) => filterShops(rows, { ...NO_SHOP_FILTERS, ...filters }).map((shop) => shop.key);
  assert.deepEqual(keys({}), ["reserved", "ikea", "zara", "emag", "butorkiraly"]);
  assert.deepEqual(keys({ changed: true }), ["reserved", "ikea"]);
  assert.deepEqual(keys({ failing: true, pipeline: "deals" }), ["ikea", "emag"]);
  assert.deepEqual(keys({ failing: true, type: "mixed" }), ["emag"]);
  assert.deepEqual(keys({ parked: true }), ["zara"]);
  assert.deepEqual(keys({ query: "butorkir" }), ["butorkiraly"]);
  assert.deepEqual(keys({ query: "BÚTOR" }), ["butorkiraly"]);
  assert.deepEqual(keys({ query: "ik ea" }), ["ikea"]);
  const filters = { query: "ikea", changed: true, failing: true, parked: false, pipeline: "deals" as const, type: "home" };
  assert.deepEqual(shopFiltersFromUrl(`?${shopFiltersToUrl(filters)}`), filters);
  assert.equal(shopFiltersToUrl(NO_SHOP_FILTERS), "");
  assert.equal(hasShopFilters(NO_SHOP_FILTERS), false);
  assert.deepEqual(shopFiltersFromUrl("?pipeline=secrets&type=<b>&failing=yes"), NO_SHOP_FILTERS);
});

test("answers that are not the API's shapes are refused", () => {
  assert.deepEqual(parseSession({ authenticated: false, username: null, csrfToken: "t" }), { authenticated: false, username: null, csrfToken: "t" });
  for (const body of [null, "x", [], { authenticated: "yes", csrfToken: "t" }, { authenticated: true }]) assert.equal(parseSession(body), null);
  assert.equal(parseOverview({ github: {}, catalogue: {}, limits: {}, pipelines: [{ key: "deals" }] }), null);
  assert.equal(parseOverview("<html>"), null);
});
