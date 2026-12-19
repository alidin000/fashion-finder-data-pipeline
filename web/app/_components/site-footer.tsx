import { BrandMark } from "./brand-mark";

// The footer shared by the search page and the 404: the mark, the promise in one line, and any
// notes the page must make about its data. `reveal` lets the search page fade it in on scroll.
export function SiteFooter({ children, reveal = false }: { children?: React.ReactNode; reveal?: boolean }) {
  return (
    <footer className="site-footer" data-reveal={reveal || undefined}>
      <div className="site-shell footer-inner">
        <div className="footer-brand">
          <BrandMark size={32} />
          <p className="footer-brand-text"><span className="footer-name body-4">Fashion Finder</span><span className="caption-2">Hungarian fashion, priced in forint.</span></p>
        </div>
        {children && <div className="footer-notes caption-2">{children}</div>}
      </div>
    </footer>
  );
}
