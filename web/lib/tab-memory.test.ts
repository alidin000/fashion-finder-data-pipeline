import assert from "node:assert/strict";
import test from "node:test";
import { createTabMemory, KEEP_MS, MAX_KEPT, tabHref } from "./tab-memory.ts";

function memoryAt(start = 1_000_000) {
  const clock = { now: start };
  return { clock, memory: createTabMemory(() => clock.now) };
}

test("going back to a tab shows what it showed, only for the same tab and address", () => {
  const { memory } = memoryAt();
  memory.remember("search", "?q=jeans", { items: [1, 2] });
  memory.remember("deals", "?type=home", { items: [3] });
  assert.deepEqual(memory.recall("search", "?q=jeans"), { items: [1, 2] });
  assert.deepEqual(memory.recall("deals", "?type=home"), { items: [3] });
  assert.equal(memory.recall("search", "?q=shoes"), null);
  assert.equal(memory.recall("deals", "?q=jeans"), null);
});

test("results older than a quarter of an hour are asked for again, counted from when the API sent them", () => {
  const { clock, memory } = memoryAt();
  memory.remember("search", "?q=jeans", "page");
  clock.now += KEEP_MS;
  assert.equal(memory.recall("search", "?q=jeans"), "page");
  clock.now += 1;
  assert.equal(memory.recall("search", "?q=jeans"), null);
  // Shown again from memory and kept again with their own time, they do not live longer.
  const fetchedAt = clock.now;
  memory.remember("deals", "", "deals");
  clock.now += KEEP_MS - 1;
  memory.remember("deals", "", "deals", fetchedAt);
  clock.now += 2;
  assert.equal(memory.recall("deals", ""), null);
});

test("only the latest few addresses are kept", () => {
  const { memory } = memoryAt();
  for (let index = 0; index <= MAX_KEPT; index += 1) memory.remember("search", `?q=${index}`, index);
  assert.equal(memory.recall("search", "?q=0"), null);
  assert.equal(memory.recall("search", "?q=1"), 1);
  assert.equal(memory.recall("search", `?q=${MAX_KEPT}`), MAX_KEPT);
});

test("each tab link returns to that tab's last address, and the start page clears the search one", () => {
  const { memory } = memoryAt();
  let changes = 0;
  const stop = memory.subscribe(() => (changes += 1));
  assert.equal(tabHref("search", "/", memory.lastAddress("search")), "/");
  memory.remember("search", "?q=jeans", "page");
  memory.remember("deals", "?type=home&min_discount=40", "deals");
  assert.equal(tabHref("search", "/", memory.lastAddress("search")), "/?q=jeans#results");
  assert.equal(tabHref("deals", "/deals", memory.lastAddress("deals")), "/deals?type=home&min_discount=40");
  memory.remember("search", "?q=jeans", "more pages"); // same address: no change to announce
  assert.equal(changes, 2);
  memory.visit("search", "");
  assert.equal(tabHref("search", "/", memory.lastAddress("search")), "/");
  assert.equal(changes, 3);
  stop();
  memory.visit("search", "?q=shoes");
  assert.equal(changes, 3);
});
