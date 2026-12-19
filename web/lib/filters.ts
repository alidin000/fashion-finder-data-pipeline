// Live filters in the results: what the search API counted in its results (facets), how it read
// the words (understood), and the chips that show and remove each chosen filter.
// The API is a separate system, so everything it sends is checked here before the page uses it.
import { CATEGORIES, EMPTY_SEARCH, GENDERS, type Gender, type SearchState } from "./search-url.ts";

export const GENDER_LABELS: Record<Gender, string> = { women: "Women", men: "Men", kids: "Kids" };

// Colours the toolbar offers when the API sent no colour counts (photo and look searches).
export const BASIC_COLOURS = ["black", "white", "grey", "beige", "brown", "blue", "navy", "green", "red", "pink", "purple", "yellow", "orange"] as const;

export type FacetValue = { value: string; label: string; count: number };
export type Facets = {
  sources: FacetValue[];
  categories: FacetValue[];
  sizes: FacetValue[];
  // Always women, men, kids in that order when present; counts may be 0.
  genders: FacetValue[];
  colours: FacetValue[];
  // Results with "On sale only" on, keeping every other filter.
  onSale: number | null;
  // The price range of the results, ignoring the price filter; null when nothing matched.
  price: { min: number; max: number } | null;
};

export type Understood = { query: string; gender: Gender | null; size: string | null; dropped: string[] };

export type FilterKey = "gender" | "size" | "category" | "colour" | "minPrice" | "maxPrice" | "source" | "onSale";
export type FilterChip = { key: FilterKey; label: string };

const record = (value: unknown): Record<string, unknown> | null => (value && typeof value === "object" && !Array.isArray(value) ? (value as Record<string, unknown>) : null);
const isGender = (value: unknown): value is Gender => typeof value === "string" && (GENDERS as readonly string[]).includes(value);
const count = (value: unknown) => (typeof value === "number" && Number.isInteger(value) && value >= 0 ? value : null);
const shortText = (value: unknown, max: number) => (typeof value === "string" && value.trim() && value.trim().length <= max ? value.trim() : null);

// One facet list: entries without a usable value or count are dropped, the first of a repeated value wins.
function facetList(raw: unknown, { max, keepZero = false, allowed }: { max: number; keepZero?: boolean; allowed?: readonly string[] }): FacetValue[] {
  if (!Array.isArray(raw)) return [];
  const seen = new Set<string>();
  const list: FacetValue[] = [];
  for (const entry of raw) {
    const item = record(entry);
    const value = shortText(item?.value, 80);
    const amount = count(item?.count);
    if (!value || amount === null || seen.has(value) || (allowed && !allowed.includes(value)) || (amount === 0 && !keepZero)) continue;
    seen.add(value);
    list.push({ value, label: shortText(item?.label, 80) ?? value, count: amount });
    if (list.length === max) break;
  }
  return list;
}

function priceRange(raw: unknown): Facets["price"] {
  const range = record(raw);
  // The API sends forints as strings ("1990"); a number is accepted too.
  const read = (value: unknown) => (typeof value === "string" && /^\d+(\.\d+)?$/.test(value.trim()) ? Number(value) : typeof value === "number" && Number.isFinite(value) && value >= 0 ? value : null);
  const min = read(range?.min);
  const max = read(range?.max);
  return min !== null && max !== null && min <= max ? { min: Math.floor(min), max: Math.ceil(max) } : null;
}

/** The first page's `facets`, or null when the response has none (later pages, photo and look searches). */
export function parseFacets(raw: unknown): Facets | null {
  const body = record(raw);
  if (!body) return null;
  const genders = facetList(body.genders, { max: 3, keepZero: true, allowed: GENDERS });
  return {
    sources: facetList(body.sources, { max: 60 }),
    // Only categories the page can put in its address, so a shared link keeps the choice.
    categories: facetList(body.categories, { max: CATEGORIES.length, allowed: CATEGORIES }),
    sizes: facetList(body.sizes, { max: 40 }),
    genders: GENDERS.flatMap((gender) => genders.filter((entry) => entry.value === gender)),
    colours: facetList(body.colours, { max: 40 }),
    onSale: count(body.on_sale),
    price: priceRange(body.price),
  };
}

/** How the API read the words, or null when it did not say. */
export function parseUnderstood(raw: unknown): Understood | null {
  const body = record(raw);
  if (!body || typeof body.query !== "string") return null;
  const dropped = Array.isArray(body.dropped) ? body.dropped.map((word) => shortText(word, 60)).filter((word): word is string => word !== null).slice(0, 10) : [];
  return { query: body.query.trim().slice(0, 200), gender: isGender(body.gender) ? body.gender : null, size: shortText(body.size, 40), dropped };
}

/**
 * Moves who the clothes are for and the size, read from the words, into the filter controls,
 * the way a budget in the words fills the price box. The query becomes the remaining words.
 *
 * The API applies a size or gender from the words only when none was sent. When one was sent and
 * the words say otherwise, the words are newer: `wordsWin` (a search the shopper just typed) takes
 * them and asks for the search to run again; otherwise nothing moves, as the results used the
 * sent filter. Null when nothing changes.
 */
export function moveUnderstood(sent: SearchState, understood: Understood | null, wordsWin: boolean): { next: SearchState; rerun: boolean } | null {
  if (!understood || (!understood.gender && !understood.size)) return null;
  const genderClash = Boolean(understood.gender && sent.gender && understood.gender !== sent.gender);
  const sizeClash = Boolean(understood.size && sent.size.trim() && understood.size !== sent.size.trim());
  if ((genderClash || sizeClash) && !wordsWin) return null;
  const next: SearchState = { ...sent, query: understood.query, gender: understood.gender ?? sent.gender, size: understood.size ?? sent.size };
  const changed = next.query !== sent.query || next.gender !== sent.gender || next.size !== sent.size;
  return changed ? { next, rerun: genderClash || sizeClash } : null;
}

/** "football shoes · Men · size 42": the words and what was read from them. */
export function showingText(state: Pick<SearchState, "query" | "gender" | "size">): string {
  return [state.query.trim(), isGender(state.gender) ? GENDER_LABELS[state.gender] : "", state.size.trim() ? `size ${state.size.trim()}` : ""].filter(Boolean).join(" · ");
}

const quoted = (words: string[]) => {
  const marks = words.map((word) => `“${word}”`);
  return marks.length > 1 ? `${marks.slice(0, -1).join(", ")} and ${marks[marks.length - 1]}` : marks[0];
};

/** What the API left out when no offer matched every word; "" when it kept them all. */
export function droppedText(dropped: string[]): string {
  return dropped.length ? `Nothing matched all your words, so this leaves out ${quoted(dropped)}.` : "";
}

/**
 * The size chips shown before "More sizes": the `limit` most listed sizes, kept in the API's
 * size order (XS…XL, then numbers), and always the chosen one. A list only a little longer
 * than the limit is shown whole. `hidden` is how many wait behind "More sizes".
 */
export function visibleSizes(sizes: FacetValue[], chosen: string, limit = 12): { shown: FacetValue[]; hidden: number } {
  const missing = chosen && !sizes.some((size) => size.value === chosen) ? [{ value: chosen, label: chosen, count: 0 }] : [];
  if (sizes.length <= limit + 2) return { shown: [...missing, ...sizes], hidden: 0 };
  const top = new Set([...sizes].sort((a, b) => b.count - a.count).slice(0, limit).map((size) => size.value));
  if (chosen) top.add(chosen);
  const shown = sizes.filter((size) => top.has(size.value));
  return { shown: [...missing, ...shown], hidden: sizes.length - shown.length };
}

/**
 * A price as typed: "15 000", "15.000 Ft" or "15000" become "15000", and so does "15 0000" typed
 * into a box that showed "15 000"; "" means no limit; null means it cannot be read as whole forints.
 */
export function normalisePrice(raw: string): string | null {
  // Spaces (no-break ones included, which \s covers) only ever group digits here.
  const value = raw.replace(/\s+/g, "").replace(/(ft|huf|forint)\.?$/i, "");
  if (!value) return "";
  const digits = /^\d{1,3}([.,]\d{3})+$/.test(value) ? value.replace(/[.,]/g, "") : value;
  return /^\d{1,9}$/.test(digits) ? String(Number(digits)) : null;
}

const forint = new Intl.NumberFormat("hu-HU", { maximumFractionDigits: 0 });
export const formatForints = (digits: string | number) => `${forint.format(Number(digits))} Ft`;
const capitalised = (value: string) => value.charAt(0).toUpperCase() + value.slice(1);

/** One removable chip per chosen filter, in the toolbar's order. Sort and words are not filters. */
export function activeFilters(state: SearchState, shopName: (key: string) => string): FilterChip[] {
  const chips: (FilterChip | null)[] = [
    isGender(state.gender) ? { key: "gender", label: GENDER_LABELS[state.gender] } : null,
    state.size.trim() ? { key: "size", label: `Size ${state.size.trim()}` } : null,
    state.category ? { key: "category", label: capitalised(state.category) } : null,
    state.colour.trim() ? { key: "colour", label: capitalised(state.colour.trim()) } : null,
    /^\d+$/.test(state.minPrice) ? { key: "minPrice", label: `From ${formatForints(state.minPrice)}` } : null,
    /^\d+$/.test(state.maxPrice) ? { key: "maxPrice", label: `Up to ${formatForints(state.maxPrice)}` } : null,
    state.source ? { key: "source", label: shopName(state.source) } : null,
    state.onSale ? { key: "onSale", label: "On sale only" } : null,
  ];
  return chips.filter((chip): chip is FilterChip => chip !== null);
}

/** The same search without one filter; the words and the order stay. */
export function withoutFilter(state: SearchState, key: FilterKey): SearchState {
  return { ...state, [key]: key === "onSale" ? false : "" };
}

/** The same words and order with every filter cleared. */
export function withoutFilters(state: SearchState): SearchState {
  return { ...EMPTY_SEARCH, query: state.query, sort: state.sort, look: state.look };
}

export type Rescue = { label: string; next: SearchState };

/**
 * Nothing matched: the chosen filters whose removal alone brings offers back, read from the
 * counts, as buttons. A list's counts ignore its own filter, so any count in it means offers wait
 * without that filter. The price range ignores both price limits, so they go together.
 */
export function rescueFilters(state: SearchState, facets: Facets | null, shopName: (key: string) => string): Rescue[] {
  if (!facets) return [];
  const has = (list: FacetValue[]) => list.some((entry) => entry.count > 0);
  const opens: Partial<Record<FilterKey, boolean>> = {
    gender: has(facets.genders),
    size: has(facets.sizes),
    category: has(facets.categories),
    colour: has(facets.colours),
    minPrice: facets.price !== null,
    maxPrice: facets.price !== null,
    source: has(facets.sources),
  };
  const rescues: Rescue[] = [];
  for (const chip of activeFilters(state, shopName)) {
    if (!opens[chip.key]) continue;
    if (chip.key === "minPrice" || chip.key === "maxPrice") {
      if (!rescues.some((rescue) => rescue.label === "Remove the price limit")) rescues.push({ label: "Remove the price limit", next: { ...state, minPrice: "", maxPrice: "" } });
      continue;
    }
    rescues.push({ label: `Remove ${chip.key === "size" ? chip.label.toLowerCase() : chip.label}`, next: withoutFilter(state, chip.key) });
  }
  return rescues;
}
