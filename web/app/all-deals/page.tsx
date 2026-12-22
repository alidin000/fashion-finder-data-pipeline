import type { Metadata } from "next";
import { AllDeals } from "./all-deals";

export const metadata: Metadata = {
  title: "All deals | Fashion Finder",
  description: "Discounts from Hungarian shops of every kind, from electronics to books, filtered by type, discount, shop and price in forint.",
};

// The All deals tab. Its filters live in the page address, which the client view reads and writes.
export default function AllDealsPage() {
  return <AllDeals />;
}
