import type { Metadata, Viewport } from "next";
import { Fraunces, Geist } from "next/font/google";
import "./globals.css";

// Downloaded at build time and served from this origin, so the CSP's font-src 'self' holds.
// One variable file; the text styles use 400 to 600 only. No Arial-based metric fallback.
const geist = Geist({
  subsets: ["latin"],
  display: "swap",
  variable: "--font-geist",
  adjustFontFallback: false,
  fallback: ["ui-sans-serif", "system-ui", "sans-serif"],
});

// The serif display face for headings (SIL Open Font License). The optical-size axis keeps it
// crisp from heading-6 to heading-1. Hungarian ő and ű come from the latin-ext file, fetched
// on demand by unicode-range. Keeps the Times-based metric fallback to limit layout shift.
const fraunces = Fraunces({
  subsets: ["latin"],
  axes: ["opsz"],
  display: "swap",
  variable: "--font-fraunces",
  fallback: ["Georgia", "ui-serif", "serif"],
});

const title = "Fashion Finder | Hungarian fashion, priced in forint";
const description = "Describe the piece and your budget in English or Hungarian, or start from a photo, then compare Hungarian fashion offers in forint.";

export const metadata: Metadata = {
  // The public demo address from the README; share images need an absolute URL.
  metadataBase: new URL("https://fashion-finder-web.onrender.com"),
  title,
  description,
  applicationName: "Fashion Finder",
  openGraph: { type: "website", siteName: "Fashion Finder", title, description },
  twitter: { card: "summary_large_image", title, description },
};

export const viewport: Viewport = {
  themeColor: "#f8f6f1",
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="en" className={`${geist.variable} ${fraunces.variable}`}>
      <body>
        <a className="skip-link button-sm" href="#main">Skip to content</a>
        {children}
      </body>
    </html>
  );
}
