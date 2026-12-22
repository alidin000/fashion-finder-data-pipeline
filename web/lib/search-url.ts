// A text search as the page address, so reload, Back and a shared link bring it back.
// Photo searches stay out of the address: the photo only ever leaves the browser to be searched.

export const CATEGORIES = ["jackets", "coats", "dresses", "sweaters", "shirts", "blouses", "tops", "trousers", "jeans", "skirts", "shorts", "shoes", "bags", "accessories"] as const;
export const SORTS = ["relevance", "price-asc", "price-desc", "recent", "discount"] as const;
export type Sort = (typeof SORTS)[number];
// Who the clothes are for; the API reads these from words like "men's" or "női" too.
export const GENDERS = ["women", "men", "kids"] as const;
export type Gender = (typeof GENDERS)[number];

export type SearchState = {
  query: string;
  category: string;
  colour: string;
  size: string;
  // "" or one of GENDERS.
  gender: string;
  // Whole forints as digits, or "" for no limit.
  minPrice: string;
  maxPrice: string;
  source: string;
  // Only offers on sale: the shop's own sale price, or a drop our price history saw.
  onSale: boolean;
  // null: the page chooses (see effectiveSort).
  sort: Sort | null;
  look: boolean;
};

export const EMPTY_SEARCH: SearchState = { query: "", category: "", colour: "", size: "", gender: "", minPrice: "", maxPrice: "", source: "", onSale: false, sort: null, look: false };

/**
 * A newly typed search starts clean: its words, a budget typed with them, and the look switch.
 * Filters, the sale toggle and the order of the last search do not carry over, so typing after
 * clothes on sale with "Men" chosen is a fresh search, not "deals for these words, men only".
 */
export function typedSearch(input: { query: string; maxPrice: string }, look: boolean): SearchState {
  return { ...EMPTY_SEARCH, query: input.query, maxPrice: input.maxPrice, look };
}

// Clothes on sale: the On sale filter alone. A plain search with an address, /?on_sale=1, which
// the Deals page's Fashion link and links to the old in-page Deals tab open.
export const ON_SALE_SEARCH: SearchState = { ...EMPTY_SEARCH, onSale: true };

/**
 * The order when the shopper picked none: biggest discount for deals, best match for words,
 * cheapest first otherwise. "Best match" without words means nothing, so it falls back the same way.
 */
export function effectiveSort(state: Pick<SearchState, "query" | "sort" | "onSale">): Sort {
  const hasQuery = Boolean(state.query.trim());
  if (state.sort && (hasQuery || state.sort !== "relevance")) return state.sort;
  if (state.onSale) return "discount";
  return hasQuery ? "relevance" : "price-asc";
}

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
  if (state.gender) params.set("gender", state.gender);
  if (state.minPrice) params.set("min_price", state.minPrice);
  if (state.maxPrice) params.set("max_price", state.maxPrice);
  if (state.source) params.set("source", state.source);
  if (state.onSale) params.set("on_sale", "1");
  if (state.sort) params.set("sort", state.sort);
  if (state.look) params.set("look", "1");
  return params.toString();
}

const forints = (value: string | null) => (/^\d{1,9}$/.test(value ?? "") ? String(Number(value)) : "");

// Null when the address holds nothing to search for, so the page stays on its start state.
// Addresses from before gender and min_price existed still open: missing values mean "any".
export function searchFromUrl(search: string): SearchState | null {
  const params = new URLSearchParams(search);
  const state: SearchState = {
    query: text(params.get("q")),
    category: oneOf(CATEGORIES, params.get("category")) ?? "",
    colour: text(params.get("colour")),
    size: text(params.get("size")).slice(0, 40),
    gender: oneOf(GENDERS, params.get("gender")) ?? "",
    minPrice: forints(params.get("min_price")),
    maxPrice: forints(params.get("max_price")),
    source: /^[a-z0-9_-]{1,40}$/.test(params.get("source") ?? "") ? (params.get("source") as string) : "",
    onSale: params.get("on_sale") === "1",
    sort: oneOf(SORTS, params.get("sort")),
    look: params.get("look") === "1",
  };
  const hasSearch = state.query || state.category || state.colour || state.size || state.gender || state.minPrice || state.maxPrice || state.source || state.onSale;
  return hasSearch ? state : null;
}
