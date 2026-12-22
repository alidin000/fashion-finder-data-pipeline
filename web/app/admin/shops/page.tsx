import type { Metadata } from "next";
import { ShopsView } from "../_components/shops-view";

export const metadata: Metadata = { title: "Shops · Admin | Fashion Finder" };

// Every configured shop: its last check, what changed, and whether the config keeps it out of runs.
export default function AdminShopsPage() {
  return <ShopsView />;
}
