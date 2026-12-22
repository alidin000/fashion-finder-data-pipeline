import type { Metadata, ResolvingMetadata } from "next";
import { AllDeals } from "./all-deals";

const title = "Deals | Fashion Finder";
const description = "Discounts from Hungarian shops of every kind, from clothes and electronics to books, filtered by type, discount, shop and price in forint.";

// The share text says Deals. A page's openGraph and twitter replace the layout's whole, so the
// site's share image (app/opengraph-image.tsx) is carried over from the layout.
export async function generateMetadata(_props: unknown, parent: ResolvingMetadata): Promise<Metadata> {
  const shared = await parent;
  return {
    title,
    description,
    openGraph: { type: "website", siteName: "Fashion Finder", title, description, images: shared.openGraph?.images },
    twitter: { card: "summary_large_image", title, description, images: shared.twitter?.images },
  };
}

// The Deals tab. Its filters live in the page address, which the client view reads and writes.
export default function DealsPage() {
  return <AllDeals />;
}
