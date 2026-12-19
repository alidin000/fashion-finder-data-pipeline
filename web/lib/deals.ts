// A deal on one offer, as the API gives it, and the words a card shows for it.
// The API is a separate system, so its answer is checked here, not trusted.

export type Deal = {
  was: string;
  percent: number;
  // "shop": the shop shows a crossed-out regular price. "tracked": our own price history saw it fall.
  basis: "shop" | "tracked";
};

const MONEY = /^\d{1,9}(\.\d{1,2})?$/;

export function parseDeal(value: unknown): Deal | null {
  if (!value || typeof value !== "object") return null;
  const { was, percent, basis } = value as Record<string, unknown>;
  if (typeof was !== "string" || !MONEY.test(was)) return null;
  if (typeof percent !== "number" || !Number.isInteger(percent) || percent < 1 || percent > 90) return null;
  if (basis !== "shop" && basis !== "tracked") return null;
  return { was, percent, basis };
}

/**
 * "−33%" for the photo corner, "Was 14 990 Ft" under the price, and a line that says where the
 * old price comes from, so a price drop we only saw ourselves is not passed off as the shop's sale.
 */
export function dealLabels(deal: Deal, formatHuf: (amount: string) => string): { badge: string; was: string; source: string } {
  const was = `${formatHuf(deal.was)} Ft`;
  return {
    badge: `−${deal.percent}%`,
    was: `Was ${was}`,
    source: deal.basis === "shop" ? `On sale at the shop: ${deal.percent}% off ${was}` : `Price drop we tracked: ${deal.percent}% below its lowest price of the 30 days before`,
  };
}
