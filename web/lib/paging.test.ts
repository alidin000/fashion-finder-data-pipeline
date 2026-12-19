import assert from "node:assert/strict";
import test from "node:test";
import { countText } from "./paging.ts";

test("says 'so far' only while more results can still load", () => {
  assert.equal(countText(20, true), "20 offers so far");
  assert.equal(countText(87, false), "87 offers");
  assert.equal(countText(1, false), "1 offer");
});
