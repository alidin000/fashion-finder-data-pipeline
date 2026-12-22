import Link from "next/link";
import { BrandMark } from "./brand-mark";

// The address of the Deals tab: everything on sale, biggest discount first.
export const DEALS_HREF = "/?on_sale=1#results";

// The address of the All deals tab: discounts from shops of every kind, not only fashion.
export const ALL_DEALS_HREF = "/all-deals";

// The header bar shared by the search page, All deals and the 404: a plain full-width strip that
// stays at the top. `current` marks the brand link as the page the shopper is on. On the search
// page `onDeals` opens the deals in place and `onSearch` returns to the search box; elsewhere both
// are plain links. `allDealsCurrent` marks the All deals tab on its own page.
export function SiteHeader({ current = false, onDeals, dealsCurrent = false, onSearch, allDealsCurrent = false }: { current?: boolean; onDeals?: () => void; dealsCurrent?: boolean; onSearch?: () => void; allDealsCurrent?: boolean }) {
  return (
    <header className="site-header">
      <div className="header-bar site-shell">
        <Link className="brand" href="/" aria-current={current ? "page" : undefined}>
          <BrandMark className="brand-mark" size={32} />
          <span className="brand-name body-4">Fashion Finder</span>
        </Link>
        <nav className="header-nav" aria-label="Sections">
          <Link className="header-tab button-sm" href="/" onClick={onSearch ? (event) => { event.preventDefault(); onSearch(); } : undefined}>Search</Link>
          <Link className="header-tab button-sm" href={DEALS_HREF} aria-current={dealsCurrent ? "page" : undefined} onClick={onDeals ? (event) => { event.preventDefault(); onDeals(); } : undefined}>Deals</Link>
          <Link className="header-tab button-sm" href={ALL_DEALS_HREF} aria-current={allDealsCurrent ? "page" : undefined}>All deals</Link>
        </nav>
        <span className="market-label caption-3">Hungary · HUF</span>
      </div>
    </header>
  );
}
