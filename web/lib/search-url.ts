// A text search as the page address, so reload, Back and a shared link bring it back.
// Photo searches stay out of the address: the photo only ever leaves the browser to be searched.

export const CATEGORIES = ["jackets", "coats", "dresses", "sweaters", "shirts", "blouses", "tops", "trousers", "jeans", "skirts", "shorts", "shoes", "bags", "accessories"] as const;
export const SORTS = ["relevance", "price-asc", "price-desc", "recent"] as const;
export type Sort = (typeof SORTS)[number];

export type SearchState = {
  query: string;
  category: string;
  colour: string;
  size: string;
  maxPrice: string;
  source: string;
  // null: the page chooses, best match with words and cheapest first without.
  sort: Sort | null;
  look: boolean;
};

export const EMPTY_SEARCH: SearchState = { query: "", category: "", colour: "", size: "", maxPrice: "", source: "", sort: null, look: false };

// Shared links are typed by people and bots alike: keep text short and drop values the form cannot show.
const MAX_TEXT = 200;
const text = (value: string | null) => (value ?? "").trim().slice(0, MAX_TEXT);
const oneOf = <T extends string>(list: readonly T[], value: string | null): T | null => (list as readonly string[]).includes(value ?? "") ? (value as T) : null;

export function isSort(value: string | null): value is Sort {
  return oneOf(SORTS, value) !== null;
}

// Only what was chosen, always in this order, so the same search always has the same address.
export function searchToUrl(state: SearchState): string {
  const params = new URLSearchParams();
  if (state.query.trim()) params.set("q", state.query.trim());
  if (state.category) params.set("category", state.category);
  if (state.colour.trim()) params.set("colour", state.colour.trim());
  if (state.size.trim()) params.set("size", state.size.trim());
  if (state.maxPrice) params.set("max_price", state.maxPrice);
  if (state.source) params.set("source", state.source);
  if (state.sort) params.set("sort", state.sort);
  if (state.look) params.set("look", "1");
  return params.toString();
}

// Null when the address holds nothing to search for, so the page stays on its start state.
export function searchFromUrl(search: string): SearchState | null {
  const params = new URLSearchParams(search);
  const state: SearchState = {
    query: text(params.get("q")),
    category: oneOf(CATEGORIES, params.get("category")) ?? "",
    colour: text(params.get("colour")),
    size: text(params.get("size")),
    maxPrice: /^\d{1,9}$/.test(params.get("max_price") ?? "") ? (params.get("max_price") as string) : "",
    source: /^[a-z0-9_-]{1,40}$/.test(params.get("source") ?? "") ? (params.get("source") as string) : "",
    sort: oneOf(SORTS, params.get("sort")),
    look: params.get("look") === "1",
  };
  const hasSearch = state.query || state.category || state.colour || state.size || state.maxPrice || state.source;
  return hasSearch ? state : null;
}
