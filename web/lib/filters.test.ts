import assert from "node:assert/strict";
import test from "node:test";
import { activeFilters, droppedText, moveUnderstood, normalisePrice, parseFacets, parseUnderstood, rescueFilters, showingText, visibleSizes, withoutFilter, withoutFilters } from "./filters.ts";
import { EMPTY_SEARCH, searchToUrl } from "./search-url.ts";

// Intl puts a no-break space between thousands (Hungarian groups five digits and up); compare with plain spaces.
const plain = (value: string) => value.replace(/\u00a0/g, " ");
const shops = (key: string) => ({ reserved: "Reserved", ccc: "CCC" })[key] ?? key;
const sizes = (...values: [string, number][]) => values.map(([value, count]) => ({ value, label: value, count }));

test("reads the contract's facets, prices given as strings included", () => {
  const facets = parseFacets({
    sources: [{ value: "ccc", label: "CCC", count: 120 }],
    categories: [{ value: "shoes", count: 300 }],
    sizes: [{ value: "S", count: 52 }, { value: "40", count: 31 }],
    genders: [{ value: "women", count: 10 }, { value: "men", count: 40 }, { value: "kids", count: 12 }],
    colours: [{ value: "black", count: 80 }],
    on_sale: 37,
    price: { min: "1990", max: "89990" },
  });
  assert.deepEqual(facets, {
    sources: [{ value: "ccc", label: "CCC", count: 120 }],
    categories: [{ value: "shoes", label: "shoes", count: 300 }],
    sizes: sizes(["S", 52], ["40", 31]),
    genders: [{ value: "women", label: "women", count: 10 }, { value: "men", label: "men", count: 40 }, { value: "kids", label: "kids", count: 12 }],
    colours: [{ value: "black", label: "black", count: 80 }],
    onSale: 37,
    price: { min: 1990, max: 89990 },
  });
});

test("bad facets are dropped entry by entry, never trusted whole", () => {
  assert.equal(parseFacets(null), null);
  assert.equal(parseFacets("facets"), null);
  assert.equal(parseFacets([]), null);
  const facets = parseFacets({
    sources: [{ value: "ccc", count: -1 }, { value: "", count: 3 }, { value: "hm", count: "9" }, { value: "zara", count: 0 }, { value: "zara", count: 4 }, { value: "zara", count: 7 }, null, "ccc"],
    // A category the page cannot put in its address would be lost on reload.
    categories: [{ value: "../admin", count: 5 }, { value: "coats", count: 2.5 }, { value: "jeans", count: 8 }],
    sizes: "S,M",
    // Out of order and with a stranger: back to women, men, kids, zero counts kept.
    genders: [{ value: "kids", count: 0 }, { value: "aliens", count: 9 }, { value: "women", count: 4 }],
    colours: Array.from({ length: 60 }, (_, index) => ({ value: `c${index}`, count: 1 })),
    on_sale: -3,
    price: { min: "90000", max: "100" },
  });
  assert.deepEqual(facets?.sources, [{ value: "zara", label: "zara", count: 4 }]);
  assert.deepEqual(facets?.categories, [{ value: "jeans", label: "jeans", count: 8 }]);
  assert.deepEqual(facets?.sizes, []);
  assert.deepEqual(facets?.genders.map((entry) => [entry.value, entry.count]), [["women", 4], ["kids", 0]]);
  assert.equal(facets?.colours.length, 40);
  assert.equal(facets?.onSale, null);
  assert.equal(facets?.price, null);
});

test("reads how the words were understood, and nothing it cannot use", () => {
  assert.deepEqual(parseUnderstood({ query: "football shoes", words: ["football", "shoes"], gender: "men", size: "42", dropped: [] }), { query: "football shoes", gender: "men", size: "42", dropped: [] });
  assert.deepEqual(parseUnderstood({ query: " ruha ", gender: "unisex", size: "", dropped: ["piros", 7, ""] }), { query: "ruha", gender: null, size: null, dropped: ["piros"] });
  assert.equal(parseUnderstood(undefined), null);
  assert.equal(parseUnderstood({ gender: "men" }), null);
});

test("men's football shoes 42 moves Men and size 42 into the filters and keeps the rest as words", () => {
  const sent = { ...EMPTY_SEARCH, query: "men's football shoes 42", maxPrice: "20000" };
  const moved = moveUnderstood(sent, { query: "football shoes", gender: "men", size: "42", dropped: [] }, true);
  assert.deepEqual(moved, { next: { ...sent, query: "football shoes", gender: "men", size: "42" }, rerun: false });
  // The next request sends them as filters, and the address says so.
  assert.equal(searchToUrl(moved!.next), "q=football+shoes&size=42&gender=men&max_price=20000");
  assert.equal(showingText(moved!.next), "football shoes · Men · size 42");
});

test("words that name another size than the chosen one win only in a typed search, which runs again", () => {
  const sent = { ...EMPTY_SEARCH, query: "sneakers 40", size: "42" };
  const understood = { query: "sneakers", gender: null, size: "40", dropped: [] };
  assert.deepEqual(moveUnderstood(sent, understood, true), { next: { ...sent, query: "sneakers", size: "40" }, rerun: true });
  // From a link or a filter change the results used the chosen size: leave the words alone.
  assert.equal(moveUnderstood(sent, understood, false), null);
});

test("nothing moves when the words held no size or gender, or said what is already chosen", () => {
  const sent = { ...EMPTY_SEARCH, query: "red dress" };
  assert.equal(moveUnderstood(sent, { query: "red dress", gender: null, size: null, dropped: ["red"] }, true), null);
  assert.equal(moveUnderstood(sent, null, true), null);
  assert.equal(moveUnderstood({ ...EMPTY_SEARCH, query: "shoes", gender: "men" }, { query: "shoes", gender: "men", size: null, dropped: [] }, true), null);
  // The same gender, said again in the words: only the words are tidied, no second request.
  assert.deepEqual(moveUnderstood({ ...EMPTY_SEARCH, query: "men's shoes", gender: "men" }, { query: "shoes", gender: "men", size: null, dropped: [] }, false), { next: { ...EMPTY_SEARCH, query: "shoes", gender: "men" }, rerun: false });
});

test("says which words were left out", () => {
  assert.equal(droppedText([]), "");
  assert.equal(droppedText(["red"]), "Nothing matched all your words, so this leaves out “red”.");
  assert.equal(droppedText(["red", "silk", "maxi"]), "Nothing matched all your words, so this leaves out “red”, “silk” and “maxi”.");
});

test("shows the most listed sizes in size order, the chosen one always, and the rest behind More sizes", () => {
  const all = sizes(["XS", 2], ["S", 50], ["M", 60], ["L", 40], ["XL", 3], ["36", 1], ["37", 9], ["38", 20], ["39", 21], ["40", 30], ["41", 25], ["42", 22], ["43", 8], ["44", 7], ["45", 1], ["46", 1]);
  const { shown, hidden } = visibleSizes(all, "", 12);
  assert.deepEqual(shown.map((size) => size.value), ["S", "M", "L", "XL", "37", "38", "39", "40", "41", "42", "43", "44"]);
  assert.equal(hidden, 4);
  // A rare chosen size stays visible, in its place.
  assert.deepEqual(visibleSizes(all, "46", 12).shown.map((size) => size.value).slice(-2), ["44", "46"]);
  // A chosen size the results no longer list still shows, so it can be seen and removed.
  assert.deepEqual(visibleSizes(sizes(["S", 5], ["M", 6]), "XXL").shown, [{ value: "XXL", label: "XXL", count: 0 }, ...sizes(["S", 5], ["M", 6])]);
  // One or two more than the limit are not worth a button.
  assert.equal(visibleSizes(all.slice(0, 14), "", 12).hidden, 0);
});

test("reads prices the way people type them", () => {
  assert.equal(normalisePrice("15 000"), "15000");
  assert.equal(normalisePrice("15\u00a0000 Ft"), "15000");
  assert.equal(normalisePrice("15.000"), "15000");
  assert.equal(normalisePrice(" 8000huf "), "8000");
  assert.equal(normalisePrice("0050"), "50");
  // Typing on after the box showed the applied "15 000" adds digits, not a broken group.
  assert.equal(normalisePrice("15\u00a00000"), "150000");
  assert.equal(normalisePrice(""), "");
  assert.equal(normalisePrice("   "), "");
  assert.equal(normalisePrice("-5"), null);
  assert.equal(normalisePrice("15k"), null);
  assert.equal(normalisePrice("1234567890"), null);
  assert.equal(normalisePrice("12,5"), null);
});

test("every chosen filter is one chip; removing it keeps the words, the order and the other filters", () => {
  const state = { ...EMPTY_SEARCH, query: "football shoes", gender: "men", size: "42", category: "shoes", colour: "black", minPrice: "5000", maxPrice: "15000", source: "reserved", onSale: true, sort: "price-asc" as const };
  const chips = activeFilters(state, shops);
  assert.deepEqual(chips.map((chip) => [chip.key, plain(chip.label)]), [
    ["gender", "Men"], ["size", "Size 42"], ["category", "Shoes"], ["colour", "Black"], ["minPrice", "From 5000 Ft"], ["maxPrice", "Up to 15 000 Ft"], ["source", "Reserved"], ["onSale", "On sale only"],
  ]);
  assert.deepEqual(withoutFilter(state, "size"), { ...state, size: "" });
  assert.deepEqual(withoutFilter(state, "onSale"), { ...state, onSale: false });
  assert.deepEqual(withoutFilters(state), { ...EMPTY_SEARCH, query: "football shoes", sort: "price-asc" });
  assert.deepEqual(activeFilters(EMPTY_SEARCH, shops), []);
});

test("when nothing matched, offers to remove only the filters whose counts promise offers", () => {
  const state = { ...EMPTY_SEARCH, query: "boots", size: "42", category: "shoes", source: "ccc", minPrice: "5000", maxPrice: "6000" };
  const facets = parseFacets({ sizes: [{ value: "38", count: 4 }], categories: [], sources: [{ value: "hm", count: 2 }], genders: [], colours: [], on_sale: 0, price: { min: "1990", max: "8990" } });
  const rescues = rescueFilters(state, facets, shops);
  assert.deepEqual(rescues.map((rescue) => rescue.label), ["Remove size 42", "Remove the price limit", "Remove CCC"]);
  assert.deepEqual(rescues[1].next, { ...state, minPrice: "", maxPrice: "" });
  assert.deepEqual(rescueFilters(state, null, shops), []);
});
