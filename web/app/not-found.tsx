import type { Metadata } from "next";
import Link from "next/link";
import { EXAMPLE_SEARCHES, exampleHref } from "./_components/example-searches";
import { Icon } from "./_components/icons";
import { SiteFooter } from "./_components/site-footer";
import { SiteHeader } from "./_components/site-header";

export const metadata: Metadata = {
  title: "Page not found | Fashion Finder",
  description: "This address is not part of Fashion Finder.",
};

export default function NotFound() {
  return (
    <>
      <SiteHeader />
      <main id="main" tabIndex={-1}>
        <div className="site-shell">
          <section className="not-found" aria-labelledby="not-found-title">
            <div className="not-found-copy">
              <span className="eyebrow caption-3">Error 404 · Page not found</span>
              <h1 id="not-found-title" className="hero-title heading-4 md:heading-2">Sold out, or never in stock.</h1>
              <p className="hero-lede title-2">This address is not part of Fashion Finder. The link may be old or mistyped.</p>
              <Link className="btn btn-primary button-md" href="/"><Icon name="arrow-left" />Back to search</Link>
              <div className="try-row">
                <span className="try-label caption-3" id="try-label">Or try</span>
                {EXAMPLE_SEARCHES.map((example) => <Link className="chip-button button-xsm" href={exampleHref(example.text)} key={example.text} lang={example.lang} aria-describedby="try-label">{example.text}</Link>)}
              </div>
            </div>
            {/* Decorative: the empty tag of a page that is not on the rail. */}
            <div className="hero-art lost-art" aria-hidden="true">
              <span className="rail" />
              <div className="rail-tags">
                <div className="swing-tag is-cheapest">
                  <div className="tag-body">
                    <span className="tag-hole" />
                    <span className="tag-word heading-6">404</span>
                    <span className="tag-gloss caption-4">page</span>
                    <span className="art-silhouette coat" />
                    <span className="tag-price body-1">Sold out</span>
                  </div>
                </div>
              </div>
            </div>
          </section>
        </div>
      </main>
      <SiteFooter />
    </>
  );
}
