"use client";

import { use } from "react";

import { ClaimReview } from "@/components/notices/ClaimReview";

/** One claim of a developer project, to review (reached from the Claims tab of Contract). */
export default function ClaimPage({
  params,
}: {
  params: Promise<{ id: string; claimId: string }>;
}) {
  const { id: projectId, claimId } = use(params);
  return <ClaimReview projectId={projectId} claimId={claimId} />;
}
