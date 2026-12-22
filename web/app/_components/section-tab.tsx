"use client";

import Link from "next/link";
import { useSyncExternalStore } from "react";
import type { Section } from "../../lib/sections";
import { tabHref, tabMemory } from "../../lib/tab-memory";

// A header tab that returns to the shopper's last search or deals filters, kept in memory by
// lib/tab-memory.ts, so switching tabs and back shows the same results. The current tab keeps its
// plain address, so pressing it still starts over. The server render and the first client render
// use the plain address, so hydration matches; the kept one follows.
export function SectionTab({ section, label, href, current, onActivate }: { section: Section; label: string; href: string; current: boolean; onActivate?: () => void }) {
  const target = useSyncExternalStore(tabMemory.subscribe, () => (current ? href : tabHref(section, href, tabMemory.lastAddress(section))), () => href);
  return (
    <Link
      className="header-tab button-sm"
      href={target}
      aria-current={current ? "page" : undefined}
      onClick={onActivate ? (event) => { event.preventDefault(); onActivate(); } : undefined}
    >
      {label}
    </Link>
  );
}
