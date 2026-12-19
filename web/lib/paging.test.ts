import assert from "node:assert/strict";
import test from "node:test";
import { AUTO_PAGES, countText, nextPage } from "./paging.ts";

test("loads pages by itself, then asks once, then stops at the last page", () => {
  assert.equal(nextPage(true, 0), "auto");
  assert.equal(nextPage(true, AUTO_PAGES - 1), "auto");
  // After AUTO_PAGES automatic pages the shopper presses once; the page resets the count to 0.
  assert.equal(nextPage(true, AUTO_PAGES), "button");
  assert.equal(nextPage(false, 0), "end");
  assert.equal(nextPage(false, AUTO_PAGES), "end");
});

test("says 'so far' only while more results can still load", () => {
  assert.equal(countText(20, true), "20 offers so far");
  assert.equal(countText(87, false), "87 offers");
  assert.equal(countText(1, false), "1 offer");
});
