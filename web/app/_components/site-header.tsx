import Link from "next/link";
import { type HeaderTab, SECTIONS } from "../../lib/sections";
import { AdminTab } from "./admin-tab";
import { BrandMark } from "./brand-mark";

// The header bar shared by the search page, Deals, the admin and the 404: a plain full-width strip
// that stays at the top, with the two tabs, and Admin for a signed-in owner. `current` marks the tab
// of the page the shopper is on. On the search page `onSearch` returns to the search box in place,
// keeping the results; elsewhere Search is a plain link.
export function SiteHeader({ current, onSearch }: { current?: HeaderTab; onSearch?: () => void }) {
  return (
    <header className="site-header">
      <div className="header-bar site-shell">
        <Link className="brand" href="/">
          <BrandMark className="brand-mark" size={32} />
          <span className="brand-name body-4">Fashion Finder</span>
        </Link>
        <nav className="header-nav" aria-label="Sections">
          {SECTIONS.map((section) => {
            const inPlace = section.key === "search" ? onSearch : undefined;
            return <Link key={section.key} className="header-tab button-sm" href={section.href} aria-current={current === section.key ? "page" : undefined} onClick={inPlace ? (event) => { event.preventDefault(); inPlace(); } : undefined}>{section.label}</Link>;
          })}
          <AdminTab current={current === "admin"} />
        </nav>
        <span className="market-label caption-3">Hungary · HUF</span>
      </div>
    </header>
  );
}
