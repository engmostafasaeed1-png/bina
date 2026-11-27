"use client";

import { use } from "react";

import { DeadlinesView } from "@/components/notices/DeadlinesView";

/** The Deadlines list kept to this project. */
export default function ProjectDeadlinesPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  return <DeadlinesView fixedProjectId={id} />;
}
