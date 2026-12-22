// What the Search and Deals tabs showed last, kept in this browser tab's memory while the shopper
// moves between them, so going back shows the same results at once instead of asking the API
// again. Each tab also keeps its last address, which the header's tab links return to. A reload
// or a new browser tab starts empty, and results older than KEEP_MS are asked for again.

export type TabKey = "search" | "deals";

// Prices on screen are re-checked live after 13 hours (lib/recheck.ts), and the catalogue changes
// a few times a day, so a quarter of an hour old is still the same answer.
export const KEEP_MS = 15 * 60 * 1000;
// A few recent addresses, so Back and Forward between recent searches are instant too.
export const MAX_KEPT = 6;

type Kept = { tab: TabKey; address: string; savedAt: number; value: unknown };

export type TabMemory = {
  /**
   * Keeps what `address` (the page's `?…` part, "" for none) shows now, and makes it the tab's last
   * address. `fetchedAt` (ms) is when the API sent it, so showing kept results again never makes
   * them look newer than they are.
   */
  remember<T>(tab: TabKey, address: string, value: T, fetchedAt?: number): void;
  /** What `address` showed, or null when nothing is kept or it is older than KEEP_MS. */
  recall<T>(tab: TabKey, address: string): T | null;
  /** The shopper is on `address` now, with nothing worth keeping (the start page, a failed search). */
  visit(tab: TabKey, address: string): void;
  /** The tab's last address, "" before any. */
  lastAddress(tab: TabKey): string;
  /** Calls `changed` when a last address changes; returns the unsubscribe. */
  subscribe(changed: () => void): () => void;
};

export function createTabMemory(clock: () => number = Date.now): TabMemory {
  const kept: Kept[] = []; // oldest first
  const last = new Map<TabKey, string>();
  const listeners = new Set<() => void>();
  const find = (tab: TabKey, address: string) => kept.findIndex((entry) => entry.tab === tab && entry.address === address);

  function visit(tab: TabKey, address: string) {
    if (last.get(tab) === address) return;
    last.set(tab, address);
    for (const changed of listeners) changed();
  }

  return {
    remember(tab, address, value, fetchedAt = clock()) {
      const index = find(tab, address);
      if (index >= 0) kept.splice(index, 1);
      kept.push({ tab, address, savedAt: fetchedAt, value });
      if (kept.length > MAX_KEPT) kept.splice(0, kept.length - MAX_KEPT);
      visit(tab, address);
    },
    recall<T>(tab: TabKey, address: string) {
      const index = find(tab, address);
      if (index < 0) return null;
      if (clock() - kept[index].savedAt > KEEP_MS) {
        kept.splice(index, 1);
        return null;
      }
      return kept[index].value as T;
    },
    visit,
    lastAddress: (tab) => last.get(tab) ?? "",
    subscribe(changed) {
      listeners.add(changed);
      return () => listeners.delete(changed);
    },
  };
}

// One memory for the whole browser tab: client-side navigation keeps this module loaded.
export const tabMemory = createTabMemory();

/**
 * Where a header tab goes: its own page with the last address the shopper had there. The search
 * tab opens at the results, as a shared search link does.
 */
export function tabHref(tab: TabKey, base: string, address: string): string {
  if (!address) return base;
  return tab === "search" ? `${base}${address}#results` : `${base}${address}`;
}
