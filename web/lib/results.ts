// What the results bar says about the search it shows, so the shopper sees how it was read.
// The filters it used show as removable chips (lib/filters.ts).

/**
 * "Results for" + "“black jacket”"; "Like your photo" for a photo search; "Your finds" for filters
 * alone; "On sale now" for the On sale filter alone. The lead is separate so a narrow screen can
 * keep it for screen readers only.
 */
export function resultsHeading(kind: "text" | "photo", query: string, onSale = false): { lead: string; subject: string } {
  if (kind === "photo") return { lead: "", subject: "Like your photo" };
  const words = query.trim();
  if (words) return { lead: onSale ? "Deals for" : "Results for", subject: `“${words}”` };
  return { lead: "", subject: onSale ? "On sale now" : "Your finds" };
}
