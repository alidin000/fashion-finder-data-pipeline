// What the results bar says about the search it shows, so the shopper sees how it was read.
import type { SearchState } from "./search-url.ts";

const forint = new Intl.NumberFormat("hu-HU", { maximumFractionDigits: 0 });

/**
 * "Results for" + "“black jacket”"; "Like your photo" for a photo search; "Your finds" for filters
 * alone. The lead is separate so a narrow screen can keep it for screen readers only.
 */
export function resultsHeading(kind: "text" | "photo", query: string): { lead: string; subject: string } {
  if (kind === "photo") return { lead: "", subject: "Like your photo" };
  const words = query.trim();
  return words ? { lead: "Results for", subject: `“${words}”` } : { lead: "", subject: "Your finds" };
}

/** The filters a search used, in the form's words: "Coats · black · size M · under 15 000 Ft · Reserved". */
export function filterSummary(state: Pick<SearchState, "category" | "colour" | "size" | "maxPrice" | "source">, shopName: (key: string) => string): string {
  const parts = [
    state.category ? state.category[0].toUpperCase() + state.category.slice(1) : "",
    state.colour.trim(),
    state.size.trim() ? `size ${state.size.trim()}` : "",
    /^\d+$/.test(state.maxPrice) ? `under ${forint.format(Number(state.maxPrice))} Ft` : "",
    state.source ? shopName(state.source) : "",
  ];
  return parts.filter(Boolean).join(" · ");
}
