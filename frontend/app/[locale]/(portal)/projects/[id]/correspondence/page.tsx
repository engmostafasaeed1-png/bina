"use client";

import { use } from "react";

import { CorrespondenceView } from "@/components/pmo/CorrespondenceView";

/** The project's Aconex mail register, the first mail shown beside it on wide screens. */
export default function PmoCorrespondencePage({ params }: { params: Promise<{ id: string }> }) {
  const { id: projectId } = use(params);
  return <CorrespondenceView projectId={projectId} />;
}
