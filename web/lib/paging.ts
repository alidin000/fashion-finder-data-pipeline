// Text results arrive a page at a time. The next page loads by itself as the shopper nears the end
// of the list; after AUTO_PAGES pages in a row it waits for one press, so the footer stays reachable.

export const AUTO_PAGES = 4;

export type NextPage = "auto" | "button" | "end";

/** How the next page arrives: by itself, on a press, or not at all because everything is shown. */
export function nextPage(hasMore: boolean, autoLoaded: number): NextPage {
  if (!hasMore) return "end";
  return autoLoaded < AUTO_PAGES ? "auto" : "button";
}

/** "20 offers so far" while more can load; "87 offers" once everything is shown. */
export function countText(count: number, hasMore: boolean): string {
  const offers = `${count} ${count === 1 ? "offer" : "offers"}`;
  return hasMore ? `${offers} so far` : offers;
}
