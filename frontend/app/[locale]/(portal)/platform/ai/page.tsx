"use client";

import { Suspense } from "react";

import { ProviderList } from "@/components/platform/ai/ProviderList";
import { SkeletonCards } from "@/components/ui/Skeleton";

/**
 * The Providers tab of the AI console: list, add, edit, test and delete providers, with their
 * accuracy results. The heading, the owner gate and the master switch are in the layout. The
 * boundary lets the page render statically without the query the filters keep.
 */
export default function PlatformAiProvidersPage() {
  return (
    <Suspense fallback={<SkeletonCards />}>
      <ProviderList />
    </Suspense>
  );
}
