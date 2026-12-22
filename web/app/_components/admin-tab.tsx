"use client";

import Link from "next/link";
import { useSyncExternalStore } from "react";
import { ADMIN_HINT_EVENT, hasAdminHint } from "../../lib/admin";
import { ADMIN_SECTION } from "../../lib/sections";

// The cookie can change at sign-in or sign-out on this tab (the admin page sends the event), or in
// another tab (seen when this one gets focus again).
function subscribe(changed: () => void) {
  window.addEventListener(ADMIN_HINT_EVENT, changed);
  window.addEventListener("focus", changed);
  return () => {
    window.removeEventListener(ADMIN_HINT_EVENT, changed);
    window.removeEventListener("focus", changed);
  };
}

// The header's Admin tab: only for a signed-in owner, read from the API's harmless hint cookie so
// public pages make no extra call. The server render never shows it, so cached pages stay the same
// for everyone. On the admin pages it always shows, marked as the current tab.
export function AdminTab({ current }: { current: boolean }) {
  const signedIn = useSyncExternalStore(subscribe, () => hasAdminHint(document.cookie), () => false);
  if (!signedIn && !current) return null;
  return <Link className="header-tab button-sm" href={ADMIN_SECTION.href} aria-current={current ? "page" : undefined}>{ADMIN_SECTION.label}</Link>;
}
