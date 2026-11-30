"use client";

import { useSearchParams } from "next/navigation";
import { Suspense, use } from "react";

import { ToolHeader } from "@/components/pmo/ToolHeader";
import { TenderList } from "@/components/tenders/TenderList";
import { SkeletonCards } from "@/components/ui/Skeleton";

/**
 * The project's tenders (module `tender_analysis`): status cards, a search, saved views and the
 * table, with "New tender" for an editor. `?tab=` names the tab a tender opens on. The boundary
 * lets the page render statically without the query.
 */
export default function TendersPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  return (
    <section className="space-y-3">
      <ToolHeader tool="tenders" />
      <Suspense fallback={<SkeletonCards />}>
        <Tenders projectId={id} />
      </Suspense>
    </section>
  );
}

function Tenders({ projectId }: { projectId: string }) {
  const tab = useSearchParams()?.get("tab") ?? null;
  return <TenderList projectId={projectId} openTab={tab} />;
}
