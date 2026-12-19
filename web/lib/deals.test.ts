import assert from "node:assert/strict";
import test from "node:test";
import { dealLabels, parseDeal } from "./deals.ts";

const huf = (amount: string) => amount.replace(/\B(?=(\d{3})+$)/g, " ");

test("a shop's sale shows its percent, the old price and says it is the shop's", () => {
  const deal = parseDeal({ was: "14990", percent: 33, basis: "shop" });
  assert.deepEqual(deal, { was: "14990", percent: 33, basis: "shop" });
  const labels = dealLabels(deal!, huf);
  assert.equal(labels.badge, "−33%");
  assert.equal(labels.was, "Was 14 990 Ft");
  assert.match(labels.source, /^On sale at the shop/);
});

test("a drop we only tracked ourselves is never passed off as the shop's sale", () => {
  const labels = dealLabels(parseDeal({ was: "20000", percent: 20, basis: "tracked", since: "2026-12-18T00:00:00Z" })!, huf);
  assert.match(labels.source, /^Price drop we tracked/);
  assert.doesNotMatch(labels.source, /at the shop/);
});

test("anything the page cannot show honestly is no deal", () => {
  for (const bad of [null, "50%", {}, { was: "14990", percent: 0, basis: "shop" }, { was: "14990", percent: 95, basis: "shop" }, { was: "14990", percent: 33.5, basis: "shop" }, { was: "1e9", percent: 33, basis: "shop" }, { was: "<b>", percent: 33, basis: "shop" }, { was: "14990", percent: 33, basis: "guess" }]) {
    assert.equal(parseDeal(bad), null, JSON.stringify(bad));
  }
});
