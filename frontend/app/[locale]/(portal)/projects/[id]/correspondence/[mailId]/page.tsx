"use client";

import { use } from "react";

import { CorrespondenceView } from "@/components/pmo/CorrespondenceView";

/** One mail beside the project's mail register (the register is hidden on narrow screens). */
export default function PmoMailPage({
  params,
}: {
  params: Promise<{ id: string; mailId: string }>;
}) {
  const { id: projectId, mailId } = use(params);
  return <CorrespondenceView projectId={projectId} selectedId={mailId} />;
}
