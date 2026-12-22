import type { NextConfig } from "next";

// The browser calls the API on this origin (via the rewrite below) or on NEXT_PUBLIC_API_BASE_URL.
function apiOrigin() {
  try {
    const origin = new URL(process.env.NEXT_PUBLIC_API_BASE_URL ?? "").origin;
    return origin === "null" ? "" : ` ${origin}`;
  } catch {
    return "";
  }
}

// Conservative CSP without nonces, following the Next 16 guide: Next inlines its bootstrap scripts, and
// dev needs 'unsafe-eval'. Retailer image CDNs vary and photo previews are blob: URLs.
const contentSecurityPolicy = [
  "default-src 'self'",
  `script-src 'self' 'unsafe-inline'${process.env.NODE_ENV === "development" ? " 'unsafe-eval'" : ""}`,
  "style-src 'self' 'unsafe-inline'",
  "img-src 'self' https: data: blob:",
  `connect-src 'self'${apiOrigin()}`,
  "font-src 'self'",
  "object-src 'none'",
  "base-uri 'self'",
  "form-action 'self'",
  "frame-ancestors 'none'",
].join("; ");

// Server-side target of the /api/v1 rewrite. Render's `fromService` hostport is "host:port"
// without a scheme, and private network traffic is plain HTTP.
function apiTarget() {
  const configured = process.env.FASHION_FINDER_API_INTERNAL_URL || "http://127.0.0.1:8000";
  return /^https?:\/\//.test(configured) ? configured : `http://${configured}`;
}

const nextConfig: NextConfig = {
  reactStrictMode: true,
  // Self-contained server.js with only the traced node_modules, for the Docker image.
  output: "standalone",
  experimental: {
    // The /api/v1 rewrite gives up after 30 s by default and answers a bare 500. The free API
    // can take longer: waking from sleep restores the catalogue first, and the live Deals
    // search took 23–65 s on 2026-12-20, so shoppers saw "Search failed (500)".
    proxyTimeout: 90_000,
  },
  // All deals became the Deals tab, moving from /all-deals to /deals, on 2026-12-22. Old links and
  // bookmarks land on it with their filters: a redirect keeps the query string. The API keeps
  // /api/v1/all-deals.
  async redirects() {
    return [{ source: "/all-deals", destination: "/deals", permanent: true }];
  },
  async rewrites() {
    return [{ source: "/api/v1/:path*", destination: `${apiTarget()}/api/v1/:path*` }];
  },
  async headers() {
    return [
      { source: "/(.*)", headers: [{ key: "Content-Security-Policy", value: contentSecurityPolicy }] },
      // The owner's admin pages stay out of search engines; the pages also say so in a meta tag.
      { source: "/admin/:path*", headers: [{ key: "X-Robots-Tag", value: "noindex, nofollow" }] },
    ];
  },
};

export default nextConfig;
