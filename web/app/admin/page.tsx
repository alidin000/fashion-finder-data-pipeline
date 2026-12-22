import type { Metadata } from "next";
import { PipelinesView } from "./_components/pipelines-view";

export const metadata: Metadata = { title: "Pipelines · Admin | Fashion Finder" };

// The Clothes and Deals pipelines: what each does, its schedule, the start buttons and last runs.
export default function AdminPipelinesPage() {
  return <PipelinesView />;
}
