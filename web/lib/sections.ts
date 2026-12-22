// The header's two tabs: Search, the clothing search, and Deals, discounts from shops of every kind.
// Deals was the All deals tab at /all-deals until 2026-12-22; next.config.ts sends old links here.
import type { DealType } from "./all-deals.ts";
import { ON_SALE_SEARCH, searchToUrl } from "./search-url.ts";

export type Section = "search" | "deals";

export const SECTIONS: readonly { key: Section; label: string; href: string }[] = [
  { key: "search", label: "Search", href: "/" },
  { key: "deals", label: "Deals", href: "/deals" },
];

/**
 * Fashion deals in the clothing search, with the On sale filter on and the results in view, where
 * size, gender and colour can narrow them. Null for every other type: only clothes have those filters.
 */
export function clothingSaleHref(type: DealType | ""): string | null {
  return type === "fashion" ? `/?${searchToUrl(ON_SALE_SEARCH)}#results` : null;
}
