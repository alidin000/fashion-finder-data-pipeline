import type { Metadata } from "next";
import { AdminShell } from "./_components/admin-shell";

// The owner's admin: Pipelines (/admin) and Shops (/admin/shops). It talks to the API's
// /api/v1/admin/* through this site's /api/v1 rewrite. Never indexed: next.config.ts also sends
// X-Robots-Tag on these pages.
export const metadata: Metadata = {
  title: "Admin | Fashion Finder",
  description: "The site owner's admin for the crawl pipelines and shops.",
  robots: { index: false, follow: false, nocache: true, googleBot: { index: false, follow: false } },
};

export default function AdminLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return <AdminShell>{children}</AdminShell>;
}
