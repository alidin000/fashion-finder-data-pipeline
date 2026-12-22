// Live price re-checks: the API reads a shown offer's shop page again when its last
// check is old (POST /api/v1/offers/{id}/recheck). The page asks for the first few
// stale offers on screen, one at a time, and updates those cards in place.

export type RecheckResult = "fresh" | "updated" | "unchanged" | "unavailable" | "gone" | "failed" | "busy" | "skipped";

export type RecheckAnswer<T> = { result: RecheckResult; offer: T | null; previous_price?: string; detail?: string };

export type RecheckNote = { kind: "checking" | "changed" | "gone"; text: string };

type Checkable = { id: number; last_checked_at?: string };

const HOUR = 3_600_000;
// How many cards one batch of results may re-check; the API also limits itself. Each
// re-check holds one of the API's two threads while the shop answers, so a search sets off
// a few, not a screenful.
export const RECHECK_PER_BATCH = 3;

const RESULTS: ReadonlySet<string> = new Set(["fresh", "updated", "unchanged", "unavailable", "gone", "failed", "busy", "skipped"]);

/** The answer, or null when the body is not a re-check answer. */
export function parseRecheck<T>(value: unknown): RecheckAnswer<T> | null {
  if (!value || typeof value !== "object") return null;
  const answer = value as Record<string, unknown>;
  if (typeof answer.result !== "string" || !RESULTS.has(answer.result)) return null;
  const offer = answer.offer && typeof answer.offer === "object" ? (answer.offer as T) : null;
  const previous = typeof answer.previous_price === "string" ? answer.previous_price : undefined;
  return { result: answer.result as RecheckResult, offer, ...(previous ? { previous_price: previous } : {}) };
}

/** Ids of shown offers whose price check is older than `afterHours`, in screen order, skipping `asked`. */
export function staleOfferIds(items: Checkable[], now: Date, afterHours: number, asked: ReadonlySet<number>, limit = RECHECK_PER_BATCH): number[] {
  const ids: number[] = [];
  for (const item of items) {
    if (ids.length >= limit) break;
    if (asked.has(item.id) || !item.last_checked_at) continue;
    const checked = Date.parse(item.last_checked_at);
    if (Number.isNaN(checked) || now.getTime() - checked < afterHours * HOUR) continue;
    ids.push(item.id);
  }
  return ids;
}

/** What the card says after an answer; null leaves the card as it was. */
export function recheckNote(answer: RecheckAnswer<unknown>, formatPrice: (amount: string) => string): RecheckNote | null {
  if (answer.result === "gone" || answer.result === "unavailable") return { kind: "gone", text: "No longer available at the shop" };
  if (answer.result === "updated" && answer.previous_price) return { kind: "changed", text: `Was ${formatPrice(answer.previous_price)} Ft` };
  return null;
}

/** The shown list with the re-checked offer swapped in; other answers leave it as it is. */
export function withRechecked<T extends Checkable>(items: T[], answer: RecheckAnswer<T>): T[] {
  const offer = answer.offer;
  if (!offer || (answer.result !== "updated" && answer.result !== "unchanged")) return items;
  return items.map((item) => (item.id === offer.id ? { ...item, ...offer } : item));
}
