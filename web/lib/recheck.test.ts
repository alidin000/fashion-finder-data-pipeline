import assert from "node:assert/strict";
import test from "node:test";
import { parseRecheck, recheckNote, staleOfferIds, withRechecked } from "./recheck.ts";

const now = new Date("2026-12-19T12:00:00Z");
const hoursAgo = (hours: number) => new Date(now.getTime() - hours * 3_600_000).toISOString();
const offer = (id: number, checkedHoursAgo: number, price = "14990") => ({ id, price_amount: price, last_checked_at: hoursAgo(checkedHoursAgo) });
const format = (amount: string) => Number(amount).toLocaleString("hu-HU");

test("asks only for stale offers on screen, in order, once each, up to the limit", () => {
  const items = [offer(1, 9), offer(2, 2), offer(3, 7), { id: 4 }, offer(5, 30), offer(6, 6.5)];
  // Three at a time by default (RECHECK_PER_BATCH), so a page of results makes few slow calls.
  assert.deepEqual(staleOfferIds(items, now, 6, new Set()), [1, 3, 5]);
  assert.deepEqual(staleOfferIds(items, now, 6, new Set([1, 5])), [3, 6]);
  assert.deepEqual(staleOfferIds(items, now, 6, new Set(), 10), [1, 3, 5, 6]);
  assert.deepEqual(staleOfferIds(items, now, 6, new Set(), 2), [1, 3]);
  assert.deepEqual(staleOfferIds([{ id: 7, last_checked_at: "not a time" }], now, 6, new Set()), []);
});

test("a new price replaces the card's price and keeps its place in the list", () => {
  const items = [offer(1, 9), offer(2, 9)];
  const answer = parseRecheck<ReturnType<typeof offer>>({ result: "updated", offer: { ...offer(2, 0), price_amount: "12990" }, previous_price: "14990" });
  assert.ok(answer);
  const next = withRechecked(items, answer);
  assert.deepEqual(next.map((item) => [item.id, item.price_amount]), [[1, "14990"], [2, "12990"]]);
  assert.equal(next[1].last_checked_at, hoursAgo(0));
  assert.deepEqual(recheckNote(answer, format), { kind: "changed", text: `Was ${format("14990")} Ft` });
});

test("a gone or sold-out offer is marked, and failures change nothing", () => {
  const items = [offer(1, 9)];
  for (const result of ["gone", "unavailable"]) {
    const answer = parseRecheck<ReturnType<typeof offer>>({ result, offer: null });
    assert.ok(answer);
    assert.equal(withRechecked(items, answer), items);
    assert.equal(recheckNote(answer, format)?.kind, "gone");
  }
  for (const result of ["failed", "busy", "skipped", "fresh", "unchanged"]) {
    const answer = parseRecheck({ result, offer: offer(1, 9) });
    assert.ok(answer);
    assert.equal(recheckNote(answer, format), null);
  }
  assert.equal(parseRecheck({ result: "exploded" }), null);
  assert.equal(parseRecheck("nope"), null);
});
