import type { Metadata } from "next";
import { Suspense } from "react";

import { MapPage } from "./MapPage";

export const metadata: Metadata = {
  title: "Map",
  description: "See which companies are hiring near you, across India.",
};

export default function Page() {
  return (
    <Suspense fallback={<div className="bg-muted h-dvh w-full animate-pulse" />}>
      <MapPage />
    </Suspense>
  );
}
