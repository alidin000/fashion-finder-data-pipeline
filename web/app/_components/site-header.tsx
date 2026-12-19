import Link from "next/link";
import { BrandMark } from "./brand-mark";

// The address of the Deals tab: everything on sale, biggest discount first.
export const DEALS_HREF = "/?on_sale=1#results";

// The floating header bar shared by the search page and the 404. `current` marks the brand link
// as the page the shopper is on. On the search page `onDeals` opens the deals in place; elsewhere
// the Deals tab is a plain link to them.
export function SiteHeader({ current = false, onDeals, dealsCurrent = false }: { current?: boolean; onDeals?: () => void; dealsCurrent?: boolean }) {
  return (
    <header className="site-header">
      <div className="header-bar">
        <Link className="brand" href="/" aria-current={current ? "page" : undefined}>
          <BrandMark className="brand-mark" size={40} />
          <span className="brand-name body-4">Fashion Finder</span>
        </Link>
        <nav className="header-nav" aria-label="Sections">
          <Link className="header-tab button-sm" href={DEALS_HREF} aria-current={dealsCurrent ? "page" : undefined} onClick={onDeals ? (event) => { event.preventDefault(); onDeals(); } : undefined}>Deals</Link>
        </nav>
        <span className="market-label caption-3">Hungary · HUF</span>
      </div>
    </header>
  );
}
