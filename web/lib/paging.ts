// Text results arrive a page at a time and load by themselves as the shopper nears the end.

/** "20 offers so far" while more can load; "87 offers" once everything is shown. */
export function countText(count: number, hasMore: boolean): string {
  const offers = `${count} ${count === 1 ? "offer" : "offers"}`;
  return hasMore ? `${offers} so far` : offers;
}
