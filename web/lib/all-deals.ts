// The Deals tab (/deals): discounts from Hungarian shops of every kind, not only fashion.
// Its filters live in the page address, so reload, Back and a shared link bring them back.
// The API is a separate system, so every item and count it sends is checked here first.
import { type Deal, parseDeal } from "./deals.ts";

export const DEAL_TYPES = ["fashion", "electronics", "home", "beauty", "toys", "books", "sport", "pets", "food", "other"] as const;
export type DealType = (typeof DEAL_TYPES)[number];
export const TYPE_LABELS: Record<DealType, string> = { fashion: "Fashion", electronics: "Electronics", home: "Home", beauty: "Beauty", toys: "Toys", books: "Books", sport: "Sport", pets: "Pets", food: "Food", other: "Other" };

// "discount" first: the biggest cut leads unless the shopper picks another order.
export const DEAL_SORTS = ["discount", "price-asc", "price-desc"] as const;
export type DealSort = (typeof DEAL_SORTS)[number];
export const SORT_LABELS: Record<DealSort, string> = { discount: "Biggest discount", "price-asc": "Lowest price", "price-desc": "Highest price" };

// The lowest discounts the form offers; any other value from an address is dropped.
export const DISCOUNT_STEPS = [20, 40, 60] as const;
export const PAGE_SIZE = 24;

export type AllDealsState = {
  type: DealType | "";
  query: string;
  source: string;
  // "" or one of DISCOUNT_STEPS as digits.
  minDiscount: string;
  // Whole forints as digits, or "" for no limit.
  minPrice: string;
  maxPrice: string;
  sort: DealSort;
};

export const EMPTY_DEALS: AllDealsState = { type: "", query: "", source: "", minDiscount: "", minPrice: "", maxPrice: "", sort: "discount" };

const MAX_TEXT = 200;
const SHOP_KEY = /^[a-z0-9_-]{1,40}$/;
const oneOf = <T extends string>(list: readonly T[], value: string | null): T | null => ((list as readonly string[]).includes(value ?? "") ? (value as T) : null);
const forints = (value: string | null) => (/^\d{1,9}$/.test(value ?? "") ? String(Number(value)) : "");

export function isDealType(value: unknown): value is DealType {
  return typeof value === "string" && (DEAL_TYPES as readonly string[]).includes(value);
}

export function isDealSort(value: unknown): value is DealSort {
  return typeof value === "string" && (DEAL_SORTS as readonly string[]).includes(value);
}

/**
 * The filters a page address holds. Links are typed by people and bots alike, so text is kept
 * short and any value the form cannot show is dropped, never sent on to the API. A lowest price
 * above the highest cannot match anything, so both go.
 */
export function dealsFromUrl(search: string): AllDealsState {
  const params = new URLSearchParams(search);
  const discount = params.get("min_discount");
  const source = params.get("source") ?? "";
  let minPrice = forints(params.get("min_price"));
  let maxPrice = forints(params.get("max_price"));
  if (minPrice && maxPrice && Number(minPrice) > Number(maxPrice)) {
    minPrice = "";
    maxPrice = "";
  }
  return {
    type: oneOf(DEAL_TYPES, params.get("type")) ?? "",
    query: (params.get("q") ?? "").trim().slice(0, MAX_TEXT).trim(),
    source: SHOP_KEY.test(source) ? source : "",
    minDiscount: DISCOUNT_STEPS.some((step) => String(step) === discount) ? (discount as string) : "",
    minPrice,
    maxPrice,
    sort: oneOf(DEAL_SORTS, params.get("sort")) ?? "discount",
  };
}

// Only what was chosen, always in this order, so the same filters always have the same address.
// The default order is left out: "/deals" alone is every deal, biggest discount first.
export function dealsToUrl(state: AllDealsState): string {
  const params = new URLSearchParams();
  if (state.type) params.set("type", state.type);
  if (state.query.trim()) params.set("q", state.query.trim());
  if (state.source) params.set("source", state.source);
  if (state.minDiscount) params.set("min_discount", state.minDiscount);
  if (state.minPrice) params.set("min_price", state.minPrice);
  if (state.maxPrice) params.set("max_price", state.maxPrice);
  if (state.sort !== "discount") params.set("sort", state.sort);
  return params.toString();
}

/** The query for GET /api/v1/all-deals: the address's filters, the order always, a page size, and the next page's cursor. */
export function dealsRequest(state: AllDealsState, cursor?: string): URLSearchParams {
  const params = new URLSearchParams(dealsToUrl(state));
  params.set("sort", state.sort);
  params.set("limit", String(PAGE_SIZE));
  if (cursor) params.set("cursor", cursor);
  return params;
}

export function hasDealFilters(state: AllDealsState): boolean {
  return Boolean(state.type || state.query.trim() || state.source || state.minDiscount || state.minPrice || state.maxPrice);
}

/** Every filter and the words cleared; the order stays. */
export function withoutDealFilters(state: AllDealsState): AllDealsState {
  return { ...EMPTY_DEALS, sort: state.sort };
}

export type DealItem = {
  id: number;
  sourceKey: string;
  shop: string;
  title: string;
  category: string | null;
  // Forints as the API sends them, e.g. "21190" or "4990.50".
  price: string;
  deal: Deal;
  url: string;
  // https only: the page never loads a photo over plain http.
  images: string[];
  stock: "in_stock" | "out_of_stock" | "unknown";
  checkedAt: string | null;
  type: DealType | null;
  typeLabel: string | null;
};

const MONEY = /^\d{1,9}(\.\d{1,2})?$/;
const record = (value: unknown): Record<string, unknown> | null => (value && typeof value === "object" && !Array.isArray(value) ? (value as Record<string, unknown>) : null);
const shortText = (value: unknown, max: number) => (typeof value === "string" && value.trim() && value.trim().length <= max ? value.trim() : null);
const count = (value: unknown) => (typeof value === "number" && Number.isInteger(value) && value >= 0 ? value : null);

function webUrl(value: unknown, protocols: string[]): string | null {
  if (typeof value !== "string" || value.length > 2048) return null;
  try {
    const url = new URL(value);
    return protocols.includes(url.protocol) && url.hostname ? url.href : null;
  } catch {
    return null;
  }
}

/**
 * One deal the page can show honestly, or null. An item without a readable price, a deal the card
 * can label, an old price above the price now, or a link that opens a web page is dropped.
 * Photos keep only https addresses. A type the page does not know keeps the API's label alone.
 */
export function parseDealItem(raw: unknown): DealItem | null {
  const item = record(raw);
  if (!item) return null;
  const id = item.id;
  if (typeof id !== "number" || !Number.isSafeInteger(id) || id < 1) return null;
  const sourceKey = typeof item.source_key === "string" && SHOP_KEY.test(item.source_key) ? item.source_key : null;
  const title = typeof item.title === "string" ? item.title.trim().slice(0, 300) : "";
  const price = typeof item.price_amount === "string" && MONEY.test(item.price_amount) ? item.price_amount : null;
  const deal = parseDeal(item.deal);
  const url = webUrl(item.source_url, ["https:", "http:"]);
  if (!sourceKey || !title || !price || item.currency !== "HUF" || !deal || !url) return null;
  if (Number(deal.was) <= Number(price)) return null;
  const images = Array.isArray(item.image_urls) ? item.image_urls.map((image) => webUrl(image, ["https:"])).filter((image): image is string => image !== null).slice(0, 4) : [];
  const stock = item.availability_status === "in_stock" || item.availability_status === "out_of_stock" ? item.availability_status : "unknown";
  const checkedAt = typeof item.last_checked_at === "string" && !Number.isNaN(Date.parse(item.last_checked_at)) ? item.last_checked_at : null;
  const type = isDealType(item.type) ? item.type : null;
  return {
    id,
    sourceKey,
    shop: shortText(item.source_name, 80) ?? sourceKey,
    title,
    category: shortText(item.category, 80),
    price,
    deal,
    url,
    images,
    stock,
    checkedAt,
    type,
    typeLabel: type ? TYPE_LABELS[type] : shortText(item.type_label, 40),
  };
}

export type DealFacets = {
  // Each known type once, with how many deals it holds under the other filters.
  types: { key: DealType; count: number }[];
  shops: { key: string; name: string; count: number }[];
  // How many deals reach at least `min` percent off.
  discounts: { min: number; count: number }[];
  // Every deal that matches the filters, across all pages; null when the API did not say.
  total: number | null;
};

/** The first page's counts, or null when the response has none (later pages). */
export function parseDealFacets(raw: unknown): DealFacets | null {
  const body = record(raw);
  if (!body) return null;
  const types: DealFacets["types"] = [];
  for (const entry of Array.isArray(body.types) ? body.types : []) {
    const item = record(entry);
    const key = isDealType(item?.key) ? item.key : null;
    const amount = count(item?.count);
    if (key && amount !== null && !types.some((type) => type.key === key)) types.push({ key, count: amount });
  }
  const shops: DealFacets["shops"] = [];
  for (const entry of Array.isArray(body.shops) ? body.shops : []) {
    const item = record(entry);
    const key = typeof item?.key === "string" && SHOP_KEY.test(item.key) ? item.key : null;
    const amount = count(item?.count);
    if (key && amount !== null && amount > 0 && !shops.some((shop) => shop.key === key)) shops.push({ key, name: shortText(item?.name, 80) ?? key, count: amount });
    if (shops.length === 100) break;
  }
  const discounts: DealFacets["discounts"] = [];
  for (const entry of Array.isArray(body.discounts) ? body.discounts : []) {
    const item = record(entry);
    const min = count(item?.min);
    const amount = count(item?.count);
    if (min !== null && min >= 1 && min <= 90 && amount !== null && !discounts.some((step) => step.min === min)) discounts.push({ min, count: amount });
  }
  return { types, shops, discounts, total: count(body.total) };
}

export type DealsPage = { items: DealItem[]; nextCursor: string | null; facets: DealFacets | null };

/** A whole response, or null when it is not one; items the page cannot show are left out. */
export function parseDealsPage(raw: unknown): DealsPage | null {
  const body = record(raw);
  if (!body || !Array.isArray(body.items)) return null;
  const items = body.items.map(parseDealItem).filter((item): item is DealItem => item !== null);
  const cursor = typeof body.next_cursor === "string" && body.next_cursor.length > 0 && body.next_cursor.length <= 1000 ? body.next_cursor : null;
  return { items, nextCursor: cursor, facets: parseDealFacets(body.facets) };
}

/** A next page added under the cards already shown; a deal already on screen is not shown twice. */
export function appendDeals(shown: DealItem[], next: DealItem[]): DealItem[] {
  const seen = new Set(shown.map((item) => item.id));
  const added: DealItem[] = [];
  for (const item of next) {
    if (seen.has(item.id)) continue;
    seen.add(item.id);
    added.push(item);
  }
  return [...shown, ...added];
}

export type TypeChip = { key: DealType | ""; label: string; count: number | null };

/**
 * "All" and one chip per type, in a fixed order so chips never jump while counts change.
 * With counts, a type with no deals hides unless it is the one chosen; without counts (the
 * request failed) every type shows, so the shopper can still move on.
 */
export function typeChips(facets: DealFacets | null, chosen: DealType | ""): TypeChip[] {
  if (!facets) return [{ key: "", label: "All", count: null }, ...DEAL_TYPES.map((key) => ({ key, label: TYPE_LABELS[key], count: null }))];
  const counts = new Map(facets.types.map((type) => [type.key, type.count]));
  const all = facets.types.length ? facets.types.reduce((sum, type) => sum + type.count, 0) : facets.total;
  const chips: TypeChip[] = [{ key: "", label: "All", count: all }];
  for (const key of DEAL_TYPES) {
    const amount = counts.get(key) ?? 0;
    if (amount > 0 || key === chosen) chips.push({ key, label: TYPE_LABELS[key], count: amount });
  }
  return chips;
}

/** "Electronics deals for “tv”", "Deals for “tv”", "Electronics deals" or "Every deal". */
export function dealsHeading(state: Pick<AllDealsState, "type" | "query">): string {
  const words = state.query.trim();
  const kind = state.type ? `${TYPE_LABELS[state.type]} deals` : words ? "Deals" : "Every deal";
  return words ? `${kind} for “${words}”` : kind;
}

/** "24 of 51 deals" while more can load; "51 deals" once everything is shown. */
export function dealCountText(shown: number, total: number | null, hasMore: boolean): string {
  const deals = (amount: number) => `${amount} ${amount === 1 ? "deal" : "deals"}`;
  if (!hasMore) return deals(shown);
  return total !== null && total > shown ? `${shown} of ${deals(total)}` : `${deals(shown)} so far`;
}

const money = new Intl.NumberFormat("hu-HU", { maximumFractionDigits: 0 });

/** The forint amount without its unit, grouped the Hungarian way: "21 190", "14 990,50". */
export function formatHuf(amount: string): string {
  const [whole, fraction] = amount.split(".");
  return `${money.format(BigInt(whole))}${fraction ? `,${fraction}` : ""}`;
}
